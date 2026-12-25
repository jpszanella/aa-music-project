"""Choose, half beat by half beat, the rhythmic grid that explains the onsets.

The fine grid has 24 slots per quarter note, which holds 16ths (every 6), 32nds (every 3),
16th triplets (every 4) and 8th triplets (every 8). Straight 16ths are assumed unless the
timing clearly asks for something else: human playing is never exact.
"""

from __future__ import annotations

import numpy as np

FINE = 24  # slots per quarter note
HALF = FINE // 2

# User-facing grid choices: 8ths, 16ths, or "32" for the fine grid with 32nds and triplets.
GRIDS = {8: 2, 16: 4, 32: FINE}


def grid_slots(choice: int) -> int:
    """Grid slots per quarter note for a user-facing choice."""
    return GRIDS[choice]


SIGMA_SEC = 0.015  # usual timing spread of a good drummer
_STRAIGHT = 6
# step -> extra cost of claiming that grid for a half beat (or a whole beat for 8th triplets)
_HALF_STEPS = {_STRAIGHT: 0.0, 3: 8.0, 4: 6.0}
_BEAT_TRIPLET_COST = 2.5


def _cost(offsets: np.ndarray, step: int, slot_sec: float) -> tuple[float, np.ndarray]:
    snapped = np.round(offsets / step) * step
    error = (offsets - snapped) * slot_sec / SIGMA_SEC
    cost = float(np.sum(np.minimum(error**2, 25.0)))
    # Two different onsets landing on one slot means the grid is too coarse.
    distinct = np.diff(offsets) * slot_sec > 0.04
    cost += 25.0 * float(np.sum(distinct & (np.diff(snapped) == 0)))
    return cost, snapped


def grid_offset(positions: np.ndarray) -> float:
    """How far (in fine slots) the drummer or the beat tracker sits from the 8th-note grid.

    Only onsets close to an 8th vote: triplets and 32nds are at least 3 slots away.
    """
    deviation = positions - np.round(positions / HALF) * HALF
    near = deviation[np.abs(deviation) <= 2.0]
    return float(np.median(near)) if near.size >= 3 else 0.0


def snap_to_grid(positions: np.ndarray, slot_sec: np.ndarray) -> np.ndarray:
    """Snap sorted onset `positions` (fine slots from the start of a measure) to grid slots.

    `slot_sec` gives the duration of one slot at each onset.
    """
    snapped = np.round(positions / _STRAIGHT) * _STRAIGHT
    # Half a 32nd of slack, so that an early onset belongs to the beat it anticipates.
    beat_of = np.floor((positions + 1.5) / FINE).astype(int)
    for beat in np.unique(beat_of):
        in_beat = np.flatnonzero(beat_of == beat)
        offsets = positions[in_beat] - beat * FINE
        seconds = float(slot_sec[in_beat[0]])

        halves_cost, halves = 0.0, np.zeros(len(in_beat))
        half_of = np.floor((offsets + 1.5) / HALF).astype(int)
        for half in np.unique(half_of):
            mask = half_of == half
            local = offsets[mask] - half * HALF
            options = []
            for step, penalty in _HALF_STEPS.items():
                cost, grid = _cost(local, step, seconds)
                options.append((cost + penalty, step != _STRAIGHT, grid))
            cost, _, grid = min(options, key=lambda option: option[:2])
            halves_cost += cost
            halves[mask] = grid + half * HALF

        triplet_cost, triplets = _cost(offsets, 8, seconds)
        best = triplets if triplet_cost + _BEAT_TRIPLET_COST < halves_cost else halves
        snapped[in_beat] = best + beat * FINE
    return snapped.astype(int)
