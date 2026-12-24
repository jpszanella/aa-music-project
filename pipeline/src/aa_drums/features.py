"""Input features of the neural transcriber. Training and inference must share this file."""

from __future__ import annotations

import librosa
import numpy as np

SAMPLE_RATE = 44_100
HOP_LENGTH = 441  # 10 ms
FRAMES_PER_SEC = SAMPLE_RATE / HOP_LENGTH
N_MELS = 96


def mel_power(mono: np.ndarray) -> np.ndarray:
    """Return a `(frames, N_MELS)` mel power spectrogram of 44.1 kHz mono audio."""
    mel = librosa.feature.melspectrogram(
        y=np.asarray(mono, dtype=np.float32),
        sr=SAMPLE_RATE,
        n_fft=2048,
        hop_length=HOP_LENGTH,
        n_mels=N_MELS,
        fmin=30.0,
        fmax=16_000.0,
    )
    return mel.T.astype(np.float32)


def compress(mel: np.ndarray) -> np.ndarray:
    """Log compression relative to the loud parts of the clip, so volume does not matter."""
    reference = float(np.percentile(mel.max(axis=1), 95.0)) if mel.size else 0.0
    return np.log1p(1000.0 * mel / max(reference, 1e-10)).astype(np.float32) / 7.0
