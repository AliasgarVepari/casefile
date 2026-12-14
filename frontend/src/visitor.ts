// The visitor's own model key (owner's decision, 13 Dec 2026). The page makes up a random ID
// for its stream; a key the visitor lends is tied to that ID on the server and forgotten when
// the stream closes. The browser keeps the key in session storage only: it survives a reload
// (the page reloads itself when the world resets) and is gone when the tab closes.

export const KEY_STORAGE = "casefile.modelKey";
// Which provider the key is for (owner's request, 14 Dec 2026: any of the major ones).
export const PROVIDER_STORAGE = "casefile.modelKeyProvider";

export type KeptKey = { key: string; provider: string | null };

export function newVisitorId(): string {
  if (typeof crypto.randomUUID === "function") return crypto.randomUUID();
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  return Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join("");
}

// Storage can be switched off in the browser; the key then lasts until the page reloads.
export function storedKey(): KeptKey | null {
  try {
    const key = window.sessionStorage.getItem(KEY_STORAGE);
    return key ? { key, provider: window.sessionStorage.getItem(PROVIDER_STORAGE) } : null;
  } catch {
    return null;
  }
}

export function storeKey(key: string, provider: string | null): void {
  try {
    window.sessionStorage.setItem(KEY_STORAGE, key);
    if (provider) window.sessionStorage.setItem(PROVIDER_STORAGE, provider);
    else window.sessionStorage.removeItem(PROVIDER_STORAGE);
  } catch {
    // not kept
  }
}

export function forgetKey(): void {
  try {
    window.sessionStorage.removeItem(KEY_STORAGE);
    window.sessionStorage.removeItem(PROVIDER_STORAGE);
  } catch {
    // nothing was kept
  }
}
