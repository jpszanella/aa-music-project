# aa-drums (Phase 1 Pipeline)

Local AI drum transcription pipeline: converts audio tracks into PAS-standard MusicXML drum sheets, General MIDI (Channel 10), and a drift-free `sync_map.json`.

## Setup

```bash
cd pipeline
uv sync --extra dev
```

To enable HTDemucs source separation (`drums.wav` + `drumless.wav`):

```bash
uv sync --extra separation --extra dev
```

## Usage

Full song (with HTDemucs separation):

```bash
uv run aa-drums transcribe path/to/song.mp3 -o output/song
```

Already-isolated drum track (fast local test):

```bash
uv run aa-drums transcribe path/to/drums.wav --skip-separation -o output/drums
```

## Tests & Lint

```bash
uv run pytest
uv run ruff check .
```
