"""Measure transcription accuracy against annotated recordings (audio + MIDI pairs)."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

import mido
import numpy as np

from aa_drums.audio import load_audio
from aa_drums.models import DrumHit, DrumPiece
from aa_drums.transcribe import DrumTranscriber

# General MIDI plus the extra notes used by Roland kits (Groove MIDI Dataset).
# Pedal hi-hat (44) is left out: it is not notated by this project.
GM_TO_PIECE: dict[int, DrumPiece] = {
    35: DrumPiece.KICK,
    36: DrumPiece.KICK,
    37: DrumPiece.SNARE,
    38: DrumPiece.SNARE,
    40: DrumPiece.SNARE,
    22: DrumPiece.HIHAT_CLOSED,
    42: DrumPiece.HIHAT_CLOSED,
    26: DrumPiece.HIHAT_OPEN,
    46: DrumPiece.HIHAT_OPEN,
    48: DrumPiece.TOM_HIGH,
    50: DrumPiece.TOM_HIGH,
    45: DrumPiece.TOM_MID,
    47: DrumPiece.TOM_MID,
    43: DrumPiece.TOM_FLOOR,
    58: DrumPiece.TOM_FLOOR,
    49: DrumPiece.CRASH,
    52: DrumPiece.CRASH,
    55: DrumPiece.CRASH,
    57: DrumPiece.CRASH,
    51: DrumPiece.RIDE,
    53: DrumPiece.RIDE,
    59: DrumPiece.RIDE,
}

# Coarse classes: which instrument was hit, ignoring open/closed and tom height.
FAMILY: dict[DrumPiece, str] = {
    DrumPiece.KICK: "kick",
    DrumPiece.SNARE: "snare",
    DrumPiece.HIHAT_CLOSED: "hihat",
    DrumPiece.HIHAT_OPEN: "hihat",
    DrumPiece.TOM_HIGH: "tom",
    DrumPiece.TOM_MID: "tom",
    DrumPiece.TOM_FLOOR: "tom",
    DrumPiece.CRASH: "cymbal",
    DrumPiece.RIDE: "cymbal",
}

TOLERANCE_SEC = 0.05


@dataclass
class Score:
    """Accumulated true positives, false positives and false negatives per class."""

    tp: Counter = field(default_factory=Counter)
    fp: Counter = field(default_factory=Counter)
    fn: Counter = field(default_factory=Counter)

    def add(self, truth: dict[str, list[float]], found: dict[str, list[float]]) -> None:
        for name in set(truth) | set(found):
            matched = match_count(truth.get(name, []), found.get(name, []))
            self.tp[name] += matched
            self.fp[name] += len(found.get(name, [])) - matched
            self.fn[name] += len(truth.get(name, [])) - matched

    def f1(self, name: str | None = None) -> float:
        names = [name] if name else list(set(self.tp) | set(self.fp) | set(self.fn))
        tp = sum(self.tp[n] for n in names)
        errors = sum(self.fp[n] + self.fn[n] for n in names)
        return 2 * tp / (2 * tp + errors) if tp or errors else 0.0

    def as_dict(self) -> dict[str, float]:
        names = sorted(set(self.tp) | set(self.fn))
        return {"overall": round(self.f1(), 4)} | {n: round(self.f1(n), 4) for n in names}


def match_count(truth: list[float], found: list[float], tolerance: float = TOLERANCE_SEC) -> int:
    """Largest number of one-to-one (truth, found) pairs closer than `tolerance`."""
    truth, found = sorted(truth), sorted(found)
    i = j = matched = 0
    while i < len(truth) and j < len(found):
        if abs(truth[i] - found[j]) <= tolerance:
            matched += 1
            i += 1
            j += 1
        elif found[j] < truth[i]:
            j += 1
        else:
            i += 1
    return matched


def read_midi_hits(path: Path | str) -> list[DrumHit]:
    """Return the notated drum hits of a MIDI file with their times in seconds."""
    now = 0.0
    hits = []
    for msg in mido.MidiFile(path):
        now += msg.time
        if msg.type == "note_on" and msg.velocity > 0 and msg.note in GM_TO_PIECE:
            hits.append(
                DrumHit(time_sec=now, piece=GM_TO_PIECE[msg.note], velocity=msg.velocity / 127)
            )
    return hits


def group_times(hits: list[DrumHit], coarse: bool) -> dict[str, list[float]]:
    grouped: dict[str, set[float]] = {}
    for hit in hits:
        name = FAMILY[hit.piece] if coarse else hit.piece.value
        grouped.setdefault(name, set()).add(round(hit.time_sec, 4))
    # Two notes of the same class closer than the tolerance are one notated event.
    merged: dict[str, list[float]] = {}
    for name, times in grouped.items():
        kept: list[float] = []
        for t in sorted(times):
            if not kept or t - kept[-1] > TOLERANCE_SEC:
                kept.append(t)
        merged[name] = kept
    return merged


def evaluate_directory(folder: Path | str, transcriber: DrumTranscriber) -> dict:
    """Score `transcriber` on every `name.wav` + `name.mid` pair in `folder`."""
    pairs = [(w, w.with_suffix(".mid")) for w in sorted(Path(folder).glob("*.wav"))]
    pairs = [(wav, mid) for wav, mid in pairs if mid.is_file()]
    if not pairs:
        raise ValueError(f"No .wav/.mid pairs found in {folder}")

    fine, coarse = Score(), Score()
    per_track = []
    for wav, mid in pairs:
        audio, sr = load_audio(wav, mono=True)
        truth = read_midi_hits(mid)
        found = transcriber.transcribe(np.asarray(audio), sr)
        track = Score()
        track.add(group_times(truth, True), group_times(found, True))
        per_track.append(track.f1())
        coarse.add(group_times(truth, True), group_times(found, True))
        fine.add(group_times(truth, False), group_times(found, False))

    return {
        "tracks": len(pairs),
        "by_instrument": coarse.as_dict(),
        "by_piece": fine.as_dict(),
        "median_track_f1": round(float(np.median(per_track)), 4),
    }
