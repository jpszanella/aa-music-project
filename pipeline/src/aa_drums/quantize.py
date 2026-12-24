from __future__ import annotations

import numpy as np

from aa_drums.models import (
    DrumHit,
    DrumPiece,
    MeasureSync,
    QuantizedHit,
    QuantizedScore,
    SyncMap,
)
from aa_drums.validate import enforce_playability


def _build_beat_anchors(sync_map: SyncMap) -> np.ndarray:
    """Return monotonically increasing timestamps for every beat plus final measure end."""
    if not sync_map.measures:
        raise ValueError("SyncMap has no measures")

    anchors: list[float] = []
    for measure in sync_map.measures:
        anchors.extend(measure.beats)
    anchors.append(sync_map.measures[-1].end_sec)
    return np.asarray(anchors, dtype=np.float64)


def _add_pickup_measure(hits: list[DrumHit], sync_map: SyncMap, slot_fraction: float) -> SyncMap:
    """Prepend one measure when notes are played before the first downbeat (anacrusis).

    The new measure's beats may be negative when the audio starts mid-measure; `start_sec`
    is clamped to 0 while `beats` keep the true grid.
    """
    first = sync_map.measures[0]
    first_anchor = first.beats[0]
    beat_dur = (first.end_sec - first_anchor) / len(first.beats)
    quarter = beat_dur * first.denominator / 4
    tolerance = slot_fraction * quarter
    if not any(h.time_sec < first_anchor - tolerance for h in hits):
        return sync_map

    n = first.numerator
    beats = [round(first_anchor - (n - i) * beat_dur, 6) for i in range(n)]
    pickup = MeasureSync(
        number=1,
        start_sec=max(0.0, beats[0]),
        end_sec=first_anchor,
        beats=beats,
        numerator=first.numerator,
        denominator=first.denominator,
    )
    shifted = [m.model_copy(update={"number": m.number + 1}) for m in sync_map.measures]
    return sync_map.model_copy(update={"measures": [pickup, *shifted]})


def quantize_hits(
    hits: list[DrumHit],
    sync_map: SyncMap,
    subdivisions_per_beat: int = 4,
    title: str = "Untitled Drum Sheet",
) -> QuantizedScore:
    """Align raw drum hits onto a discrete rhythmic grid relative to real detected beats.

    Mapping each hit against the detected beat anchors prevents cumulative tempo drift
    in human-recorded tracks. Notes before the first downbeat get a pickup measure, so
    callers must use the returned `score.sync_map`, which may differ from `sync_map`.
    """
    if subdivisions_per_beat not in (2, 4):
        raise ValueError("subdivisions_per_beat must be 2 (8th) or 4 (16th)")

    if not sync_map.measures:
        raise ValueError("SyncMap has no measures")
    sync_map = _add_pickup_measure(hits, sync_map, 0.5 / subdivisions_per_beat)
    anchors = _build_beat_anchors(sync_map)
    # Grid position (in slots) of every anchor: a written beat spans 4/denominator quarters.
    steps = [
        4 * subdivisions_per_beat / m.denominator for m in sync_map.measures for _ in m.beats
    ]
    positions = np.concatenate([[0.0], np.cumsum(steps)])
    measure_starts = np.concatenate(
        [[0], np.cumsum([m.numerator * 4 * subdivisions_per_beat // m.denominator
                         for m in sync_map.measures])]
    )
    total_slots = int(measure_starts[-1])

    best_by_key: dict[tuple[int, int, DrumPiece], QuantizedHit] = {}

    first_anchor = float(anchors[0])
    last_anchor = float(anchors[-1])
    slot_tolerance = 0.5 * float(anchors[1] - anchors[0]) / steps[0]

    for hit in hits:
        t = hit.time_sec
        if t < first_anchor - slot_tolerance or t > last_anchor + slot_tolerance:
            continue

        clamped_t = float(np.clip(t, first_anchor, last_anchor))
        global_slot = int(round(float(np.interp(clamped_t, anchors, positions))))

        if global_slot < 0:
            global_slot = 0
        if global_slot >= total_slots:
            continue

        measure_num = int(np.searchsorted(measure_starts, global_slot, side="right"))
        slot_in_measure = global_slot - int(measure_starts[measure_num - 1])

        key = (measure_num, slot_in_measure, hit.piece)
        candidate = QuantizedHit(
            measure=measure_num,
            slot=slot_in_measure,
            piece=hit.piece,
            velocity=hit.velocity,
            confidence=hit.confidence,
            original_time_sec=hit.time_sec,
        )

        existing = best_by_key.get(key)
        if existing is None or (candidate.velocity * candidate.confidence) > (
            existing.velocity * existing.confidence
        ):
            best_by_key[key] = candidate

    # A crash masks the hi-hat at the same instant: that detection is crash-attack overlap.
    for m, slot, piece in list(best_by_key):
        if piece == DrumPiece.CRASH:
            best_by_key.pop((m, slot, DrumPiece.HIHAT_CLOSED), None)
            best_by_key.pop((m, slot, DrumPiece.HIHAT_OPEN), None)

    quantized_hits = enforce_playability(list(best_by_key.values()))

    return QuantizedScore(
        title=title,
        subdivisions_per_beat=subdivisions_per_beat,
        sync_map=sync_map,
        hits=quantized_hits,
    )
