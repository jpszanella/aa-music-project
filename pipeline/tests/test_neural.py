"""The neural engine: model loading, decoding and engine selection."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from aa_drums.audio import save_audio
from aa_drums.beats import track_beats
from aa_drums.features import FRAMES_PER_SEC, N_MELS, compress, mel_power
from aa_drums.models import DrumPiece
from aa_drums.neural import Activations, NeuralDrumTranscriber
from aa_drums.pipeline import PipelineConfig, run_pipeline
from tests.conftest import synthesize_drum_track


def _groove(bars: int = 4) -> np.ndarray:
    events = []
    for bar in range(bars):
        start = bar * 2.0
        events += [(start + i * 0.25, DrumPiece.HIHAT_CLOSED) for i in range(8)]
        events += [(start, DrumPiece.KICK), (start + 1.0, DrumPiece.KICK)]
        events += [(start + 0.5, DrumPiece.SNARE), (start + 1.5, DrumPiece.SNARE)]
    return synthesize_drum_track(events, duration_sec=bars * 2.0 + 0.4)


def test_features_do_not_depend_on_volume() -> None:
    audio = _groove(1)
    loud, quiet = compress(mel_power(audio)), compress(mel_power(audio * 0.05))

    assert loud.shape[1] == N_MELS
    np.testing.assert_allclose(loud, quiet, atol=1e-3)


def test_silence_gives_no_hits() -> None:
    assert NeuralDrumTranscriber().transcribe(np.zeros(44_100, dtype=np.float32)) == []


def test_model_finds_the_backbone_of_a_groove() -> None:
    hits = NeuralDrumTranscriber().transcribe(_groove())
    pieces = [h.piece for h in hits]

    assert pieces.count(DrumPiece.KICK) >= 6
    assert pieces.count(DrumPiece.SNARE) >= 6


def test_long_audio_is_processed_in_seamless_chunks() -> None:
    audio = np.tile(_groove(), 5)  # over one 30 s chunk
    acts = NeuralDrumTranscriber().activations(audio)

    assert len(acts.drums) == len(mel_power(audio))


def test_decode_places_a_peak_at_its_time() -> None:
    drums = np.zeros((200, 9), dtype=np.float32)
    drums[99:102, 0] = (0.5, 0.99, 0.5)
    silent = np.zeros(200, dtype=np.float32)

    hits = NeuralDrumTranscriber().decode(Activations(drums, silent, silent))

    assert [(h.piece, round(h.time_sec, 3)) for h in hits] == [(DrumPiece.KICK, 1.0)]


def test_beat_and_downbeat_activations_drive_the_grid() -> None:
    frames = int(8 * FRAMES_PER_SEC)
    beat, downbeat = np.zeros(frames), np.zeros(frames)
    for i, f in enumerate(range(0, frames, 50)):  # 120 BPM, downbeat on the third beat
        beat[f] = 1.0
        downbeat[f] = float(i % 4 == 2)

    sync = track_beats(np.zeros(8 * 44_100), activations=(beat, downbeat, FRAMES_PER_SEC))

    assert sync.bpm_avg == pytest.approx(120, abs=2)
    assert sync.measures[0].start_sec == pytest.approx(1.0, abs=0.05)


@pytest.mark.parametrize(
    ("config", "expected"),
    [
        ({"skip_separation": True}, "NeuralDrumTranscriber"),
        ({"separation_backend": "hpss"}, "SpectralDrumTranscriber"),
        ({"separation_backend": "hpss", "engine": "neural"}, "NeuralDrumTranscriber"),
        ({"skip_separation": True, "engine": "spectral"}, "SpectralDrumTranscriber"),
    ],
)
def test_engine_selection(tmp_path: Path, config: dict, expected: str) -> None:
    wav = save_audio(tmp_path / "g.wav", _groove(2))

    artifacts = run_pipeline(wav, tmp_path / "out", PipelineConfig(**config))

    assert json.loads(artifacts.report_path.read_text())["transcription_engine"] == expected
