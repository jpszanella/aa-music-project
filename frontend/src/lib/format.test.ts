import { describe, expect, it } from "vitest";
import { engineLabel, engineShortLabel, formatTime, pieceLabel } from "./format";

describe("formatTime", () => {
  it("formata segundos como m:ss", () => {
    expect(formatTime(0)).toBe("0:00");
    expect(formatTime(65.9)).toBe("1:05");
    expect(formatTime(600)).toBe("10:00");
  });

  it("trata valores inválidos como zero", () => {
    expect(formatTime(Number.NaN)).toBe("0:00");
    expect(formatTime(-3)).toBe("0:00");
    expect(formatTime(Number.POSITIVE_INFINITY)).toBe("0:00");
  });
});

describe("rótulos", () => {
  it("traduz peças conhecidas e mantém as desconhecidas", () => {
    expect(pieceLabel("hihat_open")).toBe("Chimbal aberto");
    expect(pieceLabel("cowbell")).toBe("cowbell");
  });

  it("traduz motores de separação", () => {
    expect(engineLabel("htdemucs")).toBe("Separação: HTDemucs (IA)");
    expect(engineLabel(null)).toBe("");
  });

  it("oferece rótulos curtos para a barra lateral", () => {
    expect(engineShortLabel("hpss")).toBe("HPSS");
    expect(engineShortLabel("none")).toBe("Isolada");
    expect(engineShortLabel(undefined)).toBe("");
  });
});
