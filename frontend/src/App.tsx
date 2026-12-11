import { useEffect, useState } from "react";
import { DISCLAIMER } from "./constants";

type PriceSource = "live" | "simulated" | null;

type Health = {
  version: string;
  // Absent when the backend is up but its simulated world is not running.
  world: { price_source: PriceSource } | null;
};

type Backend = { state: "checking" } | { state: "up"; health: Health } | { state: "down" };

// Simulated prices must always be labelled as such, so every state has its own wording.
const PRICE_LABELS = {
  live: "Live prices",
  simulated: "Simulated prices",
  none: "Waiting for prices",
} as const;

const REFRESH_MS = 5000;

export function App() {
  const [backend, setBackend] = useState<Backend>({ state: "checking" });

  useEffect(() => {
    const controller = new AbortController();
    const check = () =>
      fetch("/api/health", { signal: controller.signal })
        .then(async (response) => {
          if (!response.ok) throw new Error(`health returned ${response.status}`);
          setBackend({ state: "up", health: (await response.json()) as Health });
        })
        .catch(() => {
          if (!controller.signal.aborted) setBackend({ state: "down" });
        });
    void check();
    // The price source can change at any moment, so keep asking.
    const timer = setInterval(check, REFRESH_MS);
    return () => {
      clearInterval(timer);
      controller.abort();
    };
  }, []);

  const world = backend.state === "up" ? backend.health.world : null;

  return (
    <div className="shell">
      <header className="topbar">
        <h1>Casefile</h1>
        <div className="indicators">
          {world && (
            <span className={`prices prices-${world.price_source ?? "none"}`} data-testid="price-source">
              {PRICE_LABELS[world.price_source ?? "none"]}
            </span>
          )}
          <span className={`status status-${backend.state}`} role="status">
            {backend.state === "checking" && "Checking backend…"}
            {backend.state === "up" && `Backend up · v${backend.health.version}`}
            {backend.state === "down" && "Backend unreachable"}
          </span>
        </div>
      </header>

      <main className="placeholder">
        <p>AI fraud and risk investigator demo. The scaffold is running; the investigation UI is not built yet.</p>
      </main>

      <footer className="footer">{DISCLAIMER}</footer>
    </div>
  );
}
