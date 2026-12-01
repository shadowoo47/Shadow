import { apiRequest } from "../api";
import { authHeaders } from "../auth";
import { AppError } from "../lib/errors";

/** One provider the setup screens can offer (key status only, never values). */
export type ProviderOption = {
  id: string;
  name: string;
  description?: string;
  env_var: string;
  needs_key: boolean;
  configured: boolean;
  key_url: string;
  default_model?: string;
};

export type ToolOption = { id: string; name: string; description: string; providers: ProviderOption[] };

export type SetupCatalog = { llm: ProviderOption[]; tts: ProviderOption[]; stt: ProviderOption[]; tools: ToolOption[] };

export type SupabaseChecks = {
  email?: boolean;
  google?: boolean;
  github?: boolean;
  discord?: boolean;
  email_confirmation?: boolean;
  signup_enabled?: boolean;
};

export type SetupStage = "providers" | "account" | "persona" | "done";

export type SetupStatus = {
  complete: boolean;
  stage: SetupStage;
  auth_mode: "supabase" | "local";
  supabase: { url: string; publishable_key: string } | null;
  default_username: string;
  site_url: string;
  /** This browser may use the anonymous first-run setup routes. */
  setup_open: boolean;
  catalog?: SetupCatalog;
  active?: { llm: string; tts: string; stt: string; functions: Record<string, string> };
  system_prompt?: { configured: boolean; chars: number };
  checks?: SupabaseChecks;
  advisory?: string;
  local_token?: string;
};

export type SetupProviderRequest = {
  category: "llm" | "tts" | "stt" | "classifier" | "function";
  provider_id: string;
  function?: string;
  key?: string;
  model?: string;
};

const post = <T,>(path: string, body: unknown) => apiRequest<T>(path, { method: "POST", body: JSON.stringify(body) });

export const setupApi = {
  status: () => apiRequest<SetupStatus>("/api/setup/status"),
  provider: (body: SetupProviderRequest) => post<SetupStatus>("/api/setup/provider", body),
  saveSupabase: (url: string, publishableKey: string) =>
    post<SetupStatus>("/api/setup/supabase", { url, publishable_key: publishableKey }),
  skipSupabase: () => post<SetupStatus>("/api/setup/supabase", { skip: true }),
  backToProviders: () => post<SetupStatus>("/api/setup/stage", { stage: "providers" }),
  saveSystemPrompt: (text: string) => post<SetupStatus>("/api/setup/system-prompt", { text }),
  keepSystemPrompt: () => post<SetupStatus>("/api/setup/system-prompt", { keep: true }),
  complete: () => post<SetupStatus>("/api/setup/complete", {}),
  /** The database SQL to run once in the Supabase SQL editor (plain text). */
  supabaseSql: async (): Promise<string> => {
    let response: Response;
    try {
      response = await fetch("/api/setup/supabase-sql", { headers: authHeaders() });
    } catch (error) {
      throw new AppError("server_unreachable", { cause: error });
    }
    if (!response.ok) throw new AppError(response.status === 404 ? "not_found" : "unknown", { status: response.status });
    return response.text();
  },
};

export type PowerUpSupabase = {
  auth_mode: "supabase" | "local";
  configured: boolean;
  url: string;
  publishable_key: string;
  checks?: SupabaseChecks;
  local_token?: string;
};

export type PowerUpSystemPrompt = { text: string; configured: boolean; chars: number };

/** Power Up (always authenticated): sign-in project and the system prompt. */
export const powerupApi = {
  getSupabase: () => apiRequest<PowerUpSupabase>("/api/powerup/supabase"),
  saveSupabase: (url: string, publishableKey: string) =>
    post<PowerUpSupabase>("/api/powerup/supabase", { url, publishable_key: publishableKey }),
  disableSupabase: () => post<PowerUpSupabase>("/api/powerup/supabase", { disable: true }),
  getSystemPrompt: () => apiRequest<PowerUpSystemPrompt>("/api/powerup/system-prompt"),
  saveSystemPrompt: (text: string) => post<PowerUpSystemPrompt>("/api/powerup/system-prompt", { text }),
};

/* ------------------------------------------------------------------------ */
/* Offline fallback                                                          */
/* ------------------------------------------------------------------------ */

const option = (id: string, name: string, description: string, envVar: string, keyUrl = ""): ProviderOption => ({
  id,
  name,
  description,
  env_var: envVar,
  needs_key: Boolean(envVar),
  configured: !envVar,
  key_url: keyUrl,
});

/**
 * What the setup screens show while the server can't be reached, so the
 * steps stay readable. The server's own catalog replaces it as soon as it
 * answers (it also knows which keys are already saved).
 */
export const OFFLINE_CATALOG: SetupCatalog = {
  llm: [
    option("openai", "OpenAI", "GPT-4o and the o-series reasoning models.", "OPENAI_API_KEY", "https://platform.openai.com/api-keys"),
    option("anthropic", "Anthropic", "Claude models.", "ANTHROPIC_API_KEY", "https://console.anthropic.com/settings/keys"),
    option("groq", "Groq", "Very fast Llama models, with a free tier.", "GROQ_API_KEY", "https://console.groq.com/keys"),
    option("openrouter", "OpenRouter", "Hundreds of models behind one key.", "OPENROUTER_API_KEY", "https://openrouter.ai/keys"),
    option("xai", "xAI Grok", "Grok models from xAI.", "XAI_API_KEY", "https://console.x.ai/"),
    option("nvidia", "NVIDIA NIM", "Open models hosted on NVIDIA NIM.", "NVIDIA_API_KEY", "https://build.nvidia.com/"),
    option("xkiro", "xKiro", "xKiro intelligence models.", "XKIRO_API_KEY", "https://xkiro.com"),
    option("ollama", "Ollama", "Runs on this computer — no key. Install Ollama and pull a model first.", ""),
  ],
  tts: [
    option("edge-tts", "Microsoft Edge-TTS", "Natural Microsoft voices. Free, no key needed.", ""),
    option("elevenlabs", "ElevenLabs", "The most lifelike cloud voices.", "ELEVENLABS_API_KEY", "https://elevenlabs.io/app/settings/api-keys"),
    option("gemini", "Gemini TTS", "Google's expressive cloud voices.", "GEMINI_API_KEY", "https://aistudio.google.com/app/apikey"),
    option("piper", "Piper (offline)", "Runs on this computer. Install a voice later in Power Up → TTS.", ""),
    option("pocket-tts", "Pocket-TTS (offline)", "Runs on this computer. Install the ~150 MB model later in Power Up → TTS.", ""),
  ],
  stt: [
    option("realtimestt", "Offline (RealtimeSTT)", "Runs on this computer. Install the ~290 MB models later in Power Up → STT.", ""),
    option("groq-stt", "Groq Whisper", "Sub-second cloud transcription.", "GROQ_API_KEY", "https://console.groq.com/keys"),
    option("gemini-stt", "Gemini", "Google's multimodal speech recognition.", "GEMINI_API_KEY", "https://aistudio.google.com/app/apikey"),
  ],
  tools: [
    {
      id: "classifier",
      name: "Query classifier",
      description: "Routes each message to the right tool. Optional: local rules work without it.",
      providers: [option("cohere", "Cohere", "", "COHERE_API_KEY", "https://dashboard.cohere.com/api-keys")],
    },
    {
      id: "realtime_search",
      name: "Web search",
      description: "Live results for questions about today.",
      providers: [option("tavily", "Tavily", "", "TAVILY_API_KEY", "https://app.tavily.com/home")],
    },
    {
      id: "screen_analysis",
      name: "Screen analysis",
      description: "Describes what is on your screen when you ask.",
      providers: [
        option("gemini", "Google Gemini", "", "GEMINI_API_KEY", "https://aistudio.google.com/app/apikey"),
        option("openai", "OpenAI", "", "OPENAI_API_KEY", "https://platform.openai.com/api-keys"),
        option("openrouter", "OpenRouter", "", "OPENROUTER_API_KEY", "https://openrouter.ai/keys"),
        option("groq", "Groq", "", "GROQ_API_KEY", "https://console.groq.com/keys"),
      ],
    },
    {
      id: "automation",
      name: "Automation",
      description: "Plans multi-step actions on your computer.",
      providers: [
        option("groq", "Groq", "", "GROQ_API_KEY", "https://console.groq.com/keys"),
        option("gemini", "Google Gemini", "", "GEMINI_API_KEY", "https://aistudio.google.com/app/apikey"),
        option("xkiro", "xKiro", "", "XKIRO_API_KEY", "https://xkiro.com"),
        option("openrouter", "OpenRouter", "", "OPENROUTER_API_KEY", "https://openrouter.ai/keys"),
        option("openai", "OpenAI", "", "OPENAI_API_KEY", "https://platform.openai.com/api-keys"),
        option("cohere", "Cohere", "", "COHERE_API_KEY", "https://dashboard.cohere.com/api-keys"),
      ],
    },
  ],
};
