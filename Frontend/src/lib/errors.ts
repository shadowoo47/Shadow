/**
 * Central error handling: every error the dashboard can show goes through
 * here and comes out as a short, friendly, human message.
 *
 * - `toAppError(err, context)` classifies anything thrown (Supabase auth
 *   errors, PostgREST errors, backend API errors, network failures, provider
 *   messages streamed from the brain) into one `ErrorCode`.
 * - `friendlyMessage(err, context)` returns the text to show (toast/inline).
 *
 * Raw messages, stack traces and server internals are never shown to the
 * user; in development they are logged to the console for debugging.
 */

export type ErrorCode =
  | "invalid_login"
  | "wrong_password"
  | "email_not_verified"
  | "email_taken"
  | "invalid_email"
  | "username_taken"
  | "username_invalid"
  | "weak_password"
  | "password_mismatch"
  | "same_password"
  | "otp_invalid"
  | "rate_limited"
  | "network"
  | "server_unreachable"
  | "oauth_cancelled"
  | "oauth_failed"
  | "session_expired"
  | "unauthenticated"
  | "forbidden"
  | "auth_not_configured"
  | "db_not_ready"
  | "missing_api_key"
  | "quota_exceeded"
  | "provider_unavailable"
  | "tts_failed"
  | "stt_failed"
  | "mic_denied"
  | "payload_too_large"
  | "validation"
  | "not_found"
  | "setup_complete"
  | "setup_step_pending"
  | "sign_in_first"
  | "supabase_unreachable"
  | "supabase_unavailable"
  | "supabase_key_rejected"
  | "supabase_not_found"
  | "supabase_url_invalid"
  | "supabase_key_invalid"
  | "supabase_secret_key"
  | "supabase_incomplete"
  | "system_prompt_empty"
  | "system_prompt_too_long"
  | "api_key_invalid"
  | "invalid_model"
  | "local_token_invalid"
  | "wav_required"
  | "wav_invalid"
  | "wav_too_large"
  | "wav_too_short"
  | "wav_too_long"
  | "wav_name_taken"
  | "hf_token_required"
  | "hf_token_invalid"
  | "hf_license_required"
  | "hf_unreachable"
  | "download_failed"
  | "pocket_tts_missing"
  | "clone_consent_required"
  | "clone_reference_missing"
  | "clone_weights_missing"
  | "clone_failed"
  | "unknown";

export type ErrorContext = "auth" | "chat" | "tts" | "stt" | "api" | "profile";

export const ERROR_MESSAGES: Record<ErrorCode, { title: string; message: string }> = {
  invalid_login: {
    title: "Couldn't sign you in",
    message: "That email and password don't match. Check them and try again.",
  },
  wrong_password: {
    title: "Wrong password",
    message: "That password isn't right. Try again, or reset it with “Forgot password”.",
  },
  email_not_verified: {
    title: "Verify your email first",
    message: "Your account isn't active yet. Open the link we emailed you, or send a new one.",
  },
  email_taken: {
    title: "Email already in use",
    message: "An account with this email already exists. Sign in instead, or reset your password.",
  },
  invalid_email: {
    title: "Check your email",
    message: "That doesn't look like a valid email address.",
  },
  username_taken: {
    title: "Username taken",
    message: "Someone already uses that username. Try another one.",
  },
  username_invalid: {
    title: "Pick another username",
    message: "Use 3–20 letters, numbers or underscores.",
  },
  weak_password: {
    title: "Password too weak",
    message: "Use at least 8 characters with a mix of letters, numbers and symbols.",
  },
  password_mismatch: {
    title: "Passwords don't match",
    message: "Type the same password in both fields.",
  },
  same_password: {
    title: "Choose a new password",
    message: "Your new password must be different from the old one.",
  },
  otp_invalid: {
    title: "That link or code didn't work",
    message: "It may have expired or already been used. Send a new one and try again.",
  },
  rate_limited: {
    title: "Slow down a moment",
    message: "Too many attempts in a short time. Wait a minute, then try again.",
  },
  network: {
    title: "You're offline",
    message: "We couldn't reach the network. Check your connection and try again.",
  },
  server_unreachable: {
    title: "Shadow isn't responding",
    message: "The Shadow backend isn't reachable. Make sure it's running (npm run dev), then try again.",
  },
  oauth_cancelled: {
    title: "Sign-in cancelled",
    message: "You closed the sign-in window before finishing. Try again whenever you're ready.",
  },
  oauth_failed: {
    title: "Sign-in didn't work",
    message: "We couldn't sign you in with that provider. Try again, or use email and password.",
  },
  session_expired: {
    title: "Session expired",
    message: "For your security you've been signed out. Please sign in again.",
  },
  unauthenticated: {
    title: "Please sign in",
    message: "You need to be signed in to do that.",
  },
  forbidden: {
    title: "Not allowed",
    message: "Your account isn't allowed to do that on this Shadow server.",
  },
  auth_not_configured: {
    title: "Sign-in isn't set up yet",
    message: "Add VITE_SUPABASE_URL and VITE_SUPABASE_PUBLISHABLE_KEY to .env.local, then restart.",
  },
  db_not_ready: {
    title: "Database not ready",
    message: "The profiles table is missing. Run supabase/migrations/0001_profiles.sql in your Supabase project.",
  },
  missing_api_key: {
    title: "API key needed",
    message: "This provider needs an API key. Add it in Power Up (or .env.local) and try again.",
  },
  quota_exceeded: {
    title: "Usage limit reached",
    message: "This provider's quota or credits are used up. Try again later or switch providers in Power Up.",
  },
  provider_unavailable: {
    title: "Provider unavailable",
    message: "The selected AI provider isn't available right now. Try again, or pick another in Power Up.",
  },
  tts_failed: {
    title: "Couldn't speak that",
    message: "Voice playback failed. Try again, or choose another voice in the Voice Catalog.",
  },
  stt_failed: {
    title: "Couldn't hear that",
    message: "Speech recognition failed. Try again, or type your message instead.",
  },
  mic_denied: {
    title: "Microphone blocked",
    message: "Allow microphone access in your browser's site settings, then try again.",
  },
  payload_too_large: {
    title: "That's too large",
    message: "That message or file is too big to send. Try something smaller.",
  },
  validation: {
    title: "Check your input",
    message: "Some of the values aren't valid. Check them and try again.",
  },
  not_found: {
    title: "Not found",
    message: "We couldn't find what you were looking for.",
  },
  setup_complete: {
    title: "Setup is already finished",
    message: "Change these settings in Power Up instead.",
  },
  setup_step_pending: {
    title: "One step to go first",
    message: "Choose whether Shadow should use Supabase sign-in, then continue.",
  },
  sign_in_first: {
    title: "Sign in first",
    message: "Sign in to your Shadow account, then continue.",
  },
  supabase_unreachable: {
    title: "Couldn't reach Supabase",
    message: "Check the project URL and your internet connection, then try again.",
  },
  supabase_unavailable: {
    title: "Supabase had a problem",
    message: "Supabase answered with an error. Try again in a moment.",
  },
  supabase_key_rejected: {
    title: "Supabase rejected that key",
    message: "Copy the publishable key from Project Settings → API Keys and paste it again.",
  },
  supabase_not_found: {
    title: "That isn't a Supabase project",
    message: "Check the project URL. It looks like https://your-project.supabase.co.",
  },
  supabase_url_invalid: {
    title: "Check the project URL",
    message: "Use the project URL only, like https://your-project.supabase.co.",
  },
  supabase_key_invalid: {
    title: "That isn't a publishable key",
    message: "Copy the key that starts with sb_publishable_ (or the legacy anon key).",
  },
  supabase_secret_key: {
    title: "Never use a secret key here",
    message: "That is a secret (service-role) key. Use the publishable key: secret keys must never reach a browser.",
  },
  supabase_incomplete: {
    title: "Both values are needed",
    message: "Enter the project URL and the publishable key.",
  },
  system_prompt_empty: {
    title: "Add a system prompt",
    message: "Paste the system prompt to continue.",
  },
  system_prompt_too_long: {
    title: "That prompt is too long",
    message: "Keep the system prompt under 20,000 characters.",
  },
  api_key_invalid: {
    title: "That key looks wrong",
    message: "API keys never contain spaces or quotes. Copy it again from the provider's dashboard.",
  },
  invalid_model: {
    title: "That model can't be used",
    message: "Check the model name, or leave it empty to use the provider's default.",
  },
  local_token_invalid: {
    title: "That token didn't work",
    message: "Copy the local access token again from .runtime/api_token on the computer running Shadow.",
  },
  wav_required: {
    title: "Use a WAV file",
    message: "The recording must be a .wav file. Export or convert it to WAV, then upload it again.",
  },
  wav_invalid: {
    title: "That WAV can't be read",
    message: "The file isn't a readable WAV recording. Export it again as WAV and retry.",
  },
  wav_too_large: {
    title: "Recording too large",
    message: "Keep the recording under 25 MB. A clean 10 to 30 second clip is plenty.",
  },
  wav_too_short: {
    title: "Recording too short",
    message: "Use at least 3 seconds of clear speech. 10 to 30 seconds works best.",
  },
  wav_too_long: {
    title: "Recording too long",
    message: "Keep the recording under 10 minutes. 10 to 30 seconds works best.",
  },
  wav_name_taken: {
    title: "Rename the recording",
    message: "Too many files already use that name. Rename the WAV and upload it again.",
  },
  hf_token_required: {
    title: "Hugging Face token needed",
    message: "The voice-cloning model needs a Hugging Face Read token. Add it, then continue.",
  },
  hf_token_invalid: {
    title: "Hugging Face rejected the token",
    message: "Create a new Read token in your Hugging Face settings and paste it again.",
  },
  hf_license_required: {
    title: "Accept the model licence first",
    message: "Open the Pocket TTS page on Hugging Face, accept its terms with the same account, then continue.",
  },
  hf_unreachable: {
    title: "Couldn't reach Hugging Face",
    message: "Check your internet connection, then try again.",
  },
  download_failed: {
    title: "Download stopped",
    message: "The model download didn't finish. Check your connection and retry. It picks up where it stopped.",
  },
  pocket_tts_missing: {
    title: "Pocket TTS isn't installed",
    message: "Install the Python packages (pip install -r requirements.txt), restart Shadow, then try again.",
  },
  clone_consent_required: {
    title: "Confirm permission first",
    message: "Tick the box to confirm this is your voice or you have permission to clone it.",
  },
  clone_reference_missing: {
    title: "Upload the recording first",
    message: "The reference recording is missing. Upload the WAV again.",
  },
  clone_weights_missing: {
    title: "Download the model first",
    message: "The voice-cloning model isn't installed yet. Finish the download step, then try again.",
  },
  clone_failed: {
    title: "Couldn't clone the voice",
    message: "Try a cleaner recording: one speaker, no music or background noise.",
  },
  unknown: {
    title: "Something went wrong",
    message: "That didn't work. Please try again.",
  },
};

export class AppError extends Error {
  readonly code: ErrorCode;
  readonly status?: number;

  constructor(code: ErrorCode, options: { status?: number; cause?: unknown } = {}) {
    super(ERROR_MESSAGES[code].message);
    this.name = "AppError";
    this.code = code;
    this.status = options.status;
    if (options.cause !== undefined) (this as { cause?: unknown }).cause = options.cause;
  }

  get title(): string {
    return ERROR_MESSAGES[this.code].title;
  }
}

/** Supabase Auth error codes → our codes. */
const SUPABASE_AUTH_CODES: Record<string, ErrorCode> = {
  invalid_credentials: "invalid_login",
  email_not_confirmed: "email_not_verified",
  user_already_exists: "email_taken",
  email_exists: "email_taken",
  weak_password: "weak_password",
  same_password: "same_password",
  over_request_rate_limit: "rate_limited",
  over_email_send_rate_limit: "rate_limited",
  over_sms_send_rate_limit: "rate_limited",
  otp_expired: "otp_invalid",
  otp_disabled: "oauth_failed",
  flow_state_expired: "otp_invalid",
  flow_state_not_found: "otp_invalid",
  bad_code_verifier: "otp_invalid",
  session_expired: "session_expired",
  session_not_found: "session_expired",
  refresh_token_not_found: "session_expired",
  refresh_token_already_used: "session_expired",
  email_address_invalid: "invalid_email",
  email_address_not_authorized: "invalid_email",
  validation_failed: "validation",
  provider_disabled: "oauth_failed",
  bad_oauth_callback: "oauth_failed",
  bad_oauth_state: "oauth_failed",
  oauth_provider_not_supported: "oauth_failed",
  signup_disabled: "forbidden",
  user_banned: "forbidden",
  user_not_found: "invalid_login",
};

/** Backend envelope codes → our codes. */
const BACKEND_CODES: Record<string, ErrorCode> = {
  unauthenticated: "unauthenticated",
  missing_token: "unauthenticated",
  invalid_token: "unauthenticated",
  session_expired: "session_expired",
  forbidden: "forbidden",
  origin_not_allowed: "forbidden",
  rate_limited: "rate_limited",
  payload_too_large: "payload_too_large",
  length_required: "validation",
  validation_failed: "validation",
  not_found: "not_found",
  auth_not_configured: "auth_not_configured",
  auth_unavailable: "network",
  unknown_provider: "validation",
  invalid_provider: "validation",
  invalid_category: "validation",
  invalid_stage: "validation",
  no_key_needed: "validation",
  save_failed: "unknown",
  internal_error: "unknown",
};

/** Messages streamed from providers are free text: recognise the common cases. */
function classifyMessage(message: string, context?: ErrorContext): ErrorCode | null {
  const m = message.toLowerCase();
  if (!m) return null;
  if (/failed to fetch|networkerror|network request failed|load failed|err_internet|offline/.test(m)) return "network";
  if (/could not reach the nlui server|econnrefused|bad gateway|service unavailable|backend.*(down|unreachable)/.test(m))
    return "server_unreachable";
  if (/(insufficient_quota|quota|credits?|billing|payment required|resource[_ ]exhausted|exceeded your|402)/.test(m))
    return "quota_exceeded";
  if (/(rate[_ -]?limit|too many requests|429|slow down)/.test(m)) return "rate_limited";
  if (/(api[_ ]?key|not set|not configured|missing (a |the )?key|invalid.*key|unauthori[sz]ed|401|authentication failed|incorrect api)/.test(m))
    return context === "auth" ? "unauthenticated" : "missing_api_key";
  if (/(session.*expired|jwt expired|token.*expired)/.test(m)) return "session_expired";
  if (/(not installed|model.*not found|not downloaded|unavailable|no provider|is not ready|offline provider)/.test(m))
    return context === "tts" ? "tts_failed" : context === "stt" ? "stt_failed" : "provider_unavailable";
  if (/(timed? ?out|timeout|took too long)/.test(m)) return context === "chat" ? "provider_unavailable" : "network";
  if (/(permission denied|notallowederror|denied).*micro|micro.*(denied|blocked)/.test(m)) return "mic_denied";
  if (/too large|413/.test(m)) return "payload_too_large";
  return null;
}

type Shape = {
  name?: string;
  code?: string | number;
  status?: number;
  message?: string;
  error?: { code?: string; message?: string };
};

export function toAppError(err: unknown, context?: ErrorContext): AppError {
  if (err instanceof AppError) return err;
  const e = (err ?? {}) as Shape;
  const name = String(e.name ?? "");
  const code = typeof e.code === "string" ? e.code : "";
  const status = typeof e.status === "number" ? e.status : undefined;
  const message = typeof err === "string" ? err : String(e.message ?? "");

  // Supabase auth errors carry a stable machine code.
  if (code && SUPABASE_AUTH_CODES[code]) return new AppError(SUPABASE_AUTH_CODES[code], { status, cause: err });
  if (name === "AuthRetryableFetchError" || (name.startsWith("Auth") && status === 0)) return new AppError("network", { cause: err });
  if (name === "AuthSessionMissingError") return new AppError("session_expired", { cause: err });
  if (name === "AuthWeakPasswordError") return new AppError("weak_password", { cause: err });

  // PostgREST / Postgres errors (profiles table, username RPC).
  if (code === "23505") return new AppError("username_taken", { cause: err });
  if (code === "23514" || code === "22001") return new AppError(context === "profile" ? "username_invalid" : "validation", { cause: err });
  if (code === "42P01" || code === "PGRST205" || code === "PGRST202" || code === "42883") return new AppError("db_not_ready", { cause: err });
  if (code === "PGRST301" || code === "PGRST303") return new AppError("session_expired", { cause: err });
  if (code === "42501") return new AppError("forbidden", { cause: err });

  // Backend envelope ({"error": {"code"}}) or our own coded errors.
  const backendCode = e.error?.code ?? code;
  if (backendCode && BACKEND_CODES[backendCode]) return new AppError(BACKEND_CODES[backendCode], { status, cause: err });
  if (backendCode && backendCode in ERROR_MESSAGES) return new AppError(backendCode as ErrorCode, { status, cause: err });

  if (status !== undefined) {
    if (status === 401) return new AppError("unauthenticated", { status, cause: err });
    if (status === 403) return new AppError("forbidden", { status, cause: err });
    if (status === 404) return new AppError("not_found", { status, cause: err });
    if (status === 413) return new AppError("payload_too_large", { status, cause: err });
    if (status === 422) return new AppError("validation", { status, cause: err });
    if (status === 429) return new AppError("rate_limited", { status, cause: err });
    if (status === 502 || status === 503 || status === 504) return new AppError("server_unreachable", { status, cause: err });
  }

  if (name === "TypeError" && /fetch|network|load failed/i.test(message)) return new AppError("network", { cause: err });
  if (name === "NotAllowedError" || name === "PermissionDeniedError") return new AppError("mic_denied", { cause: err });

  const fromText = classifyMessage(message, context);
  if (fromText) return new AppError(fromText, { status, cause: err });

  if (context === "tts") return new AppError("tts_failed", { status, cause: err });
  if (context === "stt") return new AppError("stt_failed", { status, cause: err });
  return new AppError("unknown", { status, cause: err });
}

export function friendlyMessage(err: unknown, context?: ErrorContext): string {
  const appError = toAppError(err, context);
  if (import.meta.env.DEV && !(err instanceof AppError)) {
    // Developers get the raw error in the console; users never see it.
    console.debug(`[shadow:${context ?? "error"}] →`, appError.code, err);
  }
  return appError.message;
}

/** OAuth providers report failures in the callback URL (?error=…). */
export function oauthErrorFromUrl(search: string, hash = ""): AppError | null {
  const params = new URLSearchParams(search);
  const hashParams = new URLSearchParams(hash.replace(/^#/, ""));
  const error = params.get("error") || hashParams.get("error");
  if (!error) return null;
  const code = params.get("error_code") || hashParams.get("error_code") || "";
  if (error === "access_denied" && !/otp|expired/i.test(code)) return new AppError("oauth_cancelled");
  if (/otp_expired|flow_state/i.test(code)) return new AppError("otp_invalid");
  return new AppError("oauth_failed");
}
