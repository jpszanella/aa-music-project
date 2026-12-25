from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path

import mido

from aa_drums.models import DRUM_SPECS, DrumPiece, MeasureSync, QuantizedHit, QuantizedScore
from aa_drums.notation import build_voice_events, index_score_hits


def _append_note_element(
    parent: ET.Element,
    piece: DrumPiece,
    duration: int,
    note_type: str,
    dotted: bool,
    voice: int,
    is_chord: bool = False,
    triplet: bool = False,
    tuplet: str | None = None,
    grace: bool = False,
) -> None:
    spec = DRUM_SPECS[piece]
    note_el = ET.SubElement(parent, "note")
    if grace:
        ET.SubElement(note_el, "grace", slash="yes")
    if is_chord:
        ET.SubElement(note_el, "chord")

    unpitched = ET.SubElement(note_el, "unpitched")
    ET.SubElement(unpitched, "display-step").text = spec.display_step
    ET.SubElement(unpitched, "display-octave").text = str(spec.display_octave)

    if not grace:  # grace notes take no time of their own
        ET.SubElement(note_el, "duration").text = str(duration)
    ET.SubElement(note_el, "instrument", id=spec.instrument_id)
    ET.SubElement(note_el, "voice").text = str(voice)
    ET.SubElement(note_el, "type").text = note_type
    if dotted:
        ET.SubElement(note_el, "dot")
    if triplet:
        _append_triplet_ratio(note_el)
    ET.SubElement(note_el, "stem").text = spec.stem

    if spec.notehead != "normal":
        ET.SubElement(note_el, "notehead").text = spec.notehead

    if piece == DrumPiece.HIHAT_OPEN or tuplet:
        notations = ET.SubElement(note_el, "notations")
        if tuplet:
            ET.SubElement(notations, "tuplet", type=tuplet)
        if piece == DrumPiece.HIHAT_OPEN:
            technical = ET.SubElement(notations, "technical")
            ET.SubElement(technical, "open")


def _append_triplet_ratio(note_el: ET.Element) -> None:
    ratio = ET.SubElement(note_el, "time-modification")
    ET.SubElement(ratio, "actual-notes").text = "3"
    ET.SubElement(ratio, "normal-notes").text = "2"


def _append_rest_element(
    parent: ET.Element,
    duration: int,
    note_type: str,
    dotted: bool,
    voice: int,
    is_whole_measure: bool = False,
    triplet: bool = False,
    tuplet: str | None = None,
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
        if triplet:
            _append_triplet_ratio(note_el)
    if tuplet:
        ET.SubElement(ET.SubElement(note_el, "notations"), "tuplet", type=tuplet)


def _render_voice_measure(
    measure_el: ET.Element,
    hits_by_slot: dict[int, list[QuantizedHit]],
    voice: int,
    divisions: int,
    slots_per_measure: int,
) -> None:
    for event in build_voice_events(hits_by_slot, divisions, slots_per_measure):
        tuplet = "start" if event.tuplet_start else "stop" if event.tuplet_stop else None
        if event.is_rest:
            _append_rest_element(
                measure_el,
                duration=event.duration,
                note_type=event.note_type,
                dotted=event.dotted,
                voice=voice,
                is_whole_measure=event.is_whole_measure_rest,
                triplet=event.triplet,
                tuplet=tuplet,
            )
            continue
        for piece in event.flams:
            _append_note_element(
                measure_el, piece, 0, "eighth", False, voice, grace=True
            )
        for i, piece in enumerate(event.pieces):
            _append_note_element(
                measure_el,
                piece=piece,
                duration=event.duration,
                note_type=event.note_type,
                dotted=event.dotted,
                voice=voice,
                is_chord=i > 0,
                triplet=event.triplet,
                tuplet=tuplet if i == 0 else None,
            )


def build_musicxml(score: QuantizedScore) -> str:
    """Generate a PAS-standard MusicXML 4.0 document for a quantized drum score."""
    divisions = score.subdivisions_per_beat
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

    by_measure_voice = index_score_hits(score)

    part_el = ET.SubElement(root, "part", id="P1")
    previous_meter = None
    for m_sync in score.sync_map.measures:
        m_num = m_sync.number
        measure_el = ET.SubElement(part_el, "measure", number=str(m_num))
        slots_per_measure = score.slots_in(m_sync)
        meter = (m_sync.numerator, m_sync.denominator)
        if m_num > 1 and meter != previous_meter:
            time = ET.SubElement(ET.SubElement(measure_el, "attributes"), "time")
            ET.SubElement(time, "beats").text = str(meter[0])
            ET.SubElement(time, "beat-type").text = str(meter[1])
        previous_meter = meter

        if m_num == 1:
            attrs = ET.SubElement(measure_el, "attributes")
            ET.SubElement(attrs, "divisions").text = str(divisions)
            key = ET.SubElement(attrs, "key")
            ET.SubElement(key, "fifths").text = "0"
            time = ET.SubElement(attrs, "time")
            ET.SubElement(time, "beats").text = str(m_sync.numerator)
            ET.SubElement(time, "beat-type").text = str(m_sync.denominator)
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


FLAM_LEAD_SEC = 0.03


def _flam_events(
    score: QuantizedScore, slot_starts: list[int], ticks_per_slot: int, offset_ticks: int
) -> list[tuple[int, int, mido.Message]]:
    """The soft grace stroke of each flam, about 30 ms ahead of its main note."""
    events = []
    for hit in score.hits:
        if not hit.flam:
            continue
        m_sync = score.sync_map.measures[hit.measure - 1]
        quarter = (m_sync.end_sec - m_sync.beats[0]) / (m_sync.numerator * 4 / m_sync.denominator)
        lead = int(round(FLAM_LEAD_SEC / quarter * ticks_per_slot * score.subdivisions_per_beat))
        main = (slot_starts[hit.measure - 1] + hit.slot) * ticks_per_slot + offset_ticks
        start = max(0, main - lead)
        note = DRUM_SPECS[hit.piece].midi_note
        velocity = max(1, int(round(hit.velocity * 70)))
        on = mido.Message("note_on", channel=9, note=note, velocity=velocity)
        off = mido.Message("note_off", channel=9, note=note, velocity=0)
        events += [(start, 1, on), (max(start, main - 1), 0, off)]
    return events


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
    measures = score.sync_map.measures
    ticks_per_sixteenth = ticks_per_beat // 4
    ticks_per_slot = ticks_per_beat // score.subdivisions_per_beat
    slot_starts = [0]
    for m_sync in measures:
        slot_starts.append(slot_starts[-1] + score.slots_in(m_sync))

    def signature(tick: int, numerator: int, denominator: int) -> tuple[int, mido.MetaMessage]:
        msg = mido.MetaMessage("time_signature", numerator=numerator, denominator=denominator)
        return tick, msg

    def tempo(tick: int, seconds: float, quarters: float) -> tuple[int, mido.MetaMessage]:
        us = max(1, min(int(round(seconds / quarters * 1_000_000)), 0xFFFFFF))
        return tick, mido.MetaMessage("set_tempo", tempo=us)

    def quarters_in(m_sync: MeasureSync) -> float:
        return m_sync.numerator * 4 / m_sync.denominator

    # MIDI time 0 is audio time 0, so the file must account for where measure 1 begins:
    # after some lead-in, or before the audio starts (truncated pickup measure).
    first = measures[0]
    grid_start = first.beats[0]
    first_meter = (first.numerator, first.denominator)
    first_ticks = int(quarters_in(first) * ticks_per_beat)
    quarter_sec = (first.end_sec - grid_start) / quarters_in(first)
    meta: list[tuple[int, mido.MetaMessage]] = []
    offset_ticks = 0  # added to every grid tick

    if grid_start < 0.0:
        sixteenths = max(1, int(round(first.end_sec / quarter_sec * 4)))
        offset_ticks = sixteenths * ticks_per_sixteenth - first_ticks
        meta.append(signature(0, *_midi_bar_signature(sixteenths)))
        meta.append(tempo(0, first.end_sec, sixteenths / 4))
        meta.append(signature(first_ticks + offset_ticks, *first_meter))
    elif grid_start >= 0.01:
        sixteenths = max(1, int(round(grid_start / quarter_sec * 4)))
        offset_ticks = sixteenths * ticks_per_sixteenth
        short = sixteenths % (first_ticks // ticks_per_sixteenth)
        if short:
            meta.append(signature(0, *_midi_bar_signature(short)))
        meta.append(signature(short * ticks_per_sixteenth, *first_meter))
        meta.append(tempo(0, grid_start, sixteenths / 4))
    else:
        meta.append(signature(0, *first_meter))

    # Emit per-measure tempo (and meter) changes derived from the detected measures
    previous = first_meter
    for i, m_sync in enumerate(measures):
        tick = slot_starts[i] * ticks_per_slot + offset_ticks
        meter = (m_sync.numerator, m_sync.denominator)
        if meter != previous:
            meta.append(signature(tick, *meter))
            previous = meter
        if m_sync is first and grid_start < 0.0:
            continue
        meta.append(tempo(tick, max(0.05, m_sync.end_sec - m_sync.start_sec), quarters_in(m_sync)))

    last_tick = 0
    for tick, msg in sorted(meta, key=lambda item: item[0]):
        msg.time = tick - last_tick
        tempo_track.append(msg)
        last_tick = tick

    drum_track.append(mido.MetaMessage("track_name", name="Drumset", time=0))
    note_len_ticks = max(30, ticks_per_slot // 2)

    events: list[tuple[int, int, mido.Message]] = []
    for hit in score.hits:
        spec = DRUM_SPECS[hit.piece]
        grid_tick = (slot_starts[hit.measure - 1] + hit.slot) * ticks_per_slot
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

    events += _flam_events(score, slot_starts, ticks_per_slot, offset_ticks)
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
