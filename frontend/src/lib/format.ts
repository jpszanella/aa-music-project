export const PIECE_LABELS: Record<string, string> = {
  kick: "Bumbo",
  snare: "Caixa",
  hihat_closed: "Chimbal",
  hihat_open: "Chimbal aberto",
  tom_high: "Tom 1",
  tom_mid: "Tom 2",
  tom_floor: "Surdo",
  crash: "Crash",
  ride: "Ride",
};

const ENGINE_LABELS: Record<string, string> = {
  htdemucs: "Separação: HTDemucs (IA)",
  hpss: "Separação: HPSS Percussiva",
  none: "Bateria isolada",
};

export function pieceLabel(piece: string): string {
  return PIECE_LABELS[piece] ?? piece;
}

export function engineLabel(engine: string | null | undefined): string {
  if (!engine) return "";
  return ENGINE_LABELS[engine] ?? engine;
}

const ENGINE_SHORT_LABELS: Record<string, string> = {
  htdemucs: "HTDemucs",
  hpss: "HPSS",
  none: "Isolada",
};

/** Rótulo curto do motor de separação, para espaços estreitos (ex.: barra lateral). */
export function engineShortLabel(engine: string | null | undefined): string {
  if (!engine) return "";
  return ENGINE_SHORT_LABELS[engine] ?? engine;
}

/** Formata segundos como m:ss. */
export function formatTime(seconds: number): string {
  if (!Number.isFinite(seconds) || seconds < 0) return "0:00";
  const minutes = Math.floor(seconds / 60);
  const secs = Math.floor(seconds % 60);
  return `${minutes}:${String(secs).padStart(2, "0")}`;
}

export function formatDateTime(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "";
  return date.toLocaleString("pt-BR", {
    day: "2-digit",
    month: "2-digit",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}
