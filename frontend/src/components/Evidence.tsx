import { useEffect, useRef, useState } from "react";
import { getJson } from "../api";
import { clockTime, humanise } from "../format";
import type { PlatformEvent } from "../types";

type ChipProps = { eventId: string; selected: boolean; onSelect: (eventId: string) => void };

export function EvidenceChip({ eventId, selected, onSelect }: ChipProps) {
  return (
    <button
      type="button"
      className={`chip mono${selected ? " selected" : ""}`}
      aria-pressed={selected}
      title="Show the raw event"
      onClick={() => onSelect(eventId)}
    >
      {eventId}
    </button>
  );
}

export function EvidenceList({
  ids,
  selected,
  onSelect,
}: {
  ids: string[];
  selected: string | null;
  onSelect: (eventId: string) => void;
}) {
  return (
    <span className="chips">
      {ids.map((id) => (
        <EvidenceChip key={id} eventId={id} selected={id === selected} onSelect={onSelect} />
      ))}
    </span>
  );
}

type Loaded = { state: "loading" } | { state: "found"; event: PlatformEvent } | { state: "missing"; message: string };

// The raw event behind an evidence ID, exactly as stored.
export function RawEvent({ eventId, onClose }: { eventId: string; onClose: () => void }) {
  const [loaded, setLoaded] = useState<Loaded>({ state: "loading" });
  const panel = useRef<HTMLElement>(null);

  // The panel opens below the report, usually off-screen: bring it into view, and again once
  // the payload has arrived and made it taller.
  useEffect(() => {
    const smooth = !window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
    panel.current?.scrollIntoView?.({ block: "nearest", behavior: smooth ? "smooth" : "auto" });
  }, [eventId, loaded.state]);

  useEffect(() => {
    const controller = new AbortController();
    setLoaded({ state: "loading" });
    getJson<PlatformEvent>(`/api/events/${encodeURIComponent(eventId)}`, controller.signal)
      .then((event) => setLoaded({ state: "found", event }))
      .catch((error: unknown) => {
        if (!controller.signal.aborted) {
          setLoaded({ state: "missing", message: error instanceof Error ? error.message : "Could not load the event" });
        }
      });
    return () => controller.abort();
  }, [eventId]);

  return (
    <section ref={panel} className="raw-event" aria-labelledby="raw-title" aria-live="polite" data-testid="raw-event">
      <div className="panel-head">
        <h3 id="raw-title">
          Raw event <span className="mono">{eventId}</span>
        </h3>
        <button type="button" className="ghost" onClick={onClose}>
          Close
        </button>
      </div>
      {loaded.state === "loading" && <p className="muted">Loading…</p>}
      {loaded.state === "missing" && <p className="error">{loaded.message}</p>}
      {loaded.state === "found" && (
        <>
          <p className="muted">
            {humanise(loaded.event.type)} · <span className="mono">{loaded.event.account_id}</span> ·{" "}
            {clockTime(loaded.event.occurred_at)} UTC
          </p>
          <pre className="mono">{JSON.stringify(loaded.event.payload, null, 2)}</pre>
        </>
      )}
    </section>
  );
}
