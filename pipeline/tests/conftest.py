from __future__ import annotations

import numpy as np
from scipy.signal import butter, sosfilt

from aa_drums.models import DrumPiece


def _synth_kick(sr: int) -> np.ndarray:
    n = int(0.22 * sr)
    t = np.arange(n, dtype=np.float32) / sr
    # Pitch drop from 135 Hz -> 48 Hz
    freq = 48.0 + 87.0 * np.exp(-t * 38.0)
    phase = 2.0 * np.pi * np.cumsum(freq) / sr
    env = np.exp(-t * 18.0)
    return (0.95 * np.sin(phase) * env).astype(np.float32)


def _synth_snare(sr: int, rng: np.random.Generator) -> np.ndarray:
    n = int(0.18 * sr)
    t = np.arange(n, dtype=np.float32) / sr
    body = 0.55 * np.sin(2.0 * np.pi * 195.0 * t) * np.exp(-t * 28.0)
    noise = rng.standard_normal(n).astype(np.float32)
    sos = butter(4, [2400.0 / (sr * 0.5), 7200.0 / (sr * 0.5)], btype="bandpass", output="sos")
    wires = 0.70 * sosfilt(sos, noise) * np.exp(-t * 22.0)
    return (body + wires).astype(np.float32)


def _synth_hihat_closed(sr: int, rng: np.random.Generator) -> np.ndarray:
    n = int(0.06 * sr)
    t = np.arange(n, dtype=np.float32) / sr
    noise = rng.standard_normal(n).astype(np.float32)
    sos = butter(4, 7800.0 / (sr * 0.5), btype="highpass", output="sos")
    return (0.45 * sosfilt(sos, noise) * np.exp(-t * 85.0)).astype(np.float32)


def _synth_hihat_open(sr: int, rng: np.random.Generator) -> np.ndarray:
    n = int(0.32 * sr)
    t = np.arange(n, dtype=np.float32) / sr
    noise = rng.standard_normal(n).astype(np.float32)
    sos = butter(4, 7200.0 / (sr * 0.5), btype="highpass", output="sos")
    return (0.42 * sosfilt(sos, noise) * np.exp(-t * 8.5)).astype(np.float32)


def _synth_crash(sr: int, rng: np.random.Generator) -> np.ndarray:
    n = int(0.75 * sr)
    t = np.arange(n, dtype=np.float32) / sr
    noise = rng.standard_normal(n).astype(np.float32)
    sos = butter(4, 5200.0 / (sr * 0.5), btype="highpass", output="sos")
    return (0.85 * sosfilt(sos, noise) * np.exp(-t * 3.2)).astype(np.float32)


def _synth_tom(sr: int, freq_hz: float) -> np.ndarray:
    n = int(0.24 * sr)
    t = np.arange(n, dtype=np.float32) / sr
    freq = freq_hz * (1.0 + 0.12 * np.exp(-t * 35.0))
    phase = 2.0 * np.pi * np.cumsum(freq) / sr
    return (0.75 * np.sin(phase) * np.exp(-t * 14.0)).astype(np.float32)


def synthesize_drum_track(
    events: list[tuple[float, DrumPiece]],
    duration_sec: float,
    sample_rate: int = 44_100,
    seed: int = 42,
) -> np.ndarray:
    """Render a deterministic mono synthetic drum track from `(time_sec, DrumPiece)` events."""
    rng = np.random.default_rng(seed)
    total_samples = int(np.ceil(duration_sec * sample_rate))
    mix = np.zeros(total_samples, dtype=np.float32)

    samples_by_piece: dict[DrumPiece, np.ndarray] = {
        DrumPiece.KICK: _synth_kick(sample_rate),
        DrumPiece.SNARE: _synth_snare(sample_rate, rng),
        DrumPiece.HIHAT_CLOSED: _synth_hihat_closed(sample_rate, rng),
        DrumPiece.HIHAT_OPEN: _synth_hihat_open(sample_rate, rng),
        DrumPiece.CRASH: _synth_crash(sample_rate, rng),
        DrumPiece.TOM_FLOOR: _synth_tom(sample_rate, 98.0),
        DrumPiece.TOM_MID: _synth_tom(sample_rate, 148.0),
        DrumPiece.TOM_HIGH: _synth_tom(sample_rate, 215.0),
    }

    for time_sec, piece in events:
        if piece not in samples_by_piece:
            continue
        sample = samples_by_piece[piece]
        start = int(round(time_sec * sample_rate))
        if start < 0 or start >= total_samples:
            continue
        end = min(total_samples, start + len(sample))
        mix[start:end] += sample[: end - start]

    peak = float(np.max(np.abs(mix)))
    if peak > 0.95:
        mix = mix * (0.95 / peak)
    return mix
