import { useEffect, useState, type FormEvent } from "react";
import { Link, useLocation, useNavigate } from "react-router";
import { ERROR_MESSAGES } from "../../lib/errors";
import { useAuth } from "../AuthProvider";
import { VerifyEmailPanel } from "../VerifyEmailPanel";
import { AlertBox, AuthShell, Field, PrimaryButton, TextInput, useFieldId } from "../ui";

const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/;

/** Standalone verification page (e.g. after signing in with an unverified address). */
export default function VerifyEmailPage() {
  const { session } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const initial = ((location.state as { email?: string } | null)?.email || "").trim().toLowerCase();
  const [email, setEmail] = useState(initial);
  const [confirmed, setConfirmed] = useState(EMAIL_RE.test(initial));
  const [error, setError] = useState("");
  const emailId = useFieldId("email");

  useEffect(() => {
    if (session?.user?.email_confirmed_at) navigate("/", { replace: true });
  }, [session, navigate]);

  const submit = (e: FormEvent) => {
    e.preventDefault();
    const clean = email.trim().toLowerCase();
    if (!EMAIL_RE.test(clean)) {
      setError(ERROR_MESSAGES.invalid_email.message);
      return;
    }
    setError("");
    setEmail(clean);
    setConfirmed(true);
  };

  return (
    <AuthShell
      title="Verify your email"
      subtitle="Your account becomes active once your email address is confirmed."
      footer={
        <Link to="/login" className="font-medium text-[var(--shadow-cyan)] hover:underline">
          Back to sign in
        </Link>
      }
    >
      {confirmed ? (
        // Arriving here from sign-in means no email was just sent: allow a resend now.
        <VerifyEmailPanel email={email} onVerified={() => navigate("/", { replace: true })} initialCooldown={0} />
      ) : (
        <form onSubmit={submit} noValidate className="flex flex-col gap-4">
          {error ? <AlertBox>{error}</AlertBox> : null}
          <Field label="Email" htmlFor={emailId}>
            <TextInput id={emailId} type="email" autoComplete="email" autoFocus value={email} maxLength={254} onChange={(e) => setEmail(e.target.value)} />
          </Field>
          <PrimaryButton type="submit" className="w-full">
            Continue
          </PrimaryButton>
        </form>
      )}
    </AuthShell>
  );
}
