"""Odd and changing time signatures (7/8, 5/4, 7/8 verses with 4/4 choruses...).

The default 4/4 path tracks quarter-note beats. Here the grid is built from the smallest
pulse (eighth or quarter) and grouped into bars of any length, either from a meter map given
by the user or by looking for the bar lengths that make the drum pattern repeat.
"""

from __future__ import annotations

import re
from collections import Counter

import librosa
import numpy as np

from aa_drums.models import MeasureSync, SyncMap

_SPEC = re.compile(r"^(\d{1,2})/(4|8)(?:x(\d{1,3}))?$")
_CANDIDATES = {5: (5, 8), 6: (3, 4), 7: (7, 8), 8: (4, 4), 9: (9, 8), 10: (5, 4)}  # in eighths
_SR = 44_100


def parse_meter(spec: str) -> list[tuple[int, int]]:
    """`"7/8x16,4/4x2"` -> one `(numerator, denominator)` per bar; the last one repeats."""
    bars: list[tuple[int, int]] = []
    for part in spec.lower().replace(" ", "").split(","):
        match = _SPEC.match(part)
        if not match or not 2 <= int(match[1]) <= 15 or match[3] == "0":
            raise ValueError(
                f"Compasso inválido: '{part}'. Use, por exemplo, 7/8 ou 7/8x16,4/4x2 "
                "(denominador 4 ou 8)."
            )
        bars += [(int(match[1]), int(match[2]))] * int(match[3] or 1)
        if len(bars) > 2000:
            raise ValueError("Mapa de compassos longo demais.")
    return bars


def parse_auto(meter: str) -> tuple[int, ...] | None:
    """Bar lengths (in eighths) to choose from for "auto" or "auto:7/8,4/4"; None otherwise."""
    text = meter.lower().replace(" ", "")
    if text == "auto":
        return tuple(_CANDIDATES)
    if not text.startswith("auto:"):
        return None
    lengths = []
    for numerator, denominator in parse_meter(text[5:]):
        length = numerator * 8 // denominator
        if length not in _CANDIDATES:
            raise ValueError(f"A detecção automática não cobre {numerator}/{denominator}.")
        lengths.append(length)
    return tuple(dict.fromkeys(lengths))


def check_meter(meter: str) -> None:
    """Raise ValueError when `meter` is neither a meter map nor an auto request."""
    if parse_auto(meter) is None:
        parse_meter(meter)


def format_meter_map(measures: list[MeasureSync]) -> str:
    """The inverse of `parse_meter`, so a detected map can be corrected and fed back."""
    runs: list[list] = []
    for measure in measures:
        signature = f"{measure.numerator}/{measure.denominator}"
        if runs and runs[-1][0] == signature:
            runs[-1][1] += 1
        else:
            runs.append([signature, 1])
    return ",".join(f"{signature}x{count}" for signature, count in runs)


def track_pulses(
    activity: np.ndarray, frames_per_sec: float, pulse_bpm: float | None, unit: int
) -> np.ndarray:
    """Times of the regular pulse (eighths when `unit` is 8) under a `(frames,)` onset curve."""
    centred = activity - activity.mean()
    size = 1 << int(np.ceil(np.log2(2 * centred.size)))
    autocorr = np.fft.irfft(np.abs(np.fft.rfft(centred, size)) ** 2)[: centred.size]
    slowest, fastest = (110, 420) if unit == 8 else (55, 210)
    lags = np.arange(int(frames_per_sec * 60 / fastest), int(frames_per_sec * 60 / slowest) + 1)
    lags = lags[(lags > 0) & (lags < centred.size - 1)]
    if lags.size == 0:
        raise ValueError("Áudio curto demais para detectar o pulso.")
    tempi = 60.0 * frames_per_sec / lags
    centre, width = (pulse_bpm, 0.15) if pulse_bpm else (220.0 if unit == 8 else 110.0, 0.7)
    weight = np.exp(-0.5 * (np.log2(tempi / centre) / width) ** 2)
    tempo = 60.0 * frames_per_sec / lags[int(np.argmax(autocorr[lags] * weight))]

    _, frames = librosa.beat.beat_track(
        onset_envelope=activity.astype(np.float32),
        sr=_SR,
        hop_length=int(round(_SR / frames_per_sec)),
        bpm=tempo,
        tightness=400.0,
        trim=False,
    )
    return np.asarray(frames, dtype=np.float64) / frames_per_sec


def _extend(pulses: np.ndarray, activity: np.ndarray, fps: float) -> list[float]:
    """Start at the first audible pulse and continue to the end of the audio."""
    period = float(np.median(np.diff(pulses)))
    strong = np.flatnonzero(activity > 0.3 * float(np.percentile(activity, 99.5)))
    first = strong[0] / fps if strong.size else 0.0
    kept = [float(p) for p in pulses if p >= first - period / 2] or [float(first)]
    while kept[0] - period >= first - period / 2:
        kept.insert(0, max(0.0, kept[0] - period))
    end = activity.size / fps
    while kept[-1] + period < end:
        kept.append(kept[-1] + period)
    return kept


def _pulse_features(times: list[float], channels: np.ndarray, fps: float) -> np.ndarray:
    """Unit vector per pulse: what sounds on the pulse and halfway to the next one."""
    period = float(np.median(np.diff(times)))
    rows = []
    for t in times:
        row = []
        for when in (t, t + period / 2):
            frame = int(round(when * fps))
            window = channels[max(0, frame - 3) : frame + 4]
            row.append(window.max(axis=0) if len(window) else np.zeros(channels.shape[1]))
        rows.append(np.concatenate(row))
    features = np.asarray(rows, dtype=np.float64)
    features -= features.mean(axis=0)
    return features / np.maximum(np.linalg.norm(features, axis=1, keepdims=True), 1e-9)


# How common each bar length is (in eighths): the less common need more evidence.
_PRIOR = {5: -2.5, 6: 0.0, 7: 0.0, 8: 0.0, 9: -2.5, 10: -1.25}
_REACH = 1  # neighbouring bars compared on each side
_CHANGE_COST = 2.0
_ACCENT_WEIGHT = 6.0


def detect_bar_lengths(
    features: np.ndarray, accent: np.ndarray, allowed: tuple[int, ...] = tuple(_CANDIDATES)
) -> list[tuple[int, int]]:
    """Split the pulses into bars (start, length in eighths) by dynamic programming.

    A bar is plausible when it looks like its neighbour of the same length and starts on an
    accent (kick or crash). Changing length has a cost, so meters only switch for good reason.
    """
    total = len(features)
    lengths = [n for n in allowed if n <= total]
    if not lengths:
        return [(0, total)]
    similar = features @ features.T

    def fit(start: int, length: int) -> float:
        values = []
        for other in (start + k * length for k in range(-_REACH, _REACH + 1) if k):
            if 0 <= other and other + length <= total:
                idx = np.arange(length)
                values.append(float(similar[start + idx, other + idx].mean()))
        return max(values) if values else 0.0

    best: dict[tuple[int, int], tuple[float, tuple[int, int] | None]] = {}
    for start in range(total):
        for length in lengths:
            if start + length > total:
                continue
            own = length * fit(start, length) + _ACCENT_WEIGHT * float(accent[start])
            own += _PRIOR[length]
            own -= 1.0  # per bar, so that two short bars do not beat one long one for free
            previous = [
                (best[(start - p, p)][0] - (0.0 if p == length else _CHANGE_COST), (start - p, p))
                for p in lengths
                if (start - p, p) in best
            ]
            if previous:
                score, link = max(previous)
                best[(start, length)] = (score + own, link)
            elif start < max(lengths):  # first bar, possibly after a pickup
                best[(start, length)] = (own - 0.5 * start, None)

    ends = [(v[0], k) for k, v in best.items() if total - (k[0] + k[1]) < min(lengths)]
    if not ends:
        return [(0, total)]
    node: tuple[int, int] | None = max(ends)[1]
    bars = []
    while node is not None:
        bars.append(node)
        node = best[node][1]
    return bars[::-1]


def _phase(times: list[float], sizes: list[int], accent: np.ndarray) -> int:
    """Pulse on which the given meter map should start: the one that puts accents on bar 1."""
    scores = []
    for offset in range(min(sizes[0], len(times))):
        position, bar, hits = offset, 0, []
        while position < len(times):
            hits.append(accent[position])
            position += sizes[min(bar, len(sizes) - 1)]
            bar += 1
        scores.append(float(np.mean(hits)) - 0.02 * offset)
    return int(np.argmax(scores))


def build_meter_map(
    channels: np.ndarray,
    frames_per_sec: float,
    meter: str,
    accent_columns: tuple[int, ...],
    pulse_bpm: float | None = None,
) -> SyncMap:
    """Build a `SyncMap` for `meter` ("auto" or a map such as "7/8x16,4/4x2").

    `channels` is `(frames, instruments)` onset strength; `accent_columns` marks the ones
    (kick, crash) that tend to fall on the first beat of a bar.
    """
    allowed = parse_auto(meter)
    spec = None if allowed is not None else parse_meter(meter)
    unit = 8 if spec is None or any(d == 8 for _, d in spec) else 4
    activity = channels.max(axis=1)
    quarter_hint = pulse_bpm * unit / 4 if pulse_bpm else None
    pulses = track_pulses(activity, frames_per_sec, quarter_hint, unit)
    if len(pulses) < 4:
        raise ValueError("Não foi possível detectar um pulso no áudio.")
    times = _extend(pulses, activity, frames_per_sec)
    # Average over the whole song: single intervals are rounded to 10 ms frames.
    steps = np.diff(pulses)
    period = float(steps[np.abs(steps - np.median(steps)) < 0.15 * np.median(steps)].mean())
    audible = np.flatnonzero(activity > 0.3 * float(np.percentile(activity, 99.5)))
    last_sound = audible[-1] / frames_per_sec if audible.size else 0.0
    accent = np.zeros(len(times))
    for i, t in enumerate(times):
        frame = int(round(t * frames_per_sec))
        window = channels[max(0, frame - 3) : frame + 4][:, list(accent_columns)]
        accent[i] = float(window.sum(axis=1).max()) if len(window) else 0.0

    if spec is None:
        features = _pulse_features(times, channels, frames_per_sec)
        bars = detect_bar_lengths(features, accent, allowed)
        start = bars[0][0]
        signatures = [_CANDIDATES.get(length, (length, 8)) for _, length in bars]
    else:
        sizes = [n * unit // d for n, d in spec]
        start = _phase(times, sizes, accent)
        signatures = spec

    measures: list[MeasureSync] = []
    position, duration = start, activity.size / frames_per_sec
    while position < len(times) and (not measures or times[position] <= last_sound):
        numerator, denominator = signatures[min(len(measures), len(signatures) - 1)]
        size = numerator * unit // denominator
        step = unit // denominator  # pulses per written beat
        grid = times[position : position + size + 1]
        while len(grid) < size + 1:
            grid.append(grid[-1] + period)
        measures.append(
            MeasureSync(
                number=len(measures) + 1,
                start_sec=round(grid[0], 6),
                end_sec=round(grid[size], 6),
                beats=[round(grid[i], 6) for i in range(0, size, step)],
                numerator=numerator,
                denominator=denominator,
            )
        )
        position += size

    common = Counter((m.numerator, m.denominator) for m in measures).most_common(1)[0][0]
    return SyncMap(
        bpm_avg=round(60.0 / (period * unit / 4), 2),
        beats_per_measure=common[0],
        beat_unit=common[1],
        duration_sec=round(duration, 6),
        measures=measures,
    )
