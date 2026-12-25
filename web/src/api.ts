const KEY = "twiggy_token";

// Storage can be unavailable (private mode); the app then just asks to log in again.
export const getToken = (): string => { try { return localStorage.getItem(KEY) ?? ""; } catch { return ""; } };
export const setToken = (token: string) => { try { token ? localStorage.setItem(KEY, token) : localStorage.removeItem(KEY); } catch { /* ignore */ } };

function headers(): Record<string, string> {
  const token = getToken();
  return { "Content-Type": "application/json", ...(token ? { Authorization: `Bearer ${token}` } : {}) };
}

export async function api<T>(path: string, method = "GET", body?: unknown): Promise<T> {
  const response = await fetch(`/api${path}`, { method, headers: headers(), body: body ? JSON.stringify(body) : undefined });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(data.message ?? "Something went wrong");
  return data as T;
}

/** Read a server-sent-event stream with fetch, so the token stays in a header, not the URL. */
export async function stream(path: string, onEvent: (event: any) => void, body?: unknown, signal?: AbortSignal) {
  const response = await fetch(`/api${path}`, {
    method: body ? "POST" : "GET", headers: headers(), body: body ? JSON.stringify(body) : undefined, signal,
  });
  if (!response.ok || !response.body) throw new Error("Could not reach Genie");
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) return;
    buffer += value;
    const parts = buffer.split("\n\n");
    buffer = parts.pop() ?? "";
    for (const part of parts) if (part.startsWith("data: ")) onEvent(JSON.parse(part.slice(6)));
  }
}
