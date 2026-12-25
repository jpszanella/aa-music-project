"""Neural drum transcription: a small CRNN exported to ONNX (see `training/`)."""

from __future__ import annotations

import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import librosa
import numpy as np
from scipy.signal import find_peaks

from aa_drums.audio import DEFAULT_SAMPLE_RATE, to_mono
from aa_drums.features import FRAMES_PER_SEC, SAMPLE_RATE, compress, mel_power
from aa_drums.models import DrumHit, DrumPiece
from aa_drums.quantize import FLAM_PIECES

MODEL_DIR = Path(__file__).resolve().parent / "weights"
PIECES = list(DrumPiece)  # first nine model outputs; then beat and downbeat
_CHUNK = 3000  # frames (30 s)
_CONTEXT = 300  # frames of overlap on each side of a chunk


@dataclass(frozen=True)
class Activations:
    """Per-frame probabilities: `drums` is `(frames, 9)`, `beat`/`downbeat` are `(frames,)`."""

    drums: np.ndarray
    beat: np.ndarray
    downbeat: np.ndarray


@lru_cache(maxsize=1)
def _session(path: str):
    import onnxruntime

    return onnxruntime.InferenceSession(path, providers=["CPUExecutionProvider"])


class NeuralDrumTranscriber:
    def __init__(self, model_path: Path | None = None) -> None:
        self.model_path = Path(model_path or MODEL_DIR / "drums.onnx")
        settings = json.loads(self.model_path.with_suffix(".json").read_text(encoding="utf-8"))
        self.thresholds = [float(settings["thresholds"][p.value]) for p in PIECES]

    def activations(self, audio: np.ndarray, sample_rate: int = DEFAULT_SAMPLE_RATE) -> Activations:
        mono = to_mono(audio)
        if sample_rate != SAMPLE_RATE:
            mono = librosa.resample(mono, orig_sr=sample_rate, target_sr=SAMPLE_RATE)
        features = compress(mel_power(mono))
        session = _session(str(self.model_path))
        chunks = []
        for start in range(0, len(features), _CHUNK):
            lo = max(0, start - _CONTEXT)
            part = features[lo : start + _CHUNK + _CONTEXT]
            out = session.run(None, {"features": part[np.newaxis]})[0][0]
            chunks.append(out[start - lo : start - lo + _CHUNK])
        acts = np.concatenate(chunks)
        return Activations(acts[:, :9], acts[:, 9], acts[:, 10])

    def decode(self, acts: Activations) -> list[DrumHit]:
        hits = []
        for column, (piece, threshold) in enumerate(zip(PIECES, self.thresholds, strict=True)):
            curve = np.concatenate([[0.0], acts.drums[:, column], [0.0]])
            # Hands can play flams, 30 ms apart; elsewhere closer peaks are double detections.
            distance = 3 if piece in FLAM_PIECES else 4
            peaks, _ = find_peaks(curve, height=threshold, distance=distance)
            for peak in peaks:
                value = float(curve[peak])
                # Parabolic fit around the maximum for sub-frame timing.
                left, right = float(curve[peak - 1]), float(curve[peak + 1])
                curvature = left - 2 * value + right
                shift = 0.5 * (left - right) / curvature if curvature < -1e-9 else 0.0
                hits.append(
                    DrumHit(
                        time_sec=max(0.0, (peak - 1 + shift) / FRAMES_PER_SEC),
                        piece=piece,
                        velocity=round(min(1.0, 0.4 + 0.6 * value), 3),
                        confidence=round(min(1.0, value), 3),
                    )
                )
        return sorted(hits, key=lambda h: (h.time_sec, h.piece.value))

    def transcribe(
        self, audio: np.ndarray, sample_rate: int = DEFAULT_SAMPLE_RATE
    ) -> list[DrumHit]:
        mono = to_mono(audio)
        if len(mono) < 2048 or float(np.max(np.abs(mono))) < 1e-5:
            return []
        return self.decode(self.activations(mono, sample_rate))
