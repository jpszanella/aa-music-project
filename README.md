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

## Interface web (desenvolvimento)

Backend (API e estúdio atual em `http://127.0.0.1:8000`):

```bash
cd pipeline
uv run aa-drums serve
```

Frontend em outro terminal (Vite em `http://localhost:5173`, com `/api` encaminhado para a porta 8000):

```bash
cd frontend
npm install
npm run dev
```

Testes e build do frontend: `npm run test`, `npm run build`.