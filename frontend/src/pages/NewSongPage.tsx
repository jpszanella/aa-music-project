import { type FormEvent, type ReactNode, useRef, useState } from "react";
import { useNavigate } from "react-router";
import { createDemoJob, createUploadJob, createUrlJob, errorText } from "../api/client";
import type { JobDetail, Subdivision } from "../api/types";

type SourceTab = "file" | "url";
type InputMode = "full" | "isolated";

const ACCEPT = ".mp3,.wav,.flac,.ogg,.m4a,.aac,.aiff";

const MODE_LABEL: Record<InputMode, string> = {
  full: "Música completa",
  isolated: "Bateria isolada",
};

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
    if (!file) throw new Error("Escolha um arquivo de áudio (MP3, WAV, FLAC ou OGG).");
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
          <span className="eyebrow">Nova transcrição</span>
          <h1>Gerar partitura de bateria</h1>
          <p>
            Envie uma música ou cole um link. A bateria é separada, transcrita e diagramada no
            padrão PAS.
          </p>
        </div>
      </header>

      <form className="form-layout" onSubmit={(event) => void handleSubmit(event)}>
        <div className="form-main">
          <FormSection index="01" title="Origem" description="De onde vem o áudio.">
            <div className="segmented" role="tablist" aria-label="Origem do áudio">
              <button
                type="button"
                role="tab"
                aria-selected={source === "file"}
                onClick={() => {
                  setSource("file");
                  setError(null);
                }}
              >
                Arquivo
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={source === "url"}
                onClick={() => {
                  setSource("url");
                  setError(null);
                }}
              >
                Link
              </button>
            </div>

            {source === "file" ? (
              <>
                <input
                  ref={fileInput}
                  type="file"
                  accept={ACCEPT}
                  className="sr-only"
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
                  <div className="dropzone-icon" aria-hidden="true">
                    <svg
                      width="18"
                      height="18"
                      viewBox="0 0 24 24"
                      fill="none"
                      stroke="currentColor"
                      strokeWidth="1.8"
                    >
                      <path d="M12 16V4" />
                      <path d="M7 9l5-5 5 5" />
                      <path d="M4 16v3a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1v-3" />
                    </svg>
                  </div>
                  <div className="dropzone-text">
                    <span className="dropzone-title">
                      {file ? file.name : "Arraste o áudio ou clique para escolher"}
                    </span>
                    <span className="dropzone-sub">
                      {file
                        ? `${(file.size / (1024 * 1024)).toFixed(2)} MB · clique para trocar`
                        : "MP3, WAV, FLAC, OGG, M4A ou AIFF · até 100 MB"}
                    </span>
                  </div>
                </div>
              </>
            ) : (
              <div className="field">
                <label htmlFor="urlInput">Link do vídeo ou áudio</label>
                <input
                  id="urlInput"
                  type="url"
                  placeholder="https://www.youtube.com/watch?v=..."
                  autoComplete="off"
                  value={url}
                  onChange={(event) => setUrl(event.target.value)}
                />
                <span className="hint">
                  YouTube, YouTube Music, SoundCloud ou link direto. Vídeos de até 15 minutos.
                </span>
              </div>
            )}
          </FormSection>

          <FormSection index="02" title="Música" description="Dados exibidos na partitura.">
            <div className="field-grid">
              <div className="field">
                <label htmlFor="titleInput">Título</label>
                <input
                  id="titleInput"
                  type="text"
                  placeholder="Ex.: Back in Black"
                  value={title}
                  onChange={(event) => setTitle(event.target.value)}
                />
                <span className="hint">Opcional. Usa o nome do arquivo ou do vídeo.</span>
              </div>
              <div className="field">
                <label htmlFor="bpmInput">Andamento (BPM)</label>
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
                <span className="hint">Opcional. Informe quando a detecção errar.</span>
              </div>
            </div>
          </FormSection>

          <FormSection index="03" title="Transcrição" description="Como a partitura é gerada.">
            <div className="option-block">
              <span className="group-label" id="mode-label">
                Entrada
              </span>
              <div className="option-grid" role="radiogroup" aria-labelledby="mode-label">
                <OptionCard<InputMode>
                  name="mode"
                  value="full"
                  selected={mode}
                  title="Música completa"
                  description="Separa a bateria automaticamente com HTDemucs ou HPSS."
                  onSelect={setMode}
                />
                <OptionCard<InputMode>
                  name="mode"
                  value="isolated"
                  selected={mode}
                  title="Bateria isolada"
                  description="Pula a separação. Use quando já tem a faixa de bateria."
                  onSelect={setMode}
                />
              </div>
            </div>

            <div className="option-block">
              <span className="group-label" id="grid-label">
                Grade rítmica
              </span>
              <div className="option-grid" role="radiogroup" aria-labelledby="grid-label">
                <OptionCard<Subdivision>
                  name="grid"
                  value={16}
                  selected={subdivision}
                  title="Semicolcheias (1/16)"
                  description="Mais detalhada. Indicada para viradas e preenchimentos rápidos."
                  onSelect={setSubdivision}
                />
                <OptionCard<Subdivision>
                  name="grid"
                  value={8}
                  selected={subdivision}
                  title="Colcheias (1/8)"
                  description="Partitura mais limpa e fácil de ler."
                  onSelect={setSubdivision}
                />
              </div>
            </div>
          </FormSection>
        </div>

        <aside className="form-summary">
          <span className="eyebrow">Resumo</span>
          <dl className="facts">
            <div>
              <dt>Origem</dt>
              <dd>{source === "file" ? "Arquivo" : "Link"}</dd>
            </div>
            <div>
              <dt>Entrada</dt>
              <dd>{MODE_LABEL[mode]}</dd>
            </div>
            <div>
              <dt>Grade</dt>
              <dd>{subdivision === 16 ? "1/16" : "1/8"}</dd>
            </div>
            <div>
              <dt>Andamento</dt>
              <dd>{bpm.trim() ? `${bpm.trim()} BPM` : "Automático"}</dd>
            </div>
          </dl>

          {error && <div className="error-banner">{error}</div>}

          <div className="summary-actions">
            <button type="submit" className="btn btn-primary btn-block" disabled={busy !== null}>
              {busy === "form" ? "Enviando..." : "Gerar partitura"}
            </button>
            <button
              type="button"
              className="btn btn-outline btn-block"
              disabled={busy !== null}
              onClick={() => void handleDemo()}
            >
              {busy === "demo" ? "Iniciando demo..." : "Testar com demo"}
            </button>
          </div>

          <p className="summary-note">
            O processamento roda em segundo plano. Acompanhe o andamento na biblioteca.
          </p>
        </aside>
      </form>
    </section>
  );
}

function FormSection({
  index,
  title,
  description,
  children,
}: {
  index: string;
  title: string;
  description: string;
  children: ReactNode;
}) {
  return (
    <section className="form-section">
      <header className="form-section-head">
        <span className="index">[{index}]</span>
        <div>
          <h2>{title}</h2>
          <p>{description}</p>
        </div>
      </header>
      <div className="form-section-body">{children}</div>
    </section>
  );
}

interface OptionCardProps<T extends string | number> {
  name: string;
  value: T;
  selected: T;
  title: string;
  description: string;
  onSelect: (value: T) => void;
}

function OptionCard<T extends string | number>({
  name,
  value,
  selected,
  title,
  description,
  onSelect,
}: OptionCardProps<T>) {
  const checked = value === selected;
  return (
    <label className={`option${checked ? " selected" : ""}`}>
      <input
        type="radio"
        name={name}
        value={String(value)}
        checked={checked}
        onChange={() => onSelect(value)}
        className="sr-only"
      />
      <span className="option-mark" aria-hidden="true" />
      <span className="option-text">
        <strong>{title}</strong>
        <span>{description}</span>
      </span>
    </label>
  );
}
