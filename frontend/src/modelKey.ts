// Lending the visitor's own model key to the site, and taking it back.
import { useCallback, useEffect, useState } from "react";
import { ApiError, deleteRequest, putJson } from "./api";
import type { Connection } from "./live";
import type { KeyState } from "./types";
import { forgetKey, storedKey, storeKey } from "./visitor";

export type KeyView = {
  // What the server says about this visitor's key; null if they have not lent one.
  state: KeyState | null;
  busy: boolean;
  error: string | null;
  // `provider` is the ID of the provider the key is for; null leaves the choice to the server.
  save: (key: string, provider: string | null) => void;
  remove: () => void;
};

export function useModelKey(visitor: string, connection: Connection, reported: KeyState | null): KeyView {
  const [state, setState] = useState<KeyState | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const url = `/api/model-key/${visitor}`;

  const lend = useCallback(
    (key: string, provider: string | null) => {
      setBusy(true);
      setError(null);
      putJson<KeyState>(url, provider ? { key, provider } : { key })
        .then((result) => {
          storeKey(key, provider);
          setState(result);
        })
        .catch((failure: unknown) => {
          // A key the server refuses outright is not worth keeping.
          if (failure instanceof ApiError && failure.status === 400) forgetKey();
          setState(null);
          setError(failure instanceof ApiError ? failure.message : "Could not reach the server");
        })
        .finally(() => setBusy(false));
    },
    [url],
  );

  // The server forgets a key when its stream closes, so each time the stream opens the key
  // kept for this tab is lent again.
  useEffect(() => {
    if (connection !== "open") return;
    const kept = storedKey();
    if (kept) lend(kept.key, kept.provider);
  }, [connection, lend]);

  // The stream is the last word: how many investigations are left, or why the key went.
  useEffect(() => {
    if (reported === null) return;
    setState(reported);
    if (!reported.active) forgetKey();
  }, [reported]);

  const remove = useCallback(() => {
    forgetKey();
    setState(null);
    setError(null);
    deleteRequest(url).catch(() =>
      setError(
        "Deleted from this browser. The server could not be reached to confirm; it forgets your key as soon as this page closes.",
      ),
    );
  }, [url]);

  return { state, busy, error, save: lend, remove };
}
