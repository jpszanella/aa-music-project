from __future__ import annotations

import json
import re
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import Any, Literal

import numpy as np
import soundfile as sf
from fastapi import FastAPI, File, Form, HTTPException, Query, Response, UploadFile
from fastapi.responses import FileResponse, HTMLResponse
from pydantic import BaseModel

from aa_drums.jobs import (
    JOB_ID_RE,
    JobBusyError,
    JobMeta,
    JobQueue,
    JobTracker,
    Stage,
    delete_job,
    list_jobs,
    new_job_id,
    new_job_meta,
    read_job_meta,
    recover_interrupted_jobs,
    write_job_meta,
)
from aa_drums.models import DrumPiece
from aa_drums.pipeline import PIPELINE_STAGES, PipelineConfig, run_pipeline
from aa_drums.separate import is_htdemucs_available
from aa_drums.source import download_audio_from_url, validate_media_url

DEMO_TITLE = "Demo Rock Groove (MP3)"


class UrlTranscribeRequest(BaseModel):
    """JSON payload for transcribing audio directly from a URL (e.g. YouTube)."""

    url: str
    title: str | None = None
    skip_separation: bool = False
    subdivision: int = 16
    bpm_hint: float | None = None


_ALLOWED_AUDIO_EXTS = {".mp3", ".wav", ".flac", ".ogg", ".m4a", ".aac", ".aiff", ".aif"}
_MAX_UPLOAD_BYTES = 100 * 1024 * 1024  # 100 MB

_STATIC_DIR = Path(__file__).resolve().parent / "static"

_ARTIFACT_FILES: dict[str, tuple[str, str]] = {
    "pdf": ("sheet.pdf", "application/pdf"),
    "svg": ("sheet.svg", "image/svg+xml"),
    "html": ("sheet.html", "text/html; charset=utf-8"),
    "musicxml": ("sheet.musicxml", "application/vnd.recordare.musicxml+xml"),
    "midi": ("drums.mid", "audio/midi"),
    "sync_map": ("sync_map.json", "application/json"),
    "report": ("report.json", "application/json"),
    "drums": ("drums.wav", "audio/wav"),
    "drumless": ("drumless.wav", "audio/wav"),
}


def _synthesize_demo_song_mp3(out_path: Path, sample_rate: int = 44_100) -> Path:
    """Synthesize a self-contained 8-bar rock demo (drums + bass) saved as MP3."""
    from scipy.signal import butter, sosfilt

    rng = np.random.default_rng(7)
    bpm = 120.0
    beat_sec = 60.0 / bpm
    eighth_sec = beat_sec / 2.0
    bars = 8
    duration_sec = bars * 4 * beat_sec + 0.6
    total_samples = int(np.ceil(duration_sec * sample_rate))
    mix = np.zeros(total_samples, dtype=np.float32)

    def _kick() -> np.ndarray:
        n = int(0.22 * sample_rate)
        t = np.arange(n, dtype=np.float32) / sample_rate
        freq = 48.0 + 87.0 * np.exp(-t * 38.0)
        phase = 2.0 * np.pi * np.cumsum(freq) / sample_rate
        return (0.95 * np.sin(phase) * np.exp(-t * 18.0)).astype(np.float32)

    def _snare() -> np.ndarray:
        n = int(0.18 * sample_rate)
        t = np.arange(n, dtype=np.float32) / sample_rate
        body = 0.55 * np.sin(2.0 * np.pi * 195.0 * t) * np.exp(-t * 28.0)
        noise = rng.standard_normal(n).astype(np.float32)
        sos = butter(
            4,
            [2400.0 / (sample_rate * 0.5), 7200.0 / (sample_rate * 0.5)],
            btype="bandpass",
            output="sos",
        )
        wires = 0.70 * sosfilt(sos, noise) * np.exp(-t * 22.0)
        return (body + wires).astype(np.float32)

    def _hat(open_hat: bool = False) -> np.ndarray:
        n = int((0.30 if open_hat else 0.06) * sample_rate)
        t = np.arange(n, dtype=np.float32) / sample_rate
        noise = rng.standard_normal(n).astype(np.float32)
        cutoff = 7200.0 if open_hat else 7800.0
        sos = butter(4, cutoff / (sample_rate * 0.5), btype="highpass", output="sos")
        decay = 8.5 if open_hat else 85.0
        return (0.44 * sosfilt(sos, noise) * np.exp(-t * decay)).astype(np.float32)

    def _crash() -> np.ndarray:
        n = int(0.75 * sample_rate)
        t = np.arange(n, dtype=np.float32) / sample_rate
        noise = rng.standard_normal(n).astype(np.float32)
        sos = butter(4, 5200.0 / (sample_rate * 0.5), btype="highpass", output="sos")
        return (0.85 * sosfilt(sos, noise) * np.exp(-t * 3.2)).astype(np.float32)

    def _tom(freq_hz: float) -> np.ndarray:
        n = int(0.24 * sample_rate)
        t = np.arange(n, dtype=np.float32) / sample_rate
        freq = freq_hz * (1.0 + 0.12 * np.exp(-t * 35.0))
        phase = 2.0 * np.pi * np.cumsum(freq) / sample_rate
        return (0.75 * np.sin(phase) * np.exp(-t * 14.0)).astype(np.float32)

    bank = {
        DrumPiece.KICK: _kick(),
        DrumPiece.SNARE: _snare(),
        DrumPiece.HIHAT_CLOSED: _hat(False),
        DrumPiece.HIHAT_OPEN: _hat(True),
        DrumPiece.CRASH: _crash(),
        DrumPiece.TOM_HIGH: _tom(215.0),
        DrumPiece.TOM_MID: _tom(148.0),
        DrumPiece.TOM_FLOOR: _tom(98.0),
    }

    events: list[tuple[float, DrumPiece]] = [(0.0, DrumPiece.CRASH), (8.0, DrumPiece.CRASH)]
    for bar in range(bars):
        b0 = bar * 4 * beat_sec
        if bar in (3, 7):
            # Groove on beats 1-2 + tom fill on beats 3-4
            events.extend(
                [
                    (b0 + 0.0, DrumPiece.KICK),
                    (b0 + 0.0, DrumPiece.HIHAT_CLOSED),
                    (b0 + eighth_sec, DrumPiece.HIHAT_CLOSED),
                    (b0 + beat_sec, DrumPiece.SNARE),
                    (b0 + beat_sec, DrumPiece.HIHAT_CLOSED),
                    (b0 + 1.5 * beat_sec, DrumPiece.HIHAT_CLOSED),
                    (b0 + 2.0 * beat_sec, DrumPiece.TOM_HIGH),
                    (b0 + 2.5 * beat_sec, DrumPiece.TOM_HIGH),
                    (b0 + 3.0 * beat_sec, DrumPiece.TOM_MID),
                    (b0 + 3.5 * beat_sec, DrumPiece.TOM_FLOOR),
                ]
            )
        else:
            for e in range(8):
                piece = (
                    DrumPiece.HIHAT_OPEN
                    if (bar in (1, 5) and e == 7)
                    else DrumPiece.HIHAT_CLOSED
                )
                events.append((b0 + e * eighth_sec, piece))
            events.extend(
                [
                    (b0 + 0.0, DrumPiece.KICK),
                    (b0 + beat_sec, DrumPiece.SNARE),
                    (b0 + 2.0 * beat_sec, DrumPiece.KICK),
                    (b0 + 2.5 * beat_sec, DrumPiece.KICK),
                    (b0 + 3.0 * beat_sec, DrumPiece.SNARE),
                ]
            )

    for time_sec, piece in events:
        sample = bank[piece]
        start = int(round(time_sec * sample_rate))
        end = min(total_samples, start + len(sample))
        if start < total_samples:
            mix[start:end] += sample[: end - start]

    # Add a subtle harmonic bass/pad progression so full-song separation is exercised realistically
    t_full = np.arange(total_samples, dtype=np.float32) / sample_rate
    chord_roots = [110.0, 110.0, 87.31, 98.0]  # A2, A2, F2, G2
    harmonic = np.zeros(total_samples, dtype=np.float32)
    for bar in range(bars):
        b0 = int(bar * 4 * beat_sec * sample_rate)
        b1 = min(total_samples, int((bar + 1) * 4 * beat_sec * sample_rate))
        root = chord_roots[bar % len(chord_roots)]
        t_seg = t_full[b0:b1]
        harmonic[b0:b1] = 0.14 * np.sin(2.0 * np.pi * root * t_seg) + 0.07 * np.sin(
            2.0 * np.pi * (root * 1.5) * t_seg
        )
    mix = mix + harmonic

    peak = float(np.max(np.abs(mix)))
    if peak > 0.92:
        mix = mix * (0.92 / peak)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    sf.write(str(out_path), mix, sample_rate, format="MP3")
    return out_path


@dataclass(frozen=True)
class _JobSpec:
    """Parâmetros necessários para executar um job em segundo plano."""

    source: Literal["upload", "url", "demo"]
    subdivision: int
    skip_separation: bool
    bpm_hint: float | None
    title: str | None
    input_path: Path | None = None
    url: str | None = None


_PREPARE_STAGES: dict[str, Stage] = {
    "url": ("prepare", "Baixando áudio", 5),
    "demo": ("prepare", "Gerando áudio de demonstração", 5),
}
_PREPARE_ERRORS: dict[str, str] = {
    "url": "Não foi possível baixar o áudio da URL",
    "demo": "Não foi possível gerar a demonstração",
}


def _execute_job(job_dir: Path, meta: JobMeta, spec: _JobSpec) -> None:
    """Executa o pipeline completo de um job, mantendo job.json atualizado. Roda na fila."""
    prepare = _PREPARE_STAGES.get(spec.source)
    stages: list[Stage] = ([prepare] if prepare else []) + list(PIPELINE_STAGES)
    tracker = JobTracker(job_dir, meta, stages)
    try:
        input_path = spec.input_path
        title = spec.title
        if spec.source == "url":
            tracker.enter("prepare")
            downloaded = download_audio_from_url(spec.url or "", job_dir)
            input_path = downloaded.path
            title = title or downloaded.title
        elif spec.source == "demo":
            tracker.enter("prepare")
            input_path = job_dir / "input.mp3"
            _synthesize_demo_song_mp3(input_path)

        if input_path is None:
            raise RuntimeError("arquivo de áudio ausente")

        resolved_title = title or "Partitura de Bateria"
        tracker.set_title(resolved_title)
        cfg = PipelineConfig(
            skip_separation=spec.skip_separation,
            separation_backend="auto",
            save_stems=not spec.skip_separation,
            subdivisions_per_beat=spec.subdivision // 4,
            bpm_hint=spec.bpm_hint,
            title=resolved_title,
        )
        run_pipeline(input_path, job_dir, config=cfg, on_stage=tracker.enter)
        tracker.complete()
    except Exception as exc:
        prefix = None
        if tracker.current_stage == "prepare":
            prefix = _PREPARE_ERRORS.get(spec.source)
        prefix = prefix or "Não foi possível processar o áudio"
        tracker.fail(f"{prefix}: {exc}")


def _artifact_urls(job_id: str, job_dir: Path) -> dict[str, str | None]:
    has_drums = (job_dir / "drums.wav").exists()
    has_drumless = (job_dir / "drumless.wav").exists()
    has_original = any(job_dir.glob("input.*"))
    return {
        "pdf": f"/api/jobs/{job_id}/files/pdf?download=1",
        "pdf_inline": f"/api/jobs/{job_id}/files/pdf",
        "svg": f"/api/jobs/{job_id}/files/svg",
        "svg_download": f"/api/jobs/{job_id}/files/svg?download=1",
        "html": f"/api/jobs/{job_id}/files/html",
        "musicxml": f"/api/jobs/{job_id}/files/musicxml?download=1",
        "midi": f"/api/jobs/{job_id}/files/midi?download=1",
        "original_audio": f"/api/jobs/{job_id}/audio/original" if has_original else None,
        "drums_audio": f"/api/jobs/{job_id}/files/drums" if has_drums else None,
        "drumless_audio": f"/api/jobs/{job_id}/files/drumless" if has_drumless else None,
    }


def _read_json(path: Path) -> dict[str, Any] | None:
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def _job_payload(meta: JobMeta, job_dir: Path, *, detail: bool) -> dict[str, Any]:
    """Resumo do job para a biblioteca; com detail=True inclui relatório, sync map e URLs."""
    report = _read_json(job_dir / "report.json") if meta.status == "done" else None
    payload: dict[str, Any] = {
        "job_id": meta.job_id,
        "title": meta.title,
        "source": meta.source,
        "status": meta.status,
        "stage": meta.stage,
        "stage_label": meta.stage_label,
        "progress": meta.progress,
        "error": meta.error,
        "created_at": meta.created_at,
        "updated_at": meta.updated_at,
        "separation_engine": report.get("separation_engine", "none") if report else None,
        "bpm_avg": report.get("bpm_avg") if report else None,
        "measure_count": report.get("measure_count") if report else None,
    }
    if detail:
        payload["report"] = report
        payload["sync_map"] = _read_json(job_dir / "sync_map.json") if report else None
        payload["urls"] = _artifact_urls(meta.job_id, job_dir) if report else None
    return payload


def _load_detail(job_dir: Path) -> dict[str, Any]:
    meta = read_job_meta(job_dir)
    if meta is None:
        raise HTTPException(status_code=404, detail="Transcrição não encontrada.")
    return _job_payload(meta, job_dir, detail=True)


def _safe_job_dir(jobs_root: Path, job_id: str) -> Path:
    if not JOB_ID_RE.match(job_id):
        raise HTTPException(status_code=400, detail="ID de transcrição inválido.")
    job_dir = jobs_root / job_id
    if not job_dir.is_dir():
        raise HTTPException(status_code=404, detail="Transcrição não encontrada.")
    return job_dir


def create_app(jobs_root: Path | str | None = None) -> FastAPI:
    """Create the self-contained aa-drums web application."""
    root_dir = Path(jobs_root) if jobs_root is not None else Path("output/web_jobs")
    root_dir.mkdir(parents=True, exist_ok=True)
    recover_interrupted_jobs(root_dir)
    worker = JobQueue()

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        yield
        worker.stop()

    app = FastAPI(
        title="aa-drums",
        description="Transcreva áudios em partituras de bateria prontas (PAS PDF/SVG + player).",
        version="0.1.0",
        lifespan=lifespan,
    )

    def _create_job_dir() -> tuple[str, Path]:
        job_id = new_job_id()
        job_dir = root_dir / job_id
        job_dir.mkdir(parents=True, exist_ok=True)
        return job_id, job_dir

    def _enqueue(job_dir: Path, meta: JobMeta, spec: _JobSpec) -> dict[str, Any]:
        write_job_meta(job_dir, meta)
        worker.submit(partial(_execute_job, job_dir, meta, spec))
        return _load_detail(job_dir)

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

    @app.get("/api/jobs")
    async def list_all_jobs() -> dict[str, Any]:
        items = [
            _job_payload(meta, root_dir / meta.job_id, detail=False)
            for meta in list_jobs(root_dir)
        ]
        return {"items": items}

    @app.post("/api/jobs/url", status_code=202)
    async def create_url_job(req: UrlTranscribeRequest) -> dict[str, Any]:
        if req.subdivision not in (8, 16):
            raise HTTPException(status_code=422, detail="Subdivisão deve ser 8 ou 16.")
        try:
            clean_url = validate_media_url(req.url)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        title = req.title.strip() if req.title and req.title.strip() else None
        job_id, job_dir = _create_job_dir()
        meta = new_job_meta(job_id, source="url", title=title or "Obtendo título...")
        spec = _JobSpec(
            source="url",
            subdivision=req.subdivision,
            skip_separation=req.skip_separation,
            bpm_hint=req.bpm_hint if (req.bpm_hint and req.bpm_hint > 0) else None,
            title=title,
            url=clean_url,
        )
        return _enqueue(job_dir, meta, spec)

    @app.post("/api/jobs", status_code=202)
    async def create_upload_job(
        file: UploadFile = File(...),  # noqa: B008
        title: str | None = Form(default=None),
        skip_separation: bool = Form(default=False),
        subdivision: int = Form(default=16),
        bpm_hint: float | None = Form(default=None),
    ) -> dict[str, Any]:
        if subdivision not in (8, 16):
            raise HTTPException(status_code=422, detail="Subdivisão deve ser 8 ou 16.")

        original_name = Path(file.filename or "audio.mp3").name
        ext = Path(original_name).suffix.lower()
        if ext not in _ALLOWED_AUDIO_EXTS:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"Formato '{ext or 'desconhecido'}' não suportado. "
                    "Envie MP3, WAV, FLAC ou OGG."
                ),
            )

        raw_bytes = await file.read()
        if not raw_bytes:
            raise HTTPException(status_code=400, detail="O arquivo de áudio está vazio.")
        if len(raw_bytes) > _MAX_UPLOAD_BYTES:
            raise HTTPException(status_code=413, detail="Arquivo excede o limite de 100 MB.")

        job_id, job_dir = _create_job_dir()
        input_path = job_dir / f"input{ext}"
        input_path.write_bytes(raw_bytes)

        resolved_title = (
            title.strip()
            if title and title.strip()
            else Path(original_name).stem.replace("_", " ").replace("-", " ").strip().title()
        )
        meta = new_job_meta(
            job_id, source="upload", title=resolved_title, input_name=original_name
        )
        spec = _JobSpec(
            source="upload",
            subdivision=subdivision,
            skip_separation=skip_separation,
            bpm_hint=bpm_hint if (bpm_hint and bpm_hint > 0) else None,
            title=resolved_title,
            input_path=input_path,
        )
        return _enqueue(job_dir, meta, spec)

    @app.post("/api/jobs/demo", status_code=202)
    async def create_demo_job() -> dict[str, Any]:
        """Generate a built-in full-mix MP3 demo and transcribe it in the background."""
        job_id, job_dir = _create_job_dir()
        meta = new_job_meta(job_id, source="demo", title=DEMO_TITLE)
        spec = _JobSpec(
            source="demo",
            subdivision=16,
            skip_separation=False,
            bpm_hint=120.0,
            title=DEMO_TITLE,
        )
        return _enqueue(job_dir, meta, spec)

    @app.get("/api/jobs/{job_id}")
    async def get_job(job_id: str) -> dict[str, Any]:
        return _load_detail(_safe_job_dir(root_dir, job_id))

    @app.delete("/api/jobs/{job_id}", status_code=204)
    async def remove_job(job_id: str) -> Response:
        job_dir = _safe_job_dir(root_dir, job_id)
        try:
            delete_job(job_dir)
        except JobBusyError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return Response(status_code=204)

    @app.get("/api/jobs/{job_id}/audio/original")
    async def get_original_audio(job_id: str) -> FileResponse:
        job_dir = _safe_job_dir(root_dir, job_id)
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
    async def get_artifact_file(
        job_id: str,
        artifact: str,
        download: bool = Query(default=False),
    ) -> FileResponse:
        job_dir = _safe_job_dir(root_dir, job_id)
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
