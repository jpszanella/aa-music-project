import type { ReactNode } from "react";
import { Link } from "react-router";
import { type EngineState, useHealth } from "../hooks/useHealth";

function EngineBadge({ state }: { state: EngineState }) {
  let text = "Motor local pronto (HPSS)";
  if (state.kind === "loading") text = "Verificando motor...";
  else if (state.kind === "offline") text = "Servidor indisponível";
  else if (state.htdemucs) text = "HTDemucs IA ativo";

  return (
    <span className="badge">
      <span className={`badge-dot${state.kind === "offline" ? " offline" : ""}`} />
      {text}
    </span>
  );
}

export function Layout({ children }: { children: ReactNode }) {
  const engine = useHealth();

  return (
    <>
      <header className="topbar">
        <div className="topbar-inner">
          <Link to="/" className="brand">
            <span className="brand-mark">AA</span>
            <span>aa-drums</span>
          </Link>
          <div className="topbar-badges">
            <span className="badge">Padrão PAS</span>
            <EngineBadge state={engine} />
          </div>
        </div>
      </header>
      <main>{children}</main>
    </>
  );
}
