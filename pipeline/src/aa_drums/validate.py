"""Sanity checks for a transcribed score: structure, playability and MusicXML integrity."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass

from aa_drums.models import DrumPiece, QuantizedHit, QuantizedScore

FOOT_PIECES = {DrumPiece.KICK}
HIHATS = {DrumPiece.HIHAT_CLOSED, DrumPiece.HIHAT_OPEN}
MAX_HAND_PIECES = 2
LOW_CONFIDENCE = 0.5


@dataclass(frozen=True)
class Issue:
    severity: str  # "error" (the sheet is wrong) or "warning" (worth a manual check)
    code: str
    message: str
    measure: int | None = None

    def as_dict(self) -> dict:
        return asdict(self)


def _strength(hit: QuantizedHit) -> float:
    return hit.velocity * hit.confidence


def enforce_playability(hits: list[QuantizedHit]) -> list[QuantizedHit]:
    """Drop the weakest detections that no drummer could play together.

    A slot holds at most one hi-hat articulation and two pieces played with the hands.
    """
    slots: dict[tuple[int, int], list[QuantizedHit]] = defaultdict(list)
    for hit in hits:
        slots[(hit.measure, hit.slot)].append(hit)

    kept: list[QuantizedHit] = []
    for group in slots.values():
        hands = 0
        has_hihat = False
        for hit in sorted(group, key=_strength, reverse=True):
            if hit.piece in FOOT_PIECES:
                kept.append(hit)
                continue
            if hands >= MAX_HAND_PIECES or (has_hihat and hit.piece in HIHATS):
                continue
            hands += 1
            has_hihat = has_hihat or hit.piece in HIHATS
            kept.append(hit)
    return sorted(kept, key=lambda h: (h.measure, h.slot, h.piece.value))


def validate_score(score: QuantizedScore) -> list[Issue]:
    issues: list[Issue] = []
    sync = score.sync_map
    measures = sync.measures

    if not measures:
        return [Issue("error", "no_measures", "A partitura não tem compassos.")]
    for i, m in enumerate(measures):
        if m.number != i + 1:
            issues.append(Issue("error", "numbering", "Numeração fora de ordem.", m.number))
        if len(m.beats) != m.numerator:
            issues.append(Issue("error", "beat_count", "Número de tempos errado.", m.number))
        if any(b >= c for b, c in zip(m.beats, m.beats[1:], strict=False)):
            issues.append(Issue("error", "beat_order", "Tempos fora de ordem.", m.number))
        if i and abs(m.start_sec - measures[i - 1].end_sec) > 0.002:
            issues.append(Issue("error", "gap", "Compasso não encosta no anterior.", m.number))

    seen: Counter = Counter()
    slot_hits: dict[tuple[int, int], set[DrumPiece]] = defaultdict(set)
    for hit in score.hits:
        if hit.measure > len(measures) or hit.slot >= score.slots_in(measures[hit.measure - 1]):
            issues.append(Issue("error", "out_of_range", "Nota fora do compasso.", hit.measure))
        seen[(hit.measure, hit.slot, hit.piece)] += 1
        slot_hits[(hit.measure, hit.slot)].add(hit.piece)
    for (measure, _, _), count in seen.items():
        if count > 1:
            issues.append(Issue("error", "duplicate", "Nota duplicada.", measure))
    for (measure, _), pieces in slot_hits.items():
        if len(pieces - FOOT_PIECES) > MAX_HAND_PIECES:
            issues.append(
                Issue("error", "too_many_hands", "Mais peças do que duas mãos tocam.", measure)
            )

    if not score.hits:
        issues.append(Issue("warning", "empty", "Nenhuma nota foi detectada."))
    if not 40 <= sync.bpm_avg <= 240:
        issues.append(Issue("warning", "tempo", f"Andamento incomum: {sync.bpm_avg} BPM."))
    by_measure: dict[int, list[float]] = defaultdict(list)
    for hit in score.hits:
        by_measure[hit.measure].append(hit.confidence)
    for measure, values in sorted(by_measure.items()):
        if sum(values) / len(values) < LOW_CONFIDENCE:
            issues.append(
                Issue("warning", "low_confidence", "Compasso com baixa confiança.", measure)
            )
    return issues


def validate_musicxml(xml_text: str, score: QuantizedScore) -> list[Issue]:
    """Check that every voice fills its measure exactly and that no note was lost."""
    # The input is the MusicXML this pipeline just wrote, never a user's file.
    try:
        root = ET.fromstring(xml_text.split("?>", 1)[-1].split(".dtd\">", 1)[-1].strip())  # nosec B314
    except ET.ParseError as exc:
        return [Issue("error", "xml", f"MusicXML malformado: {exc}")]

    issues: list[Issue] = []
    notes = 0
    slots = {m.number: score.slots_in(m) for m in score.sync_map.measures}
    for measure in root.iter("measure"):
        number = int(measure.get("number", "0"))
        totals: Counter = Counter()
        for note in measure.findall("note"):
            if note.find("grace") is not None:
                continue
            if note.find("rest") is None:
                notes += 1
            if note.find("chord") is None:
                totals[note.findtext("voice")] += int(note.findtext("duration", "0"))
        for voice, total in totals.items():
            if total != slots.get(number):
                issues.append(
                    Issue("error", "voice_length", f"Voz {voice} não fecha o compasso.", number)
                )
    if notes != len(score.hits):
        issues.append(Issue("error", "note_count", "O MusicXML perdeu ou duplicou notas."))
    return issues
