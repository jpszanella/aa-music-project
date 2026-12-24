"""Built-in synthetic demo song (drums + bass) used by the web app."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import soundfile as sf
from scipy.signal import butter, sosfilt

from aa_drums.models import DrumPiece


def synthesize_demo_song_mp3(out_path: Path, sample_rate: int = 44_100) -> Path:
    """Synthesize a self-contained 8-bar rock demo (drums + bass) saved as MP3."""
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
