import { useEffect, useRef, useState } from "react";
import { ApiError, getJson, postJson } from "../api";
import type { Injected, ScenarioInfo } from "../types";

type Props = { onInjected: (result: Injected) => void };

export function InjectMenu({ onInjected }: Props) {
  const [scenarios, setScenarios] = useState<ScenarioInfo[]>([]);
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<{ kind: "ok" | "error"; text: string } | null>(null);
  const root = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const controller = new AbortController();
    getJson<ScenarioInfo[]>("/api/scenarios", controller.signal)
      .then(setScenarios)
      .catch(() => undefined);
    return () => controller.abort();
  }, []);

  useEffect(() => {
    if (!open) return;
    const close = (event: MouseEvent | KeyboardEvent) => {
      if (event instanceof KeyboardEvent ? event.key === "Escape" : !root.current?.contains(event.target as Node)) {
        setOpen(false);
      }
    };
    document.addEventListener("mousedown", close);
    document.addEventListener("keydown", close);
    return () => {
      document.removeEventListener("mousedown", close);
      document.removeEventListener("keydown", close);
    };
  }, [open]);

  const inject = (scenario: ScenarioInfo) => {
    setOpen(false);
    setBusy(true);
    setMessage(null);
    postJson<Injected>(`/api/scenarios/${scenario.id}/inject`)
      .then((result) => {
        setMessage({ kind: "ok", text: `${result.scenario} ${result.name} started on ${result.accounts.join(", ")}` });
        onInjected(result);
      })
      .catch((error: unknown) =>
        setMessage({ kind: "error", text: error instanceof ApiError ? error.message : "Could not start the scenario" }),
      )
      .finally(() => setBusy(false));
  };

  const groups: [string, ScenarioInfo[]][] = [
    ["Fraud patterns", scenarios.filter((s) => s.kind === "fraud")],
    ["Innocent look-alikes", scenarios.filter((s) => s.kind === "look_alike")],
  ];

  return (
    <div className="inject" ref={root}>
      <button
        type="button"
        className="primary"
        aria-haspopup="true"
        aria-expanded={open}
        aria-controls="inject-menu"
        disabled={busy || scenarios.length === 0}
        onClick={() => setOpen(!open)}
      >
        {busy ? "Starting…" : "Inject scenario"}
      </button>
      {open && (
        <div className="inject-menu" id="inject-menu">
          {groups.map(([title, items]) => (
            <div key={title} role="group" aria-label={title}>
              <p className="menu-title">{title}</p>
              {items.map((scenario) => (
                <button key={scenario.id} type="button" className="menu-item" onClick={() => inject(scenario)}>
                  <span className="mono">{scenario.id}</span> <strong>{scenario.name}</strong>
                  <span className="muted">{scenario.description}</span>
                </button>
              ))}
            </div>
          ))}
        </div>
      )}
      <span role="status" className={message?.kind === "error" ? "error" : "muted"}>
        {message?.text}
      </span>
    </div>
  );
}
