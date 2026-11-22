from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import librosa
import numpy as np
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
    """Tunable parameters for multi-band spectral drum transcription."""

    hop_length: int = 256
    min_peak_distance_sec: float = 0.065
    simultaneous_window_sec: float = 0.025
    kick_threshold: float = 0.22
    mid_threshold: float = 0.20
    cymbal_threshold: float = 0.16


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


def _onset_peaks(
    band_audio: np.ndarray,
    sr: int,
    hop_length: int,
    threshold: float,
    min_distance_sec: float,
) -> tuple[np.ndarray, np.ndarray]:
    """Detect onset peak times and normalized peak strengths in a filtered sub-band."""
    if float(np.max(np.abs(band_audio))) < 1e-4:
        return np.array([], dtype=np.float64), np.array([], dtype=np.float64)

    env = librosa.onset.onset_strength(y=band_audio, sr=sr, hop_length=hop_length)
    max_env = float(np.max(env))
    if max_env <= 1e-6:
        return np.array([], dtype=np.float64), np.array([], dtype=np.float64)

    norm_env = env / max_env
    distance_frames = max(1, int(round(min_distance_sec * sr / hop_length)))
    peaks, _ = find_peaks(
        norm_env,
        height=threshold,
        prominence=threshold * 0.45,
        distance=distance_frames,
    )
    times = librosa.frames_to_time(peaks, sr=sr, hop_length=hop_length)
    strengths = norm_env[peaks]
    return times, strengths


def _spectral_features(
    segment: np.ndarray, sr: int
) -> tuple[float, float, float]:
    """Return `(spectral_centroid_hz, spectral_flatness, dominant_freq_hz)` for a hit window."""
    if len(segment) < 64 or float(np.max(np.abs(segment))) < 1e-6:
        return 0.0, 0.0, 0.0

    window = np.hanning(len(segment))
    mag = np.abs(np.fft.rfft(segment * window)) + 1e-10
    freqs = np.fft.rfftfreq(len(segment), d=1.0 / sr)

    centroid = float(np.sum(freqs * mag) / np.sum(mag))
    geo_mean = float(np.exp(np.mean(np.log(mag))))
    arith_mean = float(np.mean(mag))
    flatness = float(np.clip(geo_mean / max(arith_mean, 1e-10), 0.0, 1.0))

    # Dominant pitched frequency in tom/snare body range (60-450 Hz)
    body_mask = (freqs >= 60.0) & (freqs <= 450.0)
    if np.any(body_mask):
        body_freqs = freqs[body_mask]
        body_mag = mag[body_mask]
        dom_freq = float(body_freqs[int(np.argmax(body_mag))])
    else:
        dom_freq = 0.0

    return centroid, flatness, dom_freq


def _estimate_cymbal_decay(
    band_audio: np.ndarray,
    center: int,
    sr: int,
    next_center: int | None = None,
) -> tuple[float, float]:
    """Return `(short_decay_ratio, long_decay_ratio)` clipped before the next cymbal hit.

    Clipping the tail window strictly before `next_center` prevents fast 8th/16th-note
    closed hi-hat patterns from leaking the next hit's attack into the current hit's tail.
    """
    attack = _rms_energy(band_audio, center, pre=int(0.004 * sr), post=int(0.032 * sr))
    if attack < 1e-6:
        return 0.0, 0.0

    guard = int(0.020 * sr)
    max_end = len(band_audio)
    if next_center is not None:
        max_end = min(max_end, max(center, next_center - guard))

    short_start = center + int(0.045 * sr)
    short_end = min(max_end, center + int(0.120 * sr))
    if short_end - short_start >= int(0.015 * sr):
        short_tail = float(np.sqrt(np.mean(band_audio[short_start:short_end] ** 2)))
        short_ratio = short_tail / attack
    else:
        short_ratio = 0.0

    long_start = center + int(0.120 * sr)
    long_end = min(max_end, center + int(0.280 * sr))
    if long_end - long_start >= int(0.025 * sr):
        long_tail = float(np.sqrt(np.mean(band_audio[long_start:long_end] ** 2)))
        long_ratio = long_tail / attack
    else:
        long_ratio = short_ratio

    return float(short_ratio), float(long_ratio)


def _has_nearby_time(t: float, times: list[float], window: float) -> bool:
    return any(abs(t - other) <= window for other in times)


class SpectralDrumTranscriber:
    """Multi-band spectral drum transcriber supporting simultaneous drum hits.

    Uses three complementary frequency bands so simultaneous hits (e.g. kick + hi-hat
    or snare + hi-hat) are detected independently rather than masking each other.
    """

    def __init__(self, config: SpectralTranscriberConfig | None = None) -> None:
        self.config = config or SpectralTranscriberConfig()

    def transcribe(
        self, audio: np.ndarray, sample_rate: int = DEFAULT_SAMPLE_RATE
    ) -> list[DrumHit]:
        mono = to_mono(audio)
        if len(mono) < 256:
            return []

        peak = float(np.max(np.abs(mono)))
        if peak < 1e-5:
            return []
        mono = mono / peak

        cfg = self.config
        low_band = _bandpass(mono, sample_rate, 30.0, 130.0)
        mid_band = _bandpass(mono, sample_rate, 140.0, 2200.0)
        wire_band = _bandpass(mono, sample_rate, 2200.0, 7500.0)
        high_band = _highpass(mono, sample_rate, 6000.0)

        pre_s = int(0.005 * sample_rate)
        post_s = int(0.045 * sample_rate)
        hits: list[DrumHit] = []

        # 1. Kick detection (low sub-bass band)
        kick_times, kick_strengths = _onset_peaks(
            low_band, sample_rate, cfg.hop_length, cfg.kick_threshold, cfg.min_peak_distance_sec
        )
        accepted_kicks: list[float] = []
        for t, strength in zip(kick_times, kick_strengths, strict=True):
            c = int(round(t * sample_rate))
            e_low = _rms_energy(low_band, c, pre_s, post_s)
            e_mid = _rms_energy(mid_band, c, pre_s, post_s)
            if e_low >= 0.04 and e_low >= e_mid * 0.45:
                accepted_kicks.append(float(t))
                velocity = float(np.clip(0.45 + 0.55 * strength, 0.25, 1.0))
                confidence = float(np.clip(e_low / (e_low + e_mid + 1e-6), 0.4, 0.98))
                hits.append(
                    DrumHit(
                        time_sec=round(float(t), 6),
                        piece=DrumPiece.KICK,
                        velocity=round(velocity, 3),
                        confidence=round(confidence, 3),
                    )
                )

        # 2. Snare & Toms detection (mid band)
        mid_times, mid_strengths = _onset_peaks(
            mid_band, sample_rate, cfg.hop_length, cfg.mid_threshold, cfg.min_peak_distance_sec
        )
        accepted_snares: list[float] = []
        for t, strength in zip(mid_times, mid_strengths, strict=True):
            c = int(round(t * sample_rate))
            e_low = _rms_energy(low_band, c, pre_s, post_s)
            e_mid = _rms_energy(mid_band, c, pre_s, post_s)
            e_wire = _rms_energy(wire_band, c, pre_s, post_s)
            e_high = _rms_energy(high_band, c, pre_s, post_s)

            # Reject pure kick bleed into mid band
            if _has_nearby_time(float(t), accepted_kicks, cfg.simultaneous_window_sec):
                if e_mid < e_low * 0.55 and e_wire < 0.05:
                    continue

            # Reject pure cymbal/hi-hat hits bleeding down into upper mid
            if e_high > e_mid * 1.4 and e_mid < 0.05:
                continue

            seg_end = min(len(mono), c + int(0.065 * sample_rate))
            seg_start = max(0, c - int(0.005 * sample_rate))
            seg = mono[seg_start:seg_end]
            _, flatness, dom_freq = _spectral_features(seg, sample_rate)

            wire_ratio = e_wire / max(e_mid, 1e-6)
            # Snare has strong wire noise (2.2-7.5 kHz) and higher spectral flatness
            if wire_ratio >= 0.28 or (wire_ratio >= 0.18 and flatness >= 0.08):
                piece = DrumPiece.SNARE
                accepted_snares.append(float(t))
                confidence = float(np.clip(0.55 + 0.4 * min(wire_ratio, 1.0), 0.5, 0.98))
            else:
                # Tonal mid hit -> classify into floor / mid / high tom by fundamental
                if dom_freq < 120.0:
                    piece = DrumPiece.TOM_FLOOR
                elif dom_freq < 175.0:
                    piece = DrumPiece.TOM_MID
                else:
                    piece = DrumPiece.TOM_HIGH
                confidence = 0.72

            velocity = float(np.clip(0.45 + 0.55 * strength, 0.25, 1.0))
            hits.append(
                DrumHit(
                    time_sec=round(float(t), 6),
                    piece=piece,
                    velocity=round(velocity, 3),
                    confidence=round(confidence, 3),
                )
            )

        # 3. Cymbals & Hi-Hat detection (high band >= 6 kHz)
        cym_times, cym_strengths = _onset_peaks(
            high_band, sample_rate, cfg.hop_length, cfg.cymbal_threshold, cfg.min_peak_distance_sec
        )
        cym_centers = [int(round(float(t) * sample_rate)) for t in cym_times]
        for idx, (t, strength) in enumerate(zip(cym_times, cym_strengths, strict=True)):
            c = cym_centers[idx]
            next_c = cym_centers[idx + 1] if idx + 1 < len(cym_centers) else None
            e_mid = _rms_energy(mid_band, c, pre_s, post_s)
            e_high = _rms_energy(high_band, c, pre_s, post_s)

            if e_high < 0.015:
                continue

            # Filter out snare wire bleed when no distinct cymbal attack is present
            if _has_nearby_time(float(t), accepted_snares, cfg.simultaneous_window_sec):
                if e_high < e_mid * 0.22:
                    continue

            short_decay, long_decay = _estimate_cymbal_decay(high_band, c, sample_rate, next_c)
            seg_end = min(len(high_band), c + int(0.070 * sample_rate))
            seg_start = max(0, c - int(0.005 * sample_rate))
            centroid, flatness, _ = _spectral_features(high_band[seg_start:seg_end], sample_rate)

            if short_decay >= 0.55 and long_decay >= 0.42 and strength >= 0.58:
                piece = DrumPiece.CRASH
            elif short_decay >= 0.32:
                if flatness < 0.22 and centroid < 9200.0:
                    piece = DrumPiece.RIDE
                else:
                    piece = DrumPiece.HIHAT_OPEN
            else:
                if centroid < 8500.0 and flatness < 0.20:
                    piece = DrumPiece.RIDE
                else:
                    piece = DrumPiece.HIHAT_CLOSED

            velocity = float(np.clip(0.40 + 0.60 * strength, 0.2, 1.0))
            hits.append(
                DrumHit(
                    time_sec=round(float(t), 6),
                    piece=piece,
                    velocity=round(velocity, 3),
                    confidence=0.75,
                )
            )

        hits.sort(key=lambda h: (h.time_sec, h.piece.value))
        return hits
