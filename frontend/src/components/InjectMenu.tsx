import { useEffect, useRef, useState } from "react";
import { ApiError, getJson, postJson } from "../api";
import type { Injected, ScenarioInfo } from "../types";

type Props = {
  onInjected: (result: Injected) => void;
  // The run's level, how many there are, and scenarios still to go before the next.
  level?: number;
  levels?: number;
  nextLevelIn?: number | null;
};

const HARDER: [number, string][] = [
  [2, "Level 2: the rules grade these wrongly"],
  [3, "Level 3: no rule flags these"],
];

export function InjectMenu({ onInjected, level = 1, levels = 1, nextLevelIn = null }: Props) {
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

  const first = scenarios.filter((s) => s.level === 1);
  const groups: [string, ScenarioInfo[]][] = [
    ["Fraud patterns", first.filter((s) => s.kind === "fraud")],
    ["Innocent look-alikes", first.filter((s) => s.kind === "look_alike")],
    ...HARDER.filter(([n]) => n <= level).map(
      ([n, title]): [string, ScenarioInfo[]] => [title, scenarios.filter((s) => s.level === n)],
    ),
  ];
  const more = nextLevelIn === null ? "" : ` Level ${level + 1} opens after ${nextLevelIn} more scenario${nextLevelIn === 1 ? "" : "s"}.`;
  const progress = levels > 1 ? `Level ${level} of ${levels}.${more}` : null;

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
          {groups.filter(([, items]) => items.length > 0).map(([title, items]) => (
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
          {progress && <p className="menu-note muted">{progress}</p>}
        </div>
      )}
      <span role="status" className={message?.kind === "error" ? "error" : "muted"}>
        {message?.text}
      </span>
    </div>
  );
}
