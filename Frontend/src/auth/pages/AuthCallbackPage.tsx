import { useEffect, useMemo } from "react";
import { Link, useNavigate } from "react-router";
import { oauthErrorFromUrl } from "../../lib/errors";
import { useAuth } from "../AuthProvider";
import { AlertBox, AuthShell, PrimaryButton, Spinner } from "../ui";

/**
 * Where OAuth providers and email links return. supabase-js exchanges the
 * PKCE code in the URL for a session on load; this page waits for it, then
 * routes to onboarding (new social users) or the dashboard.
 */
export default function AuthCallbackPage() {
  const { loading, session, needsOnboarding, profileStatus } = useAuth();
  const navigate = useNavigate();
  const params = useMemo(() => new URLSearchParams(window.location.search), []);
  const providerError = useMemo(() => oauthErrorFromUrl(window.location.search, window.location.hash), []);
  const isSignupConfirmation = params.get("flow") === "signup";
  const profileSettled = profileStatus !== "idle" && profileStatus !== "loading";

  useEffect(() => {
    if (loading || providerError || !session || !profileSettled) return;
    if (isSignupConfirmation && !needsOnboarding) return; // show the success screen first
    navigate(needsOnboarding ? "/onboarding" : "/", { replace: true });
  }, [loading, providerError, session, profileSettled, needsOnboarding, isSignupConfirmation, navigate]);

  if (providerError) {
    return (
      <AuthShell title={providerError.title}>
        <AlertBox>{providerError.message}</AlertBox>
        <Link to="/login" className="inline-flex h-11 w-full items-center justify-center rounded-xl bg-[var(--shadow-cyan)] text-[14px] font-semibold text-[#05070c]">
          Back to sign in
        </Link>
      </AuthShell>
    );
  }

  if (!loading && !session) {
    // A confirmation link opened in another browser verifies the email but
    // cannot sign in here; a stale OAuth code cannot be exchanged.
    return isSignupConfirmation ? (
      <AuthShell title="Email verified" subtitle="Your account is active. Sign in to continue.">
        <Link to="/login" className="inline-flex h-11 w-full items-center justify-center rounded-xl bg-[var(--shadow-cyan)] text-[14px] font-semibold text-[#05070c]">
          Sign in
        </Link>
      </AuthShell>
    ) : (
      <AuthShell title="Sign-in didn't finish">
        <AlertBox>That sign-in link is invalid or has expired. Please try again.</AlertBox>
        <Link to="/login" className="inline-flex h-11 w-full items-center justify-center rounded-xl bg-[var(--shadow-cyan)] text-[14px] font-semibold text-[#05070c]">
          Back to sign in
        </Link>
      </AuthShell>
    );
  }

  if (session && isSignupConfirmation && profileSettled && !needsOnboarding) {
    return (
      <AuthShell title="Account created" subtitle="Your email is verified and your account is active.">
        <PrimaryButton type="button" className="w-full" onClick={() => navigate("/", { replace: true })}>
          Continue to Shadow
        </PrimaryButton>
      </AuthShell>
    );
  }

  return (
    <AuthShell title="Signing you in">
      <div className="flex items-center gap-2 text-[13.5px] text-[var(--shadow-muted)]">
        <Spinner /> One moment…
      </div>
    </AuthShell>
  );
}
