from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console
from rich.table import Table

from aa_drums.pipeline import PipelineConfig, run_pipeline

app = typer.Typer(
    name="aa-drums",
    help="Convert audio tracks into PAS-standard drum sheet music (MusicXML), MIDI, and sync maps.",
    no_args_is_help=True,
)
console = Console()


@app.command()
def transcribe(
    audio_file: Annotated[
        Path,
        typer.Argument(exists=True, dir_okay=False, readable=True, help="Input audio file."),
    ],
    output_dir: Annotated[
        Path,
        typer.Option("-o", "--output", help="Directory where output artifacts will be written."),
    ] = Path("output"),
    skip_separation: Annotated[
        bool,
        typer.Option(
            "--skip-separation",
            help="Skip HTDemucs source separation (use when input is already isolated drums).",
        ),
    ] = False,
    no_stems: Annotated[
        bool,
        typer.Option("--no-stems", help="Do not save separated drums/drumless WAV stems."),
    ] = False,
    subdivision: Annotated[
        int,
        typer.Option(
            "--subdivision",
            help="Quantization grid: 8 (eighth notes) or 16 (sixteenth notes).",
        ),
    ] = 16,
    bpm_hint: Annotated[
        float | None,
        typer.Option("--bpm-hint", help="Optional approximate BPM to guide beat tracking."),
    ] = None,
    device: Annotated[
        str,
        typer.Option("--device", help="PyTorch device for HTDemucs: auto, cpu, cuda, mps."),
    ] = "auto",
    title: Annotated[
        str | None,
        typer.Option("--title", help="Title shown on the generated drum sheet."),
    ] = None,
) -> None:
    """Transcribe an audio file into drum sheet music (MusicXML + MIDI + sync_map.json)."""
    if subdivision not in (8, 16):
        console.print("[red]Error:[/red] --subdivision must be 8 or 16.")
        raise typer.Exit(code=2)

    config = PipelineConfig(
        skip_separation=skip_separation,
        save_stems=not no_stems,
        device=device,
        subdivisions_per_beat=subdivision // 4,
        bpm_hint=bpm_hint,
        title=title,
    )

    with console.status(f"[bold]Processing {audio_file.name}...[/bold]"):
        try:
            artifacts = run_pipeline(audio_file, output_dir, config=config)
        except Exception as exc:
            console.print(f"[red]Pipeline failed:[/red] {exc}")
            raise typer.Exit(code=1) from exc

    table = Table(title="Transcription Complete")
    table.add_column("Field", style="cyan")
    table.add_column("Value")
    table.add_row("BPM (avg)", f"{artifacts.bpm_avg:.2f}")
    table.add_row("Measures", str(artifacts.measure_count))
    table.add_row("Quantized hits", str(artifacts.hit_count))
    table.add_row("MusicXML", str(artifacts.musicxml_path))
    table.add_row("MIDI", str(artifacts.midi_path))
    table.add_row("Sync map", str(artifacts.sync_map_path))
    if artifacts.drums_audio_path:
        table.add_row("Drums stem", str(artifacts.drums_audio_path))
    if artifacts.drumless_audio_path:
        table.add_row("Drumless stem", str(artifacts.drumless_audio_path))
    console.print(table)


if __name__ == "__main__":
    app()
