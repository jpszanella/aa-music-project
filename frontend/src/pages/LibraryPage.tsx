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
      <header className="page-head">
        <div>
          <span className="eyebrow">Biblioteca</span>
          <h1>Partituras de bateria</h1>
          <p>
            Transcrições salvas neste computador. Acompanhe o processamento e abra cada partitura
            para consulta.
          </p>
        </div>
        <Link className="btn btn-primary" to="/nova">
          Nova transcrição
        </Link>
      </header>

      {banner && <div className="error-banner">{banner}</div>}

      {items === null && !error && <p className="muted">Carregando biblioteca...</p>}

      {items !== null && items.length === 0 && (
        <div className="state-card empty-state">
          <h2>Nenhuma transcrição ainda</h2>
          <p className="muted">Envie uma música ou cole um link para gerar a primeira partitura.</p>
          <div className="actions-inline">
            <Link className="btn btn-primary" to="/nova">
              Começar
            </Link>
          </div>
        </div>
      )}

      {items !== null && items.length > 0 && (
        <ul className="library">
          {items.map((item, idx) => (
            <LibraryRow
              key={item.job_id}
              index={idx + 1}
              item={item}
              onDelete={() => void handleDelete(item)}
            />
          ))}
        </ul>
      )}
    </section>
  );
}

function LibraryRow({
  index,
  item,
  onDelete,
}: {
  index: number;
  item: JobSummary;
  onDelete: () => void;
}) {
  const active = isActive(item.status);
  const pills: string[] = [];
  if (item.bpm_avg !== null) pills.push(`${Math.round(item.bpm_avg)} BPM`);
  if (item.measure_count !== null) pills.push(`${item.measure_count} compassos`);
  const engine = engineLabel(item.separation_engine);
  if (engine) pills.push(engine);

  return (
    <li className="library-row">
      <span className="index">[{String(index).padStart(2, "0")}]</span>

      <div className="row-main">
        <Link to={`/musicas/${item.job_id}`} className="row-title">
          {item.title}
        </Link>
        <div className="row-meta">
          <StatusChip status={item.status} />
          {pills.map((pill) => (
            <span key={pill}>{pill}</span>
          ))}
          <span>{formatDateTime(item.created_at)}</span>
        </div>

        {active && (
          <div className="row-progress">
            <ProgressBar value={item.progress} />
            <div className="progress-meta">
              <span>{item.stage_label}</span>
              <span>{item.progress}%</span>
            </div>
          </div>
        )}

        {item.status === "failed" && item.error && <p className="row-error">{item.error}</p>}
      </div>

      <div className="row-actions">
        <Link className="btn btn-outline btn-sm" to={`/musicas/${item.job_id}`}>
          {item.status === "done" ? "Abrir" : "Detalhes"}
        </Link>
        <button className="btn btn-ghost btn-sm" type="button" disabled={active} onClick={onDelete}>
          Apagar
        </button>
      </div>
    </li>
  );
}
