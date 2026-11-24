import { useCallback, useEffect, useState } from "react";
import { errorText, listJobs } from "../api/client";
import type { JobSummary } from "../api/types";
import { isActive } from "../lib/jobs";

const POLL_MS = 2000;
const RETRY_MS = 5000;

/**
 * Lista da biblioteca. Enquanto houver jobs ativos, atualiza a cada 2 s; `reload` força
 * uma nova leitura (ex.: depois de apagar um item).
 */
export function useLibrary() {
  const [items, setItems] = useState<JobSummary[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [version, setVersion] = useState(0);

  useEffect(() => {
    let cancelled = false;
    let timer: number | undefined;

    async function load(): Promise<void> {
      try {
        const res = await listJobs();
        if (cancelled) return;
        setItems(res.items);
        setError(null);
        if (res.items.some((job) => isActive(job.status))) {
          timer = window.setTimeout(load, POLL_MS);
        }
      } catch (err) {
        if (cancelled) return;
        setError(errorText(err));
        timer = window.setTimeout(load, RETRY_MS);
      }
    }

    void load();
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [version]);

  const reload = useCallback(() => setVersion((v) => v + 1), []);

  return { items, error, reload };
}
