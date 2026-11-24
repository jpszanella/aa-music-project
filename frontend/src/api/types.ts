export type JobStatus = "queued" | "running" | "done" | "failed";
export type JobSource = "upload" | "url" | "demo" | "legacy";
export type Subdivision = 8 | 16;

/** Item da biblioteca (GET /api/jobs). */
export interface JobSummary {
  job_id: string;
  title: string;
  status: JobStatus;
  source: JobSource;
  stage: string;
  stage_label: string;
  progress: number;
  error: string | null;
  created_at: string;
  updated_at: string;
  separation_engine: string | null;
  bpm_avg: number | null;
  measure_count: number | null;
}

export interface JobReport {
  title: string;
  input_file: string;
  separation_engine: string;
  bpm_avg: number;
  time_signature: string;
  duration_sec: number;
  measure_count: number;
  raw_hit_count: number;
  quantized_hit_count: number;
  piece_counts: Record<string, number>;
}

export interface SyncMeasure {
  number: number;
  start_sec: number;
  end_sec: number;
  beats: number[];
}

export interface SyncMap {
  bpm_avg: number;
  beats_per_measure: number;
  beat_unit: number;
  duration_sec: number;
  measures: SyncMeasure[];
}

export interface JobUrls {
  pdf: string;
  pdf_inline: string;
  svg: string;
  svg_download: string;
  html: string;
  musicxml: string;
  midi: string;
  original_audio: string | null;
  drums_audio: string | null;
  drumless_audio: string | null;
}

/** Detalhe do job (GET /api/jobs/{id}). Relatório, sync map e URLs só existem quando concluído. */
export interface JobDetail extends JobSummary {
  report: JobReport | null;
  sync_map: SyncMap | null;
  urls: JobUrls | null;
}

export interface JobListResponse {
  items: JobSummary[];
}

export interface HealthInfo {
  status: string;
  htdemucs_available: boolean;
  default_separation: string;
  url_download_available: boolean;
}

export interface UploadJobInput {
  file: File;
  title?: string;
  skipSeparation: boolean;
  subdivision: Subdivision;
  bpmHint?: number;
}

export interface UrlJobInput {
  url: string;
  title?: string;
  skipSeparation: boolean;
  subdivision: Subdivision;
  bpmHint?: number;
}
