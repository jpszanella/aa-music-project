# aa-music-project

Plataforma minimalista com IA para transcrever músicas em partituras de bateria (padrão PAS), com áudio isolado/drumless e sincronia sem drift.

## Estrutura

- `pipeline/` — Fase 1: CLI e motor de transcrição em Python (`HTDemucs` → beat tracking → detecção multibanda → quantização relativa aos beats → MusicXML + MIDI + `sync_map.json`).

## Início Rápido (Fase 1)

```bash
cd pipeline
uv sync --extra dev
uv run pytest
uv run aa-drums transcribe caminho/musica.wav --skip-separation -o output/demo
```

Para músicas completas (com separação de bateria via HTDemucs):

```bash
uv sync --extra separation
uv run aa-drums transcribe caminho/musica.mp3 -o output/musica
```