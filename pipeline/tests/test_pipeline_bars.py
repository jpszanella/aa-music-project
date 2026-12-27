"""The bars come from the neural model even when the spectral rules give the notes."""

from __future__ import annotations

from pathlib import Path

import soundfile as sf

from aa_drums import pipeline
from aa_drums.models import DrumPiece
from tests.conftest import synthesize_drum_track


def test_spectral_engine_still_gets_neural_bar_lines(tmp_path: Path, monkeypatch) -> None:
    events = [(0.5 * i, DrumPiece.SNARE if i % 2 else DrumPiece.KICK) for i in range(16)]
    song = tmp_path / "song.wav"
    sf.write(song, synthesize_drum_track(events, 8.5), 44_100)
    given = {}
    track_beats = pipeline.track_beats

    def spy(**kwargs):
        given.update(kwargs)
        return track_beats(**kwargs)

    monkeypatch.setattr(pipeline, "track_beats", spy)
    config = pipeline.PipelineConfig(separation_backend="hpss")
    result = pipeline.run_pipeline(song, tmp_path / "out", config)

    assert "Spectral" in result.report_path.read_text()
    beat, downbeat, _ = given["activations"]
    assert len(beat) == len(downbeat) > 0
