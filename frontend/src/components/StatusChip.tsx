import type { JobStatus } from "../api/types";
import { statusLabel } from "../lib/jobs";

export function StatusChip({ status }: { status: JobStatus }) {
  return <span className={`status-chip status-${status}`}>{statusLabel(status)}</span>;
}
