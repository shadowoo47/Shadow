import { createClient, type SupabaseClient } from "@supabase/supabase-js";

/**
 * The browser Supabase client (publishable key only — safe to ship).
 *
 * Created at runtime from the server's setup status (SetupProvider) — `null`
 * while Shadow runs without accounts (local mode). Sessions persist across
 * reloads (localStorage) and refresh automatically; the PKCE flow keeps
 * OAuth/email-link codes out of the URL fragment.
 *
 * `supabase` is a live binding: modules read the current client at call time.
 */
export let supabase: SupabaseClient | null = null;
let configuredFor = "";

export function configureSupabase(project: { url: string; publishableKey: string } | null): SupabaseClient | null {
  if (!project || !project.url || !project.publishableKey) {
    supabase = null;
    configuredFor = "";
    return null;
  }
  const id = `${project.url}|${project.publishableKey}`;
  if (supabase && id === configuredFor) return supabase;
  supabase = createClient(project.url, project.publishableKey, {
    auth: {
      flowType: "pkce",
      persistSession: true,
      autoRefreshToken: true,
      detectSessionInUrl: true,
      storageKey: "shadow-auth",
    },
  });
  configuredFor = id;
  return supabase;
}

export function requireSupabase(): SupabaseClient {
  if (!supabase) throw Object.assign(new Error("auth_not_configured"), { code: "auth_not_configured" });
  return supabase;
}

export type Profile = {
  id: string;
  username: string | null;
  full_name: string | null;
  avatar_url: string | null;
  created_at?: string;
};
