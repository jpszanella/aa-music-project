import { useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router";
import { deleteJob, errorText, fetchText } from "../api/client";
import { ExportBar } from "../components/ExportBar";
import { ProgressPanel } from "../components/Progress";
import { SheetView } from "../components/SheetView";
import { StatusChip } from "../components/StatusChip";
import { useJob } from "../hooks/useJob";
import { engineLabel, pieceLabel } from "../lib/format";
import { isActive } from "../lib/jobs";

type Tab = "partitura" | "pratica";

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
      <div className="card state-card">
        <h2>Transcrição não encontrada</h2>
        <p className="muted">Ela pode ter sido apagada.</p>
        <Link className="btn btn-outline" to="/">
          Voltar à biblioteca
        </Link>
      </div>
    );
  }

  if (!job) {
    return (
      <div className="card state-card">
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
      <div className="card state-card">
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
      <div className="card state-card">
        <p className="muted">Resultado indisponível para esta transcrição.</p>
      </div>
    );
  }

  const engine = engineLabel(report.separation_engine);

  return (
    <section>
      <div className="result-header no-print">
        <div>
          <h1 className="result-title">{job.title}</h1>
          <div className="meta-strip">
            <span className="meta-pill">{report.bpm_avg} BPM</span>
            <span className="meta-pill">Compasso {report.time_signature}</span>
            <span className="meta-pill">{report.measure_count} compassos</span>
            <span className="meta-pill">{report.quantized_hit_count} notas</span>
            {engine && <span className="meta-pill">{engine}</span>}
          </div>
        </div>
        <div className="result-actions">
          <ExportBar urls={urls} />
          <button className="btn btn-ghost btn-sm" type="button" onClick={() => void handleDelete()}>
            Apagar
          </button>
        </div>
      </div>
      {actionError && <div className="error-banner show">{actionError}</div>}

      <div className="tabs no-print" role="tablist" aria-label="Modos da música">
        <button
          type="button"
          role="tab"
          aria-selected={tab === "partitura"}
          className={`tab${tab === "partitura" ? " active" : ""}`}
          onClick={() => setTab("partitura")}
        >
          Partitura
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={tab === "pratica"}
          className={`tab${tab === "pratica" ? " active" : ""}`}
          onClick={() => setTab("pratica")}
        >
          Prática
        </button>
      </div>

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
            <span className="muted small">Clique em um compasso para destacá-lo.</span>
          </div>
          <div className="sheet-stage">
            {sheet && sheet.path === svgPath ? (
              <SheetView
                svgMarkup={sheet.markup}
                activeMeasure={activeMeasure}
                onSelectMeasure={setActiveMeasure}
              />
            ) : (
              <div className="card state-card">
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
        <div className="card state-card">
          <h2>Modo prática</h2>
          <p className="muted">
            Player com loop A-B, metrônomo e controle de velocidade chegam na próxima fase.
          </p>
        </div>
      )}
    </section>
  );
}
