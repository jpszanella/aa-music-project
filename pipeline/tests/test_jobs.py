from __future__ import annotations

import threading
from pathlib import Path

import pytest

from aa_drums.jobs import (
    JobBusyError,
    JobQueue,
    JobTracker,
    delete_job,
    list_jobs,
    new_job_meta,
    read_job_meta,
    write_job_meta,
)

JOB_ID = "0123456789ab"


def test_job_meta_roundtrip_is_written_atomically(tmp_path: Path) -> None:
    job_dir = tmp_path / JOB_ID
    job_dir.mkdir()
    meta = new_job_meta(JOB_ID, source="url", title="Obtendo título...")
    write_job_meta(job_dir, meta)

    loaded = read_job_meta(job_dir)
    assert loaded is not None
    assert loaded.title == "Obtendo título..."
    assert loaded.status == "queued"
    assert not (job_dir / "job.json.tmp").exists()


def test_tracker_reports_progress_by_completed_stage_weight(tmp_path: Path) -> None:
    job_dir = tmp_path / JOB_ID
    job_dir.mkdir()
    meta = new_job_meta(JOB_ID, source="url", title="Música")
    stages = [
        ("prepare", "Baixando áudio", 5),
        ("load", "Carregando", 5),
        ("engrave", "Gerando", 90),
    ]
    tracker = JobTracker(job_dir, meta, stages)

    tracker.enter("prepare")
    assert read_job_meta(job_dir).progress == 0
    assert read_job_meta(job_dir).stage_label == "Baixando áudio"

    tracker.enter("engrave")
    loaded = read_job_meta(job_dir)
    assert loaded.status == "running"
    assert loaded.progress == 10
    assert loaded.stage_label == "Gerando"

    tracker.complete()
    loaded = read_job_meta(job_dir)
    assert (loaded.status, loaded.progress, loaded.stage) == ("done", 100, "done")


def test_tracker_fail_keeps_stage_and_stores_message(tmp_path: Path) -> None:
    job_dir = tmp_path / JOB_ID
    job_dir.mkdir()
    tracker = JobTracker(
        job_dir,
        new_job_meta(JOB_ID, source="upload", title="X"),
        [("load", "Carregando", 1)],
    )
    tracker.enter("load")
    tracker.fail("Falha de teste")

    loaded = read_job_meta(job_dir)
    assert loaded.status == "failed"
    assert loaded.stage == "load"
    assert loaded.error == "Falha de teste"


def test_delete_job_refuses_active_jobs_and_removes_finished_ones(tmp_path: Path) -> None:
    job_dir = tmp_path / JOB_ID
    job_dir.mkdir()
    write_job_meta(job_dir, new_job_meta(JOB_ID, source="upload", title="Ativa"))

    with pytest.raises(JobBusyError):
        delete_job(job_dir)

    meta = read_job_meta(job_dir)
    meta.status = "done"
    write_job_meta(job_dir, meta)
    delete_job(job_dir)
    assert not job_dir.exists()


def test_list_jobs_ignores_foreign_folders_and_sorts_newest_first(tmp_path: Path) -> None:
    (tmp_path / "not-a-job").mkdir()
    older = "aaaaaaaaaaaa"
    newer = "bbbbbbbbbbbb"
    timestamps = {older: "2026-01-01T10:00:00+00:00", newer: "2026-01-02T10:00:00+00:00"}
    for job_id, created in timestamps.items():
        job_dir = tmp_path / job_id
        job_dir.mkdir()
        meta = new_job_meta(job_id, source="upload", title=job_id)
        meta.created_at = created
        write_job_meta(job_dir, meta)

    assert [m.job_id for m in list_jobs(tmp_path)] == [newer, older]


def test_corrupt_job_json_is_listed_as_failed(tmp_path: Path) -> None:
    job_dir = tmp_path / JOB_ID
    job_dir.mkdir()
    (job_dir / "job.json").write_text("{ isto nao e json", encoding="utf-8")

    loaded = read_job_meta(job_dir)
    assert loaded is not None
    assert loaded.status == "failed"


def test_folder_without_report_is_listed_as_incomplete_legacy_job(tmp_path: Path) -> None:
    job_dir = tmp_path / JOB_ID
    job_dir.mkdir()
    (job_dir / "input.mp3").write_bytes(b"x")

    loaded = read_job_meta(job_dir)
    assert loaded is not None
    assert loaded.status == "failed"
    assert loaded.source == "legacy"


def test_job_queue_runs_tasks_in_order_and_survives_errors() -> None:
    queue = JobQueue()
    results: list[int] = []
    finished = threading.Event()

    def _boom() -> None:
        raise RuntimeError("falha esperada")

    queue.submit(lambda: results.append(1))
    queue.submit(_boom)
    queue.submit(lambda: results.append(2))
    queue.submit(finished.set)

    assert finished.wait(timeout=5)
    assert results == [1, 2]
    queue.stop()
