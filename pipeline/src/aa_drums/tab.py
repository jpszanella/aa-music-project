"""Plain-text drum tab, the format drummers share online."""

from __future__ import annotations

from pathlib import Path

from aa_drums.models import DrumPiece, QuantizedScore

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
    per_beat = score.subdivisions_per_beat
    slots = score.slots_per_measure
    marks = {(h.measure, h.slot, h.piece): h for h in score.hits}
    used = [(name, symbols) for name, symbols in _ROWS
            if any(h.piece in symbols for h in score.hits)]
    syllables = ["", "e", "&", "a"] if per_beat == 4 else ["", "&"]
    count = "".join(
        syllables[s % per_beat] or str(s // per_beat % 10 + 1) for s in range(slots)
    )

    sync = score.sync_map
    lines = [
        score.title,
        f"{sync.time_signature} | {sync.bpm_avg:.0f} BPM | "
        "x = prato/chimbal, X = crash, o = tambor ou chimbal aberto",
        "",
    ]
    numbers = [m.number for m in sync.measures]
    for start in range(0, len(numbers), _MEASURES_PER_LINE):
        group = numbers[start : start + _MEASURES_PER_LINE]
        lines.append("   " + "".join(f"|{m:<{slots}}" for m in group) + "|")
        for name, symbols in used:
            cells = []
            for measure in group:
                row = "".join(
                    next((c for p, c in symbols.items() if (measure, s, p) in marks), "-")
                    for s in range(slots)
                )
                cells.append(f"|{row}")
            lines.append(f"{name} " + "".join(cells) + "|")
        lines.append("   " + "".join(f" {count}" for _ in group))
        lines.append("")
    return "\n".join(lines)


def write_tab(score: QuantizedScore, path: Path | str) -> Path:
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(build_tab(score), encoding="utf-8")
    return out
