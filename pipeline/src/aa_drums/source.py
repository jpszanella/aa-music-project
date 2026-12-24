from __future__ import annotations

import ipaddress
import shutil
import socket
import subprocess
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

DEFAULT_MAX_DURATION_SEC = 900  # 15 minutes


@dataclass(frozen=True)
class DownloadedAudio:
    """Audio file fetched from a remote media URL (e.g. YouTube, SoundCloud, direct link)."""

    path: Path
    title: str
    source_url: str
    duration_sec: float | None = None


def is_url(value: str) -> bool:
    """Return True when `value` looks like an HTTP(S) URL."""
    stripped = value.strip().lower()
    return stripped.startswith("http://") or stripped.startswith("https://")


def _is_blocked_ip(ip_str: str) -> bool:
    try:
        ip = ipaddress.ip_address(ip_str)
    except ValueError:
        return False
    # `is_global` also excludes ranges such as carrier-grade NAT (100.64.0.0/10).
    return bool(not ip.is_global or ip.is_multicast or ip.is_reserved)


def validate_media_url(url: str) -> str:
    """Validate URL scheme and reject obvious local/private SSRF targets."""
    cleaned = url.strip()
    if not cleaned:
        raise ValueError("Informe uma URL válida (ex.: link do YouTube).")

    parsed = urlparse(cleaned)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError("A URL deve começar com http:// ou https:// e conter um domínio válido.")

    host = parsed.hostname.lower().rstrip(".")
    if host in ("localhost", "0.0.0.0") or host.endswith((".local", ".internal", ".localhost")):
        raise ValueError("Endereços locais ou privados não são permitidos.")

    if _is_blocked_ip(host):
        raise ValueError("Endereços IP locais ou privados não são permitidos.")

    return cleaned


def _ensure_public_host(url: str) -> None:
    """Verify resolved DNS addresses are public before opening outbound connections."""
    host = (urlparse(url).hostname or "").lower().rstrip(".")
    if not host:
        raise ValueError("Domínio inválido na URL.")
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror:
        # Let yt-dlp surface a clear network/DNS error if resolution fails
        return

    for info in infos:
        addr = info[4][0]
        if _is_blocked_ip(addr):
            raise ValueError("O domínio informado aponta para um endereço privado/local.")


def get_ffmpeg_executable() -> str:
    """Return a working ffmpeg binary path (system PATH or bundled imageio-ffmpeg)."""
    sys_ffmpeg = shutil.which("ffmpeg")
    if sys_ffmpeg:
        return sys_ffmpeg
    try:
        import imageio_ffmpeg

        return str(imageio_ffmpeg.get_ffmpeg_exe())
    except Exception as exc:
        raise RuntimeError(
            "ffmpeg não encontrado. Instale imageio-ffmpeg ou adicione ffmpeg ao PATH."
        ) from exc


def _transcode_to_mp3(src_path: Path, dst_path: Path) -> Path:
    ffmpeg_exe = get_ffmpeg_executable()
    cmd = [
        ffmpeg_exe,
        "-y",
        "-i",
        str(src_path),
        "-vn",
        "-ar",
        "44100",
        "-ac",
        "2",
        "-b:a",
        "192k",
        str(dst_path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0 or not dst_path.exists():
        err_tail = (proc.stderr or "").strip().splitlines()[-3:]
        detail = " ".join(err_tail) if err_tail else "erro desconhecido no ffmpeg"
        raise RuntimeError(f"Falha ao converter o áudio baixado para MP3: {detail}")
    return dst_path


def download_audio_from_url(
    url: str,
    output_dir: Path | str,
    max_duration_sec: int = DEFAULT_MAX_DURATION_SEC,
    allow_generic: bool = True,
) -> DownloadedAudio:
    """Download audio from YouTube or any yt-dlp-supported URL and convert to `input.mp3`.

    `allow_generic=False` limits yt-dlp to its site-specific extractors. The generic one follows
    any link or redirect, which a server must not do on behalf of its users.
    """
    clean_url = validate_media_url(url)
    _ensure_public_host(clean_url)

    try:
        import yt_dlp
    except ImportError as exc:
        raise RuntimeError(
            "Suporte a URL requer yt-dlp. Execute `uv sync` na pasta pipeline."
        ) from exc

    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    raw_template = str(out_dir / "raw_download.%(ext)s")

    ydl_opts = {
        "format": "bestaudio/best",
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "outtmpl": raw_template,
        "socket_timeout": 30,
        "retries": 2,
        "max_filesize": 200 * 1024 * 1024,
    }
    if not allow_generic:
        ydl_opts["allowed_extractors"] = ["default", "-generic"]

    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(clean_url, download=False)
            if not info:
                raise RuntimeError("Não foi possível ler os metadados da URL informada.")
            if info.get("is_live"):
                raise ValueError("Transmissões ao vivo não são suportadas. Envie um vídeo gravado.")
            duration = info.get("duration")
            if duration is not None and float(duration) > max_duration_sec:
                max_min = max_duration_sec // 60
                raise ValueError(
                    f"O áudio excede o limite de {max_min} minutos ({int(duration)} s)."
                )

            info = ydl.extract_info(clean_url, download=True)
            downloaded_str = ydl.prepare_filename(info) if info else ""
    except ValueError:
        raise
    except Exception as exc:
        raise RuntimeError(f"Não foi possível baixar o áudio da URL: {exc}") from exc

    # Locate the downloaded raw file
    raw_file = Path(downloaded_str) if downloaded_str else None
    if raw_file is None or not raw_file.exists():
        candidates = sorted(out_dir.glob("raw_download.*"))
        if not candidates:
            raise RuntimeError("Download concluído sem arquivo de áudio gerado.")
        raw_file = candidates[0]

    mp3_path = out_dir / "input.mp3"
    try:
        if raw_file.suffix.lower() == ".mp3":
            raw_file.replace(mp3_path)
        else:
            _transcode_to_mp3(raw_file, mp3_path)
    finally:
        for leftover in out_dir.glob("raw_download.*"):
            leftover.unlink(missing_ok=True)

    raw_title = str((info or {}).get("title") or "").strip()
    title = raw_title or "Música via URL"
    duration_val = (info or {}).get("duration")

    return DownloadedAudio(
        path=mp3_path,
        title=title,
        source_url=clean_url,
        duration_sec=float(duration_val) if duration_val is not None else None,
    )
