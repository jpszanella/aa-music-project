import { type FormEvent, useRef, useState } from "react";
import { useNavigate } from "react-router";
import {
  createDemoJob,
  createUploadJob,
  createUrlJob,
  errorText,
} from "../api/client";
import type { JobDetail, Subdivision } from "../api/types";

type SourceTab = "file" | "url";
type InputMode = "full" | "isolated";

const ACCEPT = ".mp3,.wav,.flac,.ogg,.m4a,.aac,.aiff";

export function NewSongPage() {
  const navigate = useNavigate();
  const fileInput = useRef<HTMLInputElement>(null);

  const [source, setSource] = useState<SourceTab>("file");
  const [file, setFile] = useState<File | null>(null);
  const [url, setUrl] = useState("");
  const [title, setTitle] = useState("");
  const [mode, setMode] = useState<InputMode>("full");
  const [subdivision, setSubdivision] = useState<Subdivision>(16);
  const [bpm, setBpm] = useState("");
  const [dragOver, setDragOver] = useState(false);
  const [busy, setBusy] = useState<"form" | "demo" | null>(null);
  const [error, setError] = useState<string | null>(null);

  function pickFile(chosen: File) {
    setFile(chosen);
    setError(null);
    if (!title.trim()) {
      setTitle(chosen.name.replace(/\.[^.]+$/, "").replace(/[_-]+/g, " "));
    }
  }

  function sendForm(bpmHint: number | undefined): Promise<JobDetail> {
    const trimmedTitle = title.trim() || undefined;
    const skipSeparation = mode === "isolated";
    if (source === "url") {
      if (!url.trim()) throw new Error("Cole uma URL válida (ex.: link do YouTube).");
      return createUrlJob({
        url: url.trim(),
        title: trimmedTitle,
        skipSeparation,
        subdivision,
        bpmHint,
      });
    }
    if (!file) {
      throw new Error("Escolha um arquivo MP3, WAV, FLAC ou OGG (ou mude para a aba Colar link).");
    }
    return createUploadJob({
      file,
      title: trimmedTitle,
      skipSeparation,
      subdivision,
      bpmHint,
    });
  }

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError(null);

    const bpmHint = bpm.trim() ? Number(bpm) : undefined;
    if (bpmHint !== undefined && (!Number.isFinite(bpmHint) || bpmHint <= 0)) {
      setError("O BPM aproximado deve ser um número positivo.");
      return;
    }

    setBusy("form");
    try {
      const job = await sendForm(bpmHint);
      navigate(`/musicas/${job.job_id}`);
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(null);
    }
  }

  async function handleDemo() {
    setError(null);
    setBusy("demo");
    try {
      const job = await createDemoJob();
      navigate(`/musicas/${job.job_id}`);
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(null);
    }
  }

  return (
    <section>
      <header className="page-head">
        <div>
          <span className="eyebrow">Upload</span>
          <h1>Nova transcrição</h1>
          <p>
            Envie um MP3 ou cole um link do YouTube. O app separa a bateria e gera a partitura em
            PDF, SVG e MusicXML.
          </p>
        </div>
      </header>

      <div className="upload-panel">
        <form onSubmit={(event) => void handleSubmit(event)}>
          <div className="tabs" role="tablist">
            <button
              type="button"
              role="tab"
              aria-selected={source === "file"}
              className={`tab${source === "file" ? " active" : ""}`}
              onClick={() => {
                setSource("file");
                setError(null);
              }}
            >
              Enviar arquivo (MP3 / WAV)
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={source === "url"}
              className={`tab${source === "url" ? " active" : ""}`}
              onClick={() => {
                setSource("url");
                setError(null);
              }}
            >
              Colar link (YouTube / URL)
            </button>
          </div>

          {source === "file" ? (
            <>
              <input
                ref={fileInput}
                type="file"
                accept={ACCEPT}
                hidden
                onChange={(event) => {
                  const chosen = event.target.files?.[0];
                  if (chosen) pickFile(chosen);
                }}
              />
              <div
                className={`dropzone${dragOver ? " dragover" : ""}`}
                role="button"
                tabIndex={0}
                onClick={() => fileInput.current?.click()}
                onKeyDown={(event) => {
                  if (event.key === "Enter" || event.key === " ") {
                    event.preventDefault();
                    fileInput.current?.click();
                  }
                }}
                onDragOver={(event) => {
                  event.preventDefault();
                  setDragOver(true);
                }}
                onDragLeave={() => setDragOver(false)}
                onDrop={(event) => {
                  event.preventDefault();
                  setDragOver(false);
                  const dropped = event.dataTransfer.files[0];
                  if (dropped) pickFile(dropped);
                }}
              >
                <div className="dropzone-icon">
                  <svg
                    width="24"
                    height="24"
                    viewBox="0 0 24 24"
                    fill="none"
                    stroke="currentColor"
                    strokeWidth="2"
                    aria-hidden="true"
                  >
                    <path d="M9 18V5l12-2v13" />
                    <circle cx="6" cy="18" r="3" />
                    <circle cx="18" cy="16" r="3" />
                  </svg>
                </div>
                <div className="dropzone-text">
                  <div className="dropzone-title">Arraste seu MP3 ou clique para escolher o áudio</div>
                  <div className="dropzone-sub">
                    Música completa ou faixa de bateria isolada (MP3, WAV, FLAC, OGG • até 100 MB)
                  </div>
                  {file && (
                    <div className="file-pill">
                      {file.name} ({(file.size / (1024 * 1024)).toFixed(2)} MB)
                    </div>
                  )}
                </div>
              </div>
            </>
          ) : (
            <div className="url-box">
              <label htmlFor="urlInput">Link do YouTube ou URL de áudio</label>
              <input
                id="urlInput"
                type="url"
                className="url-input"
                placeholder="https://www.youtube.com/watch?v=..."
                autoComplete="off"
                value={url}
                onChange={(event) => setUrl(event.target.value)}
              />
              <div className="url-hint">
                Suporta YouTube, YouTube Music, SoundCloud e links diretos de áudio (vídeos de até 15
                minutos). O título é preenchido automaticamente se deixado em branco.
              </div>
            </div>
          )}

          <div className="form-grid">
            <div className="field">
              <label htmlFor="titleInput">Título da partitura</label>
              <input
                id="titleInput"
                type="text"
                placeholder="Ex.: Back in Black (opcional)"
                value={title}
                onChange={(event) => setTitle(event.target.value)}
              />
            </div>
            <div className="field">
              <label htmlFor="modeSelect">Tipo de entrada</label>
              <select
                id="modeSelect"
                value={mode}
                onChange={(event) => setMode(event.target.value as InputMode)}
              >
                <option value="full">Música completa (separar bateria automaticamente)</option>
                <option value="isolated">Bateria já isolada (pular separação)</option>
              </select>
            </div>
            <div className="field">
              <label htmlFor="subdivisionSelect">Grade rítmica</label>
              <select
                id="subdivisionSelect"
                value={subdivision}
                onChange={(event) =>
                  setSubdivision(Number(event.target.value) === 8 ? 8 : 16)
                }
              >
                <option value={16}>Semicolcheias (1/16 — mais detalhada)</option>
                <option value={8}>Colcheias (1/8 — mais limpa)</option>
              </select>
            </div>
            <div className="field">
              <label htmlFor="bpmInput">BPM aproximado (opcional)</label>
              <input
                id="bpmInput"
                type="number"
                min={40}
                max={240}
                step={1}
                placeholder="Detecção automática"
                value={bpm}
                onChange={(event) => setBpm(event.target.value)}
              />
            </div>
          </div>

          {error && <div className="error-banner show">{error}</div>}

          <div className="actions-row">
            <button
              type="button"
              className="btn btn-outline"
              disabled={busy !== null}
              onClick={() => void handleDemo()}
            >
              {busy === "demo" ? "Iniciando demo..." : "Testar com demo MP3"}
            </button>
            <button type="submit" className="btn btn-primary" disabled={busy !== null}>
              {busy === "form" ? "Enviando..." : "Gerar partitura completa"}
            </button>
          </div>
        </form>
      </div>
    </section>
  );
}
