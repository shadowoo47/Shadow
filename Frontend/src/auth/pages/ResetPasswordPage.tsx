import { useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router";
import { ERROR_MESSAGES, friendlyMessage } from "../../lib/errors";
import { supabase } from "../../lib/supabase";
import { useAuth } from "../AuthProvider";
import { passwordAcceptable } from "../passwordStrength";
import { AlertBox, AuthShell, Field, PasswordInput, PasswordStrengthMeter, PrimaryButton, Spinner, useFieldId } from "../ui";

/** Landing page of the reset email: the link signs the user in for this one purpose. */
export default function ResetPasswordPage() {
  const { loading, session } = useAuth();
  const navigate = useNavigate();
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [done, setDone] = useState(false);
  const pwId = useFieldId("pw");
  const confirmId = useFieldId("confirm");

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!supabase) return;
    if (!passwordAcceptable(password)) {
      setError(ERROR_MESSAGES.weak_password.message);
      return;
    }
    if (password !== confirm) {
      setError(ERROR_MESSAGES.password_mismatch.message);
      return;
    }
    setBusy(true);
    setError("");
    const { error: err } = await supabase.auth.updateUser({ password });
    setBusy(false);
    if (err) {
      setError(friendlyMessage(err, "auth"));
      return;
    }
    setDone(true);
  };

  if (loading) {
    return (
      <AuthShell title="Reset your password">
        <div className="flex items-center gap-2 text-[13.5px] text-[var(--shadow-muted)]">
          <Spinner /> Checking your reset link…
        </div>
      </AuthShell>
    );
  }

  if (!session) {
    return (
      <AuthShell title="Link expired" subtitle="This reset link is invalid or has already been used.">
        <AlertBox title={ERROR_MESSAGES.otp_invalid.title}>{ERROR_MESSAGES.otp_invalid.message}</AlertBox>
        <Link to="/forgot-password" className="inline-flex h-11 w-full items-center justify-center rounded-xl bg-[var(--shadow-cyan)] text-[14px] font-semibold text-[#05070c]">
          Send a new link
        </Link>
      </AuthShell>
    );
  }

  if (done) {
    return (
      <AuthShell title="Password updated" subtitle="Your new password is active.">
        <PrimaryButton type="button" className="w-full" onClick={() => navigate("/", { replace: true })}>
          Continue to Shadow
        </PrimaryButton>
      </AuthShell>
    );
  }

  return (
    <AuthShell title="Choose a new password" subtitle={session.user.email ? `For ${session.user.email}` : undefined}>
      {error ? <AlertBox>{error}</AlertBox> : null}
      <form onSubmit={submit} noValidate className="flex flex-col gap-4">
        <Field label="New password" htmlFor={pwId}>
          <PasswordInput id={pwId} autoComplete="new-password" autoFocus value={password} maxLength={128} onChange={(e) => setPassword(e.target.value)} />
          <PasswordStrengthMeter password={password} />
        </Field>
        <Field label="Confirm new password" htmlFor={confirmId} error={confirm && confirm !== password ? ERROR_MESSAGES.password_mismatch.message : undefined}>
          <PasswordInput id={confirmId} autoComplete="new-password" value={confirm} maxLength={128} onChange={(e) => setConfirm(e.target.value)} invalid={Boolean(confirm) && confirm !== password} />
        </Field>
        <PrimaryButton type="submit" loading={busy} disabled={!passwordAcceptable(password) || password !== confirm} className="w-full">
          Update password
        </PrimaryButton>
      </form>
    </AuthShell>
  );
}
