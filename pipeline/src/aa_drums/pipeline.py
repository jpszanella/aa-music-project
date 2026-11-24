from __future__ import annotations

import json
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from aa_drums.audio import DEFAULT_SAMPLE_RATE, load_audio, save_audio
from aa_drums.beats import track_beats
from aa_drums.engrave import write_midi, write_musicxml
from aa_drums.models import TranscriptionArtifacts
from aa_drums.quantize import quantize_hits
from aa_drums.render import write_sheet_html, write_sheet_pdf, write_sheet_svg
from aa_drums.separate import SeparationBackend, separate_drums
from aa_drums.transcribe import DrumTranscriber, SpectralDrumTranscriber

PIPELINE_STAGES: tuple[tuple[str, str, int], ...] = (
    ("load", "Carregando áudio", 5),
    ("separate", "Separando bateria", 40),
    ("beats", "Detectando andamento e compassos", 15),
    ("transcribe", "Transcrevendo peças", 20),
    ("quantize", "Quantizando notas", 5),
    ("engrave", "Gerando partitura", 15),
)
"""Etapas do pipeline na ordem de execução: (id, rótulo em pt-BR, peso relativo)."""

StageCallback = Callable[[str], None]


@dataclass
class PipelineConfig:
    """Configuration for an end-to-end drum transcription run."""

    sample_rate: int = DEFAULT_SAMPLE_RATE
    skip_separation: bool = False
    separation_backend: SeparationBackend = "auto"
    save_stems: bool = True
    demucs_model: str = "htdemucs"
    device: str = "auto"
    beats_per_measure: int = 4
    beat_unit: int = 4
    subdivisions_per_beat: int = 4
    bpm_hint: float | None = None
    title: str | None = None


def run_pipeline(
    audio_path: Path | str,
    output_dir: Path | str,
    config: PipelineConfig | None = None,
    transcriber: DrumTranscriber | None = None,
    on_stage: StageCallback | None = None,
) -> TranscriptionArtifacts:
    """Run the full drum transcription pipeline on an audio file.

    Steps:
    1. Load input audio (MP3, WAV, FLAC, OGG, etc.).
    2. Separate drums + drumless stems via HTDemucs or HPSS (unless `skip_separation=True`).
    3. Track beats and downbeats to produce a drift-free `SyncMap`.
    4. Transcribe drum hits across all supported drumset pieces.
    5. Quantize hits relative to detected beats.
    6. Engrave client-ready PDF, SVG, printable HTML, MusicXML, General MIDI, sync_map, and report.
    """
    cfg = config or PipelineConfig()
    in_path = Path(audio_path)
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    def _enter(stage: str) -> None:
        if on_stage is not None:
            on_stage(stage)

    _enter("load")
    title = cfg.title or in_path.stem.replace("_", " ").replace("-", " ").strip().title()
    audio, sr = load_audio(in_path, sample_rate=cfg.sample_rate, mono=False)

    drums_audio_path: Path | None = None
    drumless_audio_path: Path | None = None
    separation_engine = "none"

    _enter("separate")
    if cfg.skip_separation:
        drums_audio = audio
    else:
        stems = separate_drums(
            audio=audio,
            sample_rate=sr,
            model_name=cfg.demucs_model,
            device=cfg.device,
            backend=cfg.separation_backend,
        )
        drums_audio = stems.drums
        separation_engine = stems.engine
        if cfg.save_stems:
            drums_audio_path = save_audio(out_dir / "drums.wav", stems.drums, sample_rate=sr)
            drumless_audio_path = save_audio(
                out_dir / "drumless.wav", stems.drumless, sample_rate=sr
            )

    # When HTDemucs isolates clean drums, weight heavily toward the drum stem for
    # laser-sharp beat/backbeat detection while keeping 15% of the full mix so
    # drumless intros (e.g. solo guitar/piano) stay metrically anchored.
    if separation_engine == "htdemucs":
        n = min(audio.shape[-1], drums_audio.shape[-1])
        beat_source = (0.85 * drums_audio[..., :n] + 0.15 * audio[..., :n]).astype(
            drums_audio.dtype
        )
    elif cfg.skip_separation:
        beat_source = drums_audio
    else:
        beat_source = audio
    _enter("beats")
    sync_map = track_beats(
        audio=beat_source,
        sample_rate=sr,
        beats_per_measure=cfg.beats_per_measure,
        beat_unit=cfg.beat_unit,
        bpm_hint=cfg.bpm_hint,
    )

    _enter("transcribe")
    active_transcriber = transcriber or SpectralDrumTranscriber()
    raw_hits = active_transcriber.transcribe(drums_audio, sample_rate=sr)

    _enter("quantize")
    score = quantize_hits(
        hits=raw_hits,
        sync_map=sync_map,
        subdivisions_per_beat=cfg.subdivisions_per_beat,
        title=title,
    )

    _enter("engrave")
    sync_map_path = out_dir / "sync_map.json"
    sync_map_path.write_text(sync_map.model_dump_json(indent=2), encoding="utf-8")

    musicxml_path = write_musicxml(score, out_dir / "sheet.musicxml")
    midi_path = write_midi(score, out_dir / "drums.mid")
    pdf_path = write_sheet_pdf(score, out_dir / "sheet.pdf")
    svg_path = write_sheet_svg(score, out_dir / "sheet.svg")
    html_path = write_sheet_html(score, out_dir / "sheet.html")

    piece_counts = Counter(hit.piece.value for hit in score.hits)
    report = {
        "title": title,
        "input_file": str(in_path),
        "separation_engine": separation_engine,
        "bpm_avg": sync_map.bpm_avg,
        "time_signature": sync_map.time_signature,
        "duration_sec": sync_map.duration_sec,
        "measure_count": len(sync_map.measures),
        "raw_hit_count": len(raw_hits),
        "quantized_hit_count": len(score.hits),
        "piece_counts": dict(sorted(piece_counts.items())),
    }
    report_path = out_dir / "report.json"
    report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")

    return TranscriptionArtifacts(
        output_dir=out_dir,
        drums_audio_path=drums_audio_path,
        drumless_audio_path=drumless_audio_path,
        sync_map_path=sync_map_path,
        musicxml_path=musicxml_path,
        midi_path=midi_path,
        pdf_path=pdf_path,
        svg_path=svg_path,
        html_path=html_path,
        report_path=report_path,
        bpm_avg=sync_map.bpm_avg,
        measure_count=len(sync_map.measures),
        hit_count=len(score.hits),
        separation_engine=separation_engine,
    )
