import { describe, expect, it } from "vitest";
import { isActive, statusLabel } from "./jobs";
import { STEP_LABELS, stepForStage } from "./stages";

describe("stepForStage", () => {
  it("agrupa as etapas do backend nos 4 passos visuais", () => {
    expect(stepForStage("prepare")).toBe(0);
    expect(stepForStage("load")).toBe(0);
    expect(stepForStage("separate")).toBe(0);
    expect(stepForStage("beats")).toBe(1);
    expect(stepForStage("transcribe")).toBe(2);
    expect(stepForStage("quantize")).toBe(2);
    expect(stepForStage("engrave")).toBe(3);
  });

  it("retorna null para etapas sem passo visual", () => {
    expect(stepForStage("queued")).toBeNull();
    expect(stepForStage("done")).toBeNull();
  });

  it("expõe quatro passos", () => {
    expect(STEP_LABELS).toHaveLength(4);
  });
});

describe("status de job", () => {
  it("considera ativos apenas fila e execução", () => {
    expect(isActive("queued")).toBe(true);
    expect(isActive("running")).toBe(true);
    expect(isActive("done")).toBe(false);
    expect(isActive("failed")).toBe(false);
  });

  it("rotula cada status em pt-BR", () => {
    expect(statusLabel("done")).toBe("Concluída");
    expect(statusLabel("failed")).toBe("Falhou");
  });
});
