import { useEffect, useRef, useState } from "react";
import type { FormEvent } from "react";
import type { KeyView } from "../modelKey";
import type { KeyProvider } from "../types";

// Measured on the live evaluation of 12 Dec 2026 (150 requests, about $3.60), with Gemini.
const COST_NOTE = "about $0.07 each when measured in December 2026";
// The only provider this site has been run with for real. The page must say so (rule 5).
const MEASURED = "gemini";

// "Gemini, OpenAI or Anthropic".
function oneOf(names: string[]): string {
  if (names.length < 2) return names.join("");
  return `${names.slice(0, -1).join(", ")} or ${names[names.length - 1]}`;
}

type Props = {
  view: KeyView;
  // The providers a key may be for, the first being the one offered to start with.
  providers: KeyProvider[];
  // How many investigations one key pays for before the site drops it.
  investigations: number;
};

export function ModelKey({ view, providers, investigations }: Props) {
  const [open, setOpen] = useState(false);
  const [draft, setDraft] = useState("");
  const [picked, setPicked] = useState<string | null>(null);
  const chosen = providers.find((provider) => provider.id === picked) ?? providers[0] ?? null;
  const unmeasured = providers.filter((provider) => provider.id !== MEASURED).map((provider) => provider.label);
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
    if (key) view.save(key, chosen?.id ?? null);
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
            This site shows recorded investigations unless someone lends it a model API key
            {providers.length > 0 && <> ({oneOf(providers.map((provider) => provider.label))})</>}. With yours, injected
            scenarios are generated fresh, and every new high or medium flag on the site is investigated live by the
            model while this page is open. Everyone visiting sees the result.
          </p>
          <p>
            Each investigation is billed to your key by its provider. With Gemini that was {COST_NOTE}. One key pays
            for at most {investigations} investigations, then the site drops it.
          </p>
          {unmeasured.length > 0 && (
            <p className="agent-note">
              Not measured here: {oneOf(unmeasured)}. Those keys follow each provider&apos;s published API, but this
              site has not been run on them with a real key, so what an investigation costs and how well it does is
              unknown. The scorecard&apos;s evaluation was made with Gemini.
            </p>
          )}
          <p>
            Your key is sent to this site&apos;s server over HTTPS and kept in memory only: never written to disk,
            logged or shown to anyone. This browser keeps it until you close the tab or delete it.
          </p>

          {active ? (
            <div className="key-active">
              <p role="status">
                Your key is in use
                {view.state?.provider && ` with ${view.state.provider} (${view.state.model ?? "its model"})`}:{" "}
                {view.state?.left ?? 0} investigations left.{" "}
                {view.state?.note && <span className="agent-note">{view.state.note}</span>}
              </p>
              <button type="button" onClick={view.remove}>
                Delete my key
              </button>
            </div>
          ) : (
            <form className="key-form" onSubmit={submit}>
              {providers.length > 1 && (
                <>
                  <label htmlFor="model-key-provider">Model provider</label>
                  <select
                    id="model-key-provider"
                    value={chosen?.id ?? ""}
                    onChange={(event) => setPicked(event.target.value)}
                  >
                    {providers.map((provider) => (
                      <option key={provider.id} value={provider.id}>
                        {provider.label} ({provider.model})
                      </option>
                    ))}
                  </select>
                </>
              )}
              <label htmlFor="model-key-input">{chosen ? `${chosen.label} API key` : "Model API key"}</label>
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
