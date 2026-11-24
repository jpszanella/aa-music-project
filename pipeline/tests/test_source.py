from __future__ import annotations

from pathlib import Path

import pytest

from aa_drums.source import get_ffmpeg_executable, is_url, validate_media_url


def test_is_url_detection() -> None:
    assert is_url("https://www.youtube.com/watch?v=dQw4w9WgXcQ")
    assert is_url("http://youtu.be/abc123")
    assert not is_url("songs/track.mp3")
    assert not is_url("C:\\Users\\demo\\track.wav")


def test_validate_media_url_accepts_public_urls() -> None:
    url = validate_media_url("  https://www.youtube.com/watch?v=abc123  ")
    assert url == "https://www.youtube.com/watch?v=abc123"


@pytest.mark.parametrize(
    "bad_url",
    [
        "",
        "not-a-url",
        "file:///etc/passwd",
        "ftp://example.com/song.mp3",
        "http://localhost:8000/audio.mp3",
        "http://127.0.0.1/audio.mp3",
        "http://169.254.169.254/latest/meta-data/",
        "http://192.168.1.10/song.mp3",
        "http://10.0.0.5/song.mp3",
        "http://mybox.local/song.mp3",
    ],
)
def test_validate_media_url_blocks_invalid_and_private_targets(bad_url: str) -> None:
    with pytest.raises(ValueError):
        validate_media_url(bad_url)


def test_bundled_ffmpeg_is_available() -> None:
    exe = Path(get_ffmpeg_executable())
    assert exe.exists()
