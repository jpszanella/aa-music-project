"""32nd notes, triplets and flams."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path

import mido
import numpy as np
import pytest
from typer.testing import CliRunner

from aa_drums.cli import app
from aa_drums.engrave import build_musicxml, write_midi
from aa_drums.models import DrumHit, DrumPiece, MeasureSync, QuantizedScore, SyncMap
from aa_drums.quantize import quantize_hits
from aa_drums.render import build_sheet_svg, write_sheet_pdf
from aa_drums.rhythm import FINE, snap_to_grid
from aa_drums.tab import build_tab
from aa_drums.validate import validate_musicxml, validate_score

BEAT = 0.6  # 100 BPM


def _sync(bars: int) -> SyncMap:
    measures = [
        MeasureSync(
            number=i + 1,
            start_sec=i * 4 * BEAT,
            end_sec=(i + 1) * 4 * BEAT,
            bpm=100,
            beats=[(i * 4 + b) * BEAT for b in range(4)],
        )
        for i in range(bars)
    ]
    return SyncMap(
        time_signature="4/4",
        beats_per_measure=4,
        beat_unit=4,
        bpm_avg=100,
        duration_sec=bars * 4 * BEAT,
        measures=measures,
    )


def _score(beats: list[tuple[float, DrumPiece, float]], late: float = 0.0) -> QuantizedScore:
    rng = np.random.default_rng(1)
    hits = [
        DrumHit(time_sec=max(0.0, b * BEAT + late + rng.normal(0, 0.005)), piece=p, velocity=v)
        for b, p, v in beats
    ]
    return quantize_hits(hits, _sync(2), subdivisions_per_beat=FINE)


def _fills() -> list[tuple[float, DrumPiece, float]]:
    snare, tom, kick = DrumPiece.SNARE, DrumPiece.TOM_HIGH, DrumPiece.KICK
    return (
        [(i / 8, snare, 0.9) for i in range(8)]  # 32nds
        + [(1 + i / 3, snare, 0.9) for i in range(3)]  # 8th triplet
        + [(2 + i / 6, tom, 0.9) for i in range(6)]  # sextuplet
        + [(3.0, kick, 0.9), (3.45, snare, 0.5), (3.5, snare, 0.9)]  # flam
        + [(4 + i / 2, DrumPiece.HIHAT_CLOSED, 0.9) for i in range(8)]
    )


def test_each_beat_gets_its_own_subdivision() -> None:
    score = _score(_fills())

    bar = [(h.slot, h.flam) for h in score.hits if h.measure == 1]
    assert [s for s, _ in bar] == [
        *range(0, 24, 3),
        24, 32, 40,
        48, 52, 56, 60, 64, 68,
        72, 84,
    ]
    assert bar[-1] == (84, True)


def test_late_playing_is_not_written_as_32nds() -> None:
    hihat = [(i / 4, DrumPiece.HIHAT_CLOSED, 0.9) for i in range(16)]

    score = _score(hihat, late=0.03)

    assert [h.slot for h in score.hits] == list(range(0, 96, 6))


def test_tuplets_and_flams_reach_every_output(tmp_path: Path) -> None:
    score = _score(_fills())
    xml = build_musicxml(score)

    assert validate_score(score) == [] and validate_musicxml(xml, score) == []
    root = ET.fromstring(xml.split('.dtd">', 1)[1])
    assert {n.findtext("type") for n in root.iter("note")} >= {"32nd", "16th", "eighth"}
    assert len(list(root.iter("grace"))) == 1
    tuplets = [t.get("type") for t in root.iter("tuplet")]
    assert tuplets.count("start") == tuplets.count("stop") == 3
    midi = mido.MidiFile(write_midi(score, tmp_path / "d.mid"))
    notes = sum(1 for m in midi if m.type == "note_on" and m.velocity)
    assert notes == len(score.hits) + 1  # the grace stroke
    assert ">3</text>" in build_sheet_svg(score)
    assert write_sheet_pdf(score, tmp_path / "d.pdf").stat().st_size > 1000
    assert "f" in build_tab(score).split("SD |")[1].split("\n")[0]


@pytest.mark.parametrize("straight", [[0, 6, 12, 18], [0, 12], [0, 18]])
def test_sloppy_straight_playing_stays_straight(straight: list[int]) -> None:
    wobble = np.array([0.6, -0.5, 0.7, -0.6])[: len(straight)]

    got = snap_to_grid(np.array(straight) + wobble, np.full(len(straight), BEAT / FINE))

    assert got.tolist() == straight


def test_cli_rejects_unknown_grid() -> None:
    result = CliRunner().invoke(app, ["transcribe", "x.mp3", "--subdivision", "12"])

    assert result.exit_code == 2


def test_late_kick_and_echoed_hihat_do_not_become_32nds() -> None:
    hat, kick = DrumPiece.HIHAT_CLOSED, DrumPiece.KICK
    beats = [(i / 4, hat, 0.9) for i in range(16)]
    beats += [(1.0 + 0.055 / BEAT, kick, 0.9), (2.0 + 0.07 / BEAT, hat, 0.9)]

    score = _score(beats)

    assert {h.slot % 6 for h in score.hits} == {0}
    assert sum(h.piece == hat for h in score.hits) == 16
