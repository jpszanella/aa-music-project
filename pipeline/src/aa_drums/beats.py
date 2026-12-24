from __future__ import annotations

import librosa
import numpy as np
from scipy.signal import butter, sosfiltfilt

from aa_drums.audio import DEFAULT_SAMPLE_RATE, to_mono
from aa_drums.meter import build_meter_map
from aa_drums.models import DrumPiece, MeasureSync, SyncMap


def _band_envelope(
    mono: np.ndarray,
    sample_rate: int,
    hop_length: int,
    low_hz: float,
    high_hz: float | None = None,
) -> np.ndarray:
    """Compute a band-limited positive spectral-flux onset envelope."""
    n_fft = 2048
    stft_mag = np.abs(librosa.stft(mono, n_fft=n_fft, hop_length=hop_length))
    freqs = librosa.fft_frequencies(sr=sample_rate, n_fft=n_fft)
    mask = freqs >= low_hz
    if high_hz is not None:
        mask &= freqs <= high_hz
    if not np.any(mask):
        return np.zeros(stft_mag.shape[1], dtype=np.float32)

    band_log = np.log1p(50.0 * stft_mag[mask, :])
    diff = np.maximum(0.0, np.diff(band_log, axis=1, prepend=band_log[:, :1]))
    env = np.mean(diff, axis=0).astype(np.float32)
    p99 = float(np.percentile(env, 99.0)) if env.size else 0.0
    if p99 > 1e-6:
        env = np.clip(env / p99, 0.0, 2.0)
    return env


def _sample_env_at_times(
    env: np.ndarray,
    times: np.ndarray,
    sample_rate: int,
    hop_length: int,
    win_frames: int = 2,
) -> np.ndarray:
    """Return local peak envelope values around each timestamp."""
    if len(times) == 0 or len(env) == 0:
        return np.array([], dtype=np.float64)
    frames = librosa.time_to_frames(times, sr=sample_rate, hop_length=hop_length)
    n = len(env)
    vals = np.empty(len(frames), dtype=np.float64)
    for i, f in enumerate(frames):
        lo = max(0, int(f) - win_frames)
        hi = min(n, int(f) + win_frames + 1)
        vals[i] = float(np.max(env[lo:hi])) if hi > lo else 0.0
    return vals


def _score_beat_candidate(
    beat_times: np.ndarray,
    bpm: float,
    beat_env: np.ndarray,
    kick_env: np.ndarray,
    snare_env: np.ndarray,
    sample_rate: int,
    hop_length: int,
) -> float:
    """Score a candidate beat grid by transient alignment & kick/snare backbeat structure."""
    if len(beat_times) < 4 or bpm < 58.0 or bpm > 205.0:
        return -1e9

    mean_beat_env = float(np.mean(beat_env)) + 1e-6
    on_beat_vals = _sample_env_at_times(beat_env, beat_times, sample_rate, hop_length, win_frames=2)
    alignment_ratio = float(np.mean(on_beat_vals)) / mean_beat_env

    # Compare on-beat vs half-beat snare energy to separate true tempo from half-time
    half_times = 0.5 * (beat_times[:-1] + beat_times[1:])
    snare_on = _sample_env_at_times(snare_env, beat_times, sample_rate, hop_length, win_frames=2)
    snare_half = _sample_env_at_times(snare_env, half_times, sample_rate, hop_length, win_frames=2)
    kick_on = _sample_env_at_times(kick_env, beat_times, sample_rate, hop_length, win_frames=2)

    snare_on_mean = float(np.mean(snare_on)) + 1e-6
    snare_half_mean = float(np.mean(snare_half)) + 1e-6 if len(snare_half) else 1e-6
    # Quarter-note tempo puts snare ON beats (2 & 4); half-time puts snare on half-beats
    backbeat_on_ratio = snare_on_mean / (snare_on_mean + snare_half_mean)

    # Check even-vs-odd alternation (Kick on 1&3 vs Snare on 2&4)
    even_k = float(np.mean(kick_on[0::2]))
    odd_k = float(np.mean(kick_on[1::2]))
    even_s = float(np.mean(snare_on[0::2]))
    odd_s = float(np.mean(snare_on[1::2]))

    # Either (even=kick, odd=snare) or (odd=kick, even=snare) indicates clean quarter-note groove
    alt_a = (even_k - odd_k) + (odd_s - even_s)
    alt_b = (odd_k - even_k) + (even_s - odd_s)
    alternation_score = max(0.0, max(alt_a, alt_b))

    # Broad, gentle drummer tempo preference (flat across ~80-172 BPM, softly tapering at extremes)
    if 78.0 <= bpm <= 172.0:
        tempo_prior = 1.0
    elif bpm < 78.0:
        tempo_prior = max(0.65, 1.0 - (78.0 - bpm) / 80.0)
    else:
        tempo_prior = max(0.65, 1.0 - (bpm - 172.0) / 80.0)

    return (
        1.20 * alignment_ratio
        + 1.65 * backbeat_on_ratio
        + 1.35 * alternation_score
        + 0.45 * tempo_prior
    )


def _select_best_beats(
    beat_env: np.ndarray,
    kick_env: np.ndarray,
    snare_env: np.ndarray,
    sample_rate: int,
    hop_length: int,
    bpm_hint: float | None,
) -> tuple[float, np.ndarray]:
    """Select the most musically accurate tempo & beat sequence across harmonic candidates."""
    if bpm_hint is not None and bpm_hint > 0.0:
        tempo, beat_frames = librosa.beat.beat_track(
            onset_envelope=beat_env,
            sr=sample_rate,
            hop_length=hop_length,
            start_bpm=float(bpm_hint),
            tightness=110.0,
            trim=False,
        )
        tempo_val = float(np.atleast_1d(tempo)[0])
        if tempo_val <= 0.0 or not np.isfinite(tempo_val):
            tempo_val = float(bpm_hint)
        # Guard against octave flip even when bpm_hint is provided
        if tempo_val < bpm_hint * 0.65:
            tempo_val *= 2.0
            _, beat_frames = librosa.beat.beat_track(
                onset_envelope=beat_env,
                sr=sample_rate,
                hop_length=hop_length,
                bpm=tempo_val,
                tightness=110.0,
                trim=False,
            )
        elif tempo_val > bpm_hint * 1.45:
            tempo_val *= 0.5
            _, beat_frames = librosa.beat.beat_track(
                onset_envelope=beat_env,
                sr=sample_rate,
                hop_length=hop_length,
                bpm=tempo_val,
                tightness=110.0,
                trim=False,
            )
        beat_times = librosa.frames_to_time(beat_frames, sr=sample_rate, hop_length=hop_length)
        return tempo_val, beat_times

    # Unconstrained discovery: get base tempo and test metrically related candidates
    # (solves classic 2/3-time and half/double-time errors like 105 BPM vs 158 BPM)
    base_tempo_arr = librosa.feature.tempo(
        onset_envelope=beat_env,
        sr=sample_rate,
        hop_length=hop_length,
        start_bpm=120.0,
        std_bpm=1.5,
    )
    base_tempo = float(np.atleast_1d(base_tempo_arr)[0])
    if base_tempo <= 0.0 or not np.isfinite(base_tempo):
        base_tempo = 120.0

    # Also inspect raw tempogram autocorrelation peak without the 120-BPM prior bias
    tgram = librosa.feature.tempogram(
        onset_envelope=beat_env, sr=sample_rate, hop_length=hop_length
    )
    ac_mean = np.mean(tgram, axis=1)
    tempi = librosa.tempo_frequencies(len(ac_mean), sr=sample_rate, hop_length=hop_length)
    valid = np.isfinite(tempi) & (tempi >= 64.0) & (tempi <= 192.0)
    raw_candidates: list[float] = [base_tempo]
    if np.any(valid):
        valid_idx = np.where(valid)[0]
        top_local = valid_idx[np.argsort(ac_mean[valid_idx])[-3:]]
        raw_candidates.extend(float(tempi[i]) for i in top_local)

    # Expand with harmonic multiples (0.5x, 2/3x, 1.5x, 2x) and deduplicate within 2.5%
    expanded: list[float] = []
    for t in raw_candidates:
        for mult in (0.5, 2.0 / 3.0, 1.0, 1.5, 2.0):
            cand = t * mult
            if 62.0 <= cand <= 196.0:
                if not any(abs(cand - prev) / prev < 0.025 for prev in expanded):
                    expanded.append(cand)

    best_score = -1e9
    best_tempo = base_tempo
    best_beats = np.array([], dtype=np.float64)

    for cand_bpm in expanded:
        _, frames = librosa.beat.beat_track(
            onset_envelope=beat_env,
            sr=sample_rate,
            hop_length=hop_length,
            bpm=cand_bpm,
            tightness=110.0,
            trim=False,
        )
        times = librosa.frames_to_time(frames, sr=sample_rate, hop_length=hop_length)
        if len(times) < 2:
            continue
        diffs = np.diff(times)
        med = float(np.median(diffs))
        actual_bpm = 60.0 / med if med > 1e-4 else cand_bpm
        score = _score_beat_candidate(
            beat_times=times,
            bpm=actual_bpm,
            beat_env=beat_env,
            kick_env=kick_env,
            snare_env=snare_env,
            sample_rate=sample_rate,
            hop_length=hop_length,
        )
        if score > best_score:
            best_score = score
            best_tempo = actual_bpm
            best_beats = times

    if len(best_beats) < 2:
        tempo, frames = librosa.beat.beat_track(
            onset_envelope=beat_env,
            sr=sample_rate,
            hop_length=hop_length,
            start_bpm=120.0,
            trim=False,
        )
        best_tempo = float(np.atleast_1d(tempo)[0]) or 120.0
        best_beats = librosa.frames_to_time(frames, sr=sample_rate, hop_length=hop_length)

    return best_tempo, best_beats


def _estimate_downbeat_offset(
    mono: np.ndarray,
    sample_rate: int,
    beat_times: np.ndarray,
    beats_per_measure: int,
    kick_env: np.ndarray | None = None,
    snare_env: np.ndarray | None = None,
    high_env: np.ndarray | None = None,
    hop_length: int = 512,
) -> int:
    """Estimate which beat index (0..beats_per_measure-1) corresponds to measure downbeats.

    In 4/4 grooves, scores each phase by placing Kick on beats 1 & 3, Snare backbeat on
    beats 2 & 4, and Crash/accent energy on beat 1.
    """
    if len(beat_times) < beats_per_measure:
        return 0

    if kick_env is not None and snare_env is not None and beats_per_measure == 4:
        k_vals = _sample_env_at_times(kick_env, beat_times, sample_rate, hop_length, win_frames=2)
        s_vals = _sample_env_at_times(snare_env, beat_times, sample_rate, hop_length, win_frames=2)
        h_vals = (
            _sample_env_at_times(high_env, beat_times, sample_rate, hop_length, win_frames=2)
            if high_env is not None
            else np.zeros_like(k_vals)
        )

        k_phase = np.array([float(np.mean(k_vals[p::4])) for p in range(4)])
        s_phase = np.array([float(np.mean(s_vals[p::4])) for p in range(4)])
        h_phase = np.array([float(np.mean(h_vals[p::4])) for p in range(4)])

        phase_scores = np.zeros(4, dtype=np.float64)
        for p in range(4):
            phase_scores[p] = (
                1.05 * k_phase[p]
                + 0.85 * k_phase[(p + 2) % 4]
                + 1.15 * s_phase[(p + 1) % 4]
                + 1.15 * s_phase[(p + 3) % 4]
                + 0.25 * h_phase[p]
            )
        best_p = int(np.argmax(phase_scores))
        # Preserve phase 0 on near-ties so already-aligned tracks stay locked at bar 1
        if phase_scores[0] >= 0.94 * phase_scores[best_p]:
            return 0
        return best_p

    # Fallback for non-4/4 meters: low-frequency accent energy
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
    if np.max(avg_scores) <= 0.0:
        return 0
    best_phase = int(np.argmax(avg_scores))
    if avg_scores[0] >= 0.92 * avg_scores[best_phase]:
        return 0
    return best_phase


def _snap_beats_to_onsets(
    beat_times: np.ndarray,
    onset_env: np.ndarray,
    sample_rate: int,
    hop_length: int,
    max_shift_sec: float = 0.030,
) -> np.ndarray:
    """Remove small systematic phase lag between tracked beats and actual percussive attacks."""
    if len(beat_times) < 4 or len(onset_env) == 0:
        return beat_times

    max_frames = max(1, int(round(max_shift_sec * sample_rate / hop_length)))
    beat_frames = librosa.time_to_frames(beat_times, sr=sample_rate, hop_length=hop_length)
    offsets: list[float] = []
    n = len(onset_env)
    frame_sec = hop_length / sample_rate

    for bf in beat_frames:
        lo = max(0, int(bf) - max_frames)
        hi = min(n, int(bf) + max_frames + 1)
        if hi <= lo:
            continue
        seg = onset_env[lo:hi]
        if float(np.max(seg)) <= 0.15:
            continue
        peak_rel = int(np.argmax(seg)) - (int(bf) - lo)
        offsets.append(peak_rel * frame_sec)

    if len(offsets) < 4:
        return beat_times

    median_shift = float(np.median(offsets))
    if abs(median_shift) <= max_shift_sec:
        return np.maximum(0.0, beat_times + median_shift)
    return beat_times


def _extend_beats(
    beat_times: np.ndarray,
    duration_sec: float,
    beat_period: float,
    beats_per_measure: int,
) -> list[float]:
    """Extrapolate beats to cover the full audio duration, keeping index 0 a downbeat."""
    beats = [float(t) for t in beat_times if 0.0 <= t <= duration_sec]
    if not beats:
        n_beats = max(1, int(np.ceil(duration_sec / beat_period)))
        return [round(i * beat_period, 6) for i in range(n_beats)]

    # Backfill whole measures only: adding single beats would shift the downbeat phase.
    # Anything left before the first measure is handled as a pickup by `quantize_hits`.
    measure_len = beats_per_measure * beat_period
    while beats[0] - measure_len >= -beat_period / 8:
        start = beats[0] - measure_len
        beats[:0] = [max(0.0, start + i * beat_period) for i in range(beats_per_measure)]

    # Extend trailing beats to cover audio tail
    while beats[-1] + beat_period < duration_sec + beat_period * 0.5:
        beats.append(beats[-1] + beat_period)

    return beats


def _beats_from_spectrum(
    mono: np.ndarray, sample_rate: int, bpm_hint: float | None
) -> tuple[float, np.ndarray, dict]:
    """Heuristic tempo and beats, plus the onset envelopes used to find the downbeat."""
    hop_length = 512
    full_env = librosa.onset.onset_strength(y=mono, sr=sample_rate, hop_length=hop_length)
    p99 = float(np.percentile(full_env, 99.0)) if full_env.size else 0.0
    norm_full = np.clip(full_env / p99, 0.0, 2.0) if p99 > 1e-6 else full_env

    kick_env = _band_envelope(mono, sample_rate, hop_length, low_hz=35.0, high_hz=125.0)
    snare_body = _band_envelope(mono, sample_rate, hop_length, low_hz=160.0, high_hz=340.0)
    snare_wire = _band_envelope(mono, sample_rate, hop_length, low_hz=1800.0, high_hz=6500.0)
    snare_env = 0.45 * snare_body + 0.55 * snare_wire
    high_env = _band_envelope(mono, sample_rate, hop_length, low_hz=5500.0, high_hz=16000.0)

    beat_env = (0.45 * norm_full + 0.30 * kick_env + 0.25 * snare_env).astype(np.float32)

    tempo_val, beat_times = _select_best_beats(
        beat_env=beat_env,
        kick_env=kick_env,
        snare_env=snare_env,
        sample_rate=sample_rate,
        hop_length=hop_length,
        bpm_hint=bpm_hint,
    )
    beat_times = _snap_beats_to_onsets(
        beat_times=beat_times,
        onset_env=beat_env,
        sample_rate=sample_rate,
        hop_length=hop_length,
    )
    envelopes = {
        "kick_env": kick_env,
        "snare_env": snare_env,
        "high_env": high_env,
        "hop_length": hop_length,
    }
    return tempo_val, beat_times, envelopes


def _beats_from_activations(
    beat: np.ndarray,
    downbeat: np.ndarray,
    frames_per_sec: float,
    beats_per_measure: int,
    bpm_hint: float | None,
) -> tuple[float, np.ndarray, int] | None:
    """Tempo, beat times and downbeat index from the model's per-frame probabilities.

    Returns None when the model hears no clear pulse, so the caller can fall back.
    """
    if beat.size < int(2 * frames_per_sec) or int(np.sum(beat > 0.2)) < 4:
        return None
    centred = beat - beat.mean()
    size = 1 << int(np.ceil(np.log2(2 * centred.size)))
    autocorr = np.fft.irfft(np.abs(np.fft.rfft(centred, size)) ** 2)[: centred.size]

    lags = np.arange(int(frames_per_sec * 60 / 220), int(frames_per_sec * 60 / 45) + 1)
    lags = lags[lags < centred.size - 1]
    if lags.size == 0:
        return None
    tempi = 60.0 * frames_per_sec / lags
    centre, width = (bpm_hint, 0.15) if bpm_hint else (110.0, 0.9)
    weight = np.exp(-0.5 * (np.log2(tempi / centre) / width) ** 2)
    lag = lags[int(np.argmax(autocorr[lags] * weight))]
    tempo = 60.0 * frames_per_sec / lag

    hop = int(round(DEFAULT_SAMPLE_RATE / frames_per_sec))
    _, frames = librosa.beat.beat_track(
        onset_envelope=beat.astype(np.float32),
        sr=DEFAULT_SAMPLE_RATE,
        hop_length=hop,
        bpm=tempo,
        tightness=100.0,
        trim=False,
    )
    if len(frames) < beats_per_measure:
        return None
    strength = [float(downbeat[max(0, f - 4) : f + 5].max()) for f in frames]
    offset = int(
        np.argmax([np.mean(strength[p::beats_per_measure]) for p in range(beats_per_measure)])
    )
    return tempo, frames / frames_per_sec, offset


def track_beats(
    audio: np.ndarray,
    sample_rate: int = DEFAULT_SAMPLE_RATE,
    beats_per_measure: int = 4,
    beat_unit: int = 4,
    bpm_hint: float | None = None,
    activations: tuple[np.ndarray, np.ndarray, float] | None = None,
    meter: str | None = None,
    drum_curves: tuple[np.ndarray, float] | None = None,
) -> SyncMap:
    """Detect beats and downbeats to build a drift-free `SyncMap`.

    `activations` is `(beat, downbeat, frames_per_sec)` from the neural model. Without it, or
    when it shows no pulse, tempo and downbeat come from spectral heuristics.

    `meter` ("auto" or e.g. "7/8x16,4/4x2") handles odd and changing time signatures; it uses
    `drum_curves`, the model's `((frames, 9), frames_per_sec)`, or onset envelopes without it.
    """
    mono = to_mono(audio)
    duration_sec = float(len(mono) / sample_rate)
    if duration_sec <= 0.0:
        raise ValueError("Audio is empty")

    if meter:
        if drum_curves is not None:
            curves, fps = drum_curves
            columns = list(DrumPiece)
            accents = (columns.index(DrumPiece.KICK), columns.index(DrumPiece.CRASH))
        else:
            hop, pad = 512, 8
            # Leading silence, or an attack on the very first sample would not register.
            padded = np.concatenate([np.zeros(pad * hop, dtype=mono.dtype), mono])
            bands = ((35.0, 125.0), (1800.0, 6500.0), (5500.0, 16000.0))
            curves = np.stack(
                [_band_envelope(padded, sample_rate, hop, low, high) for low, high in bands],
                axis=1,
            )[pad:]
            fps, accents = sample_rate / hop, (0,)  # kick: hi-hats blur the high band
        return build_meter_map(curves, fps, meter, accents, pulse_bpm=bpm_hint)

    learned = None
    if activations is not None:
        learned = _beats_from_activations(*activations, beats_per_measure, bpm_hint)
    if learned is None:
        tempo_val, beat_times, envelopes = _beats_from_spectrum(mono, sample_rate, bpm_hint)
    else:
        tempo_val, beat_times, downbeat_offset = learned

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

    if learned is None:
        downbeat_offset = _estimate_downbeat_offset(
            mono=mono,
            sample_rate=sample_rate,
            beat_times=beat_times,
            beats_per_measure=beats_per_measure,
            **envelopes,
        )

    # Align beat sequence so index 0 is a downbeat
    aligned_beats = (
        beat_times[downbeat_offset:] if len(beat_times) > downbeat_offset else beat_times
    )
    all_beats = _extend_beats(
        aligned_beats,
        duration_sec=duration_sec,
        beat_period=median_period,
        beats_per_measure=beats_per_measure,
    )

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
