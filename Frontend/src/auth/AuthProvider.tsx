import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import type { Session, User } from "@supabase/supabase-js";
import { getLocalToken, onUnauthorized, setAccessToken, setLocalToken, type AuthMode } from "../auth";
import { config } from "../lib/config";
import { AppError, toAppError, type ErrorCode } from "../lib/errors";
import { supabase, type Profile } from "../lib/supabase";
import { useSetup } from "../setup/SetupProvider";

type ProfileStatus = "idle" | "loading" | "ready" | "missing" | "error";
type LocalState = "checking" | "signed_in" | "signed_out";

type AuthContextValue = {
  /** How this Shadow signs people in: Supabase accounts, or local mode (paired browsers). */
  mode: AuthMode;
  /** Supabase is configured on the server (accounts are available). */
  configured: boolean;
  /** True until the stored session / local pairing has been checked. */
  loading: boolean;
  /** A Supabase session, or (local mode) a valid local access token. */
  signedIn: boolean;
  session: Session | null;
  user: User | null;
  profile: Profile | null;
  profileStatus: ProfileStatus;
  profileError: ErrorCode | null;
  /** The name Shadow uses: the profile username, else DEFAULT_USERNAME. */
  username: string;
  /** Signed in but no username chosen yet (new OAuth users). */
  needsOnboarding: boolean;
  /** Why the user was signed out (shown on the sign-in screen once). */
  signOutReason: ErrorCode | null;
  clearSignOutReason: () => void;
  refreshProfile: () => Promise<Profile | null>;
  signOut: () => Promise<void>;
  /** Local mode: check a pasted local access token and remember it. */
  localSignIn: (token: string) => Promise<void>;
  /** Local mode: remember the token the server handed over when setup finished. */
  pairLocal: (token: string) => void;
};

const AuthContext = createContext<AuthContextValue | null>(null);

/** Asks the server whether a local access token is valid. */
async function checkLocalToken(token: string): Promise<"valid" | "invalid" | "unknown"> {
  try {
    const response = await fetch("/api/auth/me", { headers: { "X-Shadow-Token": token } });
    if (response.ok) return "valid";
    if (response.status === 401 || response.status === 403) return "invalid";
    return "unknown";
  } catch {
    return "unknown";
  }
}

export function AuthProvider({ children }: { children: ReactNode }) {
  const { status } = useSetup();
  const mode: AuthMode = status.auth_mode;
  // SetupProvider configured the client before this provider mounted.
  const client = mode === "supabase" ? supabase : null;

  const [loading, setLoading] = useState(Boolean(client));
  const [session, setSession] = useState<Session | null>(null);
  const [profile, setProfile] = useState<Profile | null>(null);
  const [profileStatus, setProfileStatus] = useState<ProfileStatus>("idle");
  const [profileError, setProfileError] = useState<ErrorCode | null>(null);
  const [signOutReason, setSignOutReason] = useState<ErrorCode | null>(null);
  const [localState, setLocalState] = useState<LocalState>(() =>
    mode === "local" ? (getLocalToken() ? "checking" : "signed_out") : "signed_out",
  );
  const manualSignOut = useRef(false);
  const hadSession = useRef(false);
  const profileRequest = useRef(0);
  const refreshing = useRef<Promise<void> | null>(null);

  const user = session?.user ?? null;

  // ---- Supabase mode: restore the stored session, then follow auth events.
  useEffect(() => {
    if (!client) {
      setLoading(false);
      return;
    }
    let active = true;
    client.auth
      .getSession()
      .then(({ data }) => {
        if (!active) return;
        setSession(data.session);
        setAccessToken(data.session?.access_token ?? null);
        hadSession.current = Boolean(data.session);
      })
      .catch(() => {
        /* treated as signed out */
      })
      .finally(() => active && setLoading(false));

    const { data } = client.auth.onAuthStateChange((event, next) => {
      setAccessToken(next?.access_token ?? null);
      setSession(next);
      if (event === "SIGNED_OUT") {
        if (hadSession.current && !manualSignOut.current) setSignOutReason("session_expired");
        manualSignOut.current = false;
        setProfile(null);
        setProfileStatus("idle");
      }
      hadSession.current = Boolean(next);
    });
    return () => {
      active = false;
      data.subscription.unsubscribe();
    };
  }, [client]);

  // ---- Local mode: check the remembered pairing once setup is finished.
  useEffect(() => {
    if (mode !== "local") return;
    const token = getLocalToken();
    if (!token) {
      setLocalState("signed_out");
      return;
    }
    let active = true;
    void checkLocalToken(token).then((result) => {
      if (!active) return;
      if (result === "invalid") {
        setLocalToken(null);
        setSignOutReason("local_token_invalid");
        setLocalState("signed_out");
      } else {
        // "unknown" = server offline: keep the pairing; the app reports the outage.
        setLocalState("signed_in");
      }
    });
    return () => {
      active = false;
    };
  }, [mode]);

  const loadProfile = useCallback(async (userId: string): Promise<Profile | null> => {
    if (!client) return null;
    const request = ++profileRequest.current;
    setProfileStatus("loading");
    setProfileError(null);
    const { data, error } = await client
      .from("profiles")
      .select("id, username, full_name, avatar_url, created_at")
      .eq("id", userId)
      .maybeSingle();
    if (request !== profileRequest.current) return null; // a newer request won
    if (error) {
      setProfile(null);
      setProfileStatus("error");
      setProfileError(toAppError(error, "profile").code);
      return null;
    }
    setProfile((data as Profile | null) ?? null);
    setProfileStatus(data ? "ready" : "missing");
    return (data as Profile | null) ?? null;
  }, [client]);

  useEffect(() => {
    if (user?.id) {
      void loadProfile(user.id);
    } else {
      profileRequest.current++;
      setProfile(null);
      setProfileStatus("idle");
    }
  }, [user?.id, loadProfile]);

  const signOut = useCallback(async () => {
    setSignOutReason(null);
    if (mode === "local") {
      // Forget this browser's pairing; the server keeps running.
      setLocalToken(null);
      setLocalState("signed_out");
      return;
    }
    if (!client) return;
    manualSignOut.current = true;
    // Local scope: signs out this browser; other devices keep their session.
    await client.auth.signOut({ scope: "local" }).catch(() => {});
    setAccessToken(null);
  }, [mode, client]);

  const pairLocal = useCallback((token: string) => {
    setLocalToken(token);
    setSignOutReason(null);
    setLocalState("signed_in");
  }, []);

  const localSignIn = useCallback(async (raw: string) => {
    const token = raw.trim();
    if (!token || token.length > 512 || /\s/.test(token)) throw new AppError("local_token_invalid");
    const result = await checkLocalToken(token);
    if (result === "invalid") throw new AppError("local_token_invalid");
    if (result === "unknown") throw new AppError("server_unreachable");
    pairLocal(token);
  }, [pairLocal]);

  // The backend rejected our credential.
  useEffect(() => {
    return onUnauthorized((code) => {
      if (mode === "local") {
        if (!getLocalToken()) return;
        setLocalToken(null);
        setSignOutReason("local_token_invalid");
        setLocalState("signed_out");
        return;
      }
      // Supabase: refresh once; if that fails, sign out.
      if (!client || refreshing.current) return;
      refreshing.current = (async () => {
        const { data, error } = await client.auth.refreshSession();
        if (error || !data.session) {
          setSignOutReason(code === "forbidden" ? "forbidden" : "session_expired");
          manualSignOut.current = true;
          await client.auth.signOut({ scope: "local" }).catch(() => {});
        }
      })().finally(() => {
        // Allow another attempt only after a pause (prevents refresh loops).
        window.setTimeout(() => {
          refreshing.current = null;
        }, 5000);
      });
    });
  }, [mode, client]);

  const username = profile?.username?.trim() || config.defaultUsername;
  const needsOnboarding =
    mode === "supabase" && Boolean(user) && (profileStatus === "missing" || (profileStatus === "ready" && !profile?.username));
  const isLoading = mode === "local" ? localState === "checking" : loading;
  const signedIn = mode === "local" ? localState === "signed_in" : Boolean(session);

  const value = useMemo<AuthContextValue>(
    () => ({
      mode,
      configured: Boolean(client),
      loading: isLoading,
      signedIn,
      session,
      user,
      profile,
      profileStatus,
      profileError,
      username,
      needsOnboarding,
      signOutReason,
      clearSignOutReason: () => setSignOutReason(null),
      refreshProfile: () => (user?.id ? loadProfile(user.id) : Promise.resolve(null)),
      signOut,
      localSignIn,
      pairLocal,
    }),
    [mode, client, isLoading, signedIn, session, user, profile, profileStatus, profileError, username, needsOnboarding,
      signOutReason, loadProfile, signOut, localSignIn, pairLocal],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used inside <AuthProvider>");
  return ctx;
}
