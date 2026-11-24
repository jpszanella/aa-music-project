import { useEffect, useState } from "react";
import { getHealth } from "../api/client";

export type EngineState =
  | { kind: "loading" }
  | { kind: "offline" }
  | { kind: "ready"; htdemucs: boolean };

export function useHealth(): EngineState {
  const [state, setState] = useState<EngineState>({ kind: "loading" });

  useEffect(() => {
    let cancelled = false;
    getHealth()
      .then((info) => {
        if (!cancelled) setState({ kind: "ready", htdemucs: info.htdemucs_available });
      })
      .catch(() => {
        if (!cancelled) setState({ kind: "offline" });
      });
    return () => {
      cancelled = true;
    };
  }, []);

  return state;
}
