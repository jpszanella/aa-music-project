"""Regression tests: lead-in silence, downbeat phase and pickup (anacrusis) notes."""

from __future__ import annotations

from collections import Counter
from pathlib import Path

import mido
import numpy as np
import pytest

from aa_drums.beats import track_beats
from aa_drums.engrave import write_midi
from aa_drums.models import (
    DrumHit,
    DrumPiece,
    MeasureSync,
    QuantizedHit,
    QuantizedScore,
    SyncMap,
)
from aa_drums.quantize import quantize_hits
from aa_drums.transcribe import SpectralDrumTranscriber
from tests.conftest import synthesize_drum_track


def _sync_map(first_beat: float, bars: int = 2, period: float = 0.5) -> SyncMap:
    measures = []
    for i in range(bars):
        start = first_beat + i * 4 * period
        measures.append(
            MeasureSync(
                number=i + 1,
                start_sec=start,
                end_sec=start + 4 * period,
                beats=[start + b * period for b in range(4)],
            )
        )
    return SyncMap(bpm_avg=60.0 / period, duration_sec=measures[-1].end_sec, measures=measures)


def _midi_note_times(path: Path) -> list[float]:
    now, times = 0.0, []
    for msg in mido.MidiFile(path):
        now += msg.time
        if msg.type == "note_on" and msg.velocity > 0:
            times.append(now)
    return times


@pytest.mark.parametrize("lead_in", [0.0, 0.02, 0.3, 1.3, 3.0, 65.0])
def test_midi_note_times_match_audio_after_lead_in(tmp_path: Path, lead_in: float) -> None:
    sync_map = _sync_map(lead_in)
    hits = [
        QuantizedHit(measure=m, slot=s, piece=DrumPiece.KICK, original_time_sec=0.0)
        for m, s in [(1, 0), (1, 6), (2, 0)]
    ]
    score = QuantizedScore(sync_map=sync_map, hits=hits)

    times = _midi_note_times(write_midi(score, tmp_path / "d.mid"))

    assert times == pytest.approx([lead_in, lead_in + 0.75, lead_in + 2.0], abs=0.005)


@pytest.mark.parametrize("silence", [0.3, 0.8, 1.3, 3.0])
def test_backbeat_stays_on_2_and_4_after_leading_silence(silence: float) -> None:
    sr, beat = 44_100, 0.5
    events = []
    for bar in range(8):
        start = silence + bar * 4 * beat
        events += [(start + e * beat / 2, DrumPiece.HIHAT_CLOSED) for e in range(8)]
        events += [(start + b * beat, DrumPiece.KICK) for b in (0, 2)]
        events += [(start + b * beat, DrumPiece.SNARE) for b in (1, 3)]
    audio = synthesize_drum_track(events, silence + 8 * 4 * beat + 0.4, sample_rate=sr)

    sync_map = track_beats(audio, sample_rate=sr, bpm_hint=120.0)
    score = quantize_hits(SpectralDrumTranscriber().transcribe(audio, sr), sync_map)
    snares = Counter(h.slot for h in score.hits if h.piece == DrumPiece.SNARE)

    assert snares[4] + snares[12] > 0.9 * sum(snares.values())


@pytest.mark.parametrize("first_beat", [0.5, 2.0])
def test_pickup_notes_get_their_own_measure(tmp_path: Path, first_beat: float) -> None:
    sync_map = _sync_map(first_beat)
    pickup = first_beat - 0.5
    hits = [
        DrumHit(time_sec=pickup, piece=DrumPiece.SNARE),
        DrumHit(time_sec=first_beat, piece=DrumPiece.KICK),
    ]

    score = quantize_hits(hits, sync_map)

    assert [(h.measure, h.slot) for h in score.hits] == [(1, 12), (2, 0)]
    assert [m.number for m in score.sync_map.measures] == [1, 2, 3]
    assert score.sync_map.measures[0].start_sec == pytest.approx(max(0.0, first_beat - 2.0))
    assert score.sync_map.measures[0].end_sec == pytest.approx(first_beat)
    times = _midi_note_times(write_midi(score, tmp_path / "d.mid"))
    assert times == pytest.approx([pickup, first_beat], abs=0.005)


def test_no_extra_measure_without_pickup() -> None:
    sync_map = _sync_map(1.0)
    score = quantize_hits([DrumHit(time_sec=0.98, piece=DrumPiece.KICK)], sync_map)

    assert score.sync_map == sync_map
    assert [(h.measure, h.slot) for h in score.hits] == [(1, 0)]


def test_silent_audio_still_produces_a_grid() -> None:
    sync_map = track_beats(np.zeros(44_100 * 4, dtype=np.float32), bpm_hint=120.0)

    assert sync_map.measures[0].start_sec >= 0.0
