from __future__ import annotations

from pathlib import Path

import librosa
import numpy as np
import soundfile as sf

DEFAULT_SAMPLE_RATE = 44_100
MAX_DURATION_SEC = 900  # 15 minutes


def check_duration(path: Path | str, max_sec: float = MAX_DURATION_SEC) -> None:
    """Reject overlong audio from its header, before decoding it all into memory."""
    try:
        duration = sf.info(str(path)).duration
    except Exception:
        duration = librosa.get_duration(path=str(path))
    if duration > max_sec:
        raise ValueError(f"O áudio excede o limite de {int(max_sec // 60)} minutos.")


def load_audio(
    path: Path | str,
    sample_rate: int = DEFAULT_SAMPLE_RATE,
    mono: bool = False,
) -> tuple[np.ndarray, int]:
    """Load an audio file as float32 numpy array.

    Returns shape `(samples,)` when `mono=True`, or `(channels, samples)` when `mono=False`.
    Uses `soundfile` first (fast and lossless for WAV/FLAC/OGG/MP3 via libsndfile) and falls back
    to `librosa.load` for formats soundfile cannot decode directly.
    """
    file_path = Path(path)
    if not file_path.exists():
        raise FileNotFoundError(f"Audio file not found: {file_path}")

    try:
        data, sr = sf.read(str(file_path), dtype="float32", always_2d=True)
        # soundfile returns (samples, channels) -> transpose to (channels, samples)
        audio = data.T
    except Exception:
        audio, sr = librosa.load(str(file_path), sr=None, mono=False)
        audio = np.asarray(audio, dtype=np.float32)
        if audio.ndim == 1:
            audio = audio[np.newaxis, :]

    if sr != sample_rate:
        audio = librosa.resample(audio, orig_sr=sr, target_sr=sample_rate, axis=-1).astype(
            np.float32
        )
        sr = sample_rate

    if mono:
        return to_mono(audio), sr

    return audio, sr


def to_mono(audio: np.ndarray) -> np.ndarray:
    """Convert `(channels, samples)` or `(samples,)` audio into 1D float32 mono."""
    arr = np.asarray(audio, dtype=np.float32)
    if arr.ndim == 1:
        return arr
    if arr.ndim == 2:
        return np.mean(arr, axis=0, dtype=np.float32)
    raise ValueError(f"Expected 1D or 2D audio array, got shape {arr.shape}")


def ensure_stereo(audio: np.ndarray) -> np.ndarray:
    """Ensure audio has shape `(2, samples)` float32."""
    arr = np.asarray(audio, dtype=np.float32)
    if arr.ndim == 1:
        return np.stack([arr, arr], axis=0)
    if arr.ndim == 2:
        if arr.shape[0] == 1:
            return np.repeat(arr, 2, axis=0)
        if arr.shape[0] >= 2:
            return arr[:2]
    raise ValueError(f"Cannot convert shape {arr.shape} to stereo")


def save_audio(path: Path | str, audio: np.ndarray, sample_rate: int = DEFAULT_SAMPLE_RATE) -> Path:
    """Save `(samples,)` or `(channels, samples)` audio array to disk."""
    out_path = Path(path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    arr = np.asarray(audio, dtype=np.float32)
    if arr.ndim == 2:
        arr = arr.T
    # Soft-clip guard against >1.0 peaks after stem summation
    peak = float(np.max(np.abs(arr))) if arr.size else 0.0
    if peak > 1.0:
        arr = arr / peak
    sf.write(str(out_path), arr, sample_rate)
    return out_path


def compress_to_mp3(wav: Path) -> Path:
    """Replace a WAV file by an MP3, block by block to use little memory."""
    mp3 = wav.with_suffix(".mp3")
    with sf.SoundFile(wav) as source:
        with sf.SoundFile(mp3, "w", source.samplerate, source.channels, format="MP3") as target:
            for block in source.blocks(blocksize=1 << 16, dtype="float32"):
                target.write(block)
    wav.unlink()
    return mp3
