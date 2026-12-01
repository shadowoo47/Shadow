/**
 * Dashboard configuration, delivered by the Shadow server at runtime
 * (GET /api/setup/status, applied by SetupProvider) — nothing is baked into
 * the build, so changing Supabase or the default username in the first-run
 * setup or Power Up needs no rebuild. Only public values ever arrive here:
 * the Supabase URL + publishable key (lib/supabase.ts), the public site URL
 * and the default username. Secrets stay on the server.
 */

const USERNAME_PATTERN = /^[A-Za-z0-9_]{3,20}$/;

export const config = {
  /** Where auth emails and OAuth providers send the user back to. */
  siteUrl: window.location.origin,
  /** DEFAULT_USERNAME from the server; "sir" when it is unset or invalid. */
  defaultUsername: "sir",
};

export function applyRuntimeConfig(next: { siteUrl?: string; defaultUsername?: string }): void {
  const site = (next.siteUrl || "").trim().replace(/\/+$/, "");
  config.siteUrl = /^https?:\/\/[^\s/]+$/.test(site) ? site : window.location.origin;
  const name = (next.defaultUsername || "").trim();
  config.defaultUsername = USERNAME_PATTERN.test(name) ? name : "sir";
}

export function authRedirect(path: string): string {
  return `${config.siteUrl}${path.startsWith("/") ? path : `/${path}`}`;
}
