"""Rhythmic layout shared by the MusicXML, SVG/PDF and tab writers."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, replace

from aa_drums.models import DRUM_SPECS, DrumPiece, QuantizedHit, QuantizedScore
from aa_drums.rhythm import FINE, HALF

# Duration in divisions (where divisions == subdivisions_per_beat) -> (MusicXML type, dotted)
_DURATION_TYPES: dict[int, dict[int, tuple[str, bool]]] = {
    # Fine grid: straight values only, tuplets are laid out separately.
    24: {
        96: ("whole", False),
        72: ("half", True),
        48: ("half", False),
        36: ("quarter", True),
        24: ("quarter", False),
        18: ("eighth", True),
        12: ("eighth", False),
        9: ("16th", True),
        6: ("16th", False),
        3: ("32nd", False),
    },
    4: {
        16: ("whole", False),
        12: ("half", True),
        8: ("half", False),
        6: ("quarter", True),
        4: ("quarter", False),
        3: ("eighth", True),
        2: ("eighth", False),
        1: ("16th", False),
    },
    2: {
        8: ("whole", False),
        6: ("half", True),
        4: ("half", False),
        3: ("quarter", True),
        2: ("quarter", False),
        1: ("eighth", False),
    },
}

_NOTE_INDEX = {"C": 0, "D": 1, "E": 2, "F": 3, "G": 4, "A": 5, "B": 6}
_E4_ORDINAL = 4 * 7 + _NOTE_INDEX["E"]


@dataclass(frozen=True)
class VoiceEvent:
    """Single note-chord or rest inside one measure/voice."""

    slot: int
    duration: int
    note_type: str
    dotted: bool
    pieces: tuple[DrumPiece, ...]
    is_rest: bool = False
    is_whole_measure_rest: bool = False
    triplet: bool = False  # three in the time of two
    tuplet_start: bool = False
    tuplet_stop: bool = False
    flams: tuple[DrumPiece, ...] = ()


def staff_step_for_piece(piece: DrumPiece) -> int:
    """Return PAS half-space step relative to bottom line E4 (= 0, top line F5 = 8)."""
    spec = DRUM_SPECS[piece]
    return spec.display_octave * 7 + _NOTE_INDEX[spec.display_step] - _E4_ORDINAL


def duration_table(divisions: int) -> dict[int, tuple[str, bool]]:
    if divisions not in _DURATION_TYPES:
        raise ValueError(f"Unsupported MusicXML divisions value: {divisions}")
    return _DURATION_TYPES[divisions]


def split_span(
    start_slot: int,
    length: int,
    divisions: int,
    slots_per_measure: int,
    is_rest: bool,
) -> list[int]:
    """Split a duration span into metrically readable note/rest durations."""
    table = duration_table(divisions)
    result: list[int] = []
    pos = start_slot
    remaining = length
    smallest = min(table)
    half_bar = slots_per_measure // 2

    while remaining > 0:
        chosen = smallest
        # Full empty measure rest
        if is_rest and pos == 0 and remaining == slots_per_measure and remaining in table:
            chosen = remaining
        else:
            # Determine next metric boundary we should not awkwardly cross
            if pos % divisions == 0:
                # On a beat boundary: allow up to half-bar (or end of measure on beat 1/3)
                if pos == 0:
                    max_allowed = slots_per_measure
                elif pos == half_bar:
                    max_allowed = slots_per_measure - pos
                else:
                    max_allowed = divisions
            else:
                # Off-beat: stay inside the current beat for clean readability
                next_beat = ((pos // divisions) + 1) * divisions
                max_allowed = next_beat - pos

            cap = min(remaining, max_allowed)
            for cand in sorted(table.keys(), reverse=True):
                if cand <= cap:
                    # Avoid dotted rests inside off-beat positions
                    if is_rest and table[cand][1] and (pos % divisions != 0):
                        continue
                    chosen = cand
                    break

        result.append(chosen)
        pos += chosen
        remaining -= chosen

    return result


def _rests(start: int, length: int, divisions: int, slots_per_measure: int) -> list[VoiceEvent]:
    table = duration_table(divisions)
    events = []
    for dur in split_span(start, length, divisions, slots_per_measure, is_rest=True):
        note_type, dotted = table[dur]
        events.append(VoiceEvent(start, dur, note_type, dotted, (), is_rest=True))
        start += dur
    return events


def build_voice_events(
    hits_by_slot: dict[int, list[QuantizedHit]],
    divisions: int,
    slots_per_measure: int,
) -> list[VoiceEvent]:
    """Turn the hits of one measure/voice into readable note and rest events."""
    table = duration_table(divisions)
    if not hits_by_slot:
        return [
            VoiceEvent(
                0, slots_per_measure, "whole", False, (),
                is_rest=True, is_whole_measure_rest=True,
            )
        ]

    occupied = sorted(hits_by_slot)
    if divisions == FINE:
        return _fine_events(hits_by_slot, slots_per_measure)
    events: list[VoiceEvent] = []
    if occupied[0] > 0:
        events += _rests(0, occupied[0], divisions, slots_per_measure)

    for slot, next_slot in zip(occupied, [*occupied[1:], slots_per_measure], strict=True):
        duration = split_span(slot, next_slot - slot, divisions, slots_per_measure, False)[0]
        note_type, dotted = table[duration]
        events.append(VoiceEvent(slot, duration, note_type, dotted, _chord(hits_by_slot[slot])))
        if slot + duration < next_slot:
            events += _rests(
                slot + duration, next_slot - slot - duration, divisions, slots_per_measure
            )
    return events


def _chord(hits: list[QuantizedHit]) -> tuple[DrumPiece, ...]:
    return tuple(sorted((h.piece for h in hits), key=staff_step_for_piece))


def tuplet_windows(slots: list[int]) -> list[tuple[int, int, int]]:
    """`(start, length, step)` of the triplet groups needed to hold `slots` of one voice."""
    windows: list[tuple[int, int, int]] = []
    for beat in sorted({s // FINE for s in slots}):
        inside = [s - beat * FINE for s in slots if s // FINE == beat]
        if any(s % 3 for s in inside) and all(s % 8 == 0 for s in inside):
            windows.append((beat * FINE, FINE, 8))
            continue
        for half in (0, HALF):
            if any((s - half) % 3 for s in inside if half <= s < half + HALF):
                windows.append((beat * FINE + half, HALF, 4))
    return windows


def _fine_events(
    hits_by_slot: dict[int, list[QuantizedHit]], slots_per_measure: int
) -> list[VoiceEvent]:
    table = duration_table(FINE)
    occupied = sorted(hits_by_slot)
    windows = tuplet_windows(occupied)
    events: list[VoiceEvent] = []

    def flams(slot: int) -> tuple[DrumPiece, ...]:
        return tuple(h.piece for h in hits_by_slot[slot] if h.flam)

    def straight(start: int, end: int) -> None:
        """Fill `start..end`, which holds no tuplet window."""
        if start >= end:
            return
        inside = [s for s in occupied if start <= s < end]
        if not inside:
            events.extend(_rests(start, end - start, FINE, slots_per_measure))
            return
        if inside[0] > start:
            events.extend(_rests(start, inside[0] - start, FINE, slots_per_measure))
        for slot, following in zip(inside, [*inside[1:], end], strict=True):
            duration = split_span(slot, following - slot, FINE, slots_per_measure, False)[0]
            note_type, dotted = table[duration]
            pieces = _chord(hits_by_slot[slot])
            events.append(
                VoiceEvent(slot, duration, note_type, dotted, pieces, flams=flams(slot))
            )
            if slot + duration < following:
                events.extend(
                    _rests(slot + duration, following - slot - duration, FINE, slots_per_measure)
                )

    def triplet_group(start: int, length: int, step: int) -> None:
        end = start + length
        inside = [s for s in occupied if start <= s < end]
        marks = sorted({start, *inside})
        group = []
        for slot, following in zip(marks, [*marks[1:], end], strict=True):
            position = slot
            while position < following:  # one written value per 1 or 2 triplet steps
                units = min(2, (following - position) // step) or 1
                if units == 2 and (position - start) % step:
                    units = 1
                duration = units * step
                note_type = {4: "16th", 8: "eighth", 16: "quarter"}[duration]
                is_note = position == slot and slot in hits_by_slot
                pieces = _chord(hits_by_slot[slot]) if is_note else ()
                group.append(
                    VoiceEvent(
                        position, duration, note_type, False, pieces,
                        is_rest=not is_note, triplet=True,
                        flams=flams(slot) if is_note else (),
                    )
                )
                position += duration
        group[0] = replace(group[0], tuplet_start=True)
        group[-1] = replace(group[-1], tuplet_stop=True)
        events.extend(group)

    cursor = 0
    for start, length, step in windows:
        straight(cursor, start)
        triplet_group(start, length, step)
        cursor = start + length
    straight(cursor, slots_per_measure)
    return events


def index_score_hits(
    score: QuantizedScore,
) -> dict[tuple[int, int], dict[int, list[QuantizedHit]]]:
    """Group hits as `(measure, voice) -> slot -> hits`."""
    grouped: dict[tuple[int, int], dict[int, list[QuantizedHit]]] = defaultdict(
        lambda: defaultdict(list)
    )
    for hit in score.hits:
        grouped[(hit.measure, DRUM_SPECS[hit.piece].voice)][hit.slot].append(hit)
    return grouped
