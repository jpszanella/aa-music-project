from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path

from aa_drums.models import DrumPiece, MeasureSync, QuantizedHit, QuantizedScore, SyncMap
from aa_drums.render import (
    render_pages_svg,
    staff_step_for_piece,
    write_sheet_html,
    write_sheet_pdf,
    write_sheet_svg,
)


def _make_full_song_score(num_measures: int = 32) -> QuantizedScore:
    measures = [
        MeasureSync(
            number=m,
            start_sec=(m - 1) * 2.0,
            end_sec=m * 2.0,
            beats=[(m - 1) * 2.0 + b * 0.5 for b in range(4)],
        )
        for m in range(1, num_measures + 1)
    ]
    sync_map = SyncMap(
        bpm_avg=120.0,
        beats_per_measure=4,
        beat_unit=4,
        duration_sec=num_measures * 2.0,
        measures=measures,
    )
    hits: list[QuantizedHit] = []
    for m in range(1, num_measures + 1):
        t0 = (m - 1) * 2.0
        if m == 1:
            hits.append(
                QuantizedHit(measure=m, slot=0, piece=DrumPiece.CRASH, original_time_sec=t0)
            )
        for s in range(0, 16, 2):
            piece = DrumPiece.HIHAT_OPEN if (m % 2 == 0 and s == 14) else DrumPiece.HIHAT_CLOSED
            hits.append(
                QuantizedHit(measure=m, slot=s, piece=piece, original_time_sec=t0 + s * 0.125)
            )
        hits.extend(
            [
                QuantizedHit(measure=m, slot=0, piece=DrumPiece.KICK, original_time_sec=t0),
                QuantizedHit(measure=m, slot=4, piece=DrumPiece.SNARE, original_time_sec=t0 + 0.5),
                QuantizedHit(measure=m, slot=8, piece=DrumPiece.KICK, original_time_sec=t0 + 1.0),
                QuantizedHit(measure=m, slot=10, piece=DrumPiece.KICK, original_time_sec=t0 + 1.25),
                QuantizedHit(measure=m, slot=12, piece=DrumPiece.SNARE, original_time_sec=t0 + 1.5),
            ]
        )
    return QuantizedScore(
        title="Full Song Drum Chart",
        subdivisions_per_beat=4,
        sync_map=sync_map,
        hits=hits,
    )


def test_pas_staff_step_ordering() -> None:
    assert staff_step_for_piece(DrumPiece.KICK) == 1
    assert staff_step_for_piece(DrumPiece.TOM_FLOOR) == 3
    assert staff_step_for_piece(DrumPiece.SNARE) == 5
    assert staff_step_for_piece(DrumPiece.TOM_MID) == 6
    assert staff_step_for_piece(DrumPiece.TOM_HIGH) == 7
    assert staff_step_for_piece(DrumPiece.RIDE) == 8
    assert staff_step_for_piece(DrumPiece.HIHAT_CLOSED) == 9
    assert staff_step_for_piece(DrumPiece.CRASH) == 10


def test_multipage_svg_pdf_and_html_rendering(tmp_path: Path) -> None:
    score = _make_full_song_score(num_measures=32)

    pages = render_pages_svg(score)
    assert len(pages) >= 2
    for page_svg in pages:
        root = ET.fromstring(page_svg)
        assert root.tag.endswith("svg")

    svg_path = write_sheet_svg(score, tmp_path / "sheet.svg")
    svg_text = svg_path.read_text(encoding="utf-8")
    assert 'data-measure="1"' in svg_text
    assert 'data-measure="32"' in svg_text
    assert "LEGENDA PAS" in svg_text
    assert "Full Song Drum Chart" in svg_text

    pdf_path = write_sheet_pdf(score, tmp_path / "sheet.pdf")
    pdf_bytes = pdf_path.read_bytes()
    assert pdf_bytes.startswith(b"%PDF-")
    assert len(pdf_bytes) > 4000
    # Multiple pages generated for a 32-measure score
    assert pdf_bytes.count(b"/Type /Page") >= 2

    html_path = write_sheet_html(score, tmp_path / "sheet.html")
    html_text = html_path.read_text(encoding="utf-8")
    assert "window.print()" in html_text
    assert "<svg" in html_text
    assert "Full Song Drum Chart" in html_text
