from __future__ import annotations

import json
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from aa_drums.audio import DEFAULT_SAMPLE_RATE, load_audio, save_audio
from aa_drums.beats import track_beats
from aa_drums.engrave import write_midi, write_musicxml
from aa_drums.features import FRAMES_PER_SEC
from aa_drums.meter import format_meter_map
from aa_drums.models import QuantizedScore, TranscriptionArtifacts
from aa_drums.neural import NeuralDrumTranscriber
from aa_drums.quantize import quantize_hits
from aa_drums.render import write_sheet_html, write_sheet_pdf, write_sheet_svg
from aa_drums.separate import SeparationBackend, separate_drums
from aa_drums.tab import write_tab
from aa_drums.transcribe import DrumTranscriber, SpectralDrumTranscriber
from aa_drums.validate import validate_musicxml, validate_score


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
    meter: str | None = None  # None (4/4), "auto" or "7/8x16,4/4x2"
    engine: Literal["auto", "neural", "spectral"] = "auto"


def rhythm_shapes(score: QuantizedScore) -> list[dict]:
    """Each measure as slots on a circle, for the geometric view of the web app."""
    hits: dict[int, dict[str, list[int]]] = {}
    for hit in sorted(score.hits, key=lambda h: h.slot):
        hits.setdefault(hit.measure, {}).setdefault(hit.piece.value, []).append(hit.slot)
    return [
        {"measure": m.number, "slots": score.slots_in(m), "hits": hits.get(m.number, {})}
        for m in score.sync_map.measures
    ]


def run_pipeline(
    audio_path: Path | str,
    output_dir: Path | str,
    config: PipelineConfig | None = None,
    transcriber: DrumTranscriber | None = None,
    on_stage: Callable[[str], None] = lambda stage: None,
) -> TranscriptionArtifacts:
    """Run the full drum transcription pipeline on an audio file.

    Steps:
    1. Load input audio (MP3, WAV, FLAC, OGG, etc.).
    2. Separate drums + drumless stems via HTDemucs or HPSS (unless `skip_separation=True`).
    3. Track beats and downbeats to produce a drift-free `SyncMap`.
    4. Transcribe drum hits across all supported drumset pieces.
    5. Quantize hits relative to detected beats.
    6. Engrave client-ready PDF, SVG, printable HTML, MusicXML, General MIDI, sync_map, and report.

    `on_stage` is called as each visible stage begins: separate, transcribe, rhythm, engrave.
    """
    cfg = config or PipelineConfig()
    in_path = Path(audio_path)
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    title = cfg.title or in_path.stem.replace("_", " ").replace("-", " ").strip().title()
    audio, sr = load_audio(in_path, sample_rate=cfg.sample_rate, mono=False)

    drums_audio_path: Path | None = None
    drumless_audio_path: Path | None = None
    separation_engine = "none"

    if cfg.skip_separation:
        drums_audio = audio
    else:
        on_stage("separate")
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
    on_stage("transcribe")
    active_transcriber = transcriber
    if active_transcriber is None:
        # The model was trained on drums alone. With other instruments bleeding through the
        # crude HPSS separation it scores below the spectral rules, so `auto` avoids it there.
        neural = cfg.engine == "neural" or (cfg.engine == "auto" and separation_engine != "hpss")
        active_transcriber = NeuralDrumTranscriber() if neural else SpectralDrumTranscriber()

    activations = drum_curves = None
    if isinstance(active_transcriber, NeuralDrumTranscriber):
        # When forced on a mix without HTDemucs, the full mix beats the HPSS residue.
        model_audio = drums_audio if separation_engine != "hpss" else audio
        acts = active_transcriber.activations(model_audio, sample_rate=sr)
        activations = (acts.beat, acts.downbeat, FRAMES_PER_SEC)
        drum_curves = (acts.drums, FRAMES_PER_SEC)
        raw_hits = active_transcriber.decode(acts)
    else:
        raw_hits = active_transcriber.transcribe(drums_audio, sample_rate=sr)
        if transcriber is None:
            # Even when the rules give the notes, the model is far better at finding the bars.
            acts = NeuralDrumTranscriber().activations(audio, sample_rate=sr)
            if cfg.meter:
                drum_curves = (acts.drums, FRAMES_PER_SEC)
            else:
                activations = (acts.beat, acts.downbeat, FRAMES_PER_SEC)

    on_stage("rhythm")
    sync_map = track_beats(
        audio=beat_source,
        sample_rate=sr,
        beats_per_measure=cfg.beats_per_measure,
        beat_unit=cfg.beat_unit,
        bpm_hint=cfg.bpm_hint,
        activations=activations,
        meter=cfg.meter,
        drum_curves=drum_curves,
    )

    score = quantize_hits(
        hits=raw_hits,
        sync_map=sync_map,
        subdivisions_per_beat=cfg.subdivisions_per_beat,
        title=title,
    )
    sync_map = score.sync_map  # may include a pickup measure

    on_stage("engrave")
    sync_map_path = out_dir / "sync_map.json"
    sync_map_path.write_text(sync_map.model_dump_json(indent=2), encoding="utf-8")

    musicxml_path = write_musicxml(score, out_dir / "sheet.musicxml")
    midi_path = write_midi(score, out_dir / "drums.mid")
    pdf_path = write_sheet_pdf(score, out_dir / "sheet.pdf")
    svg_path = write_sheet_svg(score, out_dir / "sheet.svg")
    html_path = write_sheet_html(score, out_dir / "sheet.html")
    tab_path = write_tab(score, out_dir / "drums.txt")
    issues = validate_score(score) + validate_musicxml(
        musicxml_path.read_text(encoding="utf-8"), score
    )

    rhythm_path = out_dir / "rhythm.json"
    rhythm_path.write_text(json.dumps(rhythm_shapes(score)), encoding="utf-8")

    piece_counts = Counter(hit.piece.value for hit in score.hits)
    report = {
        "title": title,
        "input_file": str(in_path),
        "separation_engine": separation_engine,
        "transcription_engine": type(active_transcriber).__name__,
        "bpm_avg": sync_map.bpm_avg,
        "time_signature": sync_map.time_signature,
        "meter_map": format_meter_map(sync_map.measures),
        "duration_sec": sync_map.duration_sec,
        "measure_count": len(sync_map.measures),
        "raw_hit_count": len(raw_hits),
        "quantized_hit_count": len(score.hits),
        "piece_counts": dict(sorted(piece_counts.items())),
        "validation": [issue.as_dict() for issue in issues],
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
        tab_path=tab_path,
        report_path=report_path,
        bpm_avg=sync_map.bpm_avg,
        measure_count=len(sync_map.measures),
        hit_count=len(score.hits),
        separation_engine=separation_engine,
    )
