import { useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router";
import { deleteJob, errorText, fetchText } from "../api/client";
import { ProgressPanel } from "../components/Progress";
import { SheetView } from "../components/SheetView";
import { StatusChip } from "../components/StatusChip";
import { useJob } from "../hooks/useJob";
import { engineLabel, engineShortLabel, pieceLabel } from "../lib/format";
import { isActive } from "../lib/jobs";

type Tab = "partitura" | "pratica";

const TABS: { id: Tab; label: string }[] = [
  { id: "partitura", label: "Partitura" },
  { id: "pratica", label: "Prática" },
];

export function SongPage() {
  const { jobId = "" } = useParams();
  const navigate = useNavigate();
  const { job, error, notFound } = useJob(jobId);

  const [tab, setTab] = useState<Tab>("partitura");
  const [activeMeasure, setActiveMeasure] = useState(1);
  const [sheet, setSheet] = useState<{ path: string; markup: string } | null>(null);
  const [sheetError, setSheetError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);

  const svgPath = job?.status === "done" ? (job.urls?.svg ?? null) : null;

  useEffect(() => {
    if (!svgPath) return;
    let cancelled = false;
    fetchText(svgPath)
      .then((markup) => {
        if (cancelled) return;
        setSheet({ path: svgPath, markup });
        setSheetError(null);
      })
      .catch((err: unknown) => {
        if (!cancelled) setSheetError(errorText(err));
      });
    return () => {
      cancelled = true;
    };
  }, [svgPath]);

  async function handleDelete() {
    if (!job) return;
    if (!window.confirm(`Apagar "${job.title}"? Os arquivos gerados serão removidos.`)) return;
    setActionError(null);
    try {
      await deleteJob(job.job_id);
      navigate("/");
    } catch (err) {
      setActionError(errorText(err));
    }
  }

  if (notFound) {
    return (
      <div className="state-card">
        <h2>Transcrição não encontrada</h2>
        <p className="muted">Ela pode ter sido apagada.</p>
        <div className="actions-inline">
          <Link className="btn btn-outline" to="/">
            Voltar à biblioteca
          </Link>
        </div>
      </div>
    );
  }

  if (!job) {
    return (
      <div className="state-card">
        {error ? (
          <>
            <h2>Não foi possível carregar</h2>
            <p className="error-text">{error}</p>
            <p className="muted">Tentando novamente...</p>
          </>
        ) : (
          <>
            <div className="spinner" />
            <p className="muted">Carregando transcrição...</p>
          </>
        )}
      </div>
    );
  }

  if (isActive(job.status)) return <ProgressPanel job={job} />;

  if (job.status === "failed") {
    return (
      <div className="state-card">
        <StatusChip status="failed" />
        <h2>Não foi possível transcrever</h2>
        <p className="error-text">{job.error ?? "Erro desconhecido."}</p>
        <div className="actions-inline">
          <Link className="btn btn-primary" to="/nova">
            Enviar outra música
          </Link>
          <Link className="btn btn-outline" to="/">
            Voltar à biblioteca
          </Link>
          <button className="btn btn-ghost" type="button" onClick={() => void handleDelete()}>
            Apagar
          </button>
        </div>
        {actionError && <p className="error-text">{actionError}</p>}
      </div>
    );
  }

  const { report, urls } = job;
  if (!report || !urls) {
    return (
      <div className="state-card">
        <p className="muted">Resultado indisponível para esta transcrição.</p>
      </div>
    );
  }

  const engine = engineLabel(report.separation_engine);

  return (
    <div className="song-layout">
      <aside className="song-aside no-print">
        <Link to="/" className="back-link">
          ← Biblioteca
        </Link>
        <h1 className="song-title">{job.title}</h1>

        <dl className="facts">
          <div>
            <dt>Andamento</dt>
            <dd>{Math.round(report.bpm_avg)} BPM</dd>
          </div>
          <div>
            <dt>Compasso</dt>
            <dd>{report.time_signature}</dd>
          </div>
          <div>
            <dt>Compassos</dt>
            <dd>{report.measure_count}</dd>
          </div>
          <div>
            <dt>Notas</dt>
            <dd>{report.quantized_hit_count}</dd>
          </div>
          {engine && (
            <div>
              <dt>Separação</dt>
              <dd>{engineShortLabel(report.separation_engine)}</dd>
            </div>
          )}
        </dl>

        <div className="side-tabs" role="tablist" aria-orientation="vertical" aria-label="Modos">
          {TABS.map((item, idx) => (
            <button
              key={item.id}
              type="button"
              role="tab"
              aria-selected={tab === item.id}
              className={`side-tab${tab === item.id ? " active" : ""}`}
              onClick={() => setTab(item.id)}
            >
              <span className="index">[{String(idx + 1).padStart(2, "0")}]</span>
              {item.label}
            </button>
          ))}
        </div>

        <section className="aside-section">
          <span className="eyebrow">Exportar</span>
          <ul className="export-list">
            <li>
              <a href={urls.pdf}>
                Partitura PDF <span>baixar</span>
              </a>
            </li>
            <li>
              <a href={urls.svg_download}>
                SVG <span>baixar</span>
              </a>
            </li>
            <li>
              <a href={urls.midi}>
                MIDI <span>baixar</span>
              </a>
            </li>
            <li>
              <a href={urls.musicxml}>
                MusicXML <span>baixar</span>
              </a>
            </li>
          </ul>
        </section>

        <div className="aside-footer">
          <button
            type="button"
            className="btn btn-ghost btn-sm"
            onClick={() => void handleDelete()}
          >
            Apagar transcrição
          </button>
          {actionError && <p className="error-text">{actionError}</p>}
        </div>
      </aside>

      <div className="song-main">
        {tab === "partitura" ? (
          <>
            <div className="pieces-strip no-print">
              {Object.entries(report.piece_counts).map(([piece, count]) => (
                <span key={piece} className="piece-chip">
                  {pieceLabel(piece)}
                  <strong>{count}</strong>
                </span>
              ))}
            </div>

            <div className="sheet-toolbar no-print">
              <span className="measure-badge">
                Compasso {activeMeasure} / {report.measure_count}
              </span>
              <span>Clique em um compasso para destacá-lo.</span>
              <button
                type="button"
                className="btn btn-outline btn-sm toolbar-action"
                onClick={() => window.print()}
              >
                Imprimir
              </button>
            </div>

            <div className="sheet-stage">
              {sheet && sheet.path === svgPath ? (
                <SheetView
                  svgMarkup={sheet.markup}
                  activeMeasure={activeMeasure}
                  onSelectMeasure={setActiveMeasure}
                />
              ) : (
                <div className="state-card">
                  {sheetError ? (
                    <p className="error-text">{sheetError}</p>
                  ) : (
                    <p className="muted">Carregando partitura...</p>
                  )}
                </div>
              )}
            </div>
          </>
        ) : (
          <div className="state-card">
            <span className="eyebrow">Em construção</span>
            <h2>Modo prática</h2>
            <p className="muted">
              Player com loop A-B, metrônomo e controle de velocidade chegam na próxima fase.
            </p>
          </div>
        )}
      </div>
    </div>
  );
}
