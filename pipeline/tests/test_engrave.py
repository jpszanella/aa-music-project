from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path

import mido

from aa_drums.engrave import build_musicxml, write_midi, write_musicxml
from aa_drums.models import DrumPiece, MeasureSync, QuantizedHit, QuantizedScore, SyncMap


def _sample_score() -> QuantizedScore:
    sync_map = SyncMap(
        bpm_avg=120.0,
        beats_per_measure=4,
        beat_unit=4,
        duration_sec=4.0,
        measures=[
            MeasureSync(number=1, start_sec=0.0, end_sec=2.0, beats=[0.0, 0.5, 1.0, 1.5]),
            MeasureSync(number=2, start_sec=2.0, end_sec=4.0, beats=[2.0, 2.5, 3.0, 3.5]),
        ],
    )
    hits = [
        # Measure 1: classic rock groove (8th hats, kick 1&3, snare 2&4, open hat on 4&)
        QuantizedHit(measure=1, slot=0, piece=DrumPiece.KICK, original_time_sec=0.0),
        QuantizedHit(measure=1, slot=0, piece=DrumPiece.HIHAT_CLOSED, original_time_sec=0.0),
        QuantizedHit(measure=1, slot=2, piece=DrumPiece.HIHAT_CLOSED, original_time_sec=0.25),
        QuantizedHit(measure=1, slot=4, piece=DrumPiece.SNARE, original_time_sec=0.5),
        QuantizedHit(measure=1, slot=4, piece=DrumPiece.HIHAT_CLOSED, original_time_sec=0.5),
        QuantizedHit(measure=1, slot=6, piece=DrumPiece.HIHAT_CLOSED, original_time_sec=0.75),
        QuantizedHit(measure=1, slot=8, piece=DrumPiece.KICK, original_time_sec=1.0),
        QuantizedHit(measure=1, slot=8, piece=DrumPiece.HIHAT_CLOSED, original_time_sec=1.0),
        QuantizedHit(measure=1, slot=10, piece=DrumPiece.KICK, original_time_sec=1.25),
        QuantizedHit(measure=1, slot=10, piece=DrumPiece.HIHAT_CLOSED, original_time_sec=1.25),
        QuantizedHit(measure=1, slot=12, piece=DrumPiece.SNARE, original_time_sec=1.5),
        QuantizedHit(measure=1, slot=12, piece=DrumPiece.HIHAT_CLOSED, original_time_sec=1.5),
        QuantizedHit(measure=1, slot=14, piece=DrumPiece.HIHAT_OPEN, original_time_sec=1.75),
        # Measure 2: crash + kick on 1, rest of bar empty
        QuantizedHit(measure=2, slot=0, piece=DrumPiece.CRASH, original_time_sec=2.0),
        QuantizedHit(measure=2, slot=0, piece=DrumPiece.KICK, original_time_sec=2.0),
    ]
    return QuantizedScore(
        title="Rock Groove", subdivisions_per_beat=4, sync_map=sync_map, hits=hits
    )


def test_musicxml_structure_and_exact_measure_durations(tmp_path: Path) -> None:
    score = _sample_score()
    xml_text = build_musicxml(score)
    xml_path = write_musicxml(score, tmp_path / "sheet.musicxml")
    assert xml_path.exists()

    # Strip DOCTYPE line to parse strictly with ElementTree
    xml_no_doctype = "\n".join(
        line for line in xml_text.splitlines() if "<!DOCTYPE" not in line
    )
    root = ET.fromstring(xml_no_doctype)
    assert root.tag == "score-partwise"

    clef_sign = root.find(".//clef/sign")
    assert clef_sign is not None and clef_sign.text == "percussion"

    measures = root.findall("./part/measure")
    assert len(measures) == 2

    # Invariant: every voice in every measure sums to exact measure length (16 divisions)
    for measure in measures:
        durations_by_voice: dict[str, int] = {"1": 0, "2": 0}
        for note in measure.findall("note"):
            if note.find("chord") is not None:
                continue
            voice = note.findtext("voice")
            dur = int(note.findtext("duration") or "0")
            assert voice in durations_by_voice
            durations_by_voice[voice] += dur

        assert durations_by_voice == {"1": 16, "2": 16}

    # Verify chord element exists for simultaneous snare + hi-hat on measure 1
    chords = measures[0].findall("note/chord")
    assert len(chords) >= 2

    # Verify open hi-hat renders with circle-x notehead and <open/> articulation
    noteheads = [el.text for el in measures[0].findall("note/notehead")]
    assert "circle-x" in noteheads
    assert measures[0].find(".//notations/technical/open") is not None


def test_midi_output_uses_gm_channel_10(tmp_path: Path) -> None:
    score = _sample_score()
    midi_path = write_midi(score, tmp_path / "drums.mid")
    assert midi_path.exists()

    mid = mido.MidiFile(str(midi_path))
    assert len(mid.tracks) == 2

    note_ons = [msg for msg in mid.tracks[1] if msg.type == "note_on" and msg.velocity > 0]
    assert len(note_ons) == len(score.hits)
    assert all(msg.channel == 9 for msg in note_ons)

    midi_notes = {msg.note for msg in note_ons}
    assert {36, 38, 42, 46, 49}.issubset(midi_notes)
