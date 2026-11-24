import type {
  HealthInfo,
  JobDetail,
  JobListResponse,
  UploadJobInput,
  UrlJobInput,
} from "./types";

export class ApiError extends Error {
  readonly status: number;

  constructor(message: string, status: number) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

/** Extrai uma mensagem legível do corpo de erro do FastAPI (detail como texto ou lista). */
function detailMessage(body: unknown, fallback: string): string {
  if (body && typeof body === "object" && "detail" in body) {
    const detail = (body as { detail: unknown }).detail;
    if (typeof detail === "string") return detail;
    if (Array.isArray(detail) && detail.length > 0) {
      const first = detail[0] as { msg?: unknown } | undefined;
      if (typeof first?.msg === "string") return first.msg;
    }
  }
  return fallback;
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, init);
  if (!res.ok) {
    let body: unknown = null;
    try {
      body = await res.json();
    } catch {
      body = null;
    }
    throw new ApiError(
      detailMessage(body, `Erro ${res.status} ao falar com o servidor.`),
      res.status,
    );
  }
  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

export function errorText(err: unknown): string {
  return err instanceof Error ? err.message : "Erro inesperado.";
}

export function getHealth(): Promise<HealthInfo> {
  return request<HealthInfo>("/api/health");
}

export function listJobs(): Promise<JobListResponse> {
  return request<JobListResponse>("/api/jobs");
}

export function getJob(jobId: string): Promise<JobDetail> {
  return request<JobDetail>(`/api/jobs/${encodeURIComponent(jobId)}`);
}

export function deleteJob(jobId: string): Promise<void> {
  return request<void>(`/api/jobs/${encodeURIComponent(jobId)}`, { method: "DELETE" });
}

export function createUploadJob(input: UploadJobInput): Promise<JobDetail> {
  const form = new FormData();
  form.append("file", input.file);
  if (input.title) form.append("title", input.title);
  form.append("skip_separation", String(input.skipSeparation));
  form.append("subdivision", String(input.subdivision));
  if (input.bpmHint !== undefined) form.append("bpm_hint", String(input.bpmHint));
  return request<JobDetail>("/api/jobs", { method: "POST", body: form });
}

export function createUrlJob(input: UrlJobInput): Promise<JobDetail> {
  return request<JobDetail>("/api/jobs/url", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      url: input.url,
      title: input.title || null,
      skip_separation: input.skipSeparation,
      subdivision: input.subdivision,
      bpm_hint: input.bpmHint ?? null,
    }),
  });
}

export function createDemoJob(): Promise<JobDetail> {
  return request<JobDetail>("/api/jobs/demo", { method: "POST" });
}

/** Baixa um artefato de texto (ex.: SVG da partitura). */
export async function fetchText(path: string): Promise<string> {
  const res = await fetch(path);
  if (!res.ok) throw new ApiError(`Erro ${res.status} ao carregar ${path}.`, res.status);
  return res.text();
}
