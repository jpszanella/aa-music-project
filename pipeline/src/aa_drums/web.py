import asyncio
import json
import logging
import re
import shutil
import time
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Annotated, Any
from urllib.parse import urlsplit

from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.types import ASGIApp, Receive, Scope, Send

from aa_drums.accounts import Accounts
from aa_drums.accounts_api import AccountRoutes
from aa_drums.audio import check_duration, compress_to_mp3
from aa_drums.demo import synthesize_demo_song_mp3
from aa_drums.meter import check_meter
from aa_drums.models import TranscriptionArtifacts
from aa_drums.pipeline import PipelineConfig, run_pipeline
from aa_drums.rhythm import GRIDS, grid_slots
from aa_drums.separate import is_htdemucs_available
from aa_drums.source import download_audio_from_url, validate_media_url


class UrlTranscribeRequest(BaseModel):
    """JSON payload for transcribing audio directly from a URL (e.g. YouTube)."""

    url: str = Field(..., max_length=2048)
    title: str | None = Field(default=None, max_length=300)
    skip_separation: bool = False
    subdivision: int = 16
    bpm_hint: float | None = Field(default=None, ge=0, le=400)
    meter: str | None = Field(default=None, max_length=1000)


_ALLOWED_AUDIO_EXTS = {".mp3", ".wav", ".flac", ".ogg", ".m4a", ".aac", ".aiff", ".aif"}
_JOB_ID_RE = re.compile(r"^[a-f0-9]{12}$")
_MAX_UPLOAD_BYTES = 100 * 1024 * 1024  # 100 MB
_UPLOAD_CHUNK_BYTES = 1024 * 1024
_MAX_TITLE_CHARS = 120
_JOB_TTL_SEC = 24 * 3600
_MAX_REMEMBERED_RESULTS = 200
LOOPBACK_HOSTS = ["127.0.0.1", "localhost", "testserver"]

_SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": (
        "default-src 'self'; script-src 'self'; "
        "style-src 'self' 'unsafe-inline'; img-src 'self' data:; media-src 'self'; "
        "object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
    ),
}

_log = logging.getLogger(__name__)

_STATIC_DIR = Path(__file__).resolve().parent / "static"

_ARTIFACT_FILES: dict[str, tuple[str, str]] = {
    "pdf": ("sheet.pdf", "application/pdf"),
    "svg": ("sheet.svg", "image/svg+xml"),
    "html": ("sheet.html", "text/html; charset=utf-8"),
    "musicxml": ("sheet.musicxml", "application/vnd.recordare.musicxml+xml"),
    "midi": ("drums.mid", "audio/midi"),
    "tab": ("drums.txt", "text/plain; charset=utf-8"),
    "sync_map": ("sync_map.json", "application/json"),
    "report": ("report.json", "application/json"),
    "drums": ("drums.mp3", "audio/mpeg"),
    "drumless": ("drumless.mp3", "audio/mpeg"),
}


def _job_response_payload(
    job_id: str,
    job_dir: Path,
    artifacts: TranscriptionArtifacts | None = None,
) -> dict[str, Any]:
    report_path = job_dir / "report.json"
    sync_map_path = job_dir / "sync_map.json"
    if not report_path.exists() or not sync_map_path.exists():
        raise HTTPException(status_code=404, detail="Transcrição não encontrada.")

    report = json.loads(report_path.read_text(encoding="utf-8"))
    sync_map = json.loads(sync_map_path.read_text(encoding="utf-8"))

    rhythm_path = job_dir / "rhythm.json"  # absent in jobs made by older versions
    rhythm = json.loads(rhythm_path.read_text(encoding="utf-8")) if rhythm_path.exists() else []

    has_drums = (job_dir / "drums.mp3").exists()
    has_drumless = (job_dir / "drumless.mp3").exists()
    has_original = any(job_dir.glob("input.*"))

    urls: dict[str, str | None] = {
        "pdf": f"/api/jobs/{job_id}/files/pdf?download=1",
        "pdf_inline": f"/api/jobs/{job_id}/files/pdf",
        "svg": f"/api/jobs/{job_id}/files/svg",
        "svg_download": f"/api/jobs/{job_id}/files/svg?download=1",
        "html": f"/api/jobs/{job_id}/files/html",
        "musicxml": f"/api/jobs/{job_id}/files/musicxml?download=1",
        "midi": f"/api/jobs/{job_id}/files/midi?download=1",
        "tab": f"/api/jobs/{job_id}/files/tab?download=1",
        "original_audio": f"/api/jobs/{job_id}/audio/original" if has_original else None,
        "drums_audio": f"/api/jobs/{job_id}/files/drums" if has_drums else None,
        "drumless_audio": f"/api/jobs/{job_id}/files/drumless" if has_drumless else None,
    }

    return {
        "job_id": job_id,
        "title": report.get("title", "Partitura de Bateria"),
        "separation_engine": (
            artifacts.separation_engine if artifacts else report.get("separation_engine", "none")
        ),
        "report": report,
        "sync_map": sync_map,
        "rhythm": rhythm,
        "urls": urls,
    }


def _safe_job_dir(jobs_root: Path, job_id: str) -> Path:
    if not _JOB_ID_RE.match(job_id):
        raise HTTPException(status_code=400, detail="ID de transcrição inválido.")
    job_dir = jobs_root / job_id
    if not job_dir.is_dir():
        raise HTTPException(status_code=404, detail="Transcrição não encontrada.")
    return job_dir


def _clean_title(title: str | None, fallback: str) -> str:
    """Strip control characters (invalid in XML/SVG) and cap the length."""
    cleaned = "".join(c for c in (title or "") if c.isprintable()).strip()
    return cleaned[:_MAX_TITLE_CHARS] or fallback


def _clean_meter(meter: str | None) -> str | None:
    meter = (meter or "").strip().lower()
    if meter:
        try:
            check_meter(meter)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    return meter or None


def _remove_expired_jobs(root: Path, ttl_sec: float, keep: set[str]) -> None:
    cutoff = time.time() - ttl_sec
    for job in root.iterdir():
        if not job.is_dir() or not _JOB_ID_RE.match(job.name) or job.name in keep:
            continue
        if job.stat().st_mtime < cutoff:
            shutil.rmtree(job, ignore_errors=True)


async def _save_upload(upload: UploadFile, dest: Path, limit: int) -> None:
    """Stream an upload to disk, stopping as soon as it exceeds `limit` bytes."""
    size = 0
    with dest.open("wb") as out:
        while chunk := await upload.read(_UPLOAD_CHUNK_BYTES):
            size += len(chunk)
            if size > limit:
                raise HTTPException(status_code=413, detail="Arquivo excede o limite de 100 MB.")
            out.write(chunk)
    if size == 0:
        raise HTTPException(status_code=400, detail="O arquivo de áudio está vazio.")


class BehindProxy:
    """Take the visitor's address and scheme from the headers of the hosting's proxy.

    Only for servers that nobody can reach except through that proxy, which must overwrite both
    headers: otherwise visitors could invent an address and escape the limit of login attempts.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            headers = dict(scope["headers"])
            scope = dict(scope)
            if headers.get(b"x-forwarded-proto") == b"https":
                scope["scheme"] = "https"
            if address := headers.get(b"x-real-ip"):
                scope["client"] = (address.decode("latin-1"), 0)
        await self.app(scope, receive, send)


def create_app(
    jobs_root: Path | str | None = None,
    allowed_hosts: list[str] | None = None,
    max_upload_bytes: int = _MAX_UPLOAD_BYTES,
    require_login: bool = False,
    invite: str | None = None,
    behind_proxy: bool = False,
    max_jobs: int = 2,
) -> FastAPI:
    """Create the self-contained aa-drums web application.

    Visitors can transcribe unless `require_login`; with `invite`, new accounts need that code.
    At most `max_jobs` songs are transcribed at a time; the others wait.
    """
    root_dir = Path(jobs_root) if jobs_root is not None else Path("output/web_jobs")
    root_dir.mkdir(parents=True, exist_ok=True)

    app = FastAPI(
        title="aa-drums",
        description="Transcreva áudios em partituras de bateria prontas (PAS PDF/SVG + player).",
        version="0.1.0",
    )

    people = AccountRoutes(Accounts(root_dir / "accounts.db"), root_dir, require_login, invite)
    app.include_router(people.router)
    Transcriber = Annotated[dict | None, Depends(people.may_transcribe)]  # noqa: N806

    slots = asyncio.Semaphore(max_jobs)
    stages: dict[str, str] = {}  # progress id chosen by the browser -> current stage
    # Same id -> {"job_id"} or {"error"}, for browsers that lost the connection while waiting.
    results: dict[str, dict[str, str]] = {}

    def remember(request: Request, result: dict[str, str]) -> None:
        key = request.headers.get("x-progress-id", "")
        if _JOB_ID_RE.match(key):
            results[key] = result
            if len(results) > _MAX_REMEMBERED_RESULTS:
                results.pop(next(iter(results)))

    @contextmanager
    def progress(request: Request) -> Iterator[Callable[[str], None]]:
        """Publish the stage of this request for as long as it runs."""
        key = request.headers.get("x-progress-id", "")
        if not _JOB_ID_RE.match(key):
            yield lambda stage: None
            return
        stages[key] = "queue"
        try:
            yield lambda stage: stages.update({key: stage})
        except HTTPException as exc:
            remember(request, {"error": str(exc.detail)})
            raise
        finally:
            stages.pop(key, None)

    app.add_middleware(TrustedHostMiddleware, allowed_hosts=allowed_hosts or LOOPBACK_HOSTS)

    @app.middleware("http")
    async def guard(request: Request, call_next: Callable) -> Response:
        # Browsers send Origin on cross-site POSTs: refuse pages from other sites.
        origin = request.headers.get("origin")
        if (
            request.method not in ("GET", "HEAD")
            and origin
            and urlsplit(origin).netloc != request.headers.get("host")
        ):
            response: Response = JSONResponse({"detail": "Origem não permitida."}, status_code=403)
        else:
            response = await call_next(request)
        response.headers.update(_SECURITY_HEADERS)
        if request.url.path.endswith("/files/html"):  # the printable sheet has an inline button
            policy = _SECURITY_HEADERS["Content-Security-Policy"]
            response.headers["Content-Security-Policy"] = policy.replace(
                "script-src 'self'", "script-src 'self' 'unsafe-inline'"
            )
        return response

    if behind_proxy:
        app.add_middleware(BehindProxy)

    def new_job() -> tuple[str, Path]:
        _remove_expired_jobs(root_dir, _JOB_TTL_SEC, people.accounts.owned_jobs())
        job_id = uuid.uuid4().hex[:12]
        job_dir = root_dir / job_id
        job_dir.mkdir(parents=True)
        return job_id, job_dir

    async def process(
        job_dir: Path, audio_path: Path, cfg: PipelineConfig, on_stage: Callable[[str], None]
    ) -> Any:
        try:
            await run_in_threadpool(check_duration, audio_path)
            artifacts = await run_in_threadpool(
                run_pipeline, audio_path, job_dir, cfg, on_stage=on_stage
            )
            for stem in ("drums", "drumless"):  # WAV is ten times the disk and mobile data
                if (job_dir / f"{stem}.wav").exists():
                    await run_in_threadpool(compress_to_mp3, job_dir / f"{stem}.wav")
            return artifacts
        except ValueError as exc:
            shutil.rmtree(job_dir, ignore_errors=True)
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except Exception as exc:
            shutil.rmtree(job_dir, ignore_errors=True)
            _log.exception("Transcription failed")  # details stay on the server
            raise HTTPException(
                status_code=422, detail="Não foi possível processar o áudio."
            ) from exc

    def finish(
        request: Request, user: dict | None, job_id: str, job_dir: Path, artifacts: Any
    ) -> dict[str, Any]:
        payload = _job_response_payload(job_id, job_dir, artifacts)
        people.keep(user, request, job_id, payload["title"])
        remember(request, {"job_id": job_id})
        return payload

    app.mount("/static", StaticFiles(directory=_STATIC_DIR), name="static")

    @app.get("/", response_class=HTMLResponse)
    async def index() -> HTMLResponse:
        index_file = _STATIC_DIR / "index.html"
        return HTMLResponse(index_file.read_text(encoding="utf-8"))

    @app.get("/api/health")
    async def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "htdemucs_available": is_htdemucs_available(),
            "default_separation": "htdemucs" if is_htdemucs_available() else "hpss",
            "url_download_available": True,
        }

    @app.get("/api/progress/{progress_id}")
    async def get_progress(progress_id: str) -> dict[str, str | None]:
        return {"stage": stages.get(progress_id), **results.get(progress_id, {})}

    @app.post("/api/transcribe-url")
    async def transcribe_url(
        req: UrlTranscribeRequest, request: Request, user: Transcriber
    ) -> dict[str, Any]:
        if req.subdivision not in GRIDS:
            raise HTTPException(status_code=422, detail="Subdivisão deve ser 8, 16 ou 32.")

        try:
            clean_url = validate_media_url(req.url)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        meter = _clean_meter(req.meter)
        with progress(request) as on_stage:
            async with slots:
                job_id, job_dir = new_job()
                try:
                    on_stage("download")
                    downloaded = await run_in_threadpool(
                        download_audio_from_url, clean_url, job_dir, allow_generic=False
                    )
                except ValueError as exc:
                    shutil.rmtree(job_dir, ignore_errors=True)
                    raise HTTPException(status_code=400, detail=str(exc)) from exc
                except Exception as exc:
                    shutil.rmtree(job_dir, ignore_errors=True)
                    _log.exception("Download failed")
                    raise HTTPException(
                        status_code=422,
                        detail=(
                            "Não foi possível baixar o áudio deste link. Alguns sites bloqueiam "
                            "servidores: envie o arquivo de áudio."
                        ),
                    ) from exc

                cfg = PipelineConfig(
                    skip_separation=req.skip_separation,
                    separation_backend="auto",
                    save_stems=not req.skip_separation,
                    subdivisions_per_beat=grid_slots(req.subdivision),
                    bpm_hint=req.bpm_hint or None,
                    title=_clean_title(req.title, _clean_title(downloaded.title, "Partitura")),
                    meter=meter,
                )
                artifacts = await process(job_dir, downloaded.path, cfg, on_stage)
                return finish(request, user, job_id, job_dir, artifacts)

    @app.post("/api/transcribe")
    async def transcribe_upload(
        request: Request,
        user: Transcriber,
        file: UploadFile = File(...),  # noqa: B008
        title: str | None = Form(default=None),
        skip_separation: bool = Form(default=False),
        subdivision: int = Form(default=16),
        bpm_hint: float | None = Form(default=None),
        meter: str | None = Form(default=None, max_length=1000),
    ) -> dict[str, Any]:
        if subdivision not in GRIDS:
            raise HTTPException(status_code=422, detail="Subdivisão deve ser 8, 16 ou 32.")

        original_name = Path(file.filename or "audio.mp3").name
        ext = Path(original_name).suffix.lower()
        if ext not in _ALLOWED_AUDIO_EXTS:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"Formato '{ext or 'desconhecido'}' não suportado. Envie MP3, WAV, FLAC ou OGG."
                ),
            )

        if bpm_hint is not None and not 0 <= bpm_hint <= 400:
            raise HTTPException(status_code=422, detail="BPM deve estar entre 0 e 400.")

        fallback = Path(original_name).stem.replace("_", " ").replace("-", " ").strip().title()
        cfg = PipelineConfig(
            skip_separation=skip_separation,
            separation_backend="auto",
            save_stems=not skip_separation,
            subdivisions_per_beat=grid_slots(subdivision),
            bpm_hint=bpm_hint or None,
            title=_clean_title(title, _clean_title(fallback, "Partitura")),
            meter=_clean_meter(meter),
        )

        with progress(request) as on_stage:
            async with slots:
                job_id, job_dir = new_job()
                input_path = job_dir / f"input{ext}"
                try:
                    await _save_upload(file, input_path, max_upload_bytes)
                except HTTPException:
                    shutil.rmtree(job_dir, ignore_errors=True)
                    raise
                artifacts = await process(job_dir, input_path, cfg, on_stage)
                return finish(request, user, job_id, job_dir, artifacts)

    @app.post("/api/demo")
    async def transcribe_demo(request: Request, user: Transcriber) -> dict[str, Any]:
        """Generate a built-in full-mix MP3 demo and run the complete transcription pipeline."""
        cfg = PipelineConfig(
            skip_separation=False,
            separation_backend="auto",
            save_stems=True,
            subdivisions_per_beat=4,
            bpm_hint=120.0,
            title="Demo Rock Groove (MP3)",
        )
        with progress(request) as on_stage:
            async with slots:
                job_id, job_dir = new_job()
                input_path = job_dir / "input.mp3"
                await run_in_threadpool(synthesize_demo_song_mp3, input_path)
                artifacts = await process(job_dir, input_path, cfg, on_stage)
                return finish(request, user, job_id, job_dir, artifacts)

    def open_job(job_id: str, request: Request) -> Path:
        job_dir = _safe_job_dir(root_dir, job_id)
        people.may_open(request, job_id)
        return job_dir

    @app.post("/api/songs/{job_id}")
    def keep_song(
        job_id: str, request: Request, user: Annotated[dict, Depends(people.member)]
    ) -> dict[str, Any]:
        """Keep a sheet made before signing in."""
        title = _job_response_payload(job_id, open_job(job_id, request))["title"]
        people.may_transcribe(request)
        people.accounts.add_song(user["id"], job_id, title)
        return {"ok": True}

    @app.get("/api/jobs/{job_id}")
    def get_job(job_id: str, request: Request) -> dict[str, Any]:
        job_dir = open_job(job_id, request)
        return _job_response_payload(job_id, job_dir)

    @app.get("/api/jobs/{job_id}/audio/original")
    def get_original_audio(job_id: str, request: Request) -> FileResponse:
        job_dir = open_job(job_id, request)
        candidates = sorted(job_dir.glob("input.*"))
        if not candidates:
            raise HTTPException(status_code=404, detail="Áudio original não encontrado.")
        audio_file = candidates[0]
        media_map = {
            ".mp3": "audio/mpeg",
            ".wav": "audio/wav",
            ".flac": "audio/flac",
            ".ogg": "audio/ogg",
            ".m4a": "audio/mp4",
        }
        media_type = media_map.get(audio_file.suffix.lower(), "application/octet-stream")
        return FileResponse(path=audio_file, media_type=media_type)

    @app.get("/api/jobs/{job_id}/files/{artifact}")
    def get_artifact_file(
        job_id: str,
        artifact: str,
        request: Request,
        download: bool = Query(default=False),
    ) -> FileResponse:
        job_dir = open_job(job_id, request)
        if artifact not in _ARTIFACT_FILES:
            raise HTTPException(status_code=404, detail="Artefato desconhecido.")

        filename, media_type = _ARTIFACT_FILES[artifact]
        file_path = job_dir / filename
        if not file_path.exists():
            raise HTTPException(status_code=404, detail="Arquivo não disponível para esta música.")

        if download:
            report_path = job_dir / "report.json"
            slug = "partitura"
            if report_path.exists():
                raw_title = json.loads(report_path.read_text(encoding="utf-8")).get("title", "")
                clean = re.sub(r"[^a-zA-Z0-9_-]+", "_", raw_title.strip()).strip("_").lower()
                if clean:
                    slug = clean
            ext = Path(filename).suffix
            download_name = f"{slug}{ext}"
            return FileResponse(path=file_path, media_type=media_type, filename=download_name)

        return FileResponse(path=file_path, media_type=media_type)

    return app
