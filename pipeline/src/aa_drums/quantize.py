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
from aa_drums.rhythm import FINE, grid_offset, snap_to_grid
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


FLAM_PIECES = {DrumPiece.SNARE, DrumPiece.TOM_HIGH, DrumPiece.TOM_MID, DrumPiece.TOM_FLOOR}
FLAM_MAX_GAP_SEC = 0.055
# The grace stroke must be clearly softer: equal pairs are usually rolls or double detections.
FLAM_MAX_VELOCITY_RATIO = 0.94


def _merge_flams(hits: list[DrumHit], quarter_sec: float) -> list[DrumHit]:
    """Fold two almost simultaneous strokes on one drum into a single flam."""
    # Never wider than a 32nd would be, or fast rolls would turn into flams.
    max_gap = min(FLAM_MAX_GAP_SEC, 0.6 * quarter_sec / 8)
    merged: list[DrumHit] = []
    last: dict[DrumPiece, int] = {}
    for hit in sorted(hits, key=lambda h: h.time_sec):
        i = last.get(hit.piece)
        if (
            hit.piece in FLAM_PIECES
            and i is not None
            and hit.time_sec - merged[i].time_sec <= max_gap
            and merged[i].velocity <= FLAM_MAX_VELOCITY_RATIO * hit.velocity
        ):
            merged[i] = hit.model_copy(update={"flam": True})  # the later stroke is the main one
            continue
        last[hit.piece] = len(merged)
        merged.append(hit)
    return merged


_HIHATS = {DrumPiece.HIHAT_CLOSED, DrumPiece.HIHAT_OPEN}


def _drop_doubles(hits: list[DrumHit], quarter_sec: float) -> list[DrumHit]:
    """Remove repeated detections of one stroke, which a fine grid would write as 32nds."""
    thirty_second = quarter_sec / 8
    kept: list[DrumHit] = []
    last: dict[object, int] = {}
    for hit in sorted(hits, key=lambda h: h.time_sec):
        key = "hihat" if hit.piece in _HIHATS else hit.piece
        # Hands really do play 32nds. For hi-hat, cymbals and kick a pair that close is nearly
        # always one stroke heard twice, so their 32nds are not written.
        gap = (0.6 if hit.piece in FLAM_PIECES else 1.2) * thirty_second
        i = last.get(key)
        if i is not None and hit.time_sec - kept[i].time_sec < gap:
            if hit.confidence > kept[i].confidence:  # keep the clearer reading, at the first time
                kept[i] = hit.model_copy(update={"time_sec": kept[i].time_sec})
            continue
        last[key] = len(kept)
        kept.append(hit)
    return kept


def _group_onsets(times: np.ndarray, kicks: np.ndarray, kick_reach: float) -> np.ndarray:
    """Number the distinct onsets; strokes of one onset must land on one slot.

    Hands within 25 ms are together. A kick joins the closest of those onsets within
    `kick_reach`: its detected time is the least reliable, and would be written as a 32nd.
    """
    onset = np.full(len(times), -1)
    anchors: list[float] = []
    previous = -np.inf
    for i in np.argsort(times):
        if kicks[i]:
            continue
        if times[i] - previous > 0.025:
            anchors.append(float(times[i]))
        onset[i] = len(anchors) - 1
        previous = times[i]
    hands = np.array(anchors)
    lone: list[float] = []
    for i in np.argsort(times):
        if not kicks[i]:
            continue
        nearest = int(np.argmin(np.abs(hands - times[i]))) if hands.size else -1
        if nearest >= 0 and abs(hands[nearest] - times[i]) <= kick_reach:
            onset[i] = nearest
            continue
        if not lone or times[i] - lone[-1] > 0.025:
            lone.append(float(times[i]))
        onset[i] = len(anchors) + len(lone) - 1
    return onset


def _fine_slots(
    times: np.ndarray,
    kicks: np.ndarray,
    anchors: np.ndarray,
    positions: np.ndarray,
    starts: np.ndarray,
    quarter_sec: float,
) -> np.ndarray:
    """Global slot of each onset, choosing straight or tuplet grids measure by measure."""
    group = _group_onsets(times, kicks, 0.75 * quarter_sec / 8)
    raw = np.interp(times, anchors, positions)
    # An onset sits where its hands are; only a lone kick is placed by the kick itself.
    where = np.array(
        [
            raw[(group == k) & ~kicks if np.any((group == k) & ~kicks) else group == k].mean()
            for k in range(group.max() + 1)
        ]
    )
    order = np.argsort(where)
    onset_pos = where[order]
    slot_sec = np.diff(anchors) / np.diff(positions)
    segment = np.clip(np.searchsorted(positions, onset_pos, side="right") - 1, 0, None)
    onset_sec = slot_sec[np.minimum(segment, len(slot_sec) - 1)]
    measure = np.clip(
        np.searchsorted(starts, onset_pos + 1.5, side="right") - 1, 0, len(starts) - 2
    )
    onset_slot = np.zeros(len(onset_pos), dtype=int)
    for m in np.unique(measure):
        mask = measure == m
        window = np.abs(measure - m) <= 1
        local = onset_pos[mask] - starts[m] - grid_offset(onset_pos[window])
        onset_slot[mask] = starts[m] + np.maximum(snap_to_grid(local, onset_sec[mask]), 0)
    by_group = np.zeros(len(order), dtype=int)
    by_group[order] = onset_slot
    return by_group[group]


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
    if subdivisions_per_beat not in (2, 4, FINE):
        raise ValueError("subdivisions_per_beat must be 2 (8th), 4 (16th) or 24 (fine)")

    if not sync_map.measures:
        raise ValueError("SyncMap has no measures")
    quarter_sec = 60.0 / sync_map.bpm_avg
    hits = _merge_flams(hits, quarter_sec)
    if subdivisions_per_beat == FINE:
        hits = _drop_doubles(hits, quarter_sec)
    sync_map = _add_pickup_measure(hits, sync_map, 0.5 / min(subdivisions_per_beat, 4))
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
    if subdivisions_per_beat == FINE:
        slot_tolerance *= 3  # still a 32nd-note window, not one fine slot

    inside = [
        h
        for h in hits
        if first_anchor - slot_tolerance <= h.time_sec <= last_anchor + slot_tolerance
    ]
    times = np.clip([h.time_sec for h in inside], first_anchor, last_anchor)
    if subdivisions_per_beat == FINE and inside:
        kicks = np.array([h.piece == DrumPiece.KICK for h in inside])
        slots = _fine_slots(times, kicks, anchors, positions, measure_starts, quarter_sec)
    else:
        slots = np.round(np.interp(times, anchors, positions)).astype(int)

    for hit, global_slot in zip(inside, (int(s) for s in slots), strict=True):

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
            flam=hit.flam,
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
