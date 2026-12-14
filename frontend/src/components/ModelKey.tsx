import { useEffect, useRef, useState } from "react";
import type { FormEvent } from "react";
import type { KeyView } from "../modelKey";

// Measured on the live evaluation of 12 Dec 2026 (150 requests, about $3.60).
const COST_NOTE = "about $0.07 each when measured in December 2026";

type Props = {
  view: KeyView;
  // How many investigations one key pays for before the site drops it.
  investigations: number;
};

export function ModelKey({ view, investigations }: Props) {
  const [open, setOpen] = useState(false);
  const [draft, setDraft] = useState("");
  const root = useRef<HTMLDivElement>(null);
  const active = view.state?.active ?? false;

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

  const submit = (event: FormEvent) => {
    event.preventDefault();
    const key = draft.trim();
    // Cleared at once, so the key is not left sitting in the page.
    setDraft("");
    if (key) view.save(key);
  };

  return (
    <div className="model-key" ref={root}>
      <button type="button" aria-expanded={open} aria-controls="model-key-panel" onClick={() => setOpen(!open)}>
        Use your own model key
      </button>
      {active && <span className="pill agent-live">your key is in use</span>}
      {open && (
        <section className="key-panel" id="model-key-panel" aria-label="Your own model key">
          <p>
            This site shows recorded investigations unless someone lends it a Gemini API key. With yours, injected
            scenarios are generated fresh, and every new high or medium flag on the site is investigated live by the
            model while this page is open. Everyone visiting sees the result.
          </p>
          <p>
            Each investigation is billed to your key by Google: {COST_NOTE}. One key pays for at most {investigations}{" "}
            investigations, then the site drops it.
          </p>
          <p>
            Your key is sent to this site&apos;s server over HTTPS and kept in memory only: never written to disk,
            logged or shown to anyone. This browser keeps it until you close the tab or delete it.
          </p>

          {active ? (
            <div className="key-active">
              <p role="status">
                Your key is in use: {view.state?.left ?? 0} investigations left.{" "}
                {view.state?.note && <span className="agent-note">{view.state.note}</span>}
              </p>
              <button type="button" onClick={view.remove}>
                Delete my key
              </button>
            </div>
          ) : (
            <form className="key-form" onSubmit={submit}>
              <label htmlFor="model-key-input">Gemini API key</label>
              <input
                id="model-key-input"
                type="password"
                autoComplete="off"
                spellCheck={false}
                value={draft}
                onChange={(event) => setDraft(event.target.value)}
              />
              <button type="submit" className="primary" disabled={view.busy || draft.trim() === ""}>
                {view.busy ? "Checking…" : "Use this key"}
              </button>
            </form>
          )}

          {!active && view.state?.note && (
            <p role="alert" className="error">
              {view.state.note}
            </p>
          )}
          {view.error && (
            <p role="alert" className="error">
              {view.error}
            </p>
          )}
        </section>
      )}
    </div>
  );
}
