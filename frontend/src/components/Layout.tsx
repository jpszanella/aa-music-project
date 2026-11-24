import type { ReactNode } from "react";
import { Link, NavLink } from "react-router";
import { type EngineState, useHealth } from "../hooks/useHealth";
import { type ThemeChoice, useTheme } from "../hooks/useTheme";

const THEME_LABEL: Record<ThemeChoice, string> = {
  system: "sistema",
  light: "claro",
  dark: "escuro",
};

function EngineStatus({ state }: { state: EngineState }) {
  if (state.kind === "loading") return <span className="engine loading">motor</span>;
  if (state.kind === "offline") return <span className="engine offline">servidor offline</span>;
  return <span className="engine">{state.htdemucs ? "HTDemucs" : "HPSS"}</span>;
}

export function Layout({ children }: { children: ReactNode }) {
  const engine = useHealth();
  const { theme, cycle } = useTheme();

  return (
    <>
      <header className="topbar">
        <div className="topbar-inner">
          <Link to="/" className="brand">
            <span className="brand-mark">AA</span>
            aa-drums
          </Link>

          <nav className="nav" aria-label="Principal">
            <NavLink to="/" end className="nav-link">
              <span className="index">[01]</span>
              Biblioteca
            </NavLink>
            <NavLink to="/nova" className="nav-link">
              <span className="index">[02]</span>
              Nova transcrição
            </NavLink>
          </nav>

          <div className="topbar-right">
            <EngineStatus state={engine} />
            <button type="button" className="theme-toggle" onClick={cycle}>
              tema: {THEME_LABEL[theme]}
            </button>
          </div>
        </div>
      </header>

      <main>{children}</main>

      <footer className="site-footer">
        <div className="site-footer-inner">
          <span>aa-drums · partituras de bateria com IA</span>
          <span>padrão PAS</span>
        </div>
      </footer>
    </>
  );
}
