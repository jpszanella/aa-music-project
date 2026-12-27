from __future__ import annotations

import io
import re
from pathlib import Path

import numpy as np
import soundfile as sf
from fastapi.testclient import TestClient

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

    # 2. Upload full-song MP3 (separation enabled)
    mp3_bytes = _make_full_mix_mp3_bytes(bars=4, bpm=120.0)
    resp = client.post(
        "/api/transcribe",
        files={"file": ("rock_song.mp3", mp3_bytes, "audio/mpeg")},
        data={
            "title": "Minha Musica Rock",
            "skip_separation": "false",
            "subdivision": "16",
            "bpm_hint": "120",
        },
    )
    assert resp.status_code == 200, resp.text
    payload = resp.json()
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
    assert drums_res.headers["content-type"] == "audio/mpeg"

    drumless_res = client.get(urls["drumless_audio"])
    assert drumless_res.status_code == 200
    assert drumless_res.headers["content-type"] == "audio/mpeg"


def test_web_demo_endpoint_and_input_validation(tmp_path: Path) -> None:
    app = create_app(jobs_root=tmp_path / "jobs")
    client = TestClient(app)

    demo_res = client.post("/api/demo")
    assert demo_res.status_code == 200, demo_res.text
    demo = demo_res.json()
    assert demo["report"]["measure_count"] >= 8
    assert client.get(demo["urls"]["pdf"]).content.startswith(b"%PDF-")

    # Reject unsupported file format
    bad_ext = client.post(
        "/api/transcribe",
        files={"file": ("notes.txt", b"hello", "text/plain")},
    )
    assert bad_ext.status_code == 400

    # Reject invalid job_id (path traversal guard)
    bad_id = client.get("/api/jobs/../../etc/files/pdf")
    assert bad_id.status_code in (400, 404)


def test_web_transcribe_url_endpoint(tmp_path: Path, monkeypatch) -> None:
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

    # Reject local SSRF URL before attempting download
    blocked = client.post(
        "/api/transcribe-url",
        json={"url": "http://127.0.0.1:8000/secret.mp3"},
    )
    assert blocked.status_code == 400

    # Valid YouTube URL end-to-end journey
    res = client.post(
        "/api/transcribe-url",
        json={
            "url": "https://www.youtube.com/watch?v=demo12345",
            "skip_separation": False,
            "subdivision": 16,
            "bpm_hint": 120,
        },
    )
    assert res.status_code == 200, res.text
    payload = res.json()
    assert payload["title"] == "YouTube Rock Classic"
    assert payload["report"]["measure_count"] >= 4
    assert client.get(payload["urls"]["pdf"]).content.startswith(b"%PDF-")
    assert 'data-measure="1"' in client.get(payload["urls"]["svg"]).text
    assert client.get(payload["urls"]["original_audio"]).status_code == 200


def test_stages_are_published_only_while_the_request_runs(tmp_path: Path, monkeypatch) -> None:
    import aa_drums.web as web

    client = TestClient(create_app(jobs_root=tmp_path))
    watcher = TestClient(client.app)
    key, seen = "abcdef012345", []
    real = web.run_pipeline

    def spy(*args, on_stage, **kwargs):
        def record(stage: str) -> None:
            on_stage(stage)
            seen.append((stage, watcher.get(f"/api/progress/{key}").json()["stage"]))

        return real(*args, on_stage=record, **kwargs)

    monkeypatch.setattr(web, "run_pipeline", spy)
    res = client.post("/api/demo", headers={"X-Progress-Id": key})

    assert res.status_code == 200
    stages = ["separate", "transcribe", "rhythm", "engrave"]
    assert seen == [(stage, stage) for stage in stages]
    assert client.get(f"/api/progress/{key}").json()["stage"] is None


def test_page_ids_used_by_the_script_exist(tmp_path: Path) -> None:
    import re

    client = TestClient(create_app(jobs_root=tmp_path))
    page = client.get("/").text
    scripts = [client.get(src) for src in re.findall(r'<script src="([^"]+)"', page)]
    assert scripts and all(res.status_code == 200 for res in scripts)
    code = "".join(res.text for res in scripts)
    ids = re.findall(r'\bid="([\w-]+)"', page)

    assert len(ids) == len(set(ids))
    assert set(re.findall(r'\$\("([\w-]+)"\)', code)) <= set(ids)


def test_every_note_is_a_vertex_of_its_measure(tmp_path: Path) -> None:
    job = TestClient(create_app(jobs_root=tmp_path)).post("/api/demo").json()

    assert [bar["measure"] for bar in job["rhythm"]] == [
        m["number"] for m in job["sync_map"]["measures"]
    ]
    slots = [(bar["slots"], s) for bar in job["rhythm"] for v in bar["hits"].values() for s in v]
    assert len(slots) == job["report"]["quantized_hit_count"]
    assert all(0 <= slot < total for total, slot in slots)


def test_scripts_run_only_from_files_except_on_the_printable_sheet(tmp_path: Path) -> None:
    client = TestClient(create_app(jobs_root=tmp_path))
    job = client.post("/api/demo").json()

    page = client.get("/").headers["content-security-policy"]
    sheet = client.get(job["urls"]["html"]).headers["content-security-policy"]
    assert "script-src 'self';" in page
    assert "script-src 'self' 'unsafe-inline';" in sheet


def test_metronome_pitch_rises_from_the_kick() -> None:
    script = TestClient(create_app()).get("/static/sound.js").text
    clicks = re.search(r"clicks: \{(.*?)\}", script).group(1)
    pitch = {name: int(hz) for name, hz in re.findall(r"(\w+): (\d+)", clicks)}
    assert pitch["kick"] < pitch["snare"] < pitch["tom"] < pitch["cymbal"]


def test_silent_loop_that_unmutes_iphones_is_served(tmp_path: Path) -> None:
    response = TestClient(create_app(jobs_root=tmp_path)).get("/static/silence.wav")
    assert response.headers["content-type"].startswith("audio/")
    samples, _ = sf.read(io.BytesIO(response.content))
    assert len(samples) and not samples.any()
