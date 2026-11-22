from __future__ import annotations

import librosa
import numpy as np
from scipy.signal import butter, sosfiltfilt

from aa_drums.audio import DEFAULT_SAMPLE_RATE, to_mono
from aa_drums.models import MeasureSync, SyncMap


def _estimate_downbeat_offset(
    mono: np.ndarray,
    sample_rate: int,
    beat_times: np.ndarray,
    beats_per_measure: int,
) -> int:
    """Estimate which beat index (0..beats_per_measure-1) corresponds to measure downbeats.

    Uses low-frequency (kick/bass) energy around each beat position, favoring beat positions
    with stronger downbeat accents.
    """
    if len(beat_times) < beats_per_measure:
        return 0

    nyq = sample_rate * 0.5
    low_sos = butter(4, min(150.0 / nyq, 0.95), btype="lowpass", output="sos")
    low_audio = sosfiltfilt(low_sos, mono) if len(mono) > 32 else mono

    win_samples = max(1, int(0.06 * sample_rate))
    scores = np.zeros(beats_per_measure, dtype=np.float64)
    counts = np.zeros(beats_per_measure, dtype=np.float64)

    for idx, t in enumerate(beat_times):
        center = int(round(t * sample_rate))
        start = max(0, center - win_samples // 2)
        end = min(len(low_audio), center + win_samples)
        if end > start:
            energy = float(np.sqrt(np.mean(low_audio[start:end] ** 2)))
            phase = idx % beats_per_measure
            scores[phase] += energy
            counts[phase] += 1.0

    avg_scores = np.divide(scores, np.maximum(counts, 1.0))
    # Slight tie-break preference for phase 0 when energies are practically identical
    if np.max(avg_scores) <= 0.0:
        return 0
    best_phase = int(np.argmax(avg_scores))
    if avg_scores[0] >= 0.92 * avg_scores[best_phase]:
        return 0
    return best_phase


def _extend_beats(
    beat_times: np.ndarray,
    duration_sec: float,
    beat_period: float,
) -> list[float]:
    """Extrapolate beats forward to cover the full audio duration cleanly."""
    beats = [float(t) for t in beat_times if 0.0 <= t <= duration_sec]
    if not beats:
        n_beats = max(1, int(np.ceil(duration_sec / beat_period)))
        return [round(i * beat_period, 6) for i in range(n_beats)]

    # Backfill leading beats only if there is room for a full beat before the first detected beat
    while beats[0] - beat_period >= 0.0:
        beats.insert(0, beats[0] - beat_period)

    # Extend trailing beats to cover audio tail
    while beats[-1] + beat_period < duration_sec + beat_period * 0.5:
        beats.append(beats[-1] + beat_period)

    return beats


def track_beats(
    audio: np.ndarray,
    sample_rate: int = DEFAULT_SAMPLE_RATE,
    beats_per_measure: int = 4,
    beat_unit: int = 4,
    bpm_hint: float | None = None,
) -> SyncMap:
    """Detect beats and downbeats to build a drift-free `SyncMap`."""
    mono = to_mono(audio)
    duration_sec = float(len(mono) / sample_rate)
    if duration_sec <= 0.0:
        raise ValueError("Audio is empty")

    hop_length = 512
    onset_env = librosa.onset.onset_strength(y=mono, sr=sample_rate, hop_length=hop_length)

    start_bpm = float(bpm_hint) if bpm_hint is not None else 120.0
    tempo, beat_frames = librosa.beat.beat_track(
        onset_envelope=onset_env,
        sr=sample_rate,
        hop_length=hop_length,
        start_bpm=start_bpm,
        tightness=100.0,
        trim=False,
    )

    tempo_val = float(np.atleast_1d(tempo)[0])
    if tempo_val <= 0.0 or not np.isfinite(tempo_val):
        tempo_val = start_bpm

    # Guard against half-time/double-time octave flips when user provides a bpm_hint
    if bpm_hint is not None and bpm_hint > 0.0:
        if tempo_val < bpm_hint * 0.65:
            tempo_val *= 2.0
        elif tempo_val > bpm_hint * 1.45:
            tempo_val *= 0.5

    beat_times = librosa.frames_to_time(beat_frames, sr=sample_rate, hop_length=hop_length)

    if len(beat_times) >= 2:
        diffs = np.diff(beat_times)
        median_period = float(np.median(diffs))
        if median_period > 0:
            bpm_avg = 60.0 / median_period
        else:
            bpm_avg = tempo_val
            median_period = 60.0 / bpm_avg
    else:
        bpm_avg = tempo_val
        median_period = 60.0 / bpm_avg

    downbeat_offset = _estimate_downbeat_offset(
        mono=mono,
        sample_rate=sample_rate,
        beat_times=beat_times,
        beats_per_measure=beats_per_measure,
    )

    # Align beat sequence so index 0 is a downbeat
    aligned_beats = (
        beat_times[downbeat_offset:] if len(beat_times) > downbeat_offset else beat_times
    )
    all_beats = _extend_beats(aligned_beats, duration_sec=duration_sec, beat_period=median_period)

    # Ensure we have complete measures covering the track
    remainder = len(all_beats) % beats_per_measure
    if remainder != 0:
        needed = beats_per_measure - remainder
        for _ in range(needed):
            all_beats.append(all_beats[-1] + median_period)

    measures: list[MeasureSync] = []
    num_measures = max(1, len(all_beats) // beats_per_measure)
    for m_idx in range(num_measures):
        start_i = m_idx * beats_per_measure
        m_beats = all_beats[start_i : start_i + beats_per_measure]
        start_sec = m_beats[0]
        if start_i + beats_per_measure < len(all_beats):
            end_sec = all_beats[start_i + beats_per_measure]
        else:
            end_sec = m_beats[-1] + median_period

        measures.append(
            MeasureSync(
                number=m_idx + 1,
                start_sec=round(float(start_sec), 6),
                end_sec=round(float(end_sec), 6),
                beats=[round(float(b), 6) for b in m_beats],
            )
        )

    return SyncMap(
        bpm_avg=round(float(bpm_avg), 2),
        beats_per_measure=beats_per_measure,
        beat_unit=beat_unit,
        duration_sec=round(duration_sec, 6),
        measures=measures,
    )
