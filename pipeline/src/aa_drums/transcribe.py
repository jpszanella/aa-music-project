from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import librosa
import numpy as np
from scipy.ndimage import maximum_filter1d, median_filter
from scipy.signal import butter, find_peaks, sosfiltfilt

from aa_drums.audio import DEFAULT_SAMPLE_RATE, to_mono
from aa_drums.models import DrumHit, DrumPiece


class DrumTranscriber(Protocol):
    """Interface for Automatic Drum Transcription backends."""

    def transcribe(
        self, audio: np.ndarray, sample_rate: int = DEFAULT_SAMPLE_RATE
    ) -> list[DrumHit]: ...


@dataclass(frozen=True)
class SpectralTranscriberConfig:
    """Tunable parameters for band-limited Superflux adaptive drum transcription."""

    n_fft: int = 2048
    hop_length: int = 256
    min_peak_distance_sec: float = 0.055
    simultaneous_window_sec: float = 0.025
    local_window_sec: float = 0.75
    kick_delta: float = 0.14
    mid_delta: float = 0.14
    cymbal_delta: float = 0.11


def _bandpass(audio: np.ndarray, sr: int, low_hz: float, high_hz: float) -> np.ndarray:
    nyq = sr * 0.5
    low = max(1e-4, min(low_hz / nyq, 0.98))
    high = max(low + 1e-4, min(high_hz / nyq, 0.99))
    sos = butter(4, [low, high], btype="bandpass", output="sos")
    return sosfiltfilt(sos, audio).astype(np.float32)


def _highpass(audio: np.ndarray, sr: int, cutoff_hz: float) -> np.ndarray:
    nyq = sr * 0.5
    cutoff = max(1e-4, min(cutoff_hz / nyq, 0.99))
    sos = butter(4, cutoff, btype="highpass", output="sos")
    return sosfiltfilt(sos, audio).astype(np.float32)


def _rms_energy(signal: np.ndarray, center: int, pre: int, post: int) -> float:
    start = max(0, center - pre)
    end = min(len(signal), center + post)
    if end <= start:
        return 0.0
    return float(np.sqrt(np.mean(signal[start:end] ** 2)))


def _superflux_band(
    log_mag: np.ndarray,
    freqs: np.ndarray,
    low_hz: float,
    high_hz: float,
    lag: int = 2,
) -> np.ndarray:
    """Compute band-limited log-compressed Superflux (vibrato/ring-suppressed onset curve)."""
    mask = (freqs >= low_hz) & (freqs <= high_hz)
    if not np.any(mask):
        return np.zeros(log_mag.shape[1], dtype=np.float32)

    sub = log_mag[mask, :]
    # Frequency-axis max filter suppresses pitch vibrato & tonal sustain bleed
    ref = maximum_filter1d(sub, size=3, axis=0)
    n_frames = sub.shape[1]
    if n_frames <= lag:
        return np.zeros(n_frames, dtype=np.float32)

    shifted = np.empty_like(ref)
    shifted[:, :lag] = ref[:, :1]
    shifted[:, lag:] = ref[:, :-lag]
    diff = np.maximum(0.0, sub - shifted)
    flux = np.mean(diff, axis=0).astype(np.float32)

    pos = flux[flux > 1e-6]
    if pos.size == 0:
        return np.zeros_like(flux)
    # Use 99th percentile instead of max so a single loud crash never crushes quiet verses
    scale = float(np.percentile(pos, 99.0))
    if scale <= 1e-6:
        return np.zeros_like(flux)
    return np.clip(flux / scale, 0.0, 2.5).astype(np.float32)


def _adaptive_peaks(
    flux: np.ndarray,
    sr: int,
    hop_length: int,
    delta: float,
    abs_floor: float,
    min_distance_sec: float,
    local_window_sec: float,
) -> tuple[np.ndarray, np.ndarray]:
    """Detect onset peaks using a sliding local adaptive threshold across dynamic sections."""
    if flux.size < 4 or float(np.max(flux)) < abs_floor:
        return np.array([], dtype=np.float64), np.array([], dtype=np.float64)

    win_frames = max(7, int(round(local_window_sec * sr / hop_length)) | 1)
    local_med = median_filter(flux, size=win_frames, mode="reflect")
    local_max = maximum_filter1d(flux, size=win_frames, mode="reflect")
    adaptive_thresh = np.maximum(abs_floor, local_med + delta + 0.12 * local_max)

    excess = flux - adaptive_thresh
    distance_frames = max(1, int(round(min_distance_sec * sr / hop_length)))
    peaks, _ = find_peaks(
        excess,
        height=0.0,
        prominence=max(0.03, delta * 0.35),
        distance=distance_frames,
    )
    if len(peaks) == 0:
        return np.array([], dtype=np.float64), np.array([], dtype=np.float64)

    # Sub-frame parabolic refinement for tighter onset timing
    refined_frames = peaks.astype(np.float64)
    n = len(flux)
    for i, p in enumerate(peaks):
        if 0 < p < n - 1:
            y0, y1, y2 = float(flux[p - 1]), float(flux[p]), float(flux[p + 1])
            denom = y0 - 2.0 * y1 + y2
            if abs(denom) > 1e-8:
                shift = np.clip(0.5 * (y0 - y2) / denom, -0.5, 0.5)
                refined_frames[i] = float(p) + float(shift)

    times = refined_frames * (hop_length / sr)
    strengths = np.clip(flux[peaks], 0.0, 1.5)
    return times, strengths


def _spectral_features(
    segment: np.ndarray, sr: int
) -> tuple[float, float, float, float]:
    """Return `(centroid_hz, flatness, dom_body_freq_hz, body_tonality)` for a hit window."""
    if len(segment) < 64 or float(np.max(np.abs(segment))) < 1e-6:
        return 0.0, 0.0, 0.0, 0.0

    window = np.hanning(len(segment))
    mag = np.abs(np.fft.rfft(segment * window)) + 1e-10
    freqs = np.fft.rfftfreq(len(segment), d=1.0 / sr)

    centroid = float(np.sum(freqs * mag) / np.sum(mag))
    geo_mean = float(np.exp(np.mean(np.log(mag))))
    arith_mean = float(np.mean(mag))
    flatness = float(np.clip(geo_mean / max(arith_mean, 1e-10), 0.0, 1.0))

    # Dominant pitched frequency & tonal resonance ratio in tom/snare body range (65-420 Hz)
    body_mask = (freqs >= 65.0) & (freqs <= 420.0)
    if np.any(body_mask):
        body_freqs = freqs[body_mask]
        body_mag = mag[body_mask]
        peak_idx = int(np.argmax(body_mag))
        dom_freq = float(body_freqs[peak_idx])
        med_mag = float(np.median(body_mag)) + 1e-10
        body_tonality = float(body_mag[peak_idx] / med_mag)
    else:
        dom_freq = 0.0
        body_tonality = 0.0

    return centroid, flatness, dom_freq, body_tonality


def _estimate_cymbal_decay(
    band_audio: np.ndarray,
    center: int,
    sr: int,
    next_center: int | None = None,
) -> tuple[float, float, float]:
    """Return `(short_decay, long_decay, vlong_decay)` anchored on the true attack peak.

    Anchoring on the local RMS peak prevents early onset timestamps from shifting attack
    energy into the decay window, while clipping before `next_center` keeps fast 8th/16th
    hi-hat grooves clean.
    """
    n = len(band_audio)
    # Locate true peak energy inside [center - 4ms, center + 30ms]
    win = max(1, int(0.016 * sr))
    search_start = max(0, center - int(0.004 * sr))
    search_end = min(n, center + int(0.030 * sr))
    if search_end <= search_start:
        return 0.0, 0.0, 0.0

    peak_c = search_start + int(np.argmax(np.abs(band_audio[search_start:search_end])))
    attack = _rms_energy(band_audio, peak_c, pre=win // 2, post=win)
    if attack < 1e-6:
        return 0.0, 0.0, 0.0

    guard = int(0.018 * sr)
    max_end = n
    if next_center is not None:
        max_end = min(max_end, max(peak_c, next_center - guard))

    def _window_ratio(start_ms: float, end_ms: float, min_ms: float) -> float | None:
        s = peak_c + int(start_ms * 0.001 * sr)
        e = min(max_end, peak_c + int(end_ms * 0.001 * sr))
        if e - s < int(min_ms * 0.001 * sr):
            return None
        rms = float(np.sqrt(np.mean(band_audio[s:e] ** 2)))
        return float(np.clip(rms / attack, 0.0, 1.5))

    short_r = _window_ratio(55.0, 130.0, 18.0)
    long_r = _window_ratio(130.0, 270.0, 25.0)
    vlong_r = _window_ratio(220.0, 440.0, 35.0)

    short_val = short_r if short_r is not None else 0.0
    # When the next cymbal hit arrives too soon for a long tail window (e.g. fast 16th hats),
    # treat long/vlong sustain conservatively as 0 rather than assuming an open/crash ring.
    long_val = long_r if long_r is not None else 0.0
    vlong_val = vlong_r if vlong_r is not None else 0.0
    return short_val, long_val, vlong_val


def _has_nearby_time(t: float, times: list[float], window: float) -> bool:
    return any(abs(t - other) <= window for other in times)


def _merge_peak_streams(
    times_a: np.ndarray,
    strengths_a: np.ndarray,
    times_b: np.ndarray,
    strengths_b: np.ndarray,
    merge_window_sec: float = 0.035,
) -> tuple[np.ndarray, np.ndarray]:
    """Combine two onset streams, keeping the stronger peak when detections coincide."""
    combined = [
        (float(t), float(s)) for t, s in zip(times_a, strengths_a, strict=True)
    ] + [(float(t), float(s)) for t, s in zip(times_b, strengths_b, strict=True)]
    if not combined:
        return np.array([], dtype=np.float64), np.array([], dtype=np.float64)

    combined.sort(key=lambda item: item[0])
    merged: list[tuple[float, float]] = [combined[0]]
    for t, s in combined[1:]:
        prev_t, prev_s = merged[-1]
        if t - prev_t <= merge_window_sec:
            if s > prev_s:
                merged[-1] = (t, s)
        else:
            merged.append((t, s))

    return (
        np.asarray([m[0] for m in merged], dtype=np.float64),
        np.asarray([m[1] for m in merged], dtype=np.float64),
    )


class SpectralDrumTranscriber:
    """Band-limited adaptive Superflux drum transcriber supporting simultaneous drum hits.

    Uses log-compressed Superflux onset curves with sliding local adaptive thresholds so
    quiet verses and loud choruses are transcribed with balanced fidelity across all 9
    PAS drumset pieces.
    """

    def __init__(self, config: SpectralTranscriberConfig | None = None) -> None:
        self.config = config or SpectralTranscriberConfig()

    def transcribe(
        self, audio: np.ndarray, sample_rate: int = DEFAULT_SAMPLE_RATE
    ) -> list[DrumHit]:
        mono = to_mono(audio)
        if len(mono) < 512:
            return []

        peak = float(np.max(np.abs(mono)))
        if peak < 1e-5:
            return []
        mono = mono / peak

        cfg = self.config
        stft_mag = np.abs(librosa.stft(mono, n_fft=cfg.n_fft, hop_length=cfg.hop_length))
        freqs = librosa.fft_frequencies(sr=sample_rate, n_fft=cfg.n_fft)
        log_mag = np.log1p(100.0 * stft_mag)

        # Band-limited Superflux onset envelopes
        kick_flux = _superflux_band(log_mag, freqs, 35.0, 125.0, lag=2)
        snare_body_flux = _superflux_band(log_mag, freqs, 145.0, 340.0, lag=2)
        snare_wire_flux = _superflux_band(log_mag, freqs, 1800.0, 6500.0, lag=2)
        snare_flux = (0.50 * snare_body_flux + 0.50 * snare_wire_flux).astype(np.float32)
        tom_flux = _superflux_band(log_mag, freqs, 75.0, 320.0, lag=2)
        cym_flux = _superflux_band(log_mag, freqs, 6200.0, 16500.0, lag=1)

        # Zero-phase sub-band audio for accurate attack/decay & acoustic classification
        low_band = _bandpass(mono, sample_rate, 30.0, 130.0)
        mid_band = _bandpass(mono, sample_rate, 140.0, 2200.0)
        wire_band = _bandpass(mono, sample_rate, 2200.0, 7500.0)
        ride_band = _bandpass(mono, sample_rate, 2600.0, 6200.0)
        crash_band = _bandpass(mono, sample_rate, 5500.0, 14500.0)
        high_band = _highpass(mono, sample_rate, 6000.0)

        # Track-wide energy floors (reject silent intros/outros while keeping quiet verses)
        low_floor = max(0.022, 0.08 * float(np.percentile(np.abs(low_band), 99.0)))
        mid_floor = max(0.018, 0.07 * float(np.percentile(np.abs(mid_band), 99.0)))
        high_floor = max(0.010, 0.06 * float(np.percentile(np.abs(high_band), 99.0)))

        pre_s = int(0.005 * sample_rate)
        post_s = int(0.045 * sample_rate)
        hits: list[DrumHit] = []

        # 1. Kick detection (low sub-bass Superflux + sharp transient check)
        kick_times, kick_strengths = _adaptive_peaks(
            kick_flux,
            sample_rate,
            cfg.hop_length,
            delta=cfg.kick_delta,
            abs_floor=0.14,
            min_distance_sec=cfg.min_peak_distance_sec,
            local_window_sec=cfg.local_window_sec,
        )
        accepted_kicks: list[float] = []
        for t, strength in zip(kick_times, kick_strengths, strict=True):
            c = int(round(t * sample_rate))
            e_low = _rms_energy(low_band, c, pre_s, post_s)
            e_mid = _rms_energy(mid_band, c, pre_s, post_s)
            pre_low = _rms_energy(
                low_band, max(0, c - int(0.032 * sample_rate)), int(0.020 * sample_rate), 1
            )
            # Require genuine sub-bass thump and clear attack rise (rejects sustained bass drone)
            if e_low >= low_floor and e_low >= e_mid * 0.42 and e_low >= pre_low * 1.15:
                accepted_kicks.append(float(t))
                velocity = float(np.clip(0.40 + 0.50 * min(strength, 1.2), 0.25, 1.0))
                confidence = float(np.clip(e_low / (e_low + e_mid + 1e-6) + 0.15, 0.45, 0.98))
                hits.append(
                    DrumHit(
                        time_sec=round(float(t), 6),
                        piece=DrumPiece.KICK,
                        velocity=round(velocity, 3),
                        confidence=round(confidence, 3),
                    )
                )

        # 2. Snare & Toms detection (merged snare + tonal tom Superflux)
        snare_times, snare_strengths = _adaptive_peaks(
            snare_flux,
            sample_rate,
            cfg.hop_length,
            delta=cfg.mid_delta,
            abs_floor=0.14,
            min_distance_sec=cfg.min_peak_distance_sec,
            local_window_sec=cfg.local_window_sec,
        )
        tom_times, tom_strengths = _adaptive_peaks(
            tom_flux,
            sample_rate,
            cfg.hop_length,
            delta=cfg.mid_delta + 0.04,
            abs_floor=0.18,
            min_distance_sec=cfg.min_peak_distance_sec,
            local_window_sec=cfg.local_window_sec,
        )
        mid_times, mid_strengths = _merge_peak_streams(
            snare_times, snare_strengths, tom_times, tom_strengths, merge_window_sec=0.032
        )

        accepted_snares: list[float] = []
        for t, strength in zip(mid_times, mid_strengths, strict=True):
            c = int(round(t * sample_rate))
            e_low = _rms_energy(low_band, c, pre_s, post_s)
            e_mid = _rms_energy(mid_band, c, pre_s, post_s)
            e_wire = _rms_energy(wire_band, c, pre_s, post_s)
            e_high = _rms_energy(high_band, c, pre_s, post_s)

            if e_mid < mid_floor and e_wire < mid_floor * 1.1:
                continue

            near_kick = _has_nearby_time(float(t), accepted_kicks, cfg.simultaneous_window_sec)
            # Reject kick bleed into mid band unless strong snare wire crack is also present
            if near_kick and e_mid < e_low * 0.62 and e_wire < 0.045:
                continue

            # Reject pure cymbal/hi-hat hits bleeding down into upper mid
            if e_high > e_mid * 1.45 and e_mid < mid_floor * 2.2:
                continue

            seg_end = min(len(mono), c + int(0.068 * sample_rate))
            seg_start = max(0, c - int(0.005 * sample_rate))
            seg = mono[seg_start:seg_end]
            _, flatness, dom_freq, body_tonality = _spectral_features(seg, sample_rate)

            wire_ratio = e_wire / max(e_mid, 1e-6)
            # Snare: crisp snare wires (2.2-7.5 kHz) + shell body
            if wire_ratio >= 0.30 or (wire_ratio >= 0.19 and flatness >= 0.075):
                piece = DrumPiece.SNARE
                accepted_snares.append(float(t))
                confidence = float(np.clip(0.55 + 0.38 * min(wire_ratio, 1.0), 0.50, 0.98))
            else:
                # Strict tonal resonance gate for Toms -> eliminates phantom bleed toms
                if near_kick and e_mid < e_low * 0.85:
                    continue
                if e_mid < max(0.040, mid_floor * 2.0):
                    continue
                if body_tonality < 4.2 or e_high > e_mid * 0.80:
                    continue
                if dom_freq < 122.0:
                    piece = DrumPiece.TOM_FLOOR
                elif dom_freq < 175.0:
                    piece = DrumPiece.TOM_MID
                else:
                    piece = DrumPiece.TOM_HIGH
                confidence = float(np.clip(0.55 + 0.04 * min(body_tonality, 10.0), 0.60, 0.92))

            velocity = float(np.clip(0.40 + 0.50 * min(strength, 1.2), 0.25, 1.0))
            hits.append(
                DrumHit(
                    time_sec=round(float(t), 6),
                    piece=piece,
                    velocity=round(velocity, 3),
                    confidence=round(confidence, 3),
                )
            )

        # 3. Cymbals & Hi-Hat detection (high-band Superflux + net-decay classification)
        cym_times, cym_strengths = _adaptive_peaks(
            cym_flux,
            sample_rate,
            cfg.hop_length,
            delta=cfg.cymbal_delta,
            abs_floor=0.11,
            min_distance_sec=cfg.min_peak_distance_sec,
            local_window_sec=cfg.local_window_sec,
        )
        cym_centers = [int(round(float(t) * sample_rate)) for t in cym_times]

        # Precompute high-cymbal energies (5.5-14.5 kHz, above snare crack) for crash accents
        crash_energies = [
            _rms_energy(crash_band, c, pre_s, post_s) for c in cym_centers
        ]
        median_crash_e = float(np.median(crash_energies)) if crash_energies else 0.0

        for idx, (t, strength) in enumerate(zip(cym_times, cym_strengths, strict=True)):
            c = cym_centers[idx]
            next_c = cym_centers[idx + 1] if idx + 1 < len(cym_centers) else None
            e_mid = _rms_energy(mid_band, c, pre_s, post_s)
            e_high = _rms_energy(high_band, c, pre_s, post_s)
            e_ride = _rms_energy(ride_band, c, pre_s, post_s)
            e_crash = crash_energies[idx]

            if e_high < high_floor:
                continue

            near_snare = _has_nearby_time(float(t), accepted_snares, cfg.simultaneous_window_sec)
            # Filter out snare-wire bleed when snare hits without a distinct hi-hat/cymbal attack
            if near_snare and e_high < e_mid * 0.17 and strength < 0.45:
                continue

            short_decay, long_decay, vlong_decay = _estimate_cymbal_decay(
                high_band, c, sample_rate, next_c
            )
            seg_end = min(len(high_band), c + int(0.070 * sample_rate))
            seg_start = max(0, c - int(0.005 * sample_rate))
            centroid, flatness, _, _ = _spectral_features(high_band[seg_start:seg_end], sample_rate)

            ride_ping_ratio = e_ride / max(e_high, 1e-6)

            # True crash cymbals sustain past 220ms and stand out loudly above steady hats;
            # apply stricter gating when simultaneous with snare so snare reverb never fires Crash.
            if near_snare:
                is_crash = (
                    short_decay >= 0.52
                    and long_decay >= 0.40
                    and vlong_decay >= 0.34
                    and e_high >= e_mid * 0.42
                    and median_crash_e > 1e-6
                    and e_crash >= median_crash_e * 1.95
                )
            else:
                is_accented_crash = (
                    median_crash_e > 1e-6 and e_crash >= median_crash_e * 1.50
                ) or strength >= 0.68
                is_crash = (
                    short_decay >= 0.46
                    and long_decay >= 0.36
                    and vlong_decay >= 0.28
                    and is_accented_crash
                )

            if is_crash:
                piece = DrumPiece.CRASH
                confidence = 0.85
            elif short_decay >= 0.42 and long_decay >= (0.40 if near_snare else 0.30):
                if (
                    not near_snare
                    and ride_ping_ratio >= 1.55
                    and flatness < 0.16
                    and centroid < 8800.0
                ):
                    piece = DrumPiece.RIDE
                    confidence = 0.76
                else:
                    piece = DrumPiece.HIHAT_OPEN
                    confidence = 0.78
            else:
                if (
                    not near_snare
                    and ride_ping_ratio >= 1.70
                    and flatness < 0.15
                    and centroid < 8400.0
                ):
                    piece = DrumPiece.RIDE
                    confidence = 0.74
                else:
                    piece = DrumPiece.HIHAT_CLOSED
                    confidence = 0.84

            velocity = float(np.clip(0.38 + 0.52 * min(strength, 1.2), 0.22, 1.0))
            hits.append(
                DrumHit(
                    time_sec=round(float(t), 6),
                    piece=piece,
                    velocity=round(velocity, 3),
                    confidence=round(confidence, 3),
                )
            )

        hits.sort(key=lambda h: (h.time_sec, h.piece.value))
        return hits
