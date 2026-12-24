"""Odd and changing time signatures."""

from __future__ import annotations

import json
import xml.etree.ElementTree as ET
from pathlib import Path

import mido
import numpy as np
import pytest
from fastapi.testclient import TestClient

from aa_drums.audio import save_audio
from aa_drums.engrave import build_musicxml, write_midi
from aa_drums.meter import (
    build_meter_map,
    check_meter,
    format_meter_map,
    parse_auto,
    parse_meter,
)
from aa_drums.models import DrumHit, DrumPiece
from aa_drums.pipeline import PipelineConfig, run_pipeline
from aa_drums.quantize import quantize_hits
from aa_drums.render import build_sheet_svg
from aa_drums.tab import build_tab
from aa_drums.validate import validate_musicxml, validate_score
from aa_drums.web import create_app
from tests.conftest import synthesize_drum_track

FPS = 100.0
EIGHTH = 0.3  # seconds (30 frames)


def _bar_curves(bars: list[int], lead: float = 0.0) -> tuple[np.ndarray, list[float]]:
    """Ideal model output: hi-hat eighths, crash+kick on one, snare mid-bar."""
    total = lead + sum(bars) * EIGHTH + 0.1
    curves = np.zeros((int(total * FPS), 9))
    columns = list(DrumPiece)
    starts, t = [], lead
    for n in bars:
        starts.append(t)
        for i in range(n):
            frame = int(round((t + i * EIGHTH) * FPS))
            curves[frame, columns.index(DrumPiece.HIHAT_CLOSED)] = 0.8
            if i == 0:
                curves[frame, columns.index(DrumPiece.KICK)] = 1.0
                curves[frame, columns.index(DrumPiece.CRASH)] = 0.9
            if i == n // 2:
                curves[frame, columns.index(DrumPiece.SNARE)] = 1.0
        t += n * EIGHTH
    return curves, starts


def test_meter_map_syntax_round_trips() -> None:
    assert parse_meter("7/8x2, 4/4") == [(7, 8), (7, 8), (4, 4)]
    assert parse_auto("auto:7/8,4/4") == (7, 8)


@pytest.mark.parametrize("bad", ["5/7", "8/7", "1/4", "7/8x0", "x", "99/8", "auto:13/8"])
def test_impossible_meters_are_refused(bad: str) -> None:
    with pytest.raises(ValueError):
        check_meter(bad)


@pytest.mark.parametrize(
    ("meter", "bars"),
    [("7/8x3,4/4x2,7/8x3", [7, 7, 7, 8, 8, 7, 7, 7]), ("5/4", [10] * 4), ("5/8", [5] * 6)],
)
def test_meter_map_places_every_bar(meter: str, bars: list[int]) -> None:
    curves, starts = _bar_curves(bars, lead=0.5)

    sync = build_meter_map(curves, FPS, meter, (0, 7))

    assert [m.start_sec for m in sync.measures] == pytest.approx(starts, abs=0.03)
    assert [m.numerator * 8 // m.denominator for m in sync.measures] == bars
    assert sync.bpm_avg == pytest.approx(100, abs=1)


def test_auto_detects_a_change_of_meter() -> None:
    curves, _ = _bar_curves([7] * 6 + [8] * 4)

    sync = build_meter_map(curves, FPS, "auto", (0, 7))

    assert format_meter_map(sync.measures) == "7/8x6,4/4x4"


def test_mixed_meters_reach_every_output(tmp_path: Path) -> None:
    curves, starts = _bar_curves([7, 7, 8, 7])
    sync = build_meter_map(curves, FPS, "7/8x2,4/4,7/8", (0, 7))
    hits = [DrumHit(time_sec=s + i * EIGHTH, piece=DrumPiece.KICK)
            for s, n in zip(starts, [7, 7, 8, 7], strict=True) for i in (0, n - 1)]

    score = quantize_hits(hits, sync)

    assert [(h.measure, h.slot) for h in score.hits] == [
        (1, 0), (1, 12), (2, 0), (2, 12), (3, 0), (3, 14), (4, 0), (4, 12)
    ]
    xml = build_musicxml(score)
    assert validate_score(score) == [] and validate_musicxml(xml, score) == []
    times = ET.fromstring(xml.split(".dtd\">", 1)[1]).iter("time")
    assert [(t.findtext("beats"), t.findtext("beat-type")) for t in times] == [
        ("7", "8"), ("4", "4"), ("7", "8")
    ]
    midi = mido.MidiFile(write_midi(score, tmp_path / "d.mid"))
    now, notes, meters = 0.0, [], []
    for msg in midi:
        now += msg.time
        if msg.type == "note_on" and msg.velocity:
            notes.append(now)
        elif msg.type == "time_signature":
            meters.append((msg.numerator, msg.denominator))
    assert notes == pytest.approx([h.time_sec for h in hits], abs=0.02)
    assert meters == [(7, 8), (4, 4), (7, 8)]
    assert "[4/4]" in build_tab(score)
    assert 'data-measure="4"' in build_sheet_svg(score)


def test_pipeline_and_web_accept_a_meter(tmp_path: Path) -> None:
    events = []
    for bar in range(4):
        t = bar * 7 * EIGHTH
        events += [(t + i * EIGHTH, DrumPiece.HIHAT_CLOSED) for i in range(7)]
        events += [(t, DrumPiece.KICK), (t + 4 * EIGHTH, DrumPiece.SNARE)]
    audio = synthesize_drum_track(events, duration_sec=4 * 7 * EIGHTH + 0.3)
    wav = save_audio(tmp_path / "seven.wav", audio)

    for name, options in (
        ("neural", {"skip_separation": True}),
        ("hpss", {"separation_backend": "hpss"}),  # rules give the notes, the model the bars
    ):
        artifacts = run_pipeline(wav, tmp_path / name, PipelineConfig(meter="7/8", **options))
        assert json.loads(artifacts.report_path.read_text())["meter_map"] == "7/8x4", name

    client = TestClient(create_app(jobs_root=tmp_path / "jobs"))
    upload = {"file": ("s.wav", wav.read_bytes(), "audio/wav")}
    bad = client.post("/api/transcribe", files=upload, data={"meter": "5/7"})
    assert bad.status_code == 422
    good = client.post("/api/transcribe", files=upload,
                       data={"meter": "7/8", "skip_separation": "true"})
    assert good.status_code == 200, good.text
    assert good.json()["report"]["meter_map"] == "7/8x4"
