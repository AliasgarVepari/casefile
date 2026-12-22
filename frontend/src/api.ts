// Calls to the backend. Same origin always: in development Vite forwards /api to it.

export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message);
  }
}

// The server's `detail` when it gave one (a string, or FastAPI's list of field errors), else
// the status line.
async function failure(response: Response): Promise<ApiError> {
  let message = `${response.status} ${response.statusText}`.trim();
  try {
    const body = (await response.json()) as { detail?: unknown };
    if (typeof body.detail === "string") message = body.detail;
    else if (Array.isArray(body.detail)) {
      const parts = body.detail
        .map((item: unknown) => (item && typeof item === "object" && "msg" in item ? String(item.msg) : null))
        .filter((part): part is string => part !== null);
      if (parts.length > 0) message = parts.join("; ");
    }
  } catch {
    // keep the status line
  }
  return new ApiError(response.status, message);
}

async function read<T>(response: Response): Promise<T> {
  if (response.ok) return (await response.json()) as T;
  throw await failure(response);
}

function send(method: string, body: unknown): RequestInit {
  return { method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) };
}

export async function getJson<T>(path: string, signal?: AbortSignal): Promise<T> {
  return read<T>(await fetch(path, { signal }));
}

export async function putJson<T>(path: string, body: unknown): Promise<T> {
  return read<T>(
    await fetch(path, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    }),
  );
}

export async function patchJson<T>(path: string, body: unknown): Promise<T> {
  return read<T>(await fetch(path, send("PATCH", body)));
}

// For requests answered with no content.
export async function deleteRequest(path: string): Promise<void> {
  const response = await fetch(path, { method: "DELETE" });
  if (!response.ok) throw await failure(response);
}

// For deletions the server answers with a body (a setting back at its default).
export async function deleteJson<T>(path: string): Promise<T> {
  return read<T>(await fetch(path, { method: "DELETE" }));
}

export async function postJson<T>(path: string, body?: unknown): Promise<T> {
  if (body === undefined) return read<T>(await fetch(path, { method: "POST" }));
  return read<T>(
    await fetch(path, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    }),
  );
}
