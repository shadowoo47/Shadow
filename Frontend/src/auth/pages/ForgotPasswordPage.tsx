import { useEffect, useState, type FormEvent } from "react";
import { Link, useLocation } from "react-router";
import { authRedirect } from "../../lib/config";
import { ERROR_MESSAGES, friendlyMessage } from "../../lib/errors";
import { supabase } from "../../lib/supabase";
import { AlertBox, AuthShell, Field, PrimaryButton, TextInput, useFieldId } from "../ui";

const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/;
const COOLDOWN_S = 60;

export default function ForgotPasswordPage() {
  const location = useLocation();
  const [email, setEmail] = useState(((location.state as { email?: string } | null)?.email || "").trim());
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [sent, setSent] = useState(false);
  const [cooldown, setCooldown] = useState(0);
  const emailId = useFieldId("email");

  useEffect(() => {
    if (cooldown <= 0) return;
    const id = window.setInterval(() => setCooldown((c) => Math.max(0, c - 1)), 1000);
    return () => window.clearInterval(id);
  }, [cooldown > 0]); // eslint-disable-line react-hooks/exhaustive-deps

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!supabase || cooldown > 0) return;
    const clean = email.trim().toLowerCase();
    if (!EMAIL_RE.test(clean)) {
      setError(ERROR_MESSAGES.invalid_email.message);
      return;
    }
    setBusy(true);
    setError("");
    const { error: err } = await supabase.auth.resetPasswordForEmail(clean, { redirectTo: authRedirect("/reset-password") });
    setBusy(false);
    if (err) {
      setError(friendlyMessage(err, "auth"));
      return;
    }
    // Same answer whether or not the address has an account (no enumeration).
    setSent(true);
    setCooldown(COOLDOWN_S);
  };

  return (
    <AuthShell
      title="Reset your password"
      subtitle="We'll email you a link to choose a new one."
      footer={
        <Link to="/login" className="font-medium text-[var(--shadow-cyan)] hover:underline">
          Back to sign in
        </Link>
      }
    >
      {sent ? (
        <AlertBox tone="success" title="Check your inbox">
          If an account exists for that email, a reset link is on its way. It expires after a short while.
        </AlertBox>
      ) : null}
      {error ? <AlertBox>{error}</AlertBox> : null}
      <form onSubmit={submit} noValidate className="flex flex-col gap-4">
        <Field label="Email" htmlFor={emailId}>
          <TextInput id={emailId} type="email" inputMode="email" autoComplete="email" autoFocus placeholder="you@example.com" value={email} maxLength={254} onChange={(e) => setEmail(e.target.value)} />
        </Field>
        <PrimaryButton type="submit" loading={busy} disabled={cooldown > 0} className="w-full">
          {cooldown > 0 ? `Send again in ${cooldown}s` : sent ? "Send another link" : "Send reset link"}
        </PrimaryButton>
      </form>
    </AuthShell>
  );
}
