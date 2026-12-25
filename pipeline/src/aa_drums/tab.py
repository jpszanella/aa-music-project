"""Plain-text drum tab, the format drummers share online."""

from __future__ import annotations

from math import gcd
from pathlib import Path

from aa_drums.models import DrumPiece, MeasureSync, QuantizedScore

# Top to bottom, as in common drum tabs. Each row merges the pieces written on it.
_ROWS: list[tuple[str, dict[DrumPiece, str]]] = [
    ("CC", {DrumPiece.CRASH: "X"}),
    ("RD", {DrumPiece.RIDE: "x"}),
    ("HH", {DrumPiece.HIHAT_CLOSED: "x", DrumPiece.HIHAT_OPEN: "o"}),
    ("T1", {DrumPiece.TOM_HIGH: "o"}),
    ("T2", {DrumPiece.TOM_MID: "o"}),
    ("SD", {DrumPiece.SNARE: "o"}),
    ("FT", {DrumPiece.TOM_FLOOR: "o"}),
    ("BD", {DrumPiece.KICK: "o"}),
]
_MEASURES_PER_LINE = 4


def build_tab(score: QuantizedScore) -> str:
    per_quarter = score.subdivisions_per_beat
    marks = {(h.measure, h.slot, h.piece): h for h in score.hits}
    used = [(name, symbols) for name, symbols in _ROWS
            if any(h.piece in symbols for h in score.hits)]

    sixteenth = max(1, per_quarter // 4)

    def step_of(measure: MeasureSync) -> int:
        """Slots per character: 16ths, or finer only where a measure needs it."""
        used_slots = [h.slot for h in score.hits if h.measure == measure.number]
        return gcd(sixteenth, *used_slots)

    def count(measure: MeasureSync, step: int) -> str:
        beat = per_quarter * 4 // measure.denominator  # slots per written beat
        chars = []
        for slot in range(0, score.slots_in(measure), step):
            if slot % beat == 0:
                chars.append(str((slot // beat + 1) % 10))
            elif step == sixteenth and per_quarter >= 2:
                sixteenths = slot * 4 // per_quarter % 4 if per_quarter >= 4 else 2
                chars.append({1: "e", 2: "&", 3: "a"}.get(sixteenths, "&"))
            else:
                chars.append("&" if slot % per_quarter == per_quarter // 2 else ".")
        return "".join(chars)

    sync = score.sync_map
    lines = [
        score.title,
        f"{sync.time_signature} | {sync.bpm_avg:.0f} BPM | "
        "x = prato/chimbal, X = crash, o = tambor ou chimbal aberto, f = flam",
        "",
    ]
    measures = sync.measures
    meter = None
    for start in range(0, len(measures), _MEASURES_PER_LINE):
        group = measures[start : start + _MEASURES_PER_LINE]
        labels = []
        steps = {m.number: step_of(m) for m in group}
        for m in group:
            label = str(m.number)
            if (m.numerator, m.denominator) != meter:
                meter = (m.numerator, m.denominator)
                label += f" [{m.numerator}/{m.denominator}]"
            labels.append(f"|{label:<{score.slots_in(m) // steps[m.number]}}")
        lines.append("   " + "".join(labels) + "|")
        for name, symbols in used:
            cells = []
            for m in group:
                row = "".join(
                    next(
                        (
                            "f" if marks[(m.number, s, p)].flam else c
                            for p, c in symbols.items()
                            if (m.number, s, p) in marks
                        ),
                        "-",
                    )
                    for s in range(0, score.slots_in(m), steps[m.number])
                )
                cells.append(f"|{row}")
            lines.append(f"{name} " + "".join(cells) + "|")
        lines.append("   " + "".join(f" {count(m, steps[m.number])}" for m in group))
        lines.append("")
    return "\n".join(lines)


def write_tab(score: QuantizedScore, path: Path | str) -> Path:
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(build_tab(score), encoding="utf-8")
    return out
