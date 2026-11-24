import { useEffect, useState } from "react";
import { ApiError, errorText, getJob } from "../api/client";
import type { JobDetail } from "../api/types";
import { isActive } from "../lib/jobs";

const POLL_MS = 1000;
const RETRY_MS = 3000;

export interface JobState {
  job: JobDetail | null;
  error: string | null;
  notFound: boolean;
}

/**
 * Acompanha um job: consulta a API a cada segundo enquanto estiver em fila ou em execução
 * e para quando conclui ou falha. Erros de rede são reexecutados após RETRY_MS.
 */
export function useJob(jobId: string): JobState {
  const [state, setState] = useState<JobState>({ job: null, error: null, notFound: false });

  useEffect(() => {
    let cancelled = false;
    let timer: number | undefined;

    async function tick(): Promise<void> {
      try {
        const job = await getJob(jobId);
        if (cancelled) return;
        setState({ job, error: null, notFound: false });
        if (isActive(job.status)) timer = window.setTimeout(tick, POLL_MS);
      } catch (err) {
        if (cancelled) return;
        if (err instanceof ApiError && err.status === 404) {
          setState({ job: null, error: null, notFound: true });
          return;
        }
        setState((prev) => ({ ...prev, error: errorText(err) }));
        timer = window.setTimeout(tick, RETRY_MS);
      }
    }

    void tick();
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [jobId]);

  return state;
}
