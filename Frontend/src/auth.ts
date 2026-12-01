/**
 * Credentials for calls to the Shadow backend.
 *
 * Two modes, chosen by the server (setup status `auth_mode`):
 * - "supabase": the signed-in user's Supabase access token (kept here by
 *   AuthProvider on sign-in and on every refresh), sent as
 *   `Authorization: Bearer` — WebSockets: subprotocols ["shadow-auth", jwt].
 * - "local" (no accounts): the local access token this browser was paired
 *   with, sent as `X-Shadow-Token` — WebSockets: ["shadow-token", token].
 *   It is remembered in localStorage and used ONLY in local mode.
 *
 * Credentials travel only in headers or subprotocols — never in a URL,
 * never in a cookie.
 */

export type AuthMode = "supabase" | "local";

const LOCAL_TOKEN_KEY = "shadow.local-token";

let mode: AuthMode = "local";
let accessToken: string | null = null;
let localToken: string | null = readStoredLocalToken();
const unauthorizedListeners = new Set<(code: string) => void>();

function readStoredLocalToken(): string | null {
  try {
    return localStorage.getItem(LOCAL_TOKEN_KEY) || null;
  } catch {
    return null;
  }
}

export function setAuthMode(next: AuthMode): void {
  mode = next;
  // A local token has no business outside local mode: forget it.
  if (next === "supabase") setLocalToken(null);
}

export function setAccessToken(token: string | null): void {
  accessToken = token || null;
}

export function getAccessToken(): string | null {
  return accessToken;
}

export function setLocalToken(token: string | null): void {
  localToken = token || null;
  try {
    if (localToken) localStorage.setItem(LOCAL_TOKEN_KEY, localToken);
    else localStorage.removeItem(LOCAL_TOKEN_KEY);
  } catch {
    /* storage unavailable: the token lives for this tab only */
  }
}

export function getLocalToken(): string | null {
  return localToken;
}

export function authHeaders(): Record<string, string> {
  if (mode === "supabase") return accessToken ? { Authorization: `Bearer ${accessToken}` } : {};
  return localToken ? { "X-Shadow-Token": localToken } : {};
}

/** Subprotocols that carry the credential for a WebSocket handshake. */
export function wsProtocols(): string[] | undefined {
  if (mode === "supabase") return accessToken ? ["shadow-auth", accessToken] : undefined;
  return localToken ? ["shadow-token", localToken] : undefined;
}

/** AuthProvider listens so an expired/invalid credential is handled in one place. */
export function onUnauthorized(listener: (code: string) => void): () => void {
  unauthorizedListeners.add(listener);
  return () => unauthorizedListeners.delete(listener);
}

/** Call when the backend answered 401. */
export function notifyUnauthorized(code = "unauthenticated"): void {
  for (const listener of unauthorizedListeners) {
    try {
      listener(code);
    } catch {
      /* a listener must never break the caller */
    }
  }
}

/** fetch() with the credential attached; reports a 401 to AuthProvider. */
export async function authFetch(input: RequestInfo | URL, init: RequestInit = {}): Promise<Response> {
  const response = await fetch(input, {
    ...init,
    headers: { ...authHeaders(), ...(init.headers as Record<string, string> | undefined) },
  });
  if (response.status === 401) {
    const body = await response
      .clone()
      .json()
      .catch(() => null);
    notifyUnauthorized(String(body?.error?.code || "unauthenticated"));
  }
  return response;
}
