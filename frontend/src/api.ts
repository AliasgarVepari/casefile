// Calls to the backend. Same origin always: in development Vite forwards /api to it.

export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message);
  }
}

async function read<T>(response: Response): Promise<T> {
  if (response.ok) return (await response.json()) as T;
  let message = `${response.status} ${response.statusText}`.trim();
  try {
    const body = (await response.json()) as { detail?: unknown };
    if (typeof body.detail === "string") message = body.detail;
  } catch {
    // keep the status line
  }
  throw new ApiError(response.status, message);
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

// For requests answered with no content.
export async function deleteRequest(path: string): Promise<void> {
  const response = await fetch(path, { method: "DELETE" });
  if (!response.ok) throw new ApiError(response.status, `${response.status} ${response.statusText}`.trim());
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
