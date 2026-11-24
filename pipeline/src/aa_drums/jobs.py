"""Estado persistido e execução em segundo plano dos jobs de transcrição."""

from __future__ import annotations

import json
import logging
import os
import queue
import re
import shutil
import threading
import uuid
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)

JobStatus = Literal["queued", "running", "done", "failed"]
JobSource = Literal["upload", "url", "demo", "legacy"]
Stage = tuple[str, str, int]  # (id, rótulo em pt-BR, peso relativo)

JOB_META_FILE = "job.json"
JOB_ID_RE = re.compile(r"^[a-f0-9]{12}$")
ACTIVE_STATUSES: frozenset[str] = frozenset({"queued", "running"})
INTERRUPTED_MESSAGE = (
    "Processamento interrompido pelo reinício do servidor. Envie a música novamente."
)

_META_LOCK = threading.RLock()


class JobBusyError(RuntimeError):
    """Operação recusada porque o job ainda está na fila ou em processamento."""


class JobMeta(BaseModel):
    """Estado de um job, gravado em job.json dentro da pasta do job."""

    job_id: str
    status: JobStatus = "queued"
    source: JobSource = "upload"
    title: str
    input_name: str | None = None
    stage: str = "queued"
    stage_label: str = "Na fila"
    progress: int = Field(default=0, ge=0, le=100)
    error: str | None = None
    created_at: str
    updated_at: str


def utc_now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def new_job_id() -> str:
    return uuid.uuid4().hex[:12]


def new_job_meta(
    job_id: str,
    *,
    source: JobSource,
    title: str,
    input_name: str | None = None,
) -> JobMeta:
    now = utc_now_iso()
    return JobMeta(
        job_id=job_id,
        source=source,
        title=title,
        input_name=input_name,
        created_at=now,
        updated_at=now,
    )


def write_job_meta(job_dir: Path, meta: JobMeta) -> None:
    """Grava job.json de forma atômica, para que leituras concorrentes não vejam JSON parcial."""
    target = job_dir / JOB_META_FILE
    tmp = job_dir / f"{JOB_META_FILE}.tmp"
    meta.updated_at = utc_now_iso()
    with _META_LOCK:
        tmp.write_text(meta.model_dump_json(indent=2), encoding="utf-8")
        os.replace(tmp, target)


def read_job_meta(job_dir: Path) -> JobMeta | None:
    """Lê o estado do job. Pastas sem job.json (versões anteriores) são interpretadas a partir
    do report.json. Retorna None quando a pasta não representa um job."""
    if not JOB_ID_RE.match(job_dir.name) or not job_dir.is_dir():
        return None
    target = job_dir / JOB_META_FILE
    with _META_LOCK:
        if target.exists():
            try:
                return JobMeta.model_validate_json(target.read_text(encoding="utf-8"))
            except ValueError:
                logger.warning("job.json inválido em %s", job_dir)
                return _failed_meta(job_dir, "Transcrição com metadados inválidos.")
    try:
        return _legacy_meta(job_dir)
    except ValueError:
        return _failed_meta(job_dir, "Relatório da transcrição inválido.")


def _failed_meta(job_dir: Path, message: str) -> JobMeta:
    stamp = datetime.fromtimestamp(job_dir.stat().st_mtime, UTC).isoformat(timespec="seconds")
    return JobMeta(
        job_id=job_dir.name,
        status="failed",
        source="legacy",
        title="Transcrição incompleta",
        stage="unknown",
        stage_label="Falhou",
        error=message,
        created_at=stamp,
        updated_at=stamp,
    )


def _legacy_meta(job_dir: Path) -> JobMeta:
    report_path = job_dir / "report.json"
    if not report_path.exists():
        return _failed_meta(job_dir, "Processamento não concluído.")
    stamp = datetime.fromtimestamp(report_path.stat().st_mtime, UTC).isoformat(timespec="seconds")
    report = json.loads(report_path.read_text(encoding="utf-8"))
    return JobMeta(
        job_id=job_dir.name,
        status="done",
        source="legacy",
        title=report.get("title") or "Partitura de Bateria",
        stage="engrave",
        stage_label="Concluído",
        progress=100,
        created_at=stamp,
        updated_at=stamp,
    )


def iter_job_dirs(root: Path) -> list[Path]:
    if not root.is_dir():
        return []
    return sorted(p for p in root.iterdir() if p.is_dir() and JOB_ID_RE.match(p.name))


def list_jobs(root: Path) -> list[JobMeta]:
    """Lista os jobs da pasta raiz, do mais recente para o mais antigo."""
    metas = [meta for d in iter_job_dirs(root) if (meta := read_job_meta(d)) is not None]
    return sorted(metas, key=lambda m: m.created_at, reverse=True)


def recover_interrupted_jobs(root: Path) -> int:
    """Marca como falhos os jobs que ficaram em fila ou em execução quando o servidor caiu."""
    recovered = 0
    for job_dir in iter_job_dirs(root):
        if not (job_dir / JOB_META_FILE).exists():
            continue
        meta = read_job_meta(job_dir)
        if meta is None or meta.status not in ACTIVE_STATUSES:
            continue
        meta.status = "failed"
        meta.stage_label = "Interrompido"
        meta.error = INTERRUPTED_MESSAGE
        write_job_meta(job_dir, meta)
        recovered += 1
    return recovered


def delete_job(job_dir: Path) -> None:
    meta = read_job_meta(job_dir)
    if meta is not None and meta.status in ACTIVE_STATUSES:
        raise JobBusyError("Não é possível apagar uma transcrição em andamento.")
    shutil.rmtree(job_dir)


class JobTracker:
    """Atualiza job.json conforme as etapas avançam. Deve ser usado por um único escritor."""

    def __init__(self, job_dir: Path, meta: JobMeta, stages: Sequence[Stage]) -> None:
        self._job_dir = job_dir
        self._meta = meta
        self._stages = list(stages)
        self._total = sum(weight for _, _, weight in self._stages) or 1
        self.current_stage: str | None = None

    def enter(self, stage_id: str) -> None:
        before = 0
        label = stage_id
        for sid, slabel, weight in self._stages:
            if sid == stage_id:
                label = slabel
                break
            before += weight
        self.current_stage = stage_id
        self._meta.status = "running"
        self._meta.stage = stage_id
        self._meta.stage_label = label
        self._meta.progress = round(before * 100 / self._total)
        write_job_meta(self._job_dir, self._meta)

    def set_title(self, title: str) -> None:
        self._meta.title = title
        write_job_meta(self._job_dir, self._meta)

    def complete(self) -> None:
        self._meta.status = "done"
        self._meta.stage = "done"
        self._meta.stage_label = "Concluído"
        self._meta.progress = 100
        self._meta.error = None
        write_job_meta(self._job_dir, self._meta)

    def fail(self, message: str) -> None:
        self._meta.status = "failed"
        self._meta.stage_label = "Falhou"
        self._meta.error = message
        write_job_meta(self._job_dir, self._meta)


class JobQueue:
    """Executa os jobs em uma única thread daemon, um processamento por vez."""

    def __init__(self) -> None:
        self._tasks: queue.Queue[Callable[[], None] | None] = queue.Queue()
        self._thread = threading.Thread(target=self._loop, name="aa-drums-jobs", daemon=True)
        self._thread.start()

    def submit(self, task: Callable[[], None]) -> None:
        self._tasks.put(task)

    def stop(self) -> None:
        self._tasks.put(None)

    def _loop(self) -> None:
        while True:
            task = self._tasks.get()
            if task is None:
                return
            try:
                task()
            except Exception:
                logger.exception("Falha inesperada ao executar job em segundo plano")
