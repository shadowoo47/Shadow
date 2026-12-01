export type Reach = "offline" | "online";
export type Access = "free" | "free_limits" | "paid";
export type FieldKind = "text" | "secret" | "bool";

export interface SetupField {
  key: string;
  label: string;
  kind: FieldKind;
  placeholder: string;
  help: string;
  required: boolean;
}

export interface ProviderSummary {
  id: string;
  label: string;
  reach: Reach;
  access: Access;
  tags: string[];
  summary: string;
  requiresApiKey: boolean;
  tunable: string[];
  limitsNote: string;
  keyUrl: string | null;
  installHint: string | null;
  setupFields: SetupField[];
  ready: boolean;
  missing: string | null;
  settings: Record<string, unknown>;
  isDefault: boolean;
}

export interface Voice {
  id: string;
  label: string;
  language: string;
  gender: string;
  tone?: string;
  /** Offline catalog voices that still need a model download. */
  installed?: boolean;
  /** Offline providers: model name the INSTALL button downloads. */
  model?: string;
}

export interface RenderItem {
  name: string;
  url: string;
  provider: string;
  voice: string;
  text: string;
  createdAt: string;
  bytes: number;
}

export interface SynthesisResponse {
  render: RenderItem;
  sampleRate: number;
  durationMs: number;
}

export interface SynthesisRequest {
  provider: string;
  text: string;
  voice?: string;
  options?: Record<string, string | number | boolean>;
}

export type NexusEvent =
  | { type: "response.delta"; text: string }
  | { type: "response.complete"; text: string }
  | { type: "status"; state: "connecting" | "thinking" | "streaming" | "cancelled" }
  | { type: "error"; provider: string; message: string };

export interface NexusMessage {
  role: "user" | "assistant" | "system";
  content: string;
  images?: string[];
}

export interface NexusProviderInfo {
  id: string;
  name: string;
  description: string;
  is_online: boolean;
  online_enabled: boolean;
  is_ready: boolean;
  missing_requirement: string | null;
  default_model: string;
  current_model: string;
  discovered_models: string[];
  requires_api_key: boolean;
  supports_streaming: boolean;
  /** True for providers that serve a side job (Cohere = query classifier)
   *  and must not be offered as the chatting brain. */
  classifier_only?: boolean;
}

export interface QueryClassificationStatus {
  available: boolean;
  enabled: boolean;
  model: string;
  default_model: string;
  configured: boolean;
  timeout_s: number;
  max_tokens: number;
  intents: string[];
  tool_intents: string[];
  active_brain: string;
  error?: string;
}

export interface QueryClassificationTest {
  ok: boolean;
  query: string;
  source: string;
  elapsed_ms: number;
  opening_line: string;
  needs_live_data: boolean;
  intents: Array<{
    kind: string;
    subject: string;
    tool: string;
    source: string;
    confidence: number;
  }>;
}

export interface NexusStatusResponse {
  active_provider: string;
  allow_fallback: boolean;
  active_ready: boolean;
  is_online: boolean;
  current_model: string;
  providers: NexusProviderInfo[];
}

import { authHeaders, notifyUnauthorized } from "./auth";
import { AppError, toAppError, type ErrorContext } from "./lib/errors";

/**
 * Turn a failed backend response into a friendly AppError (lib/errors.ts).
 * Both error shapes are understood — legacy `{"detail": …}` and the v1
 * envelope `{"ok": false, "error": {code, message}}` — but the raw server
 * text is only used to classify the failure, never shown to the user.
 */
export function apiError(payload: unknown, status: number, context: ErrorContext = "api"): AppError {
  const p = (payload && typeof payload === "object" ? payload : {}) as Record<string, unknown>;
  const err = (p.error as { code?: string; message?: string } | undefined) ?? {};
  const detail = typeof p.detail === "string" ? p.detail : err.message || "";
  if (status === 401) notifyUnauthorized(err.code || "unauthenticated");
  return toAppError({ status, error: { code: err.code }, code: err.code, message: detail }, context);
}

/** Kept for callers that only want the text. */
export function extractErrorMessage(payload: unknown, status: number): string {
  return apiError(payload, status).message;
}

/**
 * Resolve a protected media URL (e.g. `/api/audio/*.wav`) into something a
 * plain `<audio>` element can play in ANY bind mode.
 *
 * WHY: media elements cannot send the `X-Shadow-Token` header, so in network
 * mode a raw `new Audio("/api/audio/….wav")` fetch 401s and nothing plays.
 * We fetch the bytes WITH the auth header and hand the player an opaque
 * `blob:` object URL — the token never appears in a URL (security rule), and
 * `/api/audio` stays protected (rendered audio is private user content).
 *
 * Callers should `URL.revokeObjectURL(result)` once playback finishes, when
 * the result starts with "blob:".
 */
export async function resolvePlayableUrl(url: string): Promise<string> {
  if (!url || url.startsWith("blob:") || url.startsWith("data:")) return url;
  const path = url.split("?")[0];
  if (!path.startsWith("/api/audio/")) return url;
  try {
    const res = await fetch(url, { headers: { ...authHeaders() } });
    if (!res.ok) return url; // let the player surface the error path
    const blob = await res.blob();
    return URL.createObjectURL(blob);
  } catch {
    return url;
  }
}

/** JSON request to the Shadow backend with credentials; failures become friendly AppErrors. */
export async function apiRequest<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(path, {
      ...init,
      headers: {
        // FormData bodies set their own multipart boundary header.
        ...(typeof init?.body === "string" ? { "Content-Type": "application/json" } : {}),
        ...authHeaders(),
        ...(init?.headers ?? {}),
      },
    });
  } catch (error) {
    if ((error as { name?: string })?.name === "AbortError") throw error;
    throw new AppError(navigator.onLine === false ? "network" : "server_unreachable", { cause: error });
  }

  const payload: unknown = await response.json().catch(() => null);

  if (!response.ok) {
    // The Vite proxy answers 500/502/504 with no JSON when the backend is down.
    if (payload === null && response.status >= 500) throw new AppError("server_unreachable", { status: response.status });
    throw apiError(payload, response.status);
  }

  return payload as T;
}

const request = apiRequest;

export const api = {
  getQueryClassification: () =>
    request<QueryClassificationStatus>("/api/query-classification"),
  saveQueryClassification: (updates: { enabled?: boolean; model?: string }) =>
    request<QueryClassificationStatus>("/api/query-classification", {
      method: "POST",
      body: JSON.stringify(updates),
    }),
  testQueryClassification: (query: string) =>
    request<QueryClassificationTest>("/api/query-classification/test", {
      method: "POST",
      body: JSON.stringify({ query }),
    }),
  listProviders: () => request<ProviderSummary[]>("/api/providers"),
  listVoices: (providerId: string) =>
    request<Voice[]>(`/api/providers/${encodeURIComponent(providerId)}/voices`),
  saveSettings: (
    providerId: string,
    updates: Record<string, string | number | boolean>,
    makeDefault = false,
  ) =>
    request<ProviderSummary>(`/api/providers/${encodeURIComponent(providerId)}/settings`, {
      method: "POST",
      body: JSON.stringify({ updates, makeDefault }),
    }),
  synthesize: (body: SynthesisRequest) =>
    request<SynthesisResponse>("/api/synthesize", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  listRenders: () => request<RenderItem[]>("/api/renders"),
  getModelsStatus: () =>
    request<
      Array<{
        name: string;
        provider: string;
        category: "stt" | "tts";
        description: string;
        installed: boolean;
        ready: boolean;
        local_path: string;
        instruction: string;
      }>
    >("/api/models/status"),
  downloadModel: (provider: string, model: string, background = true) =>
    request<{ success: boolean; provider: string; model: string; error?: string }>(
      "/api/models/download",
      {
        method: "POST",
        body: JSON.stringify({ provider, model, background }),
      },
    ),
  getModelsProgress: () =>
    request<Record<string, { status: string; progress: number; message: string; error?: string }>>(
      "/api/models/progress",
    ),
  toggleStt: (params: { provider_id: string; online_enabled?: boolean; make_active?: boolean }) =>
    request<{ success: boolean; active_provider: string; config: any }>("/api/stt/toggle", {
      method: "POST",
      body: JSON.stringify(params),
    }),
  toggleTts: (params: { provider_id: string; online_enabled?: boolean; make_active?: boolean }) =>
    request<{ success: boolean; active_provider: string; config: any }>("/api/tts/toggle", {
      method: "POST",
      body: JSON.stringify(params),
    }),
  getSttStatus: () =>
    request<{
      success: boolean;
      message: string;
      data: {
        active: { id: string; label?: string; command?: string; isReady?: boolean };
        active_provider: string;
        listening: boolean;
        providers: Array<{ command?: string; id: string; label?: string; isReady?: boolean }>;
        config?: {
          active_provider?: string;
          allow_fallback?: boolean;
          providers?: Record<string, { model?: string; online_enabled?: boolean }>;
        };
      };
    }>("/api/stt/status"),
  transcribeAudio: async (
    file: File | Blob,
    filename = "audio.wav",
  ): Promise<{ text: string; provider: string; model: string; online: boolean }> => {
    const formData = new FormData();
    formData.append("file", file, file instanceof File ? file.name : filename);
    let response: Response;
    try {
      response = await fetch("/api/stt/transcribe", {
        method: "POST",
        body: formData,
        headers: { ...authHeaders() },
      });
    } catch (error) {
      throw new AppError("server_unreachable", { cause: error });
    }
    if (!response.ok) {
      const err = await response.json().catch(() => null);
      throw apiError(err, response.status, "stt");
    }
    return response.json();
  },
  getCredentials: () =>
    request<{
      credentials: Array<{
        id: string;
        name: string;
        env_var: string;
        description: string;
        configured: boolean;
        masked: string;
        get_key_url: string;
        tag: string;
      }>;
      waiting_count: number;
    }>("/api/credentials"),
  saveCredentials: (keys: Record<string, string>) =>
    request<{
      credentials: Array<{
        id: string;
        name: string;
        env_var: string;
        description: string;
        configured: boolean;
        masked: string;
        get_key_url: string;
        tag: string;
      }>;
      waiting_count: number;
    }>("/api/credentials", {
      method: "POST",
      body: JSON.stringify({ keys }),
    }),
  getNexusProviders: () =>
    request<{ providers: NexusProviderInfo[]; active_provider: string; allow_fallback: boolean }>(
      "/api/nexus/providers",
    ),
  getNexusModels: (providerId: string) =>
    request<{
      provider: string;
      models: string[];
      model_details?: Array<{ id: string; name: string; free: boolean | null }>;
      current_model: string;
      default_model: string;
    }>(`/api/nexus/providers/${encodeURIComponent(providerId)}/models`),
  /** Persisted dashboard view (focus vs conversation) + active session, so a
   *  page refresh drops the user back into the view they were in. */
  getUIState: () =>
    request<{ view: string; active_session_id: string }>("/api/ui/state"),
  saveUIState: (params: { view?: string; active_session_id?: string }) =>
    request<{ success: boolean }>("/api/ui/state", {
      method: "POST",
      body: JSON.stringify(params),
    }),
  getNexusStatus: () => request<NexusStatusResponse>("/api/nexus/status"),
  updateNexusProvider: (params: {
    provider_id: string;
    model?: string;
    online_enabled?: boolean;
    make_active?: boolean;
  }) =>
    request<{
      success: boolean;
      message: string;
      provider: NexusProviderInfo;
      active_provider: string;
    }>("/api/nexus/provider", {
      method: "POST",
      body: JSON.stringify(params),
    }),
  cancelNexusChat: (sessionId: string) =>
    request<{ success: boolean; cancelled: boolean; session_id: string }>("/api/nexus/chat/cancel", {
      method: "POST",
      body: JSON.stringify({ session_id: sessionId }),
    }),
};

export function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(0)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

export function formatTime(iso: string): string {
  const parsed = new Date(iso);
  return Number.isNaN(parsed.getTime()) ? iso : parsed.toLocaleTimeString();
}

/* ==========================================================================
   Admin API — the detailed operator log (api.log) behind the Admin panel.
   Loopback-only server side; these helpers mirror NLUI/admin_api.py.
   ========================================================================== */

export interface AdminEntry {
  /** Stable identity stamped server-side (monotonic). Use this as a React
   *  key and for "which row is open" — never the array index, which shifts
   *  every time a newer record is prepended. */
  seq?: number;
  ts: number;
  run_id: string;
  kind: string;
  event: string;
  status: string;
  fields?: Record<string, unknown>;
}

export interface AdminStats {
  total: number;
  errors: number;
  chat: number;
  tool_calls: number;
  http: number;
  uptime_s: number;
  by_kind: Record<string, number>;
  by_path: Record<string, number>;
  by_tool: Record<string, number>;
  by_function: Record<string, number>;
  ring_size: number;
}

export interface AdminMeta {
  /** Round 5 (§11): the on-disk api.log sink is gone — meta reports the
   * in-memory ring, and history does not survive a restart unless the
   * owner exports it from the panel. */
  ring_size: number;
  max_records: number;
  file_sink: string;
  history: string;
}

export interface AdminLogResponse {
  entries: AdminEntry[];
  stats: AdminStats;
}

export const ADMIN_KINDS = [
  "chat",
  "tool",
  "http",
  "render-error",
  "tts",
  "stt",
  "ui",
  "download",
  "pipeline",
  "audio",
] as const;

function adminQs(params: Record<string, string | number | undefined>): string {
  const q = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v !== undefined && v !== "") q.set(k, String(v));
  }
  const s = q.toString();
  return s ? `?${s}` : "";
}

export const adminApi = {
  /** Newest-first entries plus fresh stats. */
  log: (opts: { kind?: string; status?: string; q?: string; limit?: number } = {}) =>
    request<AdminLogResponse>(
      `/api/admin/log${adminQs({
        kind: opts.kind,
        status: opts.status,
        q: opts.q,
        limit: opts.limit,
      })}`,
    ),
  stats: () => request<AdminStats>("/api/admin/stats"),
  meta: () => request<AdminMeta>("/api/admin/meta"),
  /** Clears the in-memory ring (the only sink — export first to keep). */
  clear: () =>
    request<{ success: boolean; cleared: boolean }>("/api/admin/log/clear", {
      method: "POST",
      body: JSON.stringify({}),
    }),
};
