from __future__ import annotations

import pytest

from aa_drums import trails
from aa_drums.trails import TRAILS, difficulty, plan, song_trail, step_state

STEP = TRAILS[0].steps[0]
PROG = {"level": "beginner", "styles": ["prog"], "minutes": 60}


def takes(*results: tuple[int, str]) -> list[dict]:
    return [{"bpm": bpm, "result": result, "at": i} for i, (bpm, result) in enumerate(results)]


@pytest.mark.parametrize("step", [s for t in TRAILS for s in t.steps], ids=lambda s: s.id)
def test_exercises_are_well_formed(step: trails.Step) -> None:
    count, unit = map(int, step.meter.split("/"))
    assert step.slots == count * 16 // unit
    for slots in step.voices.values():
        assert slots == sorted(set(slots)) and slots[0] >= 0 and slots[-1] < step.slots
    if step.groups:
        assert sum(step.groups) == count
    assert step.voices["kick"][0] == 0


def test_two_clean_takes_in_a_row_raise_the_tempo() -> None:
    start = step_state(STEP, "beginner", [])["bpm"]
    assert start == 65  # 60% of 110, to the nearest 5
    assert step_state(STEP, "beginner", takes((start, "clean")))["bpm"] == start
    assert step_state(STEP, "beginner", takes((start, "clean"), (start, "clean")))["bpm"] == 70
    mixed = takes((start, "clean"), (start, "almost"), (start, "clean"))
    assert step_state(STEP, "beginner", mixed)["bpm"] == start


def test_a_bad_take_slows_down_and_a_slow_one_does_not_count() -> None:
    assert step_state(STEP, "beginner", takes((65, "not_yet")))["bpm"] == 58
    slow = step_state(STEP, "beginner", takes((50, "clean"), (50, "clean")))
    assert (slow["bpm"], slow["streak"]) == (65, 0)


def test_step_is_done_at_the_target() -> None:
    log = takes((110, "clean"))
    assert not step_state(STEP, "beginner", log)["done"]
    assert step_state(STEP, "beginner", log * 2)["done"]
    assert step_state(STEP, "beginner", takes((200, "clean"), (110, "clean")))["bpm"] == 110


def test_every_step_can_be_finished_by_following_the_suggestion() -> None:
    for trail in TRAILS:
        for step in trail.steps:
            log: list[dict] = []
            while not (state := step_state(step, "beginner", log))["done"]:
                log += takes((state["bpm"], "clean"))
                assert len(log) < 60, step.id


def test_profile_decides_order_and_amount() -> None:
    ids = [trail["id"] for trail in plan(PROG, [], [], 0)["trails"]]
    assert ids == ["pulse", "odd", "feet", "prog"]
    assert plan(PROG | {"level": "advanced"}, [], [], 0)["trails"][0]["id"] == "prog"
    jazz = plan({"level": "beginner", "styles": ["jazz"], "minutes": 10}, [], [], 0)
    assert [trail["id"] for trail in jazz["trails"]] == ["pulse", "odd"]
    assert len(plan(PROG | {"minutes": 5}, [], [], 0)["today"]) == 1


def test_finished_exercise_comes_back_after_a_week() -> None:
    log = [t | {"trail": "pulse", "step": STEP.id} for t in takes((110, "clean"), (110, "clean"))]
    fresh = plan(PROG, [], log, 3600)["today"]
    assert fresh[0]["id"] == "rock-2"
    assert plan(PROG, [], log, 8 * 24 * 3600)["today"][-1]["id"] == STEP.id


def test_difficulty_explains_itself() -> None:
    easy, _ = difficulty({"kick": [0, 8], "snare": [4, 12]}, 16, 2.4, "4/4")
    voices = {"kick": list(range(14)), "snare": [4], "cymbal": [0, 4, 8, 12]}
    hard, reasons = difficulty(voices, 14, 1.4, "7/8")
    assert easy == 1 and hard == 5
    assert "compasso 7/8" in reasons and "bumbo muito rápido" in reasons
    assert not difficulty({"kick": [0]}, 12, 1.5, "6/8")[1]


def test_song_trail_takes_the_hardest_measures_and_starts_without_cymbals() -> None:
    plain = {"kick": [0, 8], "snare": [4, 12], "hihat_closed": [0, 4, 8, 12]}
    fast = plain | {"kick": list(range(16))}
    rhythm = [{"measure": n, "slots": 16, "hits": plain} for n in (1, 2, 3)]
    rhythm += [{"measure": 4, "slots": 16, "hits": fast}, {"measure": 5, "slots": 16, "hits": {}}]
    bars = [
        {
            "number": n,
            "start_sec": 2.0 * n,
            "end_sec": 2.0 * n + 2,
            "numerator": 4,
            "denominator": 4,
        }
        for n in range(1, 6)
    ]
    steps = song_trail("abc", "Riff", {"measures": bars}, rhythm).steps
    assert [step.measure for step in steps] == [1, 1, 4, 4]
    assert [set(step.voices) for step in steps[:2]] == [
        {"kick", "snare"},
        {"kick", "snare", "cymbal"},
    ]
    assert steps[0].title == "Só bumbo e caixa, compasso 1"
    assert steps[-1].target == 120
    assert "Aparece 3 vezes" in steps[1].why and "bumbo muito rápido" in steps[-1].why
