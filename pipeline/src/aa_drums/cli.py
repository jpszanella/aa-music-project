from __future__ import annotations

import json
import secrets
import webbrowser
from pathlib import Path
from typing import Annotated, Literal

import typer
from rich.console import Console
from rich.table import Table

from aa_drums.evaluate import evaluate_directory
from aa_drums.meter import check_meter
from aa_drums.neural import NeuralDrumTranscriber
from aa_drums.pipeline import PipelineConfig, run_pipeline
from aa_drums.rhythm import GRIDS, grid_slots
from aa_drums.source import download_audio_from_url, is_url
from aa_drums.transcribe import SpectralDrumTranscriber

app = typer.Typer(
    name="aa-drums",
    help=(
        "Convert audio tracks into ready-to-use PAS drum sheet music "
        "(PDF, SVG, HTML, MusicXML), MIDI, stems, and sync maps."
    ),
    no_args_is_help=True,
)
console = Console()


@app.command()
def transcribe(
    audio_source: Annotated[
        str,
        typer.Argument(
            help="Local audio file path (MP3/WAV/FLAC/OGG) or media URL (e.g. YouTube link)."
        ),
    ],
    output_dir: Annotated[
        Path,
        typer.Option("-o", "--output", help="Directory where output artifacts will be written."),
    ] = Path("output"),
    skip_separation: Annotated[
        bool,
        typer.Option(
            "--skip-separation",
            help="Skip source separation (use when input is already isolated drums).",
        ),
    ] = False,
    separation: Annotated[
        Literal["auto", "htdemucs", "hpss"],
        typer.Option(
            "--separation",
            help="Drum separation backend for full songs: auto, htdemucs, or hpss.",
        ),
    ] = "auto",
    no_stems: Annotated[
        bool,
        typer.Option("--no-stems", help="Do not save separated drums/drumless WAV stems."),
    ] = False,
    subdivision: Annotated[
        int,
        typer.Option(
            "--subdivision",
            help="Grid: 8, 16, or 32 (also detects 32nds and triplets).",
        ),
    ] = 16,
    bpm_hint: Annotated[
        float | None,
        typer.Option("--bpm-hint", help="Optional approximate BPM to guide beat tracking."),
    ] = None,
    meter: Annotated[
        str | None,
        typer.Option(
            "--meter",
            help="Time signatures: a map like '7/8x16,4/4x2' (the last entry repeats), "
            "'auto' to detect, or 'auto:7/8,4/4' to detect among those. Default: 4/4.",
        ),
    ] = None,
    engine: Annotated[
        Literal["auto", "neural", "spectral"],
        typer.Option(
            "--engine",
            help="auto uses the neural model on isolated drums or HTDemucs stems.",
        ),
    ] = "auto",
    device: Annotated[
        str,
        typer.Option("--device", help="PyTorch device for HTDemucs: auto, cpu, cuda, mps."),
    ] = "auto",
    title: Annotated[
        str | None,
        typer.Option("--title", help="Title shown on the generated drum sheet."),
    ] = None,
) -> None:
    """Transcribe an audio file or URL (e.g. YouTube) into drum sheet music (PDF + SVG + HTML)."""
    if subdivision not in GRIDS:
        console.print("[red]Error:[/red] --subdivision must be 8, 16 or 32.")
        raise typer.Exit(code=2)

    if meter:
        try:
            check_meter(meter)
        except ValueError as exc:
            console.print(f"[red]Error:[/red] {exc}")
            raise typer.Exit(code=2) from exc

    resolved_title = title
    if is_url(audio_source):
        with console.status("[bold]Downloading audio from URL...[/bold]"):
            try:
                downloaded = download_audio_from_url(audio_source, output_dir)
            except Exception as exc:
                console.print(f"[red]Download failed:[/red] {exc}")
                raise typer.Exit(code=1) from exc
        audio_file = downloaded.path
        if not resolved_title:
            resolved_title = downloaded.title
    else:
        audio_file = Path(audio_source)
        if not audio_file.is_file():
            console.print(f"[red]Error:[/red] Audio file not found: {audio_file}")
            raise typer.Exit(code=2)

    config = PipelineConfig(
        skip_separation=skip_separation,
        separation_backend=separation,
        save_stems=not no_stems,
        device=device,
        subdivisions_per_beat=grid_slots(subdivision),
        bpm_hint=bpm_hint,
        title=resolved_title,
        engine=engine,
        meter=meter,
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
    table.add_row("Separation", artifacts.separation_engine)
    table.add_row("BPM (avg)", f"{artifacts.bpm_avg:.2f}")
    table.add_row("Measures", str(artifacts.measure_count))
    if meter:
        report = json.loads(artifacts.report_path.read_text(encoding="utf-8"))
        table.add_row("Meter map", report["meter_map"])
    table.add_row("Quantized hits", str(artifacts.hit_count))
    table.add_row("Partitura PDF", str(artifacts.pdf_path))
    table.add_row("Partitura SVG", str(artifacts.svg_path))
    table.add_row("Partitura HTML", str(artifacts.html_path))
    table.add_row("MusicXML", str(artifacts.musicxml_path))
    table.add_row("MIDI", str(artifacts.midi_path))
    table.add_row("Drum tab", str(artifacts.tab_path))
    table.add_row("Sync map", str(artifacts.sync_map_path))
    if artifacts.drums_audio_path:
        table.add_row("Drums stem", str(artifacts.drums_audio_path))
    if artifacts.drumless_audio_path:
        table.add_row("Drumless stem", str(artifacts.drumless_audio_path))
    console.print(table)


@app.command()
def evaluate(
    folder: Annotated[Path, typer.Argument(help="Folder with name.wav + name.mid pairs.")],
    engine: Annotated[
        Literal["neural", "spectral"], typer.Option("--engine", help="Engine to measure.")
    ] = "neural",
    min_f1: Annotated[
        float, typer.Option("--min-f1", help="Fail if the per-instrument F1 is below this.")
    ] = 0.0,
) -> None:
    """Measure transcription accuracy (F1) against annotated recordings."""
    transcriber = NeuralDrumTranscriber() if engine == "neural" else SpectralDrumTranscriber()
    result = evaluate_directory(folder, transcriber)
    console.print_json(data=result)
    if result["by_instrument"]["overall"] < min_f1:
        console.print(f"[red]F1 below the required {min_f1}[/red]")
        raise typer.Exit(code=1)


@app.command()
def serve(
    host: Annotated[str, typer.Option("--host", help="Host interface to bind.")] = "127.0.0.1",
    port: Annotated[int, typer.Option("--port", help="Port to listen on.")] = 8000,
    jobs_dir: Annotated[
        Path,
        typer.Option("--jobs-dir", help="Directory where uploaded audio and rendered sheets live."),
    ] = Path("output/web_jobs"),
    open_browser: Annotated[
        bool,
        typer.Option("--open", help="Open the app automatically in the default browser."),
    ] = False,
    require_login: Annotated[
        bool, typer.Option("--require-login", help="Only people with an account can transcribe.")
    ] = False,
    invite: Annotated[
        str | None,
        typer.Option(envvar="AA_DRUMS_INVITE", help="Code that new accounts must type."),
    ] = None,
    behind_proxy: Annotated[
        bool,
        typer.Option(
            "--behind-proxy",
            help="Trust X-Real-IP and X-Forwarded-Proto. Only if a proxy with HTTPS sets them.",
        ),
    ] = False,
    max_jobs: Annotated[
        int, typer.Option("--max-jobs", min=1, help="Songs transcribed at the same time.")
    ] = 2,
) -> None:
    """Start the complete end-user web app (upload MP3/audio -> rendered sheet + PDF + player)."""
    import uvicorn

    from aa_drums.web import LOOPBACK_HOSTS, create_app

    allowed_hosts = None
    if host not in LOOPBACK_HOSTS:
        if not (require_login and invite):
            console.print(
                "[yellow]Aviso:[/yellow] quem alcançar este endereço pode usar o app. "
                "Use --require-login e --invite para restringir."
            )
        if not behind_proxy:
            console.print(
                "[yellow]Aviso:[/yellow] sem HTTPS, senhas trafegam abertas. "
                "Na internet, use HTTPS."
            )
        allowed_hosts = ["*"]
    web_app = create_app(
        jobs_root=jobs_dir,
        allowed_hosts=allowed_hosts,
        require_login=require_login,
        invite=invite,
        behind_proxy=behind_proxy,
        max_jobs=max_jobs,
    )
    url = f"http://{host}:{port}"
    console.print(f"[bold green]aa-drums studio[/bold green] disponível em [cyan]{url}[/cyan]")
    if open_browser:
        webbrowser.open(url)
    uvicorn.run(web_app, host=host, port=port, log_level="info")


@app.command("reset-password")
def reset_password(
    email: Annotated[str, typer.Argument(help="E-mail of the account.")],
    jobs_dir: Annotated[
        Path, typer.Option("--jobs-dir", help="Same folder given to `serve`.")
    ] = Path("output/web_jobs"),
) -> None:
    """Set a new random password for someone who forgot theirs, and sign them out everywhere."""
    from aa_drums.accounts import AccountError, Accounts

    path = jobs_dir / "accounts.db"
    if not path.is_file():
        console.print(f"[red]Não há contas em {jobs_dir}[/red]")
        raise typer.Exit(1)
    password = secrets.token_urlsafe(12)
    try:
        Accounts(path).set_password(email, password)
    except AccountError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(1) from exc
    console.print(f"Nova senha de {email}: {password}", markup=False)


if __name__ == "__main__":
    app()
