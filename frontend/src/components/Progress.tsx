import type { JobSummary } from "../api/types";
import { STEP_LABELS, stepForStage } from "../lib/stages";

export function ProgressBar({ value }: { value: number }) {
  const clamped = Math.min(100, Math.max(0, value));
  return (
    <div
      className="progress-track"
      role="progressbar"
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={clamped}
    >
      <div className="progress-fill" style={{ width: `${clamped}%` }} />
    </div>
  );
}

export function StageSteps({ stage }: { stage: string }) {
  const current = stepForStage(stage);
  return (
    <div className="progress-steps">
      {STEP_LABELS.map((label, idx) => {
        const classes = ["step-chip"];
        if (current !== null && idx < current) classes.push("done");
        if (idx === current) classes.push("active");
        return (
          <span key={label} className={classes.join(" ")}>
            {label}
          </span>
        );
      })}
    </div>
  );
}

/** Painel de acompanhamento exibido enquanto a música está na fila ou sendo processada. */
export function ProgressPanel({ job }: { job: JobSummary }) {
  return (
    <div className="card state-card">
      <div className="spinner" />
      <h2>{job.title}</h2>
      <p className="muted">Separando bateria, detectando andamento e diagramando a partitura.</p>
      <ProgressBar value={job.progress} />
      <div className="progress-meta">
        <span>{job.stage_label}</span>
        <span>{job.progress}%</span>
      </div>
      <StageSteps stage={job.stage} />
    </div>
  );
}
