import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { setAuthMode } from "../auth";
import { applyRuntimeConfig } from "../lib/config";
import { configureSupabase } from "../lib/supabase";
import { FullScreenLoader } from "../auth/ui";
import { setupApi, type SetupStatus } from "./setupApi";

/**
 * Loads the server's setup status before anything else renders: whether the
 * first-run setup is finished, how browsers sign in (Supabase or local mode)
 * and the public Supabase project. Everything auth-related reads it.
 *
 * The last good status is cached (public values only) so a finished install
 * keeps working while the server restarts; with no cache and no server, the
 * setup screens show an "offline" banner and retry on their own.
 */

type SetupContextValue = {
  status: SetupStatus;
  /** The last request could not reach the server. */
  offline: boolean;
  refresh: () => Promise<SetupStatus | null>;
  /** Use a status returned by a setup write. */
  apply: (next: SetupStatus) => void;
};

const CACHE_KEY = "shadow.setup";
const RETRY_MS = 5000;

const FIRST_RUN: SetupStatus = {
  complete: false,
  stage: "providers",
  auth_mode: "local",
  supabase: null,
  default_username: "sir",
  site_url: "",
  setup_open: false,
};

type CachedStatus = Pick<SetupStatus, "complete" | "stage" | "auth_mode" | "supabase" | "default_username" | "site_url">;

function readCache(): CachedStatus | null {
  try {
    const raw = localStorage.getItem(CACHE_KEY);
    const data = raw ? (JSON.parse(raw) as CachedStatus) : null;
    return data && typeof data.complete === "boolean" && (data.auth_mode === "supabase" || data.auth_mode === "local") ? data : null;
  } catch {
    return null;
  }
}

function writeCache(status: SetupStatus): void {
  const { complete, stage, auth_mode, supabase, default_username, site_url } = status;
  try {
    localStorage.setItem(CACHE_KEY, JSON.stringify({ complete, stage, auth_mode, supabase, default_username, site_url }));
  } catch {
    /* storage unavailable */
  }
}

/** Identity of the sign-in configuration a page was started with. */
function authIdentity(status: Pick<SetupStatus, "auth_mode" | "supabase">): string {
  return status.auth_mode === "supabase" && status.supabase
    ? `supabase|${status.supabase.url}|${status.supabase.publishable_key}`
    : "local";
}

function configure(status: Pick<SetupStatus, "auth_mode" | "supabase" | "default_username" | "site_url">): void {
  applyRuntimeConfig({ siteUrl: status.site_url, defaultUsername: status.default_username });
  setAuthMode(status.auth_mode);
  configureSupabase(
    status.auth_mode === "supabase" && status.supabase
      ? { url: status.supabase.url, publishableKey: status.supabase.publishable_key }
      : null,
  );
}

const SetupContext = createContext<SetupContextValue | null>(null);

export function SetupProvider({ children }: { children: ReactNode }) {
  const [status, setStatus] = useState<SetupStatus | null>(null);
  const [offline, setOffline] = useState(false);
  const statusRef = useRef<SetupStatus | null>(null);
  // The sign-in configuration this page runs with. Changing it needs a full
  // reload (new Supabase client, and the server's CSP must allow the project).
  const identity = useRef<string | null>(null);

  const apply = useCallback((next: SetupStatus) => {
    const id = authIdentity(next);
    if (identity.current !== null && identity.current !== id) {
      writeCache(next);
      window.location.reload();
      return;
    }
    identity.current = id;
    configure(next);
    writeCache(next);
    statusRef.current = next;
    setStatus(next);
    setOffline(false);
  }, []);

  const refresh = useCallback(async () => {
    try {
      const next = await setupApi.status();
      apply(next);
      return next;
    } catch {
      setOffline(true);
      if (!statusRef.current) {
        // First load and no server: last known status, else a fresh first run.
        const cached = readCache();
        const fallback: SetupStatus = cached ? { ...FIRST_RUN, ...cached, setup_open: false } : FIRST_RUN;
        identity.current = authIdentity(fallback);
        configure(fallback);
        statusRef.current = fallback;
        setStatus(fallback);
      }
      return null;
    }
  }, [apply]);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  // While the server is unreachable, keep trying quietly.
  useEffect(() => {
    if (!offline) return;
    const timer = window.setInterval(() => void refresh(), RETRY_MS);
    return () => window.clearInterval(timer);
  }, [offline, refresh]);

  const value = useMemo<SetupContextValue | null>(
    () => (status ? { status, offline, refresh, apply } : null),
    [status, offline, refresh, apply],
  );

  if (!value) return <FullScreenLoader />;
  return <SetupContext.Provider value={value}>{children}</SetupContext.Provider>;
}

export function useSetup(): SetupContextValue {
  const ctx = useContext(SetupContext);
  if (!ctx) throw new Error("useSetup must be used inside <SetupProvider>");
  return ctx;
}
