import { useState } from "react";
import { Link } from "react-router";
import { deleteJob, errorText } from "../api/client";
import type { JobSummary } from "../api/types";
import { ProgressBar } from "../components/Progress";
import { StatusChip } from "../components/StatusChip";
import { useLibrary } from "../hooks/useLibrary";
import { engineLabel, formatDateTime } from "../lib/format";
import { isActive } from "../lib/jobs";

export function LibraryPage() {
  const { items, error, reload } = useLibrary();
  const [actionError, setActionError] = useState<string | null>(null);

  async function handleDelete(item: JobSummary) {
    if (!window.confirm(`Apagar "${item.title}"? Os arquivos gerados serão removidos.`)) return;
    setActionError(null);
    try {
      await deleteJob(item.job_id);
      reload();
    } catch (err) {
      setActionError(errorText(err));
    }
  }

  const banner = actionError ?? error;

  return (
    <section>
      <div className="page-header">
        <div>
          <h1>Biblioteca</h1>
          <p>Suas transcrições ficam salvas aqui para consulta e prática.</p>
        </div>
        <Link className="btn btn-primary" to="/nova">
          Nova transcrição
        </Link>
      </div>

      {banner && <div className="error-banner show">{banner}</div>}

      {items === null && !error && <p className="muted">Carregando biblioteca...</p>}

      {items !== null && items.length === 0 && (
        <div className="card state-card">
          <h2>Nenhuma transcrição ainda</h2>
          <p className="muted">Envie uma música ou cole um link para gerar a primeira partitura.</p>
          <Link className="btn btn-primary" to="/nova">
            Começar
          </Link>
        </div>
      )}

      {items !== null && items.length > 0 && (
        <ul className="library-grid">
          {items.map((item) => (
            <LibraryCard
              key={item.job_id}
              item={item}
              onDelete={() => void handleDelete(item)}
            />
          ))}
        </ul>
      )}
    </section>
  );
}

function LibraryCard({ item, onDelete }: { item: JobSummary; onDelete: () => void }) {
  const active = isActive(item.status);
  const pills: string[] = [];
  if (item.bpm_avg !== null) pills.push(`${Math.round(item.bpm_avg)} BPM`);
  if (item.measure_count !== null) pills.push(`${item.measure_count} compassos`);
  const engine = engineLabel(item.separation_engine);
  if (engine) pills.push(engine);

  return (
    <li className="card library-card">
      <div className="library-card-head">
        <Link to={`/musicas/${item.job_id}`} className="library-title">
          {item.title}
        </Link>
        <StatusChip status={item.status} />
      </div>

      {pills.length > 0 && (
        <div className="meta-strip">
          {pills.map((pill) => (
            <span key={pill} className="meta-pill">
              {pill}
            </span>
          ))}
        </div>
      )}

      {active && (
        <div>
          <ProgressBar value={item.progress} />
          <div className="progress-meta">
            <span>{item.stage_label}</span>
            <span>{item.progress}%</span>
          </div>
        </div>
      )}

      {item.status === "failed" && item.error && <p className="card-error">{item.error}</p>}

      <div className="library-card-foot">
        <span className="muted small">{formatDateTime(item.created_at)}</span>
        <div className="card-actions">
          <Link className="btn btn-outline btn-sm" to={`/musicas/${item.job_id}`}>
            {item.status === "done" ? "Abrir" : "Ver detalhes"}
          </Link>
          <button
            className="btn btn-ghost btn-sm"
            type="button"
            disabled={active}
            onClick={onDelete}
          >
            Apagar
          </button>
        </div>
      </div>
    </li>
  );
}
