from __future__ import annotations

from aa_drums.models import DrumHit, DrumPiece, MeasureSync, SyncMap
from aa_drums.quantize import quantize_hits


def _make_drifting_sync_map() -> SyncMap:
    # Measure 1 at 120 BPM (0.50s/beat), Measure 2 slows to 100 BPM (0.60s/beat)
    return SyncMap(
        bpm_avg=110.0,
        beats_per_measure=4,
        beat_unit=4,
        duration_sec=4.4,
        measures=[
            MeasureSync(number=1, start_sec=0.0, end_sec=2.0, beats=[0.0, 0.5, 1.0, 1.5]),
            MeasureSync(number=2, start_sec=2.0, end_sec=4.4, beats=[2.0, 2.6, 3.2, 3.8]),
        ],
    )


def test_quantize_locks_to_real_beats_with_tempo_drift() -> None:
    sync_map = _make_drifting_sync_map()
    hits = [
        DrumHit(time_sec=0.01, piece=DrumPiece.KICK),
        DrumHit(time_sec=0.50, piece=DrumPiece.SNARE),
        DrumHit(time_sec=1.25, piece=DrumPiece.HIHAT_CLOSED),  # beat 3.5 -> slot 10
        DrumHit(time_sec=2.02, piece=DrumPiece.KICK),  # measure 2 beat 1 -> slot 0
        DrumHit(time_sec=2.60, piece=DrumPiece.SNARE),  # measure 2 beat 2 -> slot 4
        DrumHit(time_sec=3.50, piece=DrumPiece.HIHAT_CLOSED),  # midpoint 3.2..3.8 -> slot 10
    ]

    score = quantize_hits(hits, sync_map, subdivisions_per_beat=4)
    got = [(h.measure, h.slot, h.piece) for h in score.hits]

    assert got == [
        (1, 0, DrumPiece.KICK),
        (1, 4, DrumPiece.SNARE),
        (1, 10, DrumPiece.HIHAT_CLOSED),
        (2, 0, DrumPiece.KICK),
        (2, 4, DrumPiece.SNARE),
        (2, 10, DrumPiece.HIHAT_CLOSED),
    ]


def test_quantize_measure_boundary_rollover_and_dedup() -> None:
    sync_map = _make_drifting_sync_map()
    hits = [
        # Slightly early before measure 2 downbeat (2.0s) -> should roll to measure 2, slot 0
        DrumHit(time_sec=1.97, piece=DrumPiece.KICK, velocity=0.9, confidence=0.9),
        # Duplicate kick right on measure 2 downbeat with lower confidence -> deduplicated
        DrumHit(time_sec=2.01, piece=DrumPiece.KICK, velocity=0.4, confidence=0.5),
    ]

    score = quantize_hits(hits, sync_map, subdivisions_per_beat=4)
    assert len(score.hits) == 1
    assert score.hits[0].measure == 2
    assert score.hits[0].slot == 0
    assert score.hits[0].velocity == 0.9
