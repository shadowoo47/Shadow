import type { ReactNode } from "react";
import { Navigate, useLocation } from "react-router";
import { useSetup } from "../setup/SetupProvider";
import { useAuth } from "./AuthProvider";
import { FullScreenLoader } from "./ui";

export { FullScreenLoader };

/**
 * The dashboard (and onboarding) go through here:
 * setup unfinished → /setup · local mode without a pairing → /local-access ·
 * signed out → /login · no username yet → /onboarding.
 */
export function RequireAuth({ children, allowOnboarding = false }: { children: ReactNode; allowOnboarding?: boolean }) {
  const { status } = useSetup();
  const { mode, loading, session, signedIn, needsOnboarding, profileStatus } = useAuth();
  const location = useLocation();
  const from = location.pathname + location.search;

  if (mode === "local") {
    if (allowOnboarding) return <Navigate to="/" replace />; // no accounts, no usernames to pick
    if (!status.complete) return <Navigate to="/setup" replace />;
    if (loading) return <FullScreenLoader />;
    if (!signedIn) return <Navigate to="/local-access" replace state={{ from }} />;
    return <>{children}</>;
  }

  // Supabase accounts. Onboarding (username) must work before setup is finished.
  if (!status.complete && !allowOnboarding) return <Navigate to="/setup" replace />;
  if (loading) return <FullScreenLoader />;
  if (!session) return <Navigate to="/login" replace state={{ from }} />;
  if (profileStatus === "idle" || profileStatus === "loading") return <FullScreenLoader label="Loading your profile…" />;
  if (needsOnboarding && !allowOnboarding) return <Navigate to="/onboarding" replace />;
  if (!needsOnboarding && allowOnboarding) return <Navigate to="/" replace />;
  return <>{children}</>;
}

/** Login / sign-up pages: only with Supabase accounts, and once setup reached the account step. */
export function PublicAuthRoute({ children }: { children: ReactNode }) {
  const { status } = useSetup();
  const { mode, loading } = useAuth();
  if (mode === "local") return <Navigate to={status.complete ? "/local-access" : "/setup"} replace />;
  if (!status.complete && status.stage !== "account") return <Navigate to="/setup" replace />;
  if (loading) return <FullScreenLoader />;
  return <>{children}</>;
}
