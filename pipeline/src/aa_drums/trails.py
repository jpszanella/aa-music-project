"""Practice trails: what to play next and how fast.

Everything here is a plain rule with a reason, so that a teacher can read it and disagree. The
numbers are starting points to be checked with real students, not measured facts.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field, replace
from typing import Any

from aa_drums.models import DrumPiece

LEVELS = ("beginner", "intermediate", "advanced")
STYLES = ("prog", "metal", "rock", "pop", "funk", "jazz", "brazilian")
RESULTS = ("clean", "almost", "not_yet")

START_AT = {"beginner": 0.6, "intermediate": 0.7, "advanced": 0.8}  # of the target tempo
CLEAN_TAKES = 2  # in a row, to move up
TEMPO_STEP = 5
SLOW_DOWN = 0.9
MIN_BPM = 30
MINUTES_PER_STEP = 5
REVIEW_AFTER_SEC = 7 * 24 * 3600
SONG_STEPS = 3  # hardest patterns of a song that get their own exercises

VOICE_OF = {
    DrumPiece.KICK.value: "kick",
    DrumPiece.SNARE.value: "snare",
    DrumPiece.HIHAT_CLOSED.value: "cymbal",
    DrumPiece.HIHAT_OPEN.value: "cymbal",
    DrumPiece.CRASH.value: "cymbal",
    DrumPiece.RIDE.value: "cymbal",
    DrumPiece.TOM_HIGH.value: "tom",
    DrumPiece.TOM_MID.value: "tom",
    DrumPiece.TOM_FLOOR.value: "tom",
}


@dataclass(frozen=True)
class Step:
    """One measure to loop until it is clean at `target` quarter notes per minute."""

    id: str
    title: str
    why: str
    meter: str
    slots: int
    voices: dict[str, list[int]]
    target: int
    groups: tuple[int, ...] | None = None  # how the pulses are felt, when not the usual way
    measure: int | None = None  # where it is in the song


@dataclass(frozen=True)
class Trail:
    id: str
    title: str
    about: str
    steps: tuple[Step, ...]
    styles: frozenset[str] = field(default_factory=frozenset)  # empty: good for everyone


def every(n: int, slots: int) -> list[int]:
    return list(range(0, slots, n))


def _step(
    id: str, title: str, why: str, meter: str, target: int, groups: tuple[int, ...] | None = None,
    **voices: list[int],
) -> Step:  # fmt: skip
    count, unit = map(int, meter.split("/"))
    return Step(id, title, why, meter, count * 16 // unit, voices, target, groups)


PULSE = Trail(
    "pulse",
    "Pulso firme",
    "O chão de tudo: mãos e pés juntos, no tempo.",
    (
        _step("rock-1", "Primeira batida", "Bumbo no 1 e no 3, caixa no 2 e no 4.", "4/4", 110,
              cymbal=every(2, 16), snare=[4, 12], kick=[0, 8]),
        _step("rock-2", "Bumbo dobrado", "O pé toca duas vezes seguidas e a mão não muda.", "4/4",
              110, cymbal=every(2, 16), snare=[4, 12], kick=[0, 8, 10]),
        _step("rock-3", "Bumbo fora do tempo", "O pé cai entre os toques do chimbal.", "4/4", 100,
              cymbal=every(2, 16), snare=[4, 12], kick=[0, 7, 10]),
        _step("rock-4", "Chimbal em semicolcheias", "Quatro toques por tempo, todos iguais.",
              "4/4", 90, cymbal=every(1, 16), snare=[4, 12], kick=[0, 8, 10]),
        _step("rock-5", "Tresillo no bumbo", "O pé toca 3 + 3 + 2 contra um pulso reto.", "4/4",
              110, cymbal=every(4, 16), snare=[4, 12], kick=[0, 6, 12]),
    ),
)  # fmt: skip

ODD = Trail(
    "odd",
    "Compassos ímpares",
    "Sentir 5, 7, 9 e 11 como grupos de 2 e 3, sem precisar contar tudo.",
    (
        _step("odd-54", "5/4 reto", "Um 4/4 com um tempo a mais no fim.", "5/4", 110,
              cymbal=every(2, 20), snare=[4, 12, 16], kick=[0, 8, 10]),
        _step("odd-78a", "7/8 em 2 + 2 + 3", "O último grupo é mais longo. Bumbo e caixa marcam.",
              "7/8", 120, (2, 2, 3), cymbal=every(2, 14), snare=[4], kick=[0, 8]),
        _step("odd-78b", "7/8 em 3 + 2 + 2", "O mesmo 7, com o grupo longo no começo.", "7/8", 120,
              (3, 2, 2), cymbal=every(2, 14), snare=[6], kick=[0, 10]),
        _step("odd-98", "9/8 em 2 + 2 + 2 + 3", "Nem sempre 9/8 é 3 + 3 + 3.", "9/8", 120,
              (2, 2, 2, 3), cymbal=every(2, 18), snare=[4, 12], kick=[0, 8, 14]),
        _step("odd-118", "11/8 em 3 + 3 + 3 + 2", "Três grupos iguais e um tropeço no fim.",
              "11/8", 120, (3, 3, 3, 2), cymbal=every(2, 22), snare=[6, 18], kick=[0, 12]),
        _step("odd-78c", "7/8 em semicolcheias", "O chimbal corre e os apoios ficam no lugar.",
              "7/8", 95, (2, 2, 3), cymbal=every(1, 14), snare=[4, 12], kick=[0, 8, 10]),
    ),
)  # fmt: skip

FEET = Trail(
    "feet",
    "Pés rápidos",
    "Do bumbo simples ao pedal duplo, sempre relaxado.",
    (
        _step("feet-1", "Bumbo em colcheias", "Dois toques por tempo, com o mesmo volume.", "4/4",
              140, cymbal=every(4, 16), snare=[4, 12], kick=every(2, 16)),
        _step("feet-2", "Galope", "Um toque longo e dois curtos: a levada clássica do metal.",
              "4/4", 130, cymbal=every(4, 16), snare=[4, 12],
              kick=[0, 2, 3, 4, 6, 7, 8, 10, 11, 12, 14, 15]),
        _step("feet-3", "Rajadas de quatro", "Meio compasso correndo, meio descansando.", "4/4",
              130, cymbal=every(4, 16), snare=[4, 12], kick=[0, 1, 2, 3, 8, 9, 10, 11]),
        _step("feet-4", "Pedal duplo contínuo", "Dezesseis toques iguais. Pare se travar a perna.",
              "4/4", 140, cymbal=every(4, 16), snare=[4, 12], kick=every(1, 16)),
    ),
    frozenset({"prog", "metal"}),
)  # fmt: skip

PROG = Trail(
    "prog",
    "Metal progressivo",
    "Compasso quebrado, pedal duplo e figuras que atravessam o pulso.",
    (
        _step("prog-1", "Riff em 3 + 3 + 3 + 3 + 4", "O bumbo segue o riff e o prato segura o 4/4.",
              "4/4", 110, cymbal=every(4, 16), snare=[8], kick=[0, 3, 6, 9, 12]),
        _step("prog-2", "7/8 com galope", "O apoio em 2 + 2 + 3 agora com o pé dobrando.", "7/8",
              110, (2, 2, 3), cymbal=every(2, 14), snare=[4, 12], kick=[0, 2, 3, 8, 10, 11]),
        _step("prog-3", "7/4 meio tempo", "Caixa espaçada e bumbo sincopado: peso sem pressa.",
              "7/4", 100, cymbal=every(4, 28), snare=[8, 24], kick=[0, 3, 6, 14, 16, 19]),
        _step("prog-4", "Cinco contra quatro", "Cinco bumbos quase iguais dentro de um 4/4.",
              "4/4", 110, cymbal=every(4, 16), snare=[4, 12], kick=[0, 3, 6, 10, 13]),
        _step("prog-5", "9/8 com pedal duplo", "Pedal corrido nos três primeiros grupos.", "9/8",
              105, (2, 2, 2, 3), cymbal=every(2, 18), snare=[4, 12],
              kick=[*range(12), 14, 16]),
        _step("prog-6", "13/8 em 3 + 3 + 3 + 2 + 2", "Um compasso longo, contado só pelos apoios.",
              "13/8", 120, (3, 3, 3, 2, 2), cymbal=every(2, 26), snare=[6, 18], kick=[0, 12, 22]),
    ),
    frozenset({"prog"}),
)  # fmt: skip

TRAILS = (PULSE, ODD, FEET, PROG)

# Which trail comes first. Those tied to a style only show up for people who like it.
ORDER = {
    "beginner": ("pulse", "odd", "feet", "prog"),
    "intermediate": ("odd", "feet", "prog", "pulse"),
    "advanced": ("prog", "odd", "feet", "pulse"),
}


# Difficulty of a measure


def to_voices(hits: dict[str, list[int]]) -> dict[str, list[int]]:
    voices: dict[str, set[int]] = {}
    for piece, slots in hits.items():
        voices.setdefault(VOICE_OF[piece], set()).update(slots)
    return {voice: sorted(slots) for voice, slots in voices.items()}


def fastest_rate(slots: list[int], total: int, seconds: float) -> float:
    """Strokes per second in the closest pair of strokes of a looped measure."""
    if len(slots) < 2:
        return 0.0
    gaps = [(b - a) % total for a, b in zip(slots, slots[1:] + slots[:1], strict=True)]
    return total / (min(gaps) * seconds)


def difficulty(
    voices: dict[str, list[int]], slots: int, seconds: float, meter: str
) -> tuple[int, list[str]]:
    """1 (easy) to 5, and the reasons in words."""
    points, reasons = 1.0, []
    notes = sum(map(len, voices.values()))
    density = notes / seconds
    if density >= 6:
        points += 1 if density < 10 else 2
        reasons.append(f"{density:.0f} notas por segundo")
    kick = fastest_rate(voices.get("kick", []), slots, seconds)
    if kick >= 5:
        points += 1 if kick < 8 else 2
        reasons.append("bumbo muito rápido" if kick >= 8 else "bumbo rápido")
    count, unit = map(int, meter.split("/"))
    if (count % 2 and count != 3) and not (unit == 8 and count % 3 == 0):
        points += 1
        reasons.append(f"compasso {meter}")
    cymbals, kicks = set(voices.get("cymbal", [])), voices.get("kick", [])
    if cymbals and sum(slot not in cymbals for slot in kicks) >= 2:
        points += 0.5
        reasons.append("bumbo entre os toques do prato")
    if len(voices.get("tom", [])) >= 3:
        points += 0.5
        reasons.append("virada nos tons")
    return min(5, int(points)), reasons


_BASE_NAMES = {
    frozenset({"kick", "snare"}): "Só bumbo e caixa",
    frozenset({"kick"}): "Só o bumbo",
    frozenset({"snare"}): "Só a caixa",
}


def _pattern_id(meter: str, slots: int, voices: dict[str, list[int]]) -> str:
    """The same measure keeps its id when the song is transcribed again."""
    text = json.dumps([meter, slots, voices], sort_keys=True)
    return hashlib.sha256(text.encode()).hexdigest()[:8]


def song_trail(job_id: str, title: str, sync_map: dict, rhythm: list[dict]) -> Trail:
    """Exercises from the hardest measures of a song, each first without the hands on cymbals."""
    bars = {bar["number"]: bar for bar in sync_map["measures"]}
    patterns: dict[str, dict[str, Any]] = {}
    for shape in rhythm:
        voices = to_voices(shape["hits"])
        if sum(map(len, voices.values())) < 3:
            continue
        bar = bars[shape["measure"]]
        seconds = bar["end_sec"] - bar["start_sec"]
        meter = f"{bar['numerator']}/{bar['denominator']}"
        key = _pattern_id(meter, shape["slots"], voices)
        level, reasons = difficulty(voices, shape["slots"], seconds, meter)
        found = patterns.setdefault(
            key,
            {"voices": voices, "slots": shape["slots"], "meter": meter, "level": level,
             "reasons": reasons, "measure": shape["measure"], "times": 0,
             "bpm": round(bar["numerator"] * 4 / bar["denominator"] * 60 / seconds)},
        )  # fmt: skip
        found["times"] += 1

    # Hardest first to choose, easiest first to practise. What repeats matters more.
    chosen = sorted(patterns.items(), key=lambda p: (-p[1]["level"], -p[1]["times"]))[:SONG_STEPS]
    steps = []
    for key, found in sorted(chosen, key=lambda p: (p[1]["level"], p[1]["measure"])):
        where = f"compasso {found['measure']}"
        often = f"Aparece {found['times']} vezes. " if found["times"] > 1 else ""
        reasons = ", ".join(found["reasons"]) or "a base da música"
        full = Step(
            id=key,
            title=f"Tudo junto, {where}",
            why=f"{often}O que pega aqui: {reasons}.",
            meter=found["meter"],
            slots=found["slots"],
            voices=found["voices"],
            target=max(MIN_BPM, found["bpm"]),
            measure=found["measure"],
        )
        base = {v: s for v, s in found["voices"].items() if v in ("kick", "snare")}
        if len(found["voices"]) > len(base) and sum(map(len, base.values())) >= 2:
            steps.append(
                replace(
                    full,
                    id=f"{key}-base",
                    title=f"{_BASE_NAMES[frozenset(base)]}, {where}",
                    why="Primeiro o esqueleto, sem os pratos.",
                    voices=base,
                )
            )
        steps.append(full)
    return Trail(f"song-{job_id}", title, "Os trechos mais difíceis da música.", tuple(steps))


# Progress


def step_state(step: Step, level: str, log: list[dict]) -> dict[str, Any]:
    """Tempo to play now, from what the person said about each take so far."""
    start = max(MIN_BPM, round(step.target * START_AT[level] / TEMPO_STEP) * TEMPO_STEP)
    bpm, streak, done, last = min(start, step.target), 0, False, None
    for take in log:
        last = take["at"]
        if take["result"] == "clean" and take["bpm"] >= bpm:
            streak = streak + 1 if take["bpm"] == bpm else 1
            bpm = min(take["bpm"], step.target)
            if streak >= CLEAN_TAKES:
                if bpm >= step.target:
                    done = True
                else:
                    bpm, streak = min(step.target, bpm + TEMPO_STEP), 0
        elif take["result"] == "almost":
            streak = 0
        elif take["result"] == "not_yet":
            bpm, streak = max(MIN_BPM, round(min(bpm, take["bpm"]) * SLOW_DOWN)), 0
    return {"bpm": bpm, "streak": streak, "done": done, "last": last, "takes": len(log)}


def trails_for(profile: dict[str, Any]) -> list[Trail]:
    """The trails of a person, most useful first."""
    styles = set(profile.get("styles", []))
    known = {trail.id: trail for trail in TRAILS}
    order = [known[name] for name in ORDER[profile.get("level", "beginner")]]
    return [trail for trail in order if not trail.styles or trail.styles & styles]


def plan(
    profile: dict[str, Any], songs: list[Trail], log: list[dict], now: float
) -> dict[str, Any]:
    """Every trail with its progress, and what to practise today."""
    level = profile.get("level", "beginner")
    takes: dict[tuple[str, str], list[dict]] = {}
    for take in log:
        takes.setdefault((take["trail"], take["step"]), []).append(take)

    trails = []
    for trail in songs + trails_for(profile):
        steps = []
        for step in trail.steps:
            state = step_state(step, level, takes.get((trail.id, step.id), []))
            steps.append(
                {
                    "trail": trail.id, "id": step.id, "title": step.title, "why": step.why,
                    "meter": step.meter, "slots": step.slots, "voices": step.voices,
                    "groups": step.groups, "target": step.target, "measure": step.measure,
                } | state
            )  # fmt: skip
        trails.append(
            {"id": trail.id, "title": trail.title, "about": trail.about, "steps": steps,
             "done": sum(step["done"] for step in steps)}
        )  # fmt: skip

    # Today: the next open step of each trail, then one thing to refresh, within the time available.
    room = max(1, int(profile.get("minutes", 20)) // MINUTES_PER_STEP)
    today = []
    for trail in trails:
        following = next((step for step in trail["steps"] if not step["done"]), None)
        if following:
            today.append(following | {"reason": f"Próximo passo de {trail['title']}"})
    stale = [
        step
        for trail in trails
        for step in trail["steps"]
        if step["done"] and now - step["last"] > REVIEW_AFTER_SEC
    ]
    if stale:
        oldest = min(stale, key=lambda step: step["last"])
        today = today[: max(1, room - 1)] + [oldest | {"reason": "Faz tempo que você não toca"}]
    return {"today": today[:room], "trails": trails}
