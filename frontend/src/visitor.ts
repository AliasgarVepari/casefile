// The visitor's own model key (owner's decision, 13 Dec 2026). The page makes up a random ID
// for its stream; a key the visitor lends is tied to that ID on the server and forgotten when
// the stream closes. The browser keeps the key in session storage only: it survives a reload
// (the page reloads itself when the world resets) and is gone when the tab closes.

export const KEY_STORAGE = "casefile.modelKey";

export function newVisitorId(): string {
  if (typeof crypto.randomUUID === "function") return crypto.randomUUID();
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  return Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join("");
}

// Storage can be switched off in the browser; the key then lasts until the page reloads.
export function storedKey(): string | null {
  try {
    return window.sessionStorage.getItem(KEY_STORAGE);
  } catch {
    return null;
  }
}

export function storeKey(key: string): void {
  try {
    window.sessionStorage.setItem(KEY_STORAGE, key);
  } catch {
    // not kept
  }
}

export function forgetKey(): void {
  try {
    window.sessionStorage.removeItem(KEY_STORAGE);
  } catch {
    // nothing was kept
  }
}
