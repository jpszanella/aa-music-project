"""Hardening of the web app and of URL handling."""

from __future__ import annotations

import io
import os
import time
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf
from fastapi.testclient import TestClient

from aa_drums.audio import check_duration
from aa_drums.source import validate_media_url
from aa_drums.web import create_app


def _client(tmp_path: Path, **kwargs) -> TestClient:
    return TestClient(create_app(jobs_root=tmp_path / "jobs", **kwargs))


def _upload(client: TestClient, content: bytes, **data):
    return client.post("/api/transcribe", files={"file": ("a.wav", content, "audio/wav")},
                       data=data)


def _wav(seconds: float = 1.0) -> bytes:
    buf = io.BytesIO()
    sf.write(buf, np.zeros(int(8000 * seconds), dtype=np.float32), 8000, format="WAV")
    return buf.getvalue()


def test_responses_carry_security_headers(tmp_path: Path) -> None:
    headers = _client(tmp_path).get("/").headers

    assert headers["x-content-type-options"] == "nosniff"
    assert "frame-ancestors 'none'" in headers["content-security-policy"]


def test_cross_site_post_is_refused(tmp_path: Path) -> None:
    res = _client(tmp_path).post("/api/demo", headers={"origin": "https://evil.example"})

    assert res.status_code == 403


def test_unknown_host_header_is_refused(tmp_path: Path) -> None:
    res = _client(tmp_path).get("/api/health", headers={"host": "rebind.evil.example"})

    assert res.status_code == 400


def test_oversized_upload_is_refused_and_leaves_nothing(tmp_path: Path) -> None:
    res = _upload(_client(tmp_path, max_upload_bytes=100), _wav())

    assert res.status_code == 413
    assert [job for job in (tmp_path / "jobs").iterdir() if job.is_dir()] == []


def test_unreadable_audio_hides_details_and_leaves_nothing(tmp_path: Path) -> None:
    res = _upload(_client(tmp_path), b"not audio at all")

    assert res.status_code == 422
    assert str(tmp_path) not in res.text
    assert [job for job in (tmp_path / "jobs").iterdir() if job.is_dir()] == []


@pytest.mark.parametrize("bpm", ["-1", "100000", "nan"])
def test_absurd_bpm_hint_is_refused(tmp_path: Path, bpm: str) -> None:
    assert _upload(_client(tmp_path), _wav(), bpm_hint=bpm).status_code == 422


def test_control_characters_are_removed_from_the_title(tmp_path: Path) -> None:
    res = _upload(_client(tmp_path), _wav(2.0), title="Ok\x00\x07" + "x" * 500,
                  skip_separation="true")

    assert res.status_code == 200, res.text
    assert res.json()["title"] == ("Ok" + "x" * 500)[:120]


def test_overlong_audio_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "long.wav"
    path.write_bytes(_wav(3.0))

    with pytest.raises(ValueError):
        check_duration(path, max_sec=2)


def test_expired_jobs_are_deleted(tmp_path: Path) -> None:
    client = _client(tmp_path)
    old = tmp_path / "jobs" / "0123456789ab"
    old.mkdir()
    os.utime(old, (time.time() - 48 * 3600,) * 2)

    _upload(client, b"junk")

    assert not old.exists()


@pytest.mark.parametrize("url", ["http://100.64.0.1/a.mp3", "http://[::1]/a.mp3",
                                 "http://[::ffff:127.0.0.1]/a.mp3"])
def test_non_public_addresses_are_blocked(url: str) -> None:
    with pytest.raises(ValueError):
        validate_media_url(url)
