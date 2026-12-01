import { useEffect, useState, type FormEvent } from "react";
import { Link, useLocation, useNavigate } from "react-router";
import { ERROR_MESSAGES, toAppError } from "../../lib/errors";
import { supabase } from "../../lib/supabase";
import { useAuth } from "../AuthProvider";
import { AlertBox, AuthShell, Divider, Field, OAuthButtons, PasswordInput, PrimaryButton, TextInput, useFieldId } from "../ui";

const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/;

export default function LoginPage() {
  const { session, needsOnboarding, signOutReason, clearSignOutReason } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const from = (location.state as { from?: string } | null)?.from || "/";
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [unverified, setUnverified] = useState(false);
  const emailId = useFieldId("email");
  const passwordId = useFieldId("password");

  useEffect(() => {
    if (session) navigate(needsOnboarding ? "/onboarding" : from, { replace: true });
  }, [session, needsOnboarding, from, navigate]);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!supabase) return;
    clearSignOutReason();
    setUnverified(false);
    const cleanEmail = email.trim().toLowerCase();
    if (!EMAIL_RE.test(cleanEmail)) {
      setError(ERROR_MESSAGES.invalid_email.message);
      return;
    }
    if (!password) {
      setError(ERROR_MESSAGES.invalid_login.message);
      return;
    }
    setBusy(true);
    setError("");
    const { error: err } = await supabase.auth.signInWithPassword({ email: cleanEmail, password });
    setBusy(false);
    if (err) {
      const appError = toAppError(err, "auth");
      setUnverified(appError.code === "email_not_verified");
      setError(appError.message);
    }
    // Success: the session effect above navigates.
  };

  return (
    <AuthShell
      title="Welcome back"
      subtitle="Sign in to continue to Shadow."
      footer={
        <>
          New here?{" "}
          <Link to="/signup" className="font-medium text-[var(--shadow-cyan)] hover:underline">
            Create an account
          </Link>
        </>
      }
    >
      {signOutReason ? (
        <AlertBox tone="info" title={ERROR_MESSAGES[signOutReason].title}>
          {ERROR_MESSAGES[signOutReason].message}
        </AlertBox>
      ) : null}
      {error ? (
        <AlertBox>
          {error}
          {unverified ? (
            <>
              {" "}
              <Link to="/verify-email" state={{ email: email.trim().toLowerCase() }} className="font-semibold underline">
                Resend the email
              </Link>
            </>
          ) : null}
        </AlertBox>
      ) : null}

      <OAuthButtons onError={setError} disabled={busy} />
      <Divider label="or" />

      <form onSubmit={submit} noValidate className="flex flex-col gap-4">
        <Field label="Email" htmlFor={emailId}>
          <TextInput
            id={emailId}
            type="email"
            autoComplete="email"
            inputMode="email"
            placeholder="you@example.com"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            maxLength={254}
            required
          />
        </Field>
        <Field
          label="Password"
          htmlFor={passwordId}
          status={
            <Link to="/forgot-password" state={{ email: email.trim() }} className="text-[12px] font-medium text-[var(--shadow-cyan)] hover:underline">
              Forgot password?
            </Link>
          }
        >
          <PasswordInput
            id={passwordId}
            autoComplete="current-password"
            placeholder="Your password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            maxLength={128}
            required
          />
        </Field>
        <PrimaryButton type="submit" loading={busy} className="mt-1 w-full">
          Sign in
        </PrimaryButton>
      </form>
    </AuthShell>
  );
}
