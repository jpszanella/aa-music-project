from __future__ import annotations

import json
from pathlib import Path

from typer.testing import CliRunner

from aa_drums.audio import save_audio
from aa_drums.cli import app
from aa_drums.models import DrumPiece
from aa_drums.pipeline import PIPELINE_STAGES, PipelineConfig, run_pipeline
from aa_drums.transcribe import SpectralDrumTranscriber
from tests.conftest import synthesize_drum_track


def _build_rock_groove_events(bars: int = 4, bpm: float = 120.0) -> list[tuple[float, DrumPiece]]:
    beat_sec = 60.0 / bpm
    eighth_sec = beat_sec / 2.0
    events: list[tuple[float, DrumPiece]] = []
    for bar in range(bars):
        bar_start = bar * 4 * beat_sec
        for eighth in range(8):
            t = bar_start + eighth * eighth_sec
            events.append((t, DrumPiece.HIHAT_CLOSED))
        # Kick on 1 & 3, Snare on 2 & 4
        events.append((bar_start + 0 * beat_sec, DrumPiece.KICK))
        events.append((bar_start + 1 * beat_sec, DrumPiece.SNARE))
        events.append((bar_start + 2 * beat_sec, DrumPiece.KICK))
        events.append((bar_start + 3 * beat_sec, DrumPiece.SNARE))
    return events


def test_pipeline_end_to_end_on_synthetic_rock_groove(tmp_path: Path) -> None:
    sr = 44_100
    events = _build_rock_groove_events(bars=4, bpm=120.0)
    audio = synthesize_drum_track(events, duration_sec=8.2, sample_rate=sr)
    wav_path = save_audio(tmp_path / "rock_120bpm.wav", audio, sample_rate=sr)

    out_dir = tmp_path / "out"
    artifacts = run_pipeline(
        wav_path,
        out_dir,
        config=PipelineConfig(skip_separation=True, bpm_hint=120.0),
    )

    assert 116.0 <= artifacts.bpm_avg <= 124.0
    assert artifacts.measure_count >= 4
    assert artifacts.sync_map_path.exists()
    assert artifacts.musicxml_path.exists()
    assert artifacts.midi_path.exists()
    assert artifacts.pdf_path.exists()
    assert artifacts.pdf_path.read_bytes().startswith(b"%PDF-")
    assert artifacts.svg_path.exists()
    assert artifacts.html_path.exists()
    assert artifacts.report_path.exists()

    report = json.loads(artifacts.report_path.read_text(encoding="utf-8"))
    piece_counts = report["piece_counts"]

    # Simultaneous kick+hat and snare+hat should all be present in the rock groove
    assert piece_counts.get("kick", 0) >= 6
    assert piece_counts.get("snare", 0) >= 6
    assert piece_counts.get("hihat_closed", 0) >= 20


def test_pipeline_mp3_full_song_with_hpss_separation(tmp_path: Path) -> None:
    import numpy as np
    import soundfile as sf

    sr = 44_100
    events = _build_rock_groove_events(bars=4, bpm=120.0)
    drums = synthesize_drum_track(events, duration_sec=8.2, sample_rate=sr)
    t = np.arange(len(drums), dtype=np.float32) / sr
    full_mix = np.clip(drums + 0.15 * np.sin(2.0 * np.pi * 110.0 * t), -0.95, 0.95).astype(
        np.float32
    )
    mp3_path = tmp_path / "full_song.mp3"
    sf.write(str(mp3_path), full_mix, sr, format="MP3")

    out_dir = tmp_path / "mp3_out"
    artifacts = run_pipeline(
        mp3_path,
        out_dir,
        config=PipelineConfig(
            skip_separation=False,
            separation_backend="hpss",
            bpm_hint=120.0,
        ),
    )
    assert artifacts.separation_engine == "hpss"
    assert artifacts.drums_audio_path is not None and artifacts.drums_audio_path.exists()
    assert artifacts.drumless_audio_path is not None and artifacts.drumless_audio_path.exists()
    assert artifacts.pdf_path.exists() and artifacts.pdf_path.read_bytes().startswith(b"%PDF-")
    assert artifacts.svg_path.exists()
    assert artifacts.hit_count > 0


def test_pipeline_reports_stages_in_order(tmp_path: Path) -> None:
    sr = 44_100
    events = _build_rock_groove_events(bars=2, bpm=120.0)
    audio = synthesize_drum_track(events, duration_sec=4.2, sample_rate=sr)
    wav_path = save_audio(tmp_path / "stages.wav", audio, sample_rate=sr)

    stages: list[str] = []
    run_pipeline(
        wav_path,
        tmp_path / "stages_out",
        config=PipelineConfig(skip_separation=True, bpm_hint=120.0),
        on_stage=stages.append,
    )

    assert stages == [stage_id for stage_id, _, _ in PIPELINE_STAGES]


def test_transcriber_detects_toms_open_hat_and_crash() -> None:
    sr = 44_100
    events = [
        (0.2, DrumPiece.KICK),
        (0.7, DrumPiece.SNARE),
        (1.2, DrumPiece.TOM_HIGH),
        (1.7, DrumPiece.TOM_MID),
        (2.2, DrumPiece.TOM_FLOOR),
        (2.8, DrumPiece.HIHAT_OPEN),
        (3.6, DrumPiece.CRASH),
    ]
    audio = synthesize_drum_track(events, duration_sec=4.6, sample_rate=sr)
    hits = SpectralDrumTranscriber().transcribe(audio, sample_rate=sr)
    detected_pieces = {h.piece for h in hits}

    assert DrumPiece.KICK in detected_pieces
    assert DrumPiece.SNARE in detected_pieces
    assert DrumPiece.CRASH in detected_pieces
    assert any(
        p in detected_pieces
        for p in (DrumPiece.TOM_HIGH, DrumPiece.TOM_MID, DrumPiece.TOM_FLOOR)
    )


def test_cli_transcribe_command(tmp_path: Path) -> None:
    sr = 44_100
    events = _build_rock_groove_events(bars=2, bpm=120.0)
    audio = synthesize_drum_track(events, duration_sec=4.2, sample_rate=sr)
    wav_path = save_audio(tmp_path / "cli_demo.wav", audio, sample_rate=sr)
    out_dir = tmp_path / "cli_out"

    runner = CliRunner()
    result = runner.invoke(
        app,
        [
            "transcribe",
            str(wav_path),
            "--skip-separation",
            "--bpm-hint",
            "120",
            "-o",
            str(out_dir),
        ],
    )
    assert result.exit_code == 0, result.output
    assert (out_dir / "sheet.pdf").exists()
    assert (out_dir / "sheet.svg").exists()
    assert (out_dir / "sheet.html").exists()
    assert (out_dir / "sheet.musicxml").exists()
    assert (out_dir / "drums.mid").exists()
    assert (out_dir / "sync_map.json").exists()
