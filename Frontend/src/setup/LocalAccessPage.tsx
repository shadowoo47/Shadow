import { useState, type FormEvent } from "react";
import { Navigate, useLocation, useNavigate } from "react-router";
import { useAuth } from "../auth/AuthProvider";
import { AlertBox, AuthShell, Field, FullScreenLoader, PasswordInput, PrimaryButton, useFieldId } from "../auth/ui";
import { ERROR_MESSAGES, friendlyMessage } from "../lib/errors";
import { useSetup } from "./SetupProvider";

/** Local mode (no accounts): pair this browser with the local access token. */
export default function LocalAccessPage() {
  const { status } = useSetup();
  const auth = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const from = (location.state as { from?: string } | null)?.from || "/";
  const [token, setToken] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const fieldId = useFieldId("local-token");

  if (!status.complete) return <Navigate to="/setup" replace />;
  if (auth.mode === "supabase") return <Navigate to="/login" replace />;
  if (auth.loading) return <FullScreenLoader />;
  if (auth.signedIn) return <Navigate to={from} replace />;

  const reason = auth.signOutReason ? ERROR_MESSAGES[auth.signOutReason] : null;

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError("");
    auth.clearSignOutReason();
    try {
      await auth.localSignIn(token);
      navigate(from, { replace: true });
    } catch (err) {
      setError(friendlyMessage(err));
      setBusy(false);
    }
  };

  return (
    <AuthShell
      title="Unlock Shadow"
      subtitle="This Shadow runs without accounts. Paste its local access token to use it in this browser."
      footer="Want accounts instead? Turn on Supabase sign-in in Power Up → Sign-in."
    >
      <form onSubmit={submit} noValidate className="flex flex-col gap-5">
        {error ? (
          <AlertBox tone="error">{error}</AlertBox>
        ) : reason ? (
          <AlertBox tone="info" title={reason.title}>
            {reason.message}
          </AlertBox>
        ) : null}
        <Field
          label="Local access token"
          htmlFor={fieldId}
          hint={
            <>
              On the computer running Shadow, open <code className="font-mono">.runtime/api_token</code> (or use{" "}
              <code className="font-mono">SHADOW_API_TOKEN</code> from <code className="font-mono">.env.local</code>).
            </>
          }
        >
          <PasswordInput
            id={fieldId}
            value={token}
            onChange={(e) => setToken(e.target.value)}
            autoComplete="off"
            spellCheck={false}
            autoFocus
            aria-describedby={`${fieldId}-hint`}
          />
        </Field>
        <PrimaryButton type="submit" loading={busy} disabled={!token.trim()} className="w-full">
          Unlock
        </PrimaryButton>
      </form>
    </AuthShell>
  );
}
