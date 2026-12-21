import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { CaseDetail } from "./components/CaseDetail";
import { CaseQueue } from "./components/CaseQueue";
import { EventFeed } from "./components/EventFeed";
import { InjectMenu } from "./components/InjectMenu";
import { ModelKey } from "./components/ModelKey";
import { ScorecardPanel } from "./components/ScorecardPanel";
import { TopBar } from "./components/TopBar";
import { ARCHITECTURE_URL, DISCLAIMER, REPOSITORY_URL } from "./constants";
import { RECORDED_RUN_NOTE, RULE_NAMES } from "./format";
import { useLive } from "./live";
import { useModelKey } from "./modelKey";
import { reloadPage } from "./reload";
import type { CaseFile, Injected } from "./types";
import { newVisitorId } from "./visitor";

// After the server says the world was reset, the page reloads this long later.
export const RELOAD_AFTER_RESET_MS = 4_000;

function useNow(everyMs: number): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), everyMs);
    return () => clearInterval(timer);
  }, [everyMs]);
  return now;
}

// Says, once, when a case becomes ready for review. The feed itself is not announced.
function useAnnouncement(cases: CaseFile[]): string {
  const seen = useRef(new Map<string, string>());
  const [text, setText] = useState("");
  useEffect(() => {
    for (const file of cases) {
      const before = seen.current.get(file.case_id);
      if (before !== undefined && before !== file.status && file.status === "awaiting_review") {
        setText(`${file.flag.rule_id} ${RULE_NAMES[file.flag.rule_id]} case is ready for review.`);
      }
      seen.current.set(file.case_id, file.status);
    }
  }, [cases]);
  return text;
}

export function App() {
  const [visitor] = useState(newVisitorId);
  const [live, dispatch] = useLive(visitor);
  const modelKey = useModelKey(visitor, live.connection, live.status?.your_key ?? null);
  const now = useNow(1000);
  const [selected, setSelected] = useState<string | null>(null);
  const [evidence, setEvidence] = useState<string | null>(null);
  const [injected, setInjected] = useState(false);
  // Accounts of the scenario just started: its first case is opened automatically.
  const [watching, setWatching] = useState<string[]>([]);

  const cases = useMemo(
    () => Object.values(live.cases).sort((a, b) => (a.case_id < b.case_id ? 1 : -1)),
    [live.cases],
  );
  const announcement = useAnnouncement(cases);

  useEffect(() => {
    if (watching.length === 0) return;
    const match = cases.find((file) => file.flag.account_ids.some((id) => watching.includes(id)));
    if (match) {
      setSelected(match.case_id);
      setEvidence(null);
      setWatching([]);
    }
  }, [cases, watching]);

  const select = useCallback((caseId: string) => {
    setSelected(caseId);
    setEvidence(null);
    setWatching([]);
  }, []);

  const onInjected = useCallback((result: Injected) => {
    setInjected(true);
    setWatching(result.accounts);
  }, []);

  const agent = live.status?.agent ?? null;

  // A reset world: give people a moment to read why, then load the new one.
  useEffect(() => {
    if (live.reset === null) return;
    const timer = window.setTimeout(reloadPage, RELOAD_AFTER_RESET_MS);
    return () => window.clearTimeout(timer);
  }, [live.reset]);
  const note = live.status?.agent_note ?? null;

  return (
    <div className="shell">
      <TopBar status={live.status} prices={live.prices} connection={live.connection} now={now} />

      {live.reset && (
        <p className="world-reset" role="alert" data-testid="world-reset">
          This world has ended ({live.reset}). A new one starts with new accounts, events and cases;
          the page reloads in a moment.
        </p>
      )}

      <div className="toolbar">
        <InjectMenu
          onInjected={onInjected}
          level={live.status?.scenario_level}
          levels={live.status?.scenario_levels}
          nextLevelIn={live.status?.next_level_in}
        />
        {live.status?.visitor_keys_allowed && (
          <ModelKey
            view={modelKey}
            providers={live.status.visitor_key_providers ?? []}
            investigations={live.status.visitor_key_investigations}
          />
        )}
        {!injected && (
          <p className="hint" data-testid="hint">
            Start here: inject a scenario and watch it get flagged, then investigated.
          </p>
        )}
        {agent === "off" && (
          <p className="agent-off" data-testid="agent-off">
            Agent off: {note ?? "no model key is configured"}, so flags are queued but not investigated.
          </p>
        )}
        {live.status?.on_visitor_key && agent !== "recorded" && agent !== "off" && (
          <p className="agent-live" data-testid="agent-visitor-key">
            {live.status.your_key?.active
              ? "Live mode on your key: scenarios are generated fresh and new flags are investigated live, for every visitor, while this page is open."
              : "Live mode: a visitor has lent the site a model key, so scenarios are generated fresh and investigated live while they are connected."}
          </p>
        )}
        {agent === "recorded" && (
          <p className="agent-note" data-testid="agent-recorded">
            Recorded run mode{note ? ` (${note})` : ""}: injected scenarios are recorded ones. {RECORDED_RUN_NOTE}
          </p>
        )}
      </div>

      <ScorecardPanel />

      <main className="board">
        <EventFeed
          events={live.events}
          held={live.held.length}
          paused={live.paused}
          highlighted={evidence}
          onPause={() => dispatch({ type: "pause" })}
          onResume={() => dispatch({ type: "resume" })}
        />
        <CaseQueue cases={cases} selected={selected} onSelect={select} />
        <CaseDetail
          file={selected ? (live.cases[selected] ?? null) : null}
          agent={agent}
          note={note}
          evidence={evidence}
          onEvidence={setEvidence}
          onCase={(updated) => dispatch({ type: "cases", cases: [updated] })}
        />
      </main>

      <p className="visually-hidden" role="status">
        {announcement}
      </p>

      <footer className="footer">
        <p data-testid="disclaimer">{DISCLAIMER}</p>
        {(REPOSITORY_URL || ARCHITECTURE_URL) && (
          <p className="links">
            {REPOSITORY_URL && <a href={REPOSITORY_URL}>Source code</a>}
            {ARCHITECTURE_URL && <a href={ARCHITECTURE_URL}>Architecture</a>}
          </p>
        )}
      </footer>
    </div>
  );
}
