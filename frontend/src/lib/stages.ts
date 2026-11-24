/** Etapas da barra de progresso visual (4 passos), na ordem exibida ao usuário. */
export const STEP_LABELS = [
  "1. Áudio & Separação",
  "2. Beat Tracking",
  "3. Transcrição de Peças",
  "4. Partitura PDF + SVG",
] as const;

/** Mapeia o id de etapa do backend (ver PIPELINE_STAGES e _PREPARE_STAGES) para o passo visual. */
const STAGE_STEP: Partial<Record<string, number>> = {
  prepare: 0,
  load: 0,
  separate: 0,
  beats: 1,
  transcribe: 2,
  quantize: 2,
  engrave: 3,
};

/** Índice do passo visual correspondente à etapa, ou null se a etapa não tem passo (ex.: fila). */
export function stepForStage(stage: string): number | null {
  return STAGE_STEP[stage] ?? null;
}
