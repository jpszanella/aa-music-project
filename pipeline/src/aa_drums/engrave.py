from __future__ import annotations

import xml.etree.ElementTree as ET
from collections import defaultdict
from pathlib import Path

import mido

from aa_drums.models import DRUM_SPECS, DrumPiece, QuantizedHit, QuantizedScore

# Duration in divisions (where divisions == subdivisions_per_beat) -> (MusicXML type, dotted)
_DURATION_TYPES_DIV4: dict[int, tuple[str, bool]] = {
    16: ("whole", False),
    12: ("half", True),
    8: ("half", False),
    6: ("quarter", True),
    4: ("quarter", False),
    3: ("eighth", True),
    2: ("eighth", False),
    1: ("16th", False),
}

_DURATION_TYPES_DIV2: dict[int, tuple[str, bool]] = {
    8: ("whole", False),
    6: ("half", True),
    4: ("half", False),
    3: ("quarter", True),
    2: ("quarter", False),
    1: ("eighth", False),
}


def _duration_table(divisions: int) -> dict[int, tuple[str, bool]]:
    if divisions == 4:
        return _DURATION_TYPES_DIV4
    if divisions == 2:
        return _DURATION_TYPES_DIV2
    raise ValueError(f"Unsupported MusicXML divisions value: {divisions}")


def _split_span(
    start_slot: int,
    length: int,
    divisions: int,
    slots_per_measure: int,
    is_rest: bool,
) -> list[int]:
    """Split a duration span into metrically readable MusicXML note/rest durations."""
    table = _duration_table(divisions)
    result: list[int] = []
    pos = start_slot
    remaining = length
    half_bar = slots_per_measure // 2

    while remaining > 0:
        chosen = 1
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


def _append_note_element(
    parent: ET.Element,
    piece: DrumPiece,
    duration: int,
    note_type: str,
    dotted: bool,
    voice: int,
    is_chord: bool = False,
) -> None:
    spec = DRUM_SPECS[piece]
    note_el = ET.SubElement(parent, "note")
    if is_chord:
        ET.SubElement(note_el, "chord")

    unpitched = ET.SubElement(note_el, "unpitched")
    ET.SubElement(unpitched, "display-step").text = spec.display_step
    ET.SubElement(unpitched, "display-octave").text = str(spec.display_octave)

    ET.SubElement(note_el, "duration").text = str(duration)
    ET.SubElement(note_el, "instrument", id=spec.instrument_id)
    ET.SubElement(note_el, "voice").text = str(voice)
    ET.SubElement(note_el, "type").text = note_type
    if dotted:
        ET.SubElement(note_el, "dot")
    ET.SubElement(note_el, "stem").text = spec.stem

    if spec.notehead != "normal":
        ET.SubElement(note_el, "notehead").text = spec.notehead

    if piece == DrumPiece.HIHAT_OPEN:
        notations = ET.SubElement(note_el, "notations")
        technical = ET.SubElement(notations, "technical")
        ET.SubElement(technical, "open")


def _append_rest_element(
    parent: ET.Element,
    duration: int,
    note_type: str,
    dotted: bool,
    voice: int,
    is_whole_measure: bool = False,
) -> None:
    note_el = ET.SubElement(parent, "note")
    if is_whole_measure:
        ET.SubElement(note_el, "rest", measure="yes")
    else:
        ET.SubElement(note_el, "rest")
    ET.SubElement(note_el, "duration").text = str(duration)
    ET.SubElement(note_el, "voice").text = str(voice)
    if not is_whole_measure:
        ET.SubElement(note_el, "type").text = note_type
        if dotted:
            ET.SubElement(note_el, "dot")


def _render_voice_measure(
    measure_el: ET.Element,
    hits_by_slot: dict[int, list[QuantizedHit]],
    voice: int,
    divisions: int,
    slots_per_measure: int,
) -> None:
    table = _duration_table(divisions)
    if not hits_by_slot:
        # Whole-measure rest for empty voice
        if slots_per_measure in table:
            note_type, dotted = table[slots_per_measure]
            _append_rest_element(
                measure_el,
                duration=slots_per_measure,
                note_type=note_type,
                dotted=dotted,
                voice=voice,
                is_whole_measure=True,
            )
            return
        for dur in _split_span(0, slots_per_measure, divisions, slots_per_measure, is_rest=True):
            note_type, dotted = table[dur]
            _append_rest_element(measure_el, dur, note_type, dotted, voice)
        return

    occupied_slots = sorted(hits_by_slot.keys())
    cursor = 0

    for idx, slot in enumerate(occupied_slots):
        if slot > cursor:
            rest_spans = _split_span(
                cursor, slot - cursor, divisions, slots_per_measure, is_rest=True
            )
            for dur in rest_spans:
                note_type, dotted = table[dur]
                _append_rest_element(measure_el, dur, note_type, dotted, voice)
            cursor = slot

        next_slot = occupied_slots[idx + 1] if idx + 1 < len(occupied_slots) else slots_per_measure
        gap = next_slot - slot

        # Pick the primary readable note duration at `slot`; any leftover becomes clean rests
        note_spans = _split_span(slot, gap, divisions, slots_per_measure, is_rest=False)
        note_dur = note_spans[0]
        note_type, dotted = table[note_dur]

        slot_hits = sorted(
            hits_by_slot[slot],
            key=lambda h: (DRUM_SPECS[h.piece].display_octave, DRUM_SPECS[h.piece].display_step),
        )
        for hit_i, hit in enumerate(slot_hits):
            _append_note_element(
                measure_el,
                piece=hit.piece,
                duration=note_dur,
                note_type=note_type,
                dotted=dotted,
                voice=voice,
                is_chord=hit_i > 0,
            )

        cursor = slot + note_dur

        # Fill trailing gap before next hit with clean rests
        if cursor < next_slot:
            trailing_rests = _split_span(
                cursor, next_slot - cursor, divisions, slots_per_measure, is_rest=True
            )
            for dur in trailing_rests:
                r_type, r_dot = table[dur]
                _append_rest_element(measure_el, dur, r_type, r_dot, voice)
            cursor = next_slot


def build_musicxml(score: QuantizedScore) -> str:
    """Generate a PAS-standard MusicXML 4.0 document for a quantized drum score."""
    divisions = score.subdivisions_per_beat
    slots_per_measure = score.slots_per_measure

    root = ET.Element("score-partwise", version="4.0")
    work = ET.SubElement(root, "work")
    ET.SubElement(work, "work-title").text = score.title

    identification = ET.SubElement(root, "identification")
    encoding = ET.SubElement(identification, "encoding")
    ET.SubElement(encoding, "software").text = "aa-drums 0.1.0"

    part_list = ET.SubElement(root, "part-list")
    score_part = ET.SubElement(part_list, "score-part", id="P1")
    ET.SubElement(score_part, "part-name").text = "Drumset"
    ET.SubElement(score_part, "part-abbreviation").text = "Drs."

    for spec in DRUM_SPECS.values():
        si = ET.SubElement(score_part, "score-instrument", id=spec.instrument_id)
        ET.SubElement(si, "instrument-name").text = spec.name

    for spec in DRUM_SPECS.values():
        mi = ET.SubElement(score_part, "midi-instrument", id=spec.instrument_id)
        ET.SubElement(mi, "midi-channel").text = "10"
        ET.SubElement(mi, "midi-program").text = "1"
        ET.SubElement(mi, "midi-unpitched").text = str(spec.midi_note + 1)

    # Index hits by (measure, voice, slot)
    by_measure_voice: dict[tuple[int, int], dict[int, list[QuantizedHit]]] = defaultdict(
        lambda: defaultdict(list)
    )
    for hit in score.hits:
        voice = DRUM_SPECS[hit.piece].voice
        by_measure_voice[(hit.measure, voice)][hit.slot].append(hit)

    part_el = ET.SubElement(root, "part", id="P1")
    for m_sync in score.sync_map.measures:
        m_num = m_sync.number
        measure_el = ET.SubElement(part_el, "measure", number=str(m_num))

        if m_num == 1:
            attrs = ET.SubElement(measure_el, "attributes")
            ET.SubElement(attrs, "divisions").text = str(divisions)
            key = ET.SubElement(attrs, "key")
            ET.SubElement(key, "fifths").text = "0"
            time = ET.SubElement(attrs, "time")
            ET.SubElement(time, "beats").text = str(score.sync_map.beats_per_measure)
            ET.SubElement(time, "beat-type").text = str(score.sync_map.beat_unit)
            clef = ET.SubElement(attrs, "clef")
            ET.SubElement(clef, "sign").text = "percussion"
            ET.SubElement(clef, "line").text = "2"

            direction = ET.SubElement(measure_el, "direction", placement="above")
            dir_type = ET.SubElement(direction, "direction-type")
            metronome = ET.SubElement(dir_type, "metronome")
            ET.SubElement(metronome, "beat-unit").text = "quarter"
            ET.SubElement(metronome, "per-minute").text = str(int(round(score.sync_map.bpm_avg)))
            ET.SubElement(direction, "sound", tempo=f"{score.sync_map.bpm_avg:.2f}")

        # Voice 1: hands (hi-hat, cymbals, snare, toms)
        _render_voice_measure(
            measure_el=measure_el,
            hits_by_slot=by_measure_voice.get((m_num, 1), {}),
            voice=1,
            divisions=divisions,
            slots_per_measure=slots_per_measure,
        )

        # Backup to start of measure for Voice 2 (kick / feet)
        backup = ET.SubElement(measure_el, "backup")
        ET.SubElement(backup, "duration").text = str(slots_per_measure)

        _render_voice_measure(
            measure_el=measure_el,
            hits_by_slot=by_measure_voice.get((m_num, 2), {}),
            voice=2,
            divisions=divisions,
            slots_per_measure=slots_per_measure,
        )

    ET.indent(root, space="  ")
    xml_body = ET.tostring(root, encoding="unicode")
    header = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<!DOCTYPE score-partwise PUBLIC "-//Recordare//DTD MusicXML 4.0 Partwise//EN" '
        '"http://www.musicxml.org/dtds/partwise.dtd">\n'
    )
    return header + xml_body + "\n"


def write_musicxml(score: QuantizedScore, path: Path | str) -> Path:
    """Write PAS-standard MusicXML to disk."""
    out_path = Path(path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(build_musicxml(score), encoding="utf-8")
    return out_path


def _midi_bar_signature(sixteenths: int) -> tuple[int, int]:
    """Time signature for a short bar lasting `sixteenths` sixteenth notes."""
    if sixteenths % 4 == 0:
        return sixteenths // 4, 4
    if sixteenths % 2 == 0:
        return sixteenths // 2, 8
    return sixteenths, 16


def write_midi(score: QuantizedScore, path: Path | str, ticks_per_beat: int = 480) -> Path:
    """Write a General MIDI Channel 10 drum track with tempo map synced to `SyncMap`."""
    out_path = Path(path)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    mid = mido.MidiFile(type=1, ticks_per_beat=ticks_per_beat)
    tempo_track = mido.MidiTrack()
    drum_track = mido.MidiTrack()
    mid.tracks.append(tempo_track)
    mid.tracks.append(drum_track)

    tempo_track.append(mido.MetaMessage("track_name", name=score.title, time=0))
    beats_per_measure = score.sync_map.beats_per_measure
    ticks_per_measure = beats_per_measure * ticks_per_beat
    ticks_per_sixteenth = ticks_per_beat // 4
    measures = score.sync_map.measures

    def signature(tick: int, numerator: int, denominator: int) -> tuple[int, mido.MetaMessage]:
        msg = mido.MetaMessage("time_signature", numerator=numerator, denominator=denominator)
        return tick, msg

    def tempo(tick: int, seconds: float, quarters: float) -> tuple[int, mido.MetaMessage]:
        us = max(1, min(int(round(seconds / quarters * 1_000_000)), 0xFFFFFF))
        return tick, mido.MetaMessage("set_tempo", tempo=us)

    # MIDI time 0 is audio time 0, so the file must account for where measure 1 begins:
    # after some lead-in, or before the audio starts (truncated pickup measure).
    first = measures[0]
    grid_start = first.beats[0]
    quarter_sec = (first.end_sec - grid_start) / beats_per_measure
    meta: list[tuple[int, mido.MetaMessage]] = []
    offset_ticks = 0  # added to every grid tick

    if grid_start < 0.0:
        sixteenths = max(1, int(round(first.end_sec / quarter_sec * 4)))
        offset_ticks = sixteenths * ticks_per_sixteenth - ticks_per_measure
        meta.append(signature(0, *_midi_bar_signature(sixteenths)))
        meta.append(tempo(0, first.end_sec, sixteenths / 4))
        meta.append(
            signature(ticks_per_measure + offset_ticks, beats_per_measure, score.sync_map.beat_unit)
        )
    elif grid_start >= 0.01:
        sixteenths = max(1, int(round(grid_start / quarter_sec * 4)))
        offset_ticks = sixteenths * ticks_per_sixteenth
        short = sixteenths % (beats_per_measure * 4)
        if short:
            meta.append(signature(0, *_midi_bar_signature(short)))
        meta.append(
            signature(short * ticks_per_sixteenth, beats_per_measure, score.sync_map.beat_unit)
        )
        meta.append(tempo(0, grid_start, sixteenths / 4))
    else:
        meta.append(signature(0, beats_per_measure, score.sync_map.beat_unit))

    # Emit per-measure tempo changes derived from detected measure durations
    for m_sync in measures:
        if m_sync is first and grid_start < 0.0:
            continue
        measure_dur = max(0.05, m_sync.end_sec - m_sync.start_sec)
        tick = (m_sync.number - 1) * ticks_per_measure + offset_ticks
        meta.append(tempo(tick, measure_dur, beats_per_measure))

    last_tick = 0
    for tick, msg in sorted(meta, key=lambda item: item[0]):
        msg.time = tick - last_tick
        tempo_track.append(msg)
        last_tick = tick

    drum_track.append(mido.MetaMessage("track_name", name="Drumset", time=0))
    ticks_per_slot = ticks_per_beat // score.subdivisions_per_beat
    note_len_ticks = max(30, ticks_per_slot // 2)

    events: list[tuple[int, int, mido.Message]] = []
    for hit in score.hits:
        spec = DRUM_SPECS[hit.piece]
        grid_tick = ((hit.measure - 1) * score.slots_per_measure + hit.slot) * ticks_per_slot
        abs_tick = max(0, grid_tick + offset_ticks)
        vel = max(1, min(127, int(round(hit.velocity * 127))))
        # Sort order: note_off (0) before note_on (1) at same tick
        events.append(
            (
                abs_tick,
                1,
                mido.Message("note_on", channel=9, note=spec.midi_note, velocity=vel, time=0),
            )
        )
        events.append(
            (
                abs_tick + note_len_ticks,
                0,
                mido.Message("note_off", channel=9, note=spec.midi_note, velocity=0, time=0),
            )
        )

    events.sort(key=lambda item: (item[0], item[1]))
    prev_tick = 0
    for abs_tick, _, msg in events:
        msg.time = max(0, abs_tick - prev_tick)
        drum_track.append(msg)
        prev_tick = abs_tick

    tempo_track.append(mido.MetaMessage("end_of_track", time=0))
    drum_track.append(mido.MetaMessage("end_of_track", time=0))

    mid.save(str(out_path))
    return out_path
