// Everything the page knows about the running world, kept current by the server's stream.
import { useEffect, useReducer } from "react";
import { getJson } from "./api";
import type { CaseFile, PlatformEvent, Tick, WorldStatus } from "./types";

export const FEED_LENGTH = 150;
const BACKLOG = 50;
// A refused stream (503 while the world is being replaced, or too many streams open) is not
// retried by the browser, so the page tries again after this long.
export const RECONNECT_MS = 5_000;
export const CLOSED = 2; // EventSource.CLOSED

export type Connection = "connecting" | "open" | "reconnecting";

export type PriceLine = { tick: Tick; previous: number | null; receivedAt: number };

export type LiveState = {
  connection: Connection;
  status: WorldStatus | null;
  statusAt: number | null;
  prices: Record<string, PriceLine>;
  // Newest first.
  events: PlatformEvent[];
  // Arrived while the feed was paused, newest first.
  held: PlatformEvent[];
  paused: boolean;
  cases: Record<string, CaseFile>;
  // Why the world ended, once the server says it has (a reset): the page then reloads.
  reset: string | null;
};

export type LiveAction =
  | { type: "connection"; value: Connection }
  | { type: "status"; status: WorldStatus; at: number }
  | { type: "tick"; tick: Tick; at: number }
  | { type: "events"; events: PlatformEvent[] }
  | { type: "cases"; cases: CaseFile[] }
  | { type: "pause" }
  | { type: "resume" }
  | { type: "reset"; reason: string };

export const initialState: LiveState = {
  connection: "connecting",
  status: null,
  statusAt: null,
  prices: {},
  events: [],
  held: [],
  paused: false,
  cases: {},
  reset: null,
};

function merge(newest: PlatformEvent[], current: PlatformEvent[]): PlatformEvent[] {
  const seen = new Set(current.map((e) => e.event_id));
  const fresh = newest.filter((e) => !seen.has(e.event_id));
  if (fresh.length === 0) return current;
  return [...fresh, ...current]
    .sort((a, b) => (a.event_id < b.event_id ? 1 : -1)) // IDs sort in the order events happened
    .slice(0, FEED_LENGTH);
}

export function reduce(state: LiveState, action: LiveAction): LiveState {
  switch (action.type) {
    case "connection":
      return { ...state, connection: action.value };
    case "status":
      return { ...state, status: action.status, statusAt: action.at };
    case "tick": {
      const last = state.prices[action.tick.symbol];
      const line = { tick: action.tick, previous: last ? last.tick.quote : null, receivedAt: action.at };
      return { ...state, prices: { ...state.prices, [action.tick.symbol]: line } };
    }
    case "events":
      if (state.paused) return { ...state, held: merge(action.events, state.held) };
      return { ...state, events: merge(action.events, state.events) };
    case "cases": {
      const cases = { ...state.cases };
      for (const incoming of action.cases) {
        const known = cases[incoming.case_id];
        // The stream and the first page load can overlap; keep whichever is newer.
        if (!known || known.updated_at <= incoming.updated_at) cases[incoming.case_id] = incoming;
      }
      return { ...state, cases };
    }
    case "pause":
      return { ...state, paused: true };
    case "resume":
      return { ...state, paused: false, held: [], events: merge(state.held, state.events) };
    case "reset":
      return { ...state, reset: action.reason };
  }
}

// `visitor` is this page's random ID: a model key the visitor lends is tied to its stream.
export function useLive(visitor: string): [LiveState, (action: LiveAction) => void] {
  const [state, dispatch] = useReducer(reduce, initialState);

  useEffect(() => {
    const controller = new AbortController();
    let source: EventSource | null = null;
    let retry: number | undefined;

    const connect = () => {
      const current = new EventSource(`/api/stream?visitor=${visitor}`);
      source = current;
      const on = <T,>(kind: string, handle: (data: T) => void) =>
        current.addEventListener(kind, (message) => handle(JSON.parse((message as MessageEvent<string>).data) as T));

      current.onopen = () => dispatch({ type: "connection", value: "open" });
      // EventSource reconnects by itself after a dropped connection, but not after a refusal.
      current.onerror = () => {
        dispatch({ type: "connection", value: "reconnecting" });
        if (current.readyState === CLOSED && source === current) retry = window.setTimeout(connect, RECONNECT_MS);
      };
      on<WorldStatus>("status", (status) => dispatch({ type: "status", status, at: Date.now() }));
      on<Tick>("tick", (tick) => dispatch({ type: "tick", tick, at: Date.now() }));
      on<PlatformEvent>("event", (event) => dispatch({ type: "events", events: [event] }));
      on<CaseFile>("case", (file) => dispatch({ type: "cases", cases: [file] }));
      // This world has ended. Nothing it sent fits the next one, so stop listening and reload.
      on<{ reason: string }>("reset", ({ reason }) => {
        current.close();
        source = null;
        dispatch({ type: "reset", reason });
      });
    };
    connect();

    getJson<PlatformEvent[]>(`/api/events?limit=${BACKLOG}`, controller.signal)
      .then((events) => dispatch({ type: "events", events }))
      .catch(() => undefined); // the stream fills the feed anyway
    getJson<CaseFile[]>("/api/cases?limit=200", controller.signal)
      .then((cases) => dispatch({ type: "cases", cases }))
      .catch(() => undefined);

    return () => {
      controller.abort();
      window.clearTimeout(retry);
      source?.close();
    };
  }, [visitor]);

  return [state, dispatch];
}
