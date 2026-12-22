// The console's own stream. A model key a visitor lends is tied to an open stream and the
// server forgets it when the last one closes, so following the link from the live view to the
// console would drop the key. The console opens a quiet stream (status and case changes only)
// under its own visitor ID; `useModelKey` then lends the tab's key again whenever it opens,
// and AI lesson drafts and rounds of rule proposals can run on it.
import { useEffect, useState } from "react";
import { CLOSED, RECONNECT_MS, type Connection } from "../live";
import type { WorldStatus } from "../types";

export type QuietStream = { connection: Connection; status: WorldStatus | null };

export function useQuietStream(visitor: string): QuietStream {
  const [connection, setConnection] = useState<Connection>("connecting");
  const [status, setStatus] = useState<WorldStatus | null>(null);

  useEffect(() => {
    let source: EventSource | null = null;
    let retry: number | undefined;

    const connect = () => {
      const current = new EventSource(`/api/stream?visitor=${visitor}&quiet=true`);
      source = current;
      current.onopen = () => setConnection("open");
      // It reconnects by itself after a dropped connection or a world reset, not after a refusal.
      current.onerror = () => {
        setConnection("reconnecting");
        if (current.readyState === CLOSED && source === current) retry = window.setTimeout(connect, RECONNECT_MS);
      };
      current.addEventListener("status", (message) =>
        setStatus(JSON.parse((message as MessageEvent<string>).data) as WorldStatus),
      );
    };
    connect();

    return () => {
      window.clearTimeout(retry);
      source?.close();
    };
  }, [visitor]);

  return { connection, status };
}
