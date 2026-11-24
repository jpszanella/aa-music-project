from __future__ import annotations

from collections import Counter

import numpy as np

from aa_drums.beats import track_beats
from aa_drums.models import DrumPiece
from aa_drums.quantize import quantize_hits
from aa_drums.transcribe import SpectralDrumTranscriber
from tests.conftest import synthesize_drum_track


def _rock_groove(bars: int, bpm: float, start_offset: float = 0.0) -> list[tuple[float, DrumPiece]]:
    beat_sec = 60.0 / bpm
    eighth_sec = beat_sec / 2.0
    events: list[tuple[float, DrumPiece]] = []
    for bar in range(bars):
        b0 = start_offset + bar * 4 * beat_sec
        for e in range(8):
            events.append((b0 + e * eighth_sec, DrumPiece.HIHAT_CLOSED))
        events.extend(
            [
                (b0 + 0.0, DrumPiece.KICK),
                (b0 + beat_sec, DrumPiece.SNARE),
                (b0 + 2.0 * beat_sec, DrumPiece.KICK),
                (b0 + 3.0 * beat_sec, DrumPiece.SNARE),
            ]
        )
    return events


def test_fast_rock_tempo_disambiguation_without_bpm_hint() -> None:
    """Ensure 158 BPM grooves lock onto ~158 BPM instead of 2/3-time (~105) or half-time."""
    sr = 44_100
    bpm = 158.0
    events = _rock_groove(bars=8, bpm=bpm)
    duration = 8 * 4 * (60.0 / bpm) + 0.4
    audio = synthesize_drum_track(events, duration_sec=duration, sample_rate=sr)

    sync_map = track_beats(audio, sample_rate=sr, bpm_hint=None)
    assert 152.0 <= sync_map.bpm_avg <= 164.0

    # Verify downbeat alignment places Snare on beats 2 & 4 (slots 4 & 12)
    hits = SpectralDrumTranscriber().transcribe(audio, sample_rate=sr)
    score = quantize_hits(hits, sync_map, subdivisions_per_beat=4)
    snare_slots = Counter(h.slot for h in score.hits if h.piece == DrumPiece.SNARE)
    on_backbeat = snare_slots[4] + snare_slots[12]
    total_snares = sum(snare_slots.values())
    assert total_snares >= 12
    assert on_backbeat / total_snares >= 0.80


def test_downbeat_alignment_recovers_backbeat_when_track_starts_on_beat_2() -> None:
    """If audio starts with an upbeat/lead-in, downbeat aligner still puts snare on beats 2 & 4."""
    sr = 44_100
    bpm = 112.0
    beat_sec = 60.0 / bpm
    # Start groove shifted by 1 beat (so beat 0 in audio is actually beat 2 = snare)
    events = [(0.0, DrumPiece.SNARE), (0.0, DrumPiece.HIHAT_CLOSED)]
    events.extend(_rock_groove(bars=6, bpm=bpm, start_offset=beat_sec))
    duration = (6 * 4 + 2) * beat_sec
    audio = synthesize_drum_track(events, duration_sec=duration, sample_rate=sr)

    sync_map = track_beats(audio, sample_rate=sr, bpm_hint=bpm)
    hits = SpectralDrumTranscriber().transcribe(audio, sample_rate=sr)
    score = quantize_hits(hits, sync_map, subdivisions_per_beat=4)

    snare_slots = Counter(h.slot for h in score.hits if h.piece == DrumPiece.SNARE)
    kick_slots = Counter(h.slot for h in score.hits if h.piece == DrumPiece.KICK)
    assert (snare_slots[4] + snare_slots[12]) > (snare_slots[0] + snare_slots[8])
    assert (kick_slots[0] + kick_slots[8]) > (kick_slots[4] + kick_slots[12])


def test_adaptive_transcriber_preserves_quiet_verse_before_loud_chorus() -> None:
    """Adaptive Superflux must detect quiet verse hits even when a much louder chorus follows."""
    sr = 44_100
    bpm = 120.0
    verse_events = _rock_groove(bars=4, bpm=bpm)
    chorus_events = _rock_groove(bars=4, bpm=bpm)
    chorus_events.append((0.0, DrumPiece.CRASH))

    verse = synthesize_drum_track(verse_events, duration_sec=8.0, sample_rate=sr) * 0.25
    chorus = synthesize_drum_track(chorus_events, duration_sec=8.2, sample_rate=sr) * 1.0
    combined = np.concatenate([verse, chorus]).astype(np.float32)

    hits = SpectralDrumTranscriber().transcribe(combined, sample_rate=sr)
    verse_hits = [h for h in hits if h.time_sec < 7.9]
    verse_counts = Counter(h.piece for h in verse_hits)

    # Quiet verse (4 bars = 8 kicks, 8 snares, 32 closed hats) must not be crushed by loud chorus
    assert verse_counts[DrumPiece.KICK] >= 6
    assert verse_counts[DrumPiece.SNARE] >= 6
    assert verse_counts[DrumPiece.HIHAT_CLOSED] >= 20
    # Clean rock groove should not hallucinate phantom toms or rides
    assert verse_counts[DrumPiece.RIDE] == 0
    assert (
        verse_counts[DrumPiece.TOM_HIGH]
        + verse_counts[DrumPiece.TOM_MID]
        + verse_counts[DrumPiece.TOM_FLOOR]
    ) == 0
