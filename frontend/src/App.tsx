import { useEffect, useState } from "react";
import { DISCLAIMER } from "./constants";

type Backend = { state: "checking" } | { state: "up"; version: string } | { state: "down" };

export function App() {
  const [backend, setBackend] = useState<Backend>({ state: "checking" });

  useEffect(() => {
    const controller = new AbortController();
    fetch("/api/health", { signal: controller.signal })
      .then(async (response) => {
        if (!response.ok) throw new Error(`health returned ${response.status}`);
        const body = (await response.json()) as { version: string };
        setBackend({ state: "up", version: body.version });
      })
      .catch(() => {
        if (!controller.signal.aborted) setBackend({ state: "down" });
      });
    return () => controller.abort();
  }, []);

  return (
    <div className="shell">
      <header className="topbar">
        <h1>Casefile</h1>
        <span className={`status status-${backend.state}`} role="status">
          {backend.state === "checking" && "Checking backend…"}
          {backend.state === "up" && `Backend up · v${backend.version}`}
          {backend.state === "down" && "Backend unreachable"}
        </span>
      </header>

      <main className="placeholder">
        <p>AI fraud and risk investigator demo. The scaffold is running; the investigation UI is not built yet.</p>
      </main>

      <footer className="footer">{DISCLAIMER}</footer>
    </div>
  );
}
