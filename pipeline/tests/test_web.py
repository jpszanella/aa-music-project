from __future__ import annotations

import io
import json
import time
from pathlib import Path

import numpy as np
import soundfile as sf
from fastapi.testclient import TestClient

from aa_drums.jobs import new_job_meta, write_job_meta
from aa_drums.models import DrumPiece
from aa_drums.web import create_app
from tests.conftest import synthesize_drum_track


def _make_full_mix_mp3_bytes(bars: int = 4, bpm: float = 120.0) -> bytes:
    sr = 44_100
    beat_sec = 60.0 / bpm
    eighth_sec = beat_sec / 2.0
    events: list[tuple[float, DrumPiece]] = []
    for bar in range(bars):
        b0 = bar * 4 * beat_sec
        for e in range(8):
            events.append((b0 + e * eighth_sec, DrumPiece.HIHAT_CLOSED))
        events.extend(
            [
                (b0 + 0 * beat_sec, DrumPiece.KICK),
                (b0 + 1 * beat_sec, DrumPiece.SNARE),
                (b0 + 2 * beat_sec, DrumPiece.KICK),
                (b0 + 3 * beat_sec, DrumPiece.SNARE),
            ]
        )

    duration_sec = bars * 4 * beat_sec + 0.4
    drums = synthesize_drum_track(events, duration_sec=duration_sec, sample_rate=sr)
    t = np.arange(len(drums), dtype=np.float32) / sr
    # Add harmonic bassline to simulate a full song mix
    bass = 0.16 * np.sin(2.0 * np.pi * 110.0 * t)
    mix = np.clip(drums + bass, -0.95, 0.95).astype(np.float32)

    buf = io.BytesIO()
    sf.write(buf, mix, sr, format="MP3")
    return buf.getvalue()


def _wait_for_job(client: TestClient, job_id: str, timeout_sec: float = 300.0) -> dict:
    """Poll the job endpoint until the background job finishes (done or failed)."""
    deadline = time.monotonic() + timeout_sec
    while time.monotonic() < deadline:
        res = client.get(f"/api/jobs/{job_id}")
        assert res.status_code == 200, res.text
        job = res.json()
        if job["status"] in ("done", "failed"):
            return job
        time.sleep(0.2)
    raise AssertionError(f"Job {job_id} não terminou em {timeout_sec} s")


def test_web_end_to_end_mp3_upload_to_pdf_svg_and_stems(tmp_path: Path) -> None:
    app = create_app(jobs_root=tmp_path / "jobs")
    client = TestClient(app)

    # 1. Homepage and health check
    home = client.get("/")
    assert home.status_code == 200
    assert "aa-drums" in home.text

    health = client.get("/api/health")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"

    # 2. Upload full-song MP3 (separation enabled) -> accepted, processed in background
    mp3_bytes = _make_full_mix_mp3_bytes(bars=4, bpm=120.0)
    resp = client.post(
        "/api/jobs",
        files={"file": ("rock_song.mp3", mp3_bytes, "audio/mpeg")},
        data={
            "title": "Minha Musica Rock",
            "skip_separation": "false",
            "subdivision": "16",
            "bpm_hint": "120",
        },
    )
    assert resp.status_code == 202, resp.text
    accepted = resp.json()
    assert accepted["status"] in ("queued", "running", "done")
    assert accepted["title"] == "Minha Musica Rock"

    payload = _wait_for_job(client, accepted["job_id"])
    assert payload["status"] == "done", payload.get("error")
    assert payload["stage"] == "done"
    assert payload["progress"] == 100
    assert payload["title"] == "Minha Musica Rock"
    assert payload["separation_engine"] in ("hpss", "htdemucs")
    assert payload["report"]["measure_count"] >= 4
    assert payload["report"]["quantized_hit_count"] > 0

    urls = payload["urls"]
    # 3. Verify ready-to-use client artifacts (PDF, SVG, HTML, MIDI, MusicXML, audio stems)
    pdf_res = client.get(urls["pdf"])
    assert pdf_res.status_code == 200
    assert pdf_res.headers["content-type"].startswith("application/pdf")
    assert pdf_res.content.startswith(b"%PDF-")

    svg_res = client.get(urls["svg"])
    assert svg_res.status_code == 200
    assert "image/svg+xml" in svg_res.headers["content-type"]
    assert 'data-measure="1"' in svg_res.text

    html_res = client.get(urls["html"])
    assert html_res.status_code == 200
    assert "Minha Musica Rock" in html_res.text

    orig_res = client.get(urls["original_audio"])
    assert orig_res.status_code == 200
    assert len(orig_res.content) == len(mp3_bytes)

    drums_res = client.get(urls["drums_audio"])
    assert drums_res.status_code == 200
    assert drums_res.content.startswith(b"RIFF")

    drumless_res = client.get(urls["drumless_audio"])
    assert drumless_res.status_code == 200
    assert drumless_res.content.startswith(b"RIFF")


def test_web_demo_job_and_input_validation(tmp_path: Path) -> None:
    app = create_app(jobs_root=tmp_path / "jobs")
    client = TestClient(app)

    accepted = client.post("/api/jobs/demo")
    assert accepted.status_code == 202, accepted.text
    demo = _wait_for_job(client, accepted.json()["job_id"])
    assert demo["status"] == "done", demo.get("error")
    assert demo["report"]["measure_count"] >= 8
    assert client.get(demo["urls"]["pdf"]).content.startswith(b"%PDF-")

    # Reject unsupported file format (validation happens before the job is created)
    bad_ext = client.post(
        "/api/jobs",
        files={"file": ("notes.txt", b"hello", "text/plain")},
    )
    assert bad_ext.status_code == 400

    # Reject invalid job_id (path traversal guard)
    bad_id = client.get("/api/jobs/../../etc/files/pdf")
    assert bad_id.status_code in (400, 404)


def test_web_job_failure_is_reported_and_stays_in_library(tmp_path: Path) -> None:
    app = create_app(jobs_root=tmp_path / "jobs")
    client = TestClient(app)

    accepted = client.post(
        "/api/jobs",
        files={"file": ("broken.mp3", b"isto nao e audio", "audio/mpeg")},
        data={"skip_separation": "true"},
    )
    assert accepted.status_code == 202, accepted.text
    job_id = accepted.json()["job_id"]

    job = _wait_for_job(client, job_id)
    assert job["status"] == "failed"
    assert job["stage_label"] == "Falhou"
    assert job["error"].startswith("Não foi possível processar o áudio")
    assert job["urls"] is None

    listed = client.get("/api/jobs").json()["items"]
    assert any(item["job_id"] == job_id and item["status"] == "failed" for item in listed)

    deleted = client.delete(f"/api/jobs/{job_id}")
    assert deleted.status_code == 204
    assert client.get(f"/api/jobs/{job_id}").status_code == 404


def test_web_transcribe_url_job(tmp_path: Path, monkeypatch) -> None:
    from aa_drums import web as web_mod
    from aa_drums.source import DownloadedAudio

    mp3_bytes = _make_full_mix_mp3_bytes(bars=4, bpm=120.0)

    def _fake_download(url: str, output_dir: Path | str, **_kwargs) -> DownloadedAudio:
        out = Path(output_dir) / "input.mp3"
        out.write_bytes(mp3_bytes)
        return DownloadedAudio(
            path=out,
            title="YouTube Rock Classic",
            source_url=url,
            duration_sec=8.4,
        )

    monkeypatch.setattr(web_mod, "download_audio_from_url", _fake_download)

    app = create_app(jobs_root=tmp_path / "jobs")
    client = TestClient(app)

    # Reject local SSRF URL before creating a job
    blocked = client.post(
        "/api/jobs/url",
        json={"url": "http://127.0.0.1:8000/secret.mp3"},
    )
    assert blocked.status_code == 400

    # Valid YouTube URL: accepted, downloaded and transcribed in background
    res = client.post(
        "/api/jobs/url",
        json={
            "url": "https://www.youtube.com/watch?v=demo12345",
            "skip_separation": False,
            "subdivision": 16,
            "bpm_hint": 120,
        },
    )
    assert res.status_code == 202, res.text
    job = _wait_for_job(client, res.json()["job_id"])
    assert job["status"] == "done", job.get("error")
    assert job["source"] == "url"
    assert job["title"] == "YouTube Rock Classic"
    assert job["report"]["measure_count"] >= 4
    assert client.get(job["urls"]["pdf"]).content.startswith(b"%PDF-")
    assert 'data-measure="1"' in client.get(job["urls"]["svg"]).text
    assert client.get(job["urls"]["original_audio"]).status_code == 200


def test_delete_is_refused_while_job_is_active(tmp_path: Path) -> None:
    root = tmp_path / "jobs"
    client = TestClient(create_app(jobs_root=root))

    job_id = "abcdef123456"
    job_dir = root / job_id
    job_dir.mkdir()
    # Queued without a worker submission: stays active for the duration of the test
    write_job_meta(job_dir, new_job_meta(job_id, source="upload", title="Em andamento"))

    res = client.delete(f"/api/jobs/{job_id}")
    assert res.status_code == 409
    assert job_dir.exists()
    assert client.get(f"/api/jobs/{job_id}").json()["status"] == "queued"


def test_restart_marks_interrupted_jobs_and_lists_legacy_outputs(tmp_path: Path) -> None:
    root = tmp_path / "jobs"
    root.mkdir()

    interrupted_id = "111111111111"
    interrupted_dir = root / interrupted_id
    interrupted_dir.mkdir()
    # Simulate a job that was running when the server stopped
    meta = new_job_meta(interrupted_id, source="upload", title="Processando")
    meta.status = "running"
    meta.stage = "separate"
    write_job_meta(interrupted_dir, meta)

    legacy_id = "222222222222"
    legacy_dir = root / legacy_id
    legacy_dir.mkdir()
    (legacy_dir / "report.json").write_text(
        json.dumps(
            {
                "title": "Musica Antiga",
                "bpm_avg": 100.0,
                "measure_count": 8,
                "separation_engine": "hpss",
                "time_signature": "4/4",
            }
        ),
        encoding="utf-8",
    )

    client = TestClient(create_app(jobs_root=root))
    items = {item["job_id"]: item for item in client.get("/api/jobs").json()["items"]}

    assert items[interrupted_id]["status"] == "failed"
    assert "reinício" in items[interrupted_id]["error"]
    assert items[legacy_id]["status"] == "done"
    assert items[legacy_id]["title"] == "Musica Antiga"
    assert items[legacy_id]["measure_count"] == 8
