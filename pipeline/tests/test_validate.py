"""Score validation, playability cleanup and ASCII tab export."""

from __future__ import annotations

import random

from aa_drums.engrave import build_musicxml
from aa_drums.models import DrumPiece, MeasureSync, QuantizedHit, QuantizedScore, SyncMap
from aa_drums.tab import build_tab
from aa_drums.validate import enforce_playability, validate_musicxml, validate_score


def _score(hits: list[tuple[int, int, DrumPiece]], bars: int = 2, sub: int = 4) -> QuantizedScore:
    measures = [
        MeasureSync(number=i + 1, start_sec=2.0 * i, end_sec=2.0 * i + 2,
                    beats=[2.0 * i + 0.5 * b for b in range(4)])
        for i in range(bars)
    ]
    return QuantizedScore(
        title="T",
        subdivisions_per_beat=sub,
        sync_map=SyncMap(bpm_avg=120, duration_sec=2.0 * bars, measures=measures),
        hits=[QuantizedHit(measure=m, slot=s, piece=p, original_time_sec=0) for m, s, p in hits],
    )


def _codes(issues) -> set[str]:
    return {i.code for i in issues}


def test_clean_score_has_no_issues() -> None:
    score = _score([(1, 0, DrumPiece.KICK), (1, 4, DrumPiece.SNARE)])

    assert validate_score(score) == []
    assert validate_musicxml(build_musicxml(score), score) == []


def test_three_hand_pieces_are_reported_then_cleaned_up() -> None:
    pieces = [DrumPiece.SNARE, DrumPiece.RIDE, DrumPiece.TOM_HIGH, DrumPiece.KICK]
    score = _score([(1, 0, p) for p in pieces])

    assert "too_many_hands" in _codes(validate_score(score))
    cleaned = enforce_playability(score.hits)
    assert len(cleaned) == 3 and DrumPiece.KICK in {h.piece for h in cleaned}


def test_only_one_hihat_articulation_survives() -> None:
    score = _score([(1, 0, DrumPiece.HIHAT_OPEN), (1, 0, DrumPiece.HIHAT_CLOSED)])

    assert len(enforce_playability(score.hits)) == 1


def test_lost_note_is_detected() -> None:
    score = _score([(1, 0, DrumPiece.KICK)])
    longer = _score([(1, 0, DrumPiece.KICK), (1, 4, DrumPiece.SNARE)])

    assert "note_count" in _codes(validate_musicxml(build_musicxml(score), longer))


def test_random_scores_always_produce_valid_musicxml() -> None:
    for seed in range(200):
        rng = random.Random(seed)
        sub = rng.choice([2, 4])
        keys = {
            (rng.randint(1, 3), rng.randrange(4 * sub), rng.choice(list(DrumPiece)))
            for _ in range(rng.randint(0, 40))
        }
        score = _score(sorted(keys), bars=3, sub=sub)

        assert validate_musicxml(build_musicxml(score), score) == [], seed


def test_tab_places_each_hit_on_its_row_and_slot() -> None:
    tab = build_tab(_score([(1, 0, DrumPiece.KICK), (1, 4, DrumPiece.SNARE),
                            (2, 2, DrumPiece.HIHAT_OPEN)]))
    rows = {line[:2]: line[3:] for line in tab.splitlines() if line[2:4] == " |"}

    assert rows["BD"] == "|o---------------|----------------|"
    assert rows["SD"] == "|----o-----------|----------------|"
    assert rows["HH"] == "|----------------|--o-------------|"
    assert "CC" not in rows
