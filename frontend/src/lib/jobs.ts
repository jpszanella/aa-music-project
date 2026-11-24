import type { JobStatus } from "../api/types";

export function isActive(status: JobStatus): boolean {
  return status === "queued" || status === "running";
}

const STATUS_LABELS: Record<JobStatus, string> = {
  queued: "Na fila",
  running: "Em andamento",
  done: "Concluída",
  failed: "Falhou",
};

export function statusLabel(status: JobStatus): string {
  return STATUS_LABELS[status];
}
