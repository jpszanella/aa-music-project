from __future__ import annotations

import numpy as np

from aa_drums.models import DrumHit, DrumPiece, QuantizedHit, QuantizedScore, SyncMap


def _build_beat_anchors(sync_map: SyncMap) -> np.ndarray:
    """Return monotonically increasing timestamps for every beat plus final measure end."""
    if not sync_map.measures:
        raise ValueError("SyncMap has no measures")

    anchors: list[float] = []
    for measure in sync_map.measures:
        anchors.extend(measure.beats)
    anchors.append(sync_map.measures[-1].end_sec)
    return np.asarray(anchors, dtype=np.float64)


def quantize_hits(
    hits: list[DrumHit],
    sync_map: SyncMap,
    subdivisions_per_beat: int = 4,
    title: str = "Untitled Drum Sheet",
) -> QuantizedScore:
    """Align raw drum hits onto a discrete rhythmic grid relative to real detected beats.

    Mapping each hit against the detected beat anchors prevents cumulative tempo drift
    in human-recorded tracks.
    """
    if subdivisions_per_beat not in (2, 4):
        raise ValueError("subdivisions_per_beat must be 2 (8th) or 4 (16th)")

    anchors = _build_beat_anchors(sync_map)
    beat_indices = np.arange(len(anchors), dtype=np.float64)
    slots_per_measure = sync_map.beats_per_measure * subdivisions_per_beat
    total_slots = len(sync_map.measures) * slots_per_measure

    best_by_key: dict[tuple[int, int, DrumPiece], QuantizedHit] = {}

    first_anchor = float(anchors[0])
    last_anchor = float(anchors[-1])
    first_beat_dur = float(anchors[1] - anchors[0]) if len(anchors) > 1 else 60.0 / sync_map.bpm_avg
    slot_tolerance = 0.5 * (first_beat_dur / subdivisions_per_beat)

    for hit in hits:
        t = hit.time_sec
        if t < first_anchor - slot_tolerance or t > last_anchor + slot_tolerance:
            continue

        clamped_t = float(np.clip(t, first_anchor, last_anchor))
        beat_pos = float(np.interp(clamped_t, anchors, beat_indices))
        global_slot = int(round(beat_pos * subdivisions_per_beat))

        if global_slot < 0:
            global_slot = 0
        if global_slot >= total_slots:
            continue

        measure_num = (global_slot // slots_per_measure) + 1
        slot_in_measure = global_slot % slots_per_measure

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

    # Physical drumkit cleanup: when a Crash and Hi-Hat collide on the exact same slot,
    # keep the Crash (the hi-hat detection is typically crash-attack overlap).
    crash_slots = {
        (m, s) for (m, s, piece) in best_by_key if piece == DrumPiece.CRASH
    }
    for m, s in crash_slots:
        best_by_key.pop((m, s, DrumPiece.HIHAT_CLOSED), None)
        best_by_key.pop((m, s, DrumPiece.HIHAT_OPEN), None)

    quantized_hits = sorted(
        best_by_key.values(),
        key=lambda h: (h.measure, h.slot, h.piece.value),
    )

    return QuantizedScore(
        title=title,
        subdivisions_per_beat=subdivisions_per_beat,
        sync_map=sync_map,
        hits=quantized_hits,
    )
