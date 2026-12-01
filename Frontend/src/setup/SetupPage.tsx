import { Navigate } from "react-router";
import { useAuth } from "../auth/AuthProvider";
import { FullScreenLoader } from "../auth/ui";
import AccountStep from "./AccountStep";
import { SUPABASE_STEP } from "./steps";
import PersonaStep from "./PersonaStep";
import SetupWizard from "./SetupWizard";
import { useSetup } from "./SetupProvider";

/**
 * /setup — the first-run flow:
 *   providers (Brain → Voice → Hearing → Tools) → Supabase
 *   ├─ connected: create account / log in → system prompt → Shadow
 *   └─ skipped:   system prompt → Shadow (this browser is paired)
 */
export default function SetupPage() {
  const { status } = useSetup();
  const auth = useAuth();

  if (status.complete) return <Navigate to="/" replace />;

  if (status.stage === "persona" && status.auth_mode === "local") return <PersonaStep />;

  if (status.stage === "account" && status.auth_mode === "supabase") {
    if (auth.loading) return <FullScreenLoader />;
    if (!auth.session) return <AccountStep />;
    if (auth.profileStatus === "idle" || auth.profileStatus === "loading") return <FullScreenLoader label="Loading your profile…" />;
    if (auth.needsOnboarding) return <Navigate to="/onboarding" replace />;
    return <PersonaStep />;
  }

  // Provider steps; a stage that no longer matches the sign-in mode (for
  // example Supabase removed by hand) goes back to the Supabase question.
  return <SetupWizard startAt={status.stage === "providers" ? undefined : SUPABASE_STEP} />;
}
