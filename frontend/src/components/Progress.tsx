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
    <ol className="steps">
      {STEP_LABELS.map((label, idx) => {
        let state = "";
        if (current !== null && idx < current) state = " done";
        if (idx === current) state = " active";
        return (
          <li key={label} className={`step${state}`}>
            <span className="index">[{String(idx + 1).padStart(2, "0")}]</span>
            <span>{label}</span>
          </li>
        );
      })}
    </ol>
  );
}

/** Acompanhamento exibido enquanto a música está na fila ou sendo processada. */
export function ProgressPanel({ job }: { job: JobSummary }) {
  return (
    <section className="state-card progress-panel">
      <span className="eyebrow">{job.stage_label}</span>
      <h2>{job.title}</h2>
      <ProgressBar value={job.progress} />
      <div className="progress-meta">
        <span>processando</span>
        <span>{job.progress}%</span>
      </div>
      <StageSteps stage={job.stage} />
    </section>
  );
}
