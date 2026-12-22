import { QueryClientProvider, type QueryClient } from "@tanstack/react-query";
import { useRef, useState, type JSX, type KeyboardEvent } from "react";
import { Footer } from "../components/Footer";
import { ModelKey } from "../components/ModelKey";
import { useModelKey } from "../modelKey";
import { newVisitorId } from "../visitor";
import { ChangeLog } from "./ChangeLog";
import { LessonQueue } from "./LessonQueue";
import { Memory } from "./Memory";
import { Playbooks } from "./Playbooks";
import { Proposals } from "./Proposals";
import { useQuietStream } from "./keyStream";
import { newConsoleClient } from "./queries";
import { Rules } from "./Rules";
import { Settings } from "./Settings";
import { TABS, useConsole, type Tab } from "./store";

function Tabs() {
  const tab = useConsole((state) => state.tab);
  const setTab = useConsole((state) => state.setTab);
  const buttons = useRef<Record<string, HTMLButtonElement | null>>({});

  // Arrow keys, Home and End move between tabs (the WAI-ARIA tabs pattern).
  const onKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    const index = TABS.findIndex((t) => t.id === tab);
    const next =
      event.key === "ArrowRight"
        ? (index + 1) % TABS.length
        : event.key === "ArrowLeft"
          ? (index - 1 + TABS.length) % TABS.length
          : event.key === "Home"
            ? 0
            : event.key === "End"
              ? TABS.length - 1
              : null;
    if (next === null) return;
    event.preventDefault();
    const target = TABS[next];
    if (!target) return;
    setTab(target.id);
    buttons.current[target.id]?.focus();
  };

  return (
    <div className="console-tabs" role="tablist" aria-label="Console sections" onKeyDown={onKeyDown}>
      {TABS.map((t) => (
        <button
          key={t.id}
          ref={(element) => {
            buttons.current[t.id] = element;
          }}
          type="button"
          role="tab"
          id={`tab-${t.id}`}
          aria-selected={t.id === tab}
          aria-controls={`panel-${t.id}`}
          tabIndex={t.id === tab ? 0 : -1}
          className={t.id === tab ? "selected" : undefined}
          onClick={() => setTab(t.id)}
        >
          {t.label}
        </button>
      ))}
    </div>
  );
}

const SECTIONS: Record<Tab, () => JSX.Element> = {
  lessons: LessonQueue,
  playbooks: Playbooks,
  rules: Rules,
  proposals: Proposals,
  memory: Memory,
  settings: Settings,
  changes: ChangeLog,
};

function Section() {
  const tab = useConsole((state) => state.tab);
  const Shown = SECTIONS[tab];
  return (
    <div className="console-panel" role="tabpanel" id={`panel-${tab}`} aria-labelledby={`tab-${tab}`}>
      <Shown />
    </div>
  );
}

// A visitor's own model key, as on the live view: AI lesson drafts and rounds of rule
// proposals need a model, and the public site has no key of its own.
function YourKey() {
  const [visitor] = useState(newVisitorId);
  const { connection, status } = useQuietStream(visitor);
  const view = useModelKey(visitor, connection, status?.your_key ?? null);
  if (!status?.visitor_keys_allowed) return null;
  return (
    <div className="console-key">
      <ModelKey
        view={view}
        providers={status.visitor_key_providers ?? []}
        investigations={status.visitor_key_investigations}
      />
      <p className="hint">
        While this page is open, AI lesson drafts and rounds of rule proposals run on it too, each using one of its
        investigations.
      </p>
    </div>
  );
}

// The console (docs/design.md, section 8): settings, playbooks, lesson drafts, rules, rule
// proposals, memory and the change log. No login, by the owner's decision.
export function Console({ client }: { client?: QueryClient }) {
  const [own] = useState(() => client ?? newConsoleClient());
  return (
    <QueryClientProvider client={own}>
      <div className="shell console">
        <header className="topbar">
          <h1>Casefile console</h1>
          <nav aria-label="Pages" className="console-nav">
            <a href="/">Back to the live view</a>
          </nav>
        </header>
        <p className="console-notice" role="note">
          There is no login: anyone who can open this site can change these settings, lessons and rules.
          Every change is recorded in the change log.
        </p>
        <YourKey />
        <main className="console-main">
          <Tabs />
          <Section />
        </main>
        <Footer />
      </div>
    </QueryClientProvider>
  );
}
