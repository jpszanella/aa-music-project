from __future__ import annotations

import html
from pathlib import Path
from typing import Protocol

from reportlab.pdfgen import canvas as rl_canvas

from aa_drums.models import DRUM_SPECS, DrumPiece, QuantizedHit, QuantizedScore
from aa_drums.notation import (
    VoiceEvent,
    build_voice_events,
    index_score_hits,
    staff_step_for_piece,
)
from aa_drums.rhythm import FINE

# Exact A4 portrait geometry in typographic points (72 pt = 1 inch)
PAGE_W = 595.28
PAGE_H = 841.89
MARGIN_X = 38.0
CONTENT_W = PAGE_W - 2 * MARGIN_X

LINE_GAP = 7.5
HALF_GAP = LINE_GAP / 2.0
STAFF_H = 4.0 * LINE_GAP  # 30.0 pt (5 staff lines)

MEASURES_PER_SYSTEM = 4
SYSTEM_PITCH = 104.0
PAGE1_FIRST_SYSTEM_Y = 186.0
CONT_FIRST_SYSTEM_Y = 74.0
FOOTER_Y = PAGE_H - 26.0

_INK = "#111827"
_MUTED = "#4B5563"
_SUBTLE = "#9CA3AF"
_BORDER = "#D1D5DB"
_PANEL_BG = "#F9FAFB"

def _step_y(staff_top: float, step: int) -> float:
    return staff_top + (8 - step) * HALF_GAP


def _beam_count(note_type: str) -> int:
    if note_type == "eighth":
        return 1
    if note_type == "16th":
        return 2
    if note_type == "32nd":
        return 3
    return 0


class _Painter(Protocol):
    """Unified vector drawing interface shared by SVG and ReportLab PDF backends."""

    def line(
        self,
        x1: float,
        y1: float,
        x2: float,
        y2: float,
        width: float = 1.0,
        color: str = _INK,
    ) -> None: ...

    def rect(
        self,
        x: float,
        y: float,
        w: float,
        h: float,
        fill: str | None = None,
        stroke: str | None = None,
        stroke_width: float = 1.0,
        rx: float = 0.0,
    ) -> None: ...

    def circle(
        self,
        cx: float,
        cy: float,
        r: float,
        fill: str | None = None,
        stroke: str | None = None,
        stroke_width: float = 1.0,
    ) -> None: ...

    def ellipse(
        self,
        cx: float,
        cy: float,
        rx: float,
        ry: float,
        angle_deg: float = 0.0,
        fill: str | None = None,
        stroke: str | None = None,
        stroke_width: float = 1.0,
    ) -> None: ...

    def polyline(
        self,
        points: list[tuple[float, float]],
        stroke: str = _INK,
        stroke_width: float = 1.2,
    ) -> None: ...

    def text(
        self,
        x: float,
        y: float,
        content: str,
        size: float = 10.0,
        bold: bool = False,
        anchor: str = "start",
        color: str = _INK,
    ) -> None: ...

    def open_measure_group(
        self, measure_num: int, x: float, y: float, w: float, h: float
    ) -> None: ...

    def close_measure_group(self) -> None: ...


def _hex_to_rgb(hex_color: str) -> tuple[float, float, float]:
    h = hex_color.lstrip("#")
    return int(h[0:2], 16) / 255.0, int(h[2:4], 16) / 255.0, int(h[4:6], 16) / 255.0


class _SvgPainter:
    """Builds a standalone A4 vector SVG page with interactive measure groups."""

    def __init__(self, width: float = PAGE_W, height: float = PAGE_H, page_num: int = 1) -> None:
        self.width = width
        self.height = height
        self.page_num = page_num
        self._parts: list[str] = [
            f'<svg xmlns="http://www.w3.org/2000/svg" '
            f'viewBox="0 0 {width:.2f} {height:.2f}" '
            f'width="{width:.2f}" height="{height:.2f}" '
            f'class="sheet-page-svg" data-page="{page_num}">',
            "<style>"
            "text{font-family:Helvetica,Arial,sans-serif;}"
            ".measure-hit{fill:transparent;cursor:pointer;transition:fill .12s ease;}"
            ".measure-group:hover .measure-hit{fill:rgba(37,99,235,0.06);}"
            ".measure-group.active .measure-hit{fill:rgba(37,99,235,0.14);}"
            "</style>",
            f'<rect x="0" y="0" width="{width:.2f}" height="{height:.2f}" fill="#FFFFFF"/>',
        ]

    def line(
        self,
        x1: float,
        y1: float,
        x2: float,
        y2: float,
        width: float = 1.0,
        color: str = _INK,
    ) -> None:
        self._parts.append(
            f'<line x1="{x1:.2f}" y1="{y1:.2f}" x2="{x2:.2f}" y2="{y2:.2f}" '
            f'stroke="{color}" stroke-width="{width:.2f}" stroke-linecap="round"/>'
        )

    def rect(
        self,
        x: float,
        y: float,
        w: float,
        h: float,
        fill: str | None = None,
        stroke: str | None = None,
        stroke_width: float = 1.0,
        rx: float = 0.0,
    ) -> None:
        fill_attr = fill if fill else "none"
        stroke_attr = f' stroke="{stroke}" stroke-width="{stroke_width:.2f}"' if stroke else ""
        rx_attr = f' rx="{rx:.2f}"' if rx > 0 else ""
        self._parts.append(
            f'<rect x="{x:.2f}" y="{y:.2f}" width="{w:.2f}" height="{h:.2f}" '
            f'fill="{fill_attr}"{stroke_attr}{rx_attr}/>'
        )

    def circle(
        self,
        cx: float,
        cy: float,
        r: float,
        fill: str | None = None,
        stroke: str | None = None,
        stroke_width: float = 1.0,
    ) -> None:
        fill_attr = fill if fill else "none"
        stroke_attr = f' stroke="{stroke}" stroke-width="{stroke_width:.2f}"' if stroke else ""
        self._parts.append(
            f'<circle cx="{cx:.2f}" cy="{cy:.2f}" r="{r:.2f}" fill="{fill_attr}"{stroke_attr}/>'
        )

    def ellipse(
        self,
        cx: float,
        cy: float,
        rx: float,
        ry: float,
        angle_deg: float = 0.0,
        fill: str | None = None,
        stroke: str | None = None,
        stroke_width: float = 1.0,
    ) -> None:
        fill_attr = fill if fill else "none"
        stroke_attr = f' stroke="{stroke}" stroke-width="{stroke_width:.2f}"' if stroke else ""
        rot_attr = (
            f' transform="rotate({angle_deg:.1f} {cx:.2f} {cy:.2f})"'
            if abs(angle_deg) > 0.1
            else ""
        )
        self._parts.append(
            f'<ellipse cx="{cx:.2f}" cy="{cy:.2f}" rx="{rx:.2f}" ry="{ry:.2f}" '
            f'fill="{fill_attr}"{stroke_attr}{rot_attr}/>'
        )

    def polyline(
        self,
        points: list[tuple[float, float]],
        stroke: str = _INK,
        stroke_width: float = 1.2,
    ) -> None:
        pts = " ".join(f"{x:.2f},{y:.2f}" for x, y in points)
        self._parts.append(
            f'<polyline points="{pts}" fill="none" stroke="{stroke}" '
            f'stroke-width="{stroke_width:.2f}" stroke-linecap="round" stroke-linejoin="round"/>'
        )

    def text(
        self,
        x: float,
        y: float,
        content: str,
        size: float = 10.0,
        bold: bool = False,
        anchor: str = "start",
        color: str = _INK,
    ) -> None:
        weight = "700" if bold else "400"
        safe = html.escape(content)
        self._parts.append(
            f'<text x="{x:.2f}" y="{y:.2f}" font-size="{size:.1f}" font-weight="{weight}" '
            f'text-anchor="{anchor}" fill="{color}">{safe}</text>'
        )

    def open_measure_group(
        self, measure_num: int, x: float, y: float, w: float, h: float
    ) -> None:
        self._parts.append(f'<g class="measure-group" data-measure="{measure_num}">')
        self._parts.append(
            f'<rect class="measure-hit" x="{x:.2f}" y="{y:.2f}" '
            f'width="{w:.2f}" height="{h:.2f}" rx="4"/>'
        )

    def close_measure_group(self) -> None:
        self._parts.append("</g>")

    def to_string(self) -> str:
        return "\n".join([*self._parts, "</svg>"])


class _PdfPainter:
    """ReportLab PDF backend matching `_SvgPainter` coordinates (top-down -> PDF bottom-up)."""

    def __init__(
        self, pdf: rl_canvas.Canvas, width: float = PAGE_W, height: float = PAGE_H
    ) -> None:
        self._pdf = pdf
        self.width = width
        self.height = height

    def _y(self, y: float) -> float:
        return self.height - y

    def line(
        self,
        x1: float,
        y1: float,
        x2: float,
        y2: float,
        width: float = 1.0,
        color: str = _INK,
    ) -> None:
        self._pdf.saveState()
        self._pdf.setStrokeColorRGB(*_hex_to_rgb(color))
        self._pdf.setLineWidth(width)
        self._pdf.setLineCap(1)
        self._pdf.line(x1, self._y(y1), x2, self._y(y2))
        self._pdf.restoreState()

    def rect(
        self,
        x: float,
        y: float,
        w: float,
        h: float,
        fill: str | None = None,
        stroke: str | None = None,
        stroke_width: float = 1.0,
        rx: float = 0.0,
    ) -> None:
        self._pdf.saveState()
        do_fill = 1 if fill else 0
        do_stroke = 1 if stroke else 0
        if fill:
            self._pdf.setFillColorRGB(*_hex_to_rgb(fill))
        if stroke:
            self._pdf.setStrokeColorRGB(*_hex_to_rgb(stroke))
            self._pdf.setLineWidth(stroke_width)
        pdf_y = self._y(y + h)
        if rx > 0:
            self._pdf.roundRect(x, pdf_y, w, h, radius=rx, stroke=do_stroke, fill=do_fill)
        else:
            self._pdf.rect(x, pdf_y, w, h, stroke=do_stroke, fill=do_fill)
        self._pdf.restoreState()

    def circle(
        self,
        cx: float,
        cy: float,
        r: float,
        fill: str | None = None,
        stroke: str | None = None,
        stroke_width: float = 1.0,
    ) -> None:
        self._pdf.saveState()
        do_fill = 1 if fill else 0
        do_stroke = 1 if stroke else 0
        if fill:
            self._pdf.setFillColorRGB(*_hex_to_rgb(fill))
        if stroke:
            self._pdf.setStrokeColorRGB(*_hex_to_rgb(stroke))
            self._pdf.setLineWidth(stroke_width)
        self._pdf.circle(cx, self._y(cy), r, stroke=do_stroke, fill=do_fill)
        self._pdf.restoreState()

    def ellipse(
        self,
        cx: float,
        cy: float,
        rx: float,
        ry: float,
        angle_deg: float = 0.0,
        fill: str | None = None,
        stroke: str | None = None,
        stroke_width: float = 1.0,
    ) -> None:
        self._pdf.saveState()
        do_fill = 1 if fill else 0
        do_stroke = 1 if stroke else 0
        if fill:
            self._pdf.setFillColorRGB(*_hex_to_rgb(fill))
        if stroke:
            self._pdf.setStrokeColorRGB(*_hex_to_rgb(stroke))
            self._pdf.setLineWidth(stroke_width)
        self._pdf.translate(cx, self._y(cy))
        if abs(angle_deg) > 0.1:
            # Flip rotation sign because PDF Y axis points upward
            self._pdf.rotate(-angle_deg)
        self._pdf.ellipse(-rx, -ry, rx, ry, stroke=do_stroke, fill=do_fill)
        self._pdf.restoreState()

    def polyline(
        self,
        points: list[tuple[float, float]],
        stroke: str = _INK,
        stroke_width: float = 1.2,
    ) -> None:
        if len(points) < 2:
            return
        self._pdf.saveState()
        self._pdf.setStrokeColorRGB(*_hex_to_rgb(stroke))
        self._pdf.setLineWidth(stroke_width)
        self._pdf.setLineCap(1)
        self._pdf.setLineJoin(1)
        path = self._pdf.beginPath()
        path.moveTo(points[0][0], self._y(points[0][1]))
        for px, py in points[1:]:
            path.lineTo(px, self._y(py))
        self._pdf.drawPath(path, stroke=1, fill=0)
        self._pdf.restoreState()

    def text(
        self,
        x: float,
        y: float,
        content: str,
        size: float = 10.0,
        bold: bool = False,
        anchor: str = "start",
        color: str = _INK,
    ) -> None:
        self._pdf.saveState()
        font_name = "Helvetica-Bold" if bold else "Helvetica"
        self._pdf.setFont(font_name, size)
        self._pdf.setFillColorRGB(*_hex_to_rgb(color))
        py = self._y(y)
        if anchor == "middle":
            self._pdf.drawCentredString(x, py, content)
        elif anchor == "end":
            self._pdf.drawRightString(x, py, content)
        else:
            self._pdf.drawString(x, py, content)
        self._pdf.restoreState()

    def open_measure_group(
        self, measure_num: int, x: float, y: float, w: float, h: float
    ) -> None:
        pass

    def close_measure_group(self) -> None:
        pass


def _draw_percussion_clef(painter: _Painter, x: float, staff_top: float) -> None:
    """Draw the standard neutral percussion clef (two vertical bars centered on lines 2-4)."""
    bar_top = staff_top + LINE_GAP
    bar_h = 2.0 * LINE_GAP
    painter.rect(x, bar_top, 2.6, bar_h, fill=_INK)
    painter.rect(x + 4.8, bar_top, 2.6, bar_h, fill=_INK)


def _draw_time_signature(
    painter: _Painter, x: float, staff_top: float, beats: int, beat_unit: int
) -> None:
    painter.text(x, staff_top + 1.85 * LINE_GAP, str(beats), size=15.0, bold=True, anchor="middle")
    painter.text(
        x, staff_top + 3.85 * LINE_GAP, str(beat_unit), size=15.0, bold=True, anchor="middle"
    )


def _draw_notehead(
    painter: _Painter,
    cx: float,
    cy: float,
    piece: DrumPiece,
    note_type: str,
    staff_top: float,
) -> None:
    spec = DRUM_SPECS[piece]
    step = staff_step_for_piece(piece)

    # Ledger line above staff for Crash (A5, step 10)
    if step >= 10:
        ledger_y = _step_y(staff_top, 10)
        painter.line(cx - 6.8, ledger_y, cx + 6.8, ledger_y, width=0.9, color=_INK)

    if spec.notehead in ("x", "circle-x"):
        r = 3.4
        painter.line(cx - r, cy - r * 0.85, cx + r, cy + r * 0.85, width=1.4, color=_INK)
        painter.line(cx - r, cy + r * 0.85, cx + r, cy - r * 0.85, width=1.4, color=_INK)
        if spec.notehead == "circle-x":
            # Open hi-hat ring above the X notehead (PAS standard)
            painter.circle(cx, cy - 8.2, 2.5, fill=None, stroke=_INK, stroke_width=1.0)
        return

    is_hollow = note_type in ("whole", "half")
    if is_hollow:
        painter.ellipse(
            cx, cy, rx=4.1, ry=2.9, angle_deg=-18.0, fill="#FFFFFF", stroke=_INK, stroke_width=1.3
        )
    else:
        painter.ellipse(cx, cy, rx=4.1, ry=2.9, angle_deg=-18.0, fill=_INK)


def _draw_rest(
    painter: _Painter,
    cx: float,
    staff_top: float,
    event: VoiceEvent,
    voice: int,
) -> None:
    if event.is_whole_measure_rest or event.note_type == "whole":
        # Whole rest hangs down from line 4 (y = staff_top + LINE_GAP)
        y = staff_top + LINE_GAP
        painter.rect(cx - 4.2, y, 8.4, 3.6, fill=_INK)
        return

    if event.note_type == "half":
        # Half rest sits on line 3 (y = staff_top + 2 * LINE_GAP)
        y = staff_top + 2.0 * LINE_GAP - 3.6
        painter.rect(cx - 4.2, y, 8.4, 3.6, fill=_INK)
        return

    # Position rests cleanly: Voice 1 in middle of staff, Voice 2 neatly below line 1
    mid_y = staff_top + 2.0 * LINE_GAP if voice == 1 else staff_top + 4.0 * LINE_GAP + 11.5
    scale = 1.0 if voice == 1 else 0.78

    if event.note_type == "quarter":
        pts = [
            (cx - 1.6 * scale, mid_y - 6.8 * scale),
            (cx + 2.2 * scale, mid_y - 2.6 * scale),
            (cx - 1.8 * scale, mid_y + 1.4 * scale),
            (cx + 2.0 * scale, mid_y + 5.2 * scale),
            (cx - 0.6 * scale, mid_y + 7.2 * scale),
        ]
        painter.polyline(pts, stroke=_INK, stroke_width=1.45 * scale)
    elif event.note_type in ("eighth", "16th", "32nd"):
        flags = _beam_count(event.note_type)
        stem_top_y = mid_y - 4.5 * scale
        stem_bot_y = mid_y + 6.5 * scale
        painter.line(cx + 2.0 * scale, stem_top_y, cx - 1.5 * scale, stem_bot_y, width=1.15 * scale)
        for f_idx in range(flags):
            fy = stem_top_y + 1.2 * scale + f_idx * 4.4 * scale
            fx = cx - 1.8 * scale - f_idx * 0.7 * scale
            painter.circle(fx, fy, 1.55 * scale, fill=_INK)
            painter.polyline(
                [
                    (fx + 0.8 * scale, fy + 0.6 * scale),
                    (cx + 0.4 * scale, fy + 1.4 * scale),
                    (cx + 1.8 * scale - f_idx * 0.5 * scale, fy - 0.8 * scale),
                ],
                stroke=_INK,
                stroke_width=1.1 * scale,
            )

    if event.dotted:
        painter.circle(cx + 5.6 * scale, mid_y - 2.0 * scale, 1.25 * scale, fill=_INK)


def _draw_flag(
    painter: _Painter, stem_x: float, stem_tip_y: float, count: int, stem_up: bool
) -> None:
    direction = 1.0 if stem_up else -1.0
    for idx in range(count):
        y0 = stem_tip_y + direction * idx * 4.5
        pts = [
            (stem_x, y0),
            (stem_x + 4.8, y0 + direction * 3.4),
            (stem_x + 5.6, y0 + direction * 7.8),
            (stem_x + 3.8, y0 + direction * 10.6),
        ]
        painter.polyline(pts, stroke=_INK, stroke_width=1.45)


def _draw_beam_segment(
    painter: _Painter, x1: float, x2: float, y: float, thickness: float = 2.7
) -> None:
    painter.rect(min(x1, x2), y - thickness / 2.0, abs(x2 - x1), thickness, fill=_INK)


def _draw_grace_note(
    painter: _Painter, cx: float, cy: float, staff_top: float
) -> None:
    """Small slashed note just before its main note (flam)."""
    x = cx - 8.0
    painter.ellipse(x, cy, rx=2.4, ry=1.7, angle_deg=-18.0, fill=_INK)
    stem_x, tip = x + 2.2, cy - 13.0
    painter.line(stem_x, cy, stem_x, tip, width=0.7, color=_INK)
    painter.line(stem_x, tip, stem_x + 3.2, tip + 4.0, width=0.8, color=_INK)
    painter.line(stem_x - 3.0, cy - 5.0, stem_x + 3.6, cy - 10.0, width=0.7, color=_INK)


def _draw_tuplet_marks(
    painter: _Painter,
    events: list[VoiceEvent],
    voice: int,
    slot_x,
    staff_top: float,
) -> None:
    """A bracketed "3" over (voice 1) or under (voice 2) each triplet group."""
    start: VoiceEvent | None = None
    for ev in events:
        if ev.tuplet_start:
            start = ev
        if ev.tuplet_stop and start is not None:
            x1, x2 = slot_x(start.slot) - 3.0, slot_x(ev.slot) + 6.0
            mid = (x1 + x2) / 2.0
            y = staff_top - 27.0 if voice == 1 else staff_top + STAFF_H + 29.0
            hook = 3.0 if voice == 1 else -3.0
            for left, right in ((x1, mid - 4.0), (mid + 4.0, x2)):
                if right > left:
                    painter.line(left, y, right, y, width=0.7, color=_INK)
            painter.line(x1, y, x1, y + hook, width=0.7, color=_INK)
            painter.line(x2, y, x2, y + hook, width=0.7, color=_INK)
            painter.text(mid, y + 2.6, "3", size=7.5, bold=True, anchor="middle")
            start = None


def _draw_voice_events(
    painter: _Painter,
    events: list[VoiceEvent],
    voice: int,
    measure_x: float,
    usable_w: float,
    staff_top: float,
    divisions: int,
    slots_per_measure: int,
) -> None:
    stem_up = voice == 1
    stem_offset_x = 3.8 if stem_up else -3.8
    beam_dir = 1.0 if stem_up else -1.0  # inward offset direction for secondary beam

    def slot_x(slot: int) -> float:
        return measure_x + ((slot + 0.5) / slots_per_measure) * usable_w

    # Draw rests first and collect note events with computed geometry
    note_items: list[tuple[VoiceEvent, float, list[float]]] = []
    for ev in events:
        cx = slot_x(ev.slot)
        if ev.is_rest:
            _draw_rest(painter, cx, staff_top, ev, voice=voice)
            continue

        ys = [_step_y(staff_top, staff_step_for_piece(p)) for p in ev.pieces]
        for p, cy in zip(ev.pieces, ys, strict=True):
            _draw_notehead(painter, cx, cy, p, ev.note_type, staff_top)
            if ev.dotted:
                dot_y = cy - 1.5 if (staff_step_for_piece(p) % 2 == 0) else cy
                painter.circle(cx + 6.6, dot_y, 1.35, fill=_INK)
            if p in ev.flams:
                _draw_grace_note(painter, cx, cy, staff_top)
        note_items.append((ev, cx, ys))

    _draw_tuplet_marks(painter, events, voice, slot_x, staff_top)

    # Partition note_items into beat-aligned beam groups. A leftover half beat (7/8, 5/8)
    # is beamed with the beat before it: 7/8 reads as 2+2+3.
    last_beat = max(0, slots_per_measure // divisions - 1)
    idx = 0
    while idx < len(note_items):
        ev, cx, ys = note_items[idx]
        if ev.note_type == "whole":
            idx += 1
            continue

        b_count = _beam_count(ev.note_type)
        beat_id = min(ev.slot // divisions, last_beat)

        # Collect consecutive beamable notes in the same beat
        group = [note_items[idx]]
        if b_count >= 1:
            nxt = idx + 1
            while nxt < len(note_items):
                n_ev = note_items[nxt][0]
                same_beat = min(n_ev.slot // divisions, last_beat) == beat_id
                same_group = n_ev.triplet == ev.triplet and not n_ev.tuplet_start
                if _beam_count(n_ev.note_type) >= 1 and same_beat and same_group:
                    # Break beam if there was a rest gap between the two notes
                    if n_ev.slot == group[-1][0].slot + group[-1][0].duration:
                        group.append(note_items[nxt])
                        nxt += 1
                        continue
                break
            idx = nxt
        else:
            idx += 1

        if len(group) >= 2:
            # Beamed group: compute shared horizontal beam Y
            if stem_up:
                top_note_y = min(min(item[2]) for item in group)
                has_open_hh = any(DrumPiece.HIHAT_OPEN in item[0].pieces for item in group)
                clearance = 21.0 if has_open_hh else 17.5
                beam_y = min(top_note_y - clearance, staff_top - 16.0)
            else:
                bot_note_y = max(max(item[2]) for item in group)
                beam_y = max(bot_note_y + 19.0, staff_top + STAFF_H + 17.0)

            stem_xs: list[float] = []
            for _g_ev, g_cx, g_ys in group:
                sx = g_cx + stem_offset_x
                stem_xs.append(sx)
                anchor_y = max(g_ys) if stem_up else min(g_ys)
                painter.line(sx, anchor_y, sx, beam_y, width=1.05, color=_INK)

            # Primary beam (8th level)
            _draw_beam_segment(painter, stem_xs[0] - 0.5, stem_xs[-1] + 0.5, beam_y, thickness=2.8)

            # Secondary beam (16th level)
            sec_y = beam_y + beam_dir * 4.5
            g_idx = 0
            while g_idx < len(group):
                if _beam_count(group[g_idx][0].note_type) < 2:
                    g_idx += 1
                    continue
                run_end = g_idx
                while (
                    run_end + 1 < len(group)
                    and _beam_count(group[run_end + 1][0].note_type) >= 2
                ):
                    run_end += 1

                if run_end > g_idx:
                    _draw_beam_segment(
                        painter, stem_xs[g_idx] - 0.5, stem_xs[run_end] + 0.5, sec_y, thickness=2.4
                    )
                else:
                    # Single 16th note inside mixed 8th/16th beat -> draw crisp inward stub beam
                    stub = 6.5
                    if g_idx == 0:
                        _draw_beam_segment(
                            painter, stem_xs[g_idx], stem_xs[g_idx] + stub, sec_y, thickness=2.4
                        )
                    else:
                        _draw_beam_segment(
                            painter, stem_xs[g_idx] - stub, stem_xs[g_idx], sec_y, thickness=2.4
                        )
                g_idx = run_end + 1

            # Tertiary beam (32nd level)
            for g_idx, (g_ev, _cx, _ys) in enumerate(group):
                if _beam_count(g_ev.note_type) < 3:
                    continue
                third_y = beam_y + beam_dir * 9.0
                towards = 1.0 if g_idx + 1 < len(group) else -1.0
                neighbour = g_idx + int(towards)
                full = (
                    0 <= neighbour < len(group) and _beam_count(group[neighbour][0].note_type) >= 3
                )
                end = stem_xs[neighbour] if full else stem_xs[g_idx] + towards * 5.0
                _draw_beam_segment(painter, stem_xs[g_idx], end, third_y, thickness=2.0)
        else:
            # Unbeamed single note (quarter, half, or isolated 8th/16th with flag)
            g_ev, g_cx, g_ys = group[0]
            sx = g_cx + stem_offset_x
            if stem_up:
                anchor_y = max(g_ys)
                top_y = min(g_ys)
                clearance = 21.0 if DrumPiece.HIHAT_OPEN in g_ev.pieces else 18.0
                tip_y = min(top_y - clearance, staff_top - 15.0)
            else:
                anchor_y = min(g_ys)
                bot_y = max(g_ys)
                tip_y = max(bot_y + 19.0, staff_top + STAFF_H + 17.0)

            painter.line(sx, anchor_y, sx, tip_y, width=1.05, color=_INK)
            if b_count >= 1:
                _draw_flag(painter, sx, tip_y, b_count, stem_up=stem_up)


def _draw_page_header_and_legend(painter: _Painter, score: QuantizedScore) -> None:
    """Draw title, tempo/meter metadata, and a compact PAS drum notation key on page 1."""
    painter.text(PAGE_W / 2.0, 40.0, score.title, size=18.0, bold=True, anchor="middle", color=_INK)
    meters = list(
        dict.fromkeys(f"{m.numerator}/{m.denominator}" for m in score.sync_map.measures)
    )
    meter_label = " e ".join(meters) if len(meters) <= 3 else "compassos variados"
    subtitle = (
        f"Partitura de Bateria (PAS)   |   {meter_label}   |   "
        f"{int(round(score.sync_map.bpm_avg))} BPM   |   {len(score.sync_map.measures)} compassos"
    )
    painter.text(PAGE_W / 2.0, 58.0, subtitle, size=9.5, anchor="middle", color=_MUTED)

    # Tempo badge on top-left above first system
    bpm_int = int(round(score.sync_map.bpm_avg))
    painter.ellipse(MARGIN_X + 4.0, 152.0, 3.2, 2.3, angle_deg=-18.0, fill=_INK)
    painter.line(MARGIN_X + 7.0, 152.0, MARGIN_X + 7.0, 139.0, width=1.0, color=_INK)
    painter.text(MARGIN_X + 12.0, 154.0, f"= {bpm_int}", size=10.0, bold=True, color=_INK)

    # Compact PAS Drum Key box
    box_x = MARGIN_X
    box_y = 70.0
    box_w = CONTENT_W
    box_h = 62.0
    painter.rect(
        box_x, box_y, box_w, box_h, fill=_PANEL_BG, stroke=_BORDER, stroke_width=0.75, rx=5
    )
    painter.text(box_x + 10.0, box_y + 12.0, "LEGENDA PAS", size=7.2, bold=True, color=_MUTED)

    legend_staff_top = box_y + 20.0
    staff_x1 = box_x + 12.0
    staff_x2 = box_x + box_w - 12.0
    for i in range(5):
        ly = legend_staff_top + i * (LINE_GAP * 0.72)
        painter.line(staff_x1, ly, staff_x2, ly, width=0.55, color=_SUBTLE)

    legend_items: list[tuple[DrumPiece, str]] = [
        (DrumPiece.CRASH, "Crash"),
        (DrumPiece.HIHAT_CLOSED, "Chimbal"),
        (DrumPiece.HIHAT_OPEN, "Ch. Aberto"),
        (DrumPiece.RIDE, "Ride"),
        (DrumPiece.TOM_HIGH, "Tom 1"),
        (DrumPiece.TOM_MID, "Tom 2"),
        (DrumPiece.SNARE, "Caixa"),
        (DrumPiece.TOM_FLOOR, "Surdo"),
        (DrumPiece.KICK, "Bumbo"),
    ]
    col_w = (staff_x2 - staff_x1 - 20.0) / len(legend_items)
    mini_half = (LINE_GAP * 0.72) / 2.0
    for i, (piece, label) in enumerate(legend_items):
        cx = staff_x1 + 10.0 + (i + 0.5) * col_w
        step = staff_step_for_piece(piece)
        cy = legend_staff_top + (8 - step) * mini_half
        spec = DRUM_SPECS[piece]
        if step >= 10:
            painter.line(cx - 5.2, cy, cx + 5.2, cy, width=0.75, color=_INK)
        if spec.notehead in ("x", "circle-x"):
            r = 2.6
            painter.line(cx - r, cy - r * 0.85, cx + r, cy + r * 0.85, width=1.15, color=_INK)
            painter.line(cx - r, cy + r * 0.85, cx + r, cy - r * 0.85, width=1.15, color=_INK)
            if spec.notehead == "circle-x":
                painter.circle(cx, cy - 5.6, 1.9, stroke=_INK, stroke_width=0.85)
        else:
            painter.ellipse(cx, cy, rx=3.1, ry=2.2, angle_deg=-18.0, fill=_INK)
        painter.text(cx, box_y + box_h - 6.0, label, size=7.2, anchor="middle", color=_MUTED)


def _draw_page_footer(painter: _Painter, title: str, page_num: int, total_pages: int) -> None:
    painter.line(
        MARGIN_X, FOOTER_Y - 12.0, PAGE_W - MARGIN_X, FOOTER_Y - 12.0, width=0.5, color=_BORDER
    )
    painter.text(MARGIN_X, FOOTER_Y, title, size=8.0, color=_MUTED)
    painter.text(
        PAGE_W - MARGIN_X,
        FOOTER_Y,
        f"aa-drums  •  Página {page_num} de {total_pages}",
        size=8.0,
        anchor="end",
        color=_MUTED,
    )


def _paginate_measures(total_measures: int) -> list[list[list[int]]]:
    """Split measure indices (1-based) into pages -> systems -> measure numbers."""
    systems: list[list[int]] = []
    for start in range(1, max(1, total_measures) + 1, MEASURES_PER_SYSTEM):
        end = min(total_measures, start + MEASURES_PER_SYSTEM - 1)
        systems.append(list(range(start, end + 1)))

    if not systems:
        return [[]]

    max_sys_page1 = max(1, int((FOOTER_Y - 36.0 - PAGE1_FIRST_SYSTEM_Y) // SYSTEM_PITCH) + 1)
    max_sys_cont = max(1, int((FOOTER_Y - 36.0 - CONT_FIRST_SYSTEM_Y) // SYSTEM_PITCH) + 1)

    pages: list[list[list[int]]] = [systems[:max_sys_page1]]
    cursor = max_sys_page1
    while cursor < len(systems):
        pages.append(systems[cursor : cursor + max_sys_cont])
        cursor += max_sys_cont
    return pages


def _paint_page(
    painter: _Painter,
    score: QuantizedScore,
    page_systems: list[list[int]],
    page_num: int,
    total_pages: int,
    by_measure_voice: dict[tuple[int, int], dict[int, list[QuantizedHit]]],
) -> None:
    divisions = score.subdivisions_per_beat
    measures = score.sync_map.measures
    meters = [(m.numerator, m.denominator) for m in measures]
    total_measures = len(score.sync_map.measures)

    if page_num == 1:
        _draw_page_header_and_legend(painter, score)
        start_y = PAGE1_FIRST_SYSTEM_Y
    else:
        painter.text(MARGIN_X, 34.0, score.title, size=10.5, bold=True, color=_MUTED)
        painter.text(
            PAGE_W - MARGIN_X,
            34.0,
            f"Página {page_num}",
            size=9.0,
            anchor="end",
            color=_SUBTLE,
        )
        start_y = CONT_FIRST_SYSTEM_Y

    for sys_idx, measure_nums in enumerate(page_systems):
        staff_top = start_y + sys_idx * SYSTEM_PITCH
        staff_bot = staff_top + STAFF_H
        n_m = len(measure_nums)

        # Left clef/meter header width
        first = measure_nums[0] - 1
        has_time_sig = first == 0 or meters[first] != meters[first - 1]
        prefix_w = 40.0 if has_time_sig else 22.0
        # Keep final partial system proportional instead of stretching 1 bar across page
        effective_cols = max(n_m, MEASURES_PER_SYSTEM) if n_m < MEASURES_PER_SYSTEM else n_m
        sys_w = (
            CONTENT_W
            if n_m == MEASURES_PER_SYSTEM
            else prefix_w + (CONTENT_W - prefix_w) * (n_m / effective_cols)
        )
        widths = [(sys_w - prefix_w) / n_m] * n_m
        if divisions == FINE:
            # Busy bars get more room: 32nds and triplets are unreadable otherwise.
            weights = [
                max(12, len({h.slot for h in score.hits if h.measure == m})) for m in measure_nums
            ]
            widths = [(sys_w - prefix_w) * w / sum(weights) for w in weights]

        # 5 staff lines across the system
        for line_i in range(5):
            ly = staff_top + line_i * LINE_GAP
            painter.line(MARGIN_X, ly, MARGIN_X + sys_w, ly, width=0.75, color=_INK)

        # Left system barline + percussion clef (+ time signature on measure 1)
        painter.line(MARGIN_X, staff_top, MARGIN_X, staff_bot, width=1.1, color=_INK)
        _draw_percussion_clef(painter, MARGIN_X + 6.5, staff_top)
        if has_time_sig:
            _draw_time_signature(
                painter,
                MARGIN_X + 27.0,
                staff_top,
                *meters[first],
            )

        # Draw each measure in the system
        for m_i, m_num in enumerate(measure_nums):
            measure_w = widths[m_i]
            mx = MARGIN_X + prefix_w + sum(widths[:m_i])
            is_last_measure = m_num == total_measures
            slots_per_measure = score.slots_in(measures[m_num - 1])

            painter.open_measure_group(
                measure_num=m_num,
                x=mx - 2.0,
                y=staff_top - 28.0,
                w=measure_w + 2.0,
                h=STAFF_H + 56.0,
            )

            # Subtle measure number above each bar (bold on first bar of system)
            painter.text(
                mx + 2.0,
                staff_top - 22.0,
                str(m_num),
                size=7.5 if m_i == 0 else 6.8,
                bold=(m_i == 0),
                color=_MUTED if m_i == 0 else _SUBTLE,
            )

            v1_hits = by_measure_voice.get((m_num, 1), {})
            v2_hits = by_measure_voice.get((m_num, 2), {})

            pad_l = 8.0
            if m_i > 0 and meters[m_num - 1] != meters[m_num - 2]:
                _draw_time_signature(painter, mx + 8.0, staff_top, *meters[m_num - 1])
                pad_l = 20.0
            pad_r = 9.0 if is_last_measure else 6.0
            usable_w = max(24.0, measure_w - pad_l - pad_r)
            content_x = mx + pad_l

            if not v1_hits and not v2_hits:
                # Single centered whole-measure rest
                whole_rest = VoiceEvent(
                    slot=0,
                    duration=slots_per_measure,
                    note_type="whole",
                    dotted=False,
                    pieces=(),
                    is_rest=True,
                    is_whole_measure_rest=True,
                )
                _draw_rest(painter, content_x + usable_w / 2.0, staff_top, whole_rest, voice=1)
            else:
                if v1_hits:
                    v1_events = build_voice_events(v1_hits, divisions, slots_per_measure)
                    _draw_voice_events(
                        painter,
                        v1_events,
                        voice=1,
                        measure_x=content_x,
                        usable_w=usable_w,
                        staff_top=staff_top,
                        divisions=divisions,
                        slots_per_measure=slots_per_measure,
                    )
                if v2_hits:
                    v2_events = build_voice_events(v2_hits, divisions, slots_per_measure)
                    _draw_voice_events(
                        painter,
                        v2_events,
                        voice=2,
                        measure_x=content_x,
                        usable_w=usable_w,
                        staff_top=staff_top,
                        divisions=divisions,
                        slots_per_measure=slots_per_measure,
                    )

            painter.close_measure_group()

            # Right barline (final thick double barline on last measure)
            bar_x = mx + measure_w
            if is_last_measure:
                painter.line(bar_x - 4.2, staff_top, bar_x - 4.2, staff_bot, width=0.95, color=_INK)
                painter.rect(bar_x - 2.2, staff_top, 2.4, STAFF_H, fill=_INK)
            else:
                painter.line(bar_x, staff_top, bar_x, staff_bot, width=0.9, color=_INK)

    _draw_page_footer(painter, score.title, page_num, total_pages)


def render_pages_svg(score: QuantizedScore) -> list[str]:
    """Render each A4 page of the drum score as an independent vector SVG string."""
    by_measure_voice = index_score_hits(score)
    pages = _paginate_measures(len(score.sync_map.measures))
    total_pages = len(pages)
    svgs: list[str] = []
    for idx, page_systems in enumerate(pages, start=1):
        painter = _SvgPainter(PAGE_W, PAGE_H, page_num=idx)
        _paint_page(painter, score, page_systems, idx, total_pages, by_measure_voice)
        svgs.append(painter.to_string())
    return svgs


def build_sheet_svg(score: QuantizedScore) -> str:
    """Build a single stacked multi-page vector SVG containing the entire drum sheet."""
    pages = render_pages_svg(score)
    if len(pages) == 1:
        return pages[0]

    page_gap = 16.0
    total_h = len(pages) * PAGE_H + (len(pages) - 1) * page_gap
    blocks = [
        f'<svg xmlns="http://www.w3.org/2000/svg" '
        f'viewBox="0 0 {PAGE_W:.2f} {total_h:.2f}" '
        f'width="{PAGE_W:.2f}" height="{total_h:.2f}">',
        f'<rect x="0" y="0" width="{PAGE_W:.2f}" height="{total_h:.2f}" fill="#E5E7EB"/>',
    ]
    for idx, page_svg in enumerate(pages):
        y_off = idx * (PAGE_H + page_gap)
        blocks.append(f'<g transform="translate(0 {y_off:.2f})">{page_svg}</g>')
    blocks.append("</svg>")
    return "\n".join(blocks)


def write_sheet_svg(score: QuantizedScore, path: Path | str) -> Path:
    """Write the complete vector SVG drum sheet to disk."""
    out_path = Path(path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(build_sheet_svg(score), encoding="utf-8")
    return out_path


def write_sheet_pdf(score: QuantizedScore, path: Path | str) -> Path:
    """Render a native multi-page vector A4 PDF drum sheet directly from `QuantizedScore`."""
    out_path = Path(path)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    by_measure_voice = index_score_hits(score)
    pages = _paginate_measures(len(score.sync_map.measures))
    total_pages = len(pages)

    pdf = rl_canvas.Canvas(str(out_path), pagesize=(PAGE_W, PAGE_H))
    pdf.setTitle(f"{score.title} — Partitura de Bateria")
    pdf.setAuthor("aa-drums")

    for idx, page_systems in enumerate(pages, start=1):
        painter = _PdfPainter(pdf, PAGE_W, PAGE_H)
        _paint_page(painter, score, page_systems, idx, total_pages, by_measure_voice)
        pdf.showPage()

    pdf.save()
    return out_path


def build_sheet_html(score: QuantizedScore) -> str:
    """Build a self-contained printable HTML document embedding all SVG pages."""
    pages_svg = render_pages_svg(score)
    safe_title = html.escape(score.title)
    pages_html = "\n".join(
        f'<section class="sheet-page">{svg}</section>' for svg in pages_svg
    )
    meta_line = (
        f"{score.sync_map.time_signature} • {int(round(score.sync_map.bpm_avg))} BPM • "
        f"{len(score.sync_map.measures)} compassos"
    )
    return f"""<!DOCTYPE html>
<html lang="pt-BR">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>{safe_title} — Partitura de Bateria</title>
  <style>
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      padding: 24px 16px 48px;
      background: #F3F4F6;
      color: #111827;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
    }}
    .toolbar {{
      max-width: 820px;
      margin: 0 auto 20px;
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 12px;
      padding: 12px 16px;
      background: #FFFFFF;
      border: 1px solid #E5E7EB;
      border-radius: 10px;
    }}
    .toolbar-title {{ font-weight: 600; font-size: 15px; }}
    .toolbar-meta {{ font-size: 13px; color: #6B7280; }}
    .btn {{
      border: none;
      background: #111827;
      color: #FFFFFF;
      padding: 8px 14px;
      border-radius: 8px;
      font-size: 13px;
      font-weight: 500;
      cursor: pointer;
    }}
    .btn:hover {{ background: #1F2937; }}
    .sheet-page {{
      max-width: 820px;
      margin: 0 auto 24px;
      background: #FFFFFF;
      border-radius: 8px;
      box-shadow: 0 2px 14px rgba(17, 24, 39, 0.08);
      overflow: hidden;
    }}
    .sheet-page svg {{
      display: block;
      width: 100%;
      height: auto;
    }}
    @media print {{
      body {{ background: #FFFFFF; padding: 0; }}
      .toolbar {{ display: none; }}
      .sheet-page {{
        max-width: none;
        margin: 0;
        border-radius: 0;
        box-shadow: none;
        page-break-after: always;
        break-after: page;
      }}
      .sheet-page:last-child {{
        page-break-after: auto;
        break-after: auto;
      }}
    }}
  </style>
</head>
<body>
  <div class="toolbar">
    <div>
      <div class="toolbar-title">{safe_title}</div>
      <div class="toolbar-meta">{meta_line}</div>
    </div>
    <button class="btn" onclick="window.print()">Imprimir / Salvar PDF</button>
  </div>
  {pages_html}
</body>
</html>
"""


def write_sheet_html(score: QuantizedScore, path: Path | str) -> Path:
    """Write a standalone printable HTML drum sheet to disk."""
    out_path = Path(path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(build_sheet_html(score), encoding="utf-8")
    return out_path
