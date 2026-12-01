import { useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";
import { Link, useNavigate } from "react-router";
import { authRedirect, config } from "../../lib/config";
import { ERROR_MESSAGES, toAppError } from "../../lib/errors";
import { supabase } from "../../lib/supabase";
import { useAuth } from "../AuthProvider";
import { passwordAcceptable } from "../passwordStrength";
import { useUsernameAvailability } from "../useUsernameAvailability";
import { VerifyEmailPanel } from "../VerifyEmailPanel";
import {
  AlertBox,
  AuthShell,
  Field,
  PasswordInput,
  PasswordStrengthMeter,
  PrimaryButton,
  SecondaryButton,
  Spinner,
  StepProgress,
  TextInput,
  useFieldId,
} from "../ui";

const STEPS = ["Your name", "Username", "Email & password", "Verify email", "All set"];
const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/;
const NAME_RE = /^[\p{L}\p{M}' .-]{1,60}$/u;

export default function SignUpPage() {
  const { session } = useAuth();
  const navigate = useNavigate();
  const [step, setStep] = useState(0);
  const [direction, setDirection] = useState<"forward" | "back">("forward");
  const [firstName, setFirstName] = useState("");
  const [lastName, setLastName] = useState("");
  const [username, setUsername] = useState(config.defaultUsername);
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [touched, setTouched] = useState<Record<string, boolean>>({});
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const startedSignedIn = useRef(Boolean(session));
  const availability = useUsernameAvailability(username);
  const ids = { first: useFieldId("first"), last: useFieldId("last"), user: useFieldId("username"), email: useFieldId("email"), pw: useFieldId("pw"), confirm: useFieldId("confirm") };

  // Already signed in when arriving here: nothing to sign up for.
  useEffect(() => {
    if (startedSignedIn.current) navigate("/", { replace: true });
  }, [navigate]);

  const go = (next: number) => {
    setDirection(next > step ? "forward" : "back");
    setError("");
    setStep(next);
  };

  const nameValid = NAME_RE.test(firstName.trim()) && (!lastName.trim() || NAME_RE.test(lastName.trim()));
  const cleanEmail = email.trim().toLowerCase();
  const emailValid = EMAIL_RE.test(cleanEmail);
  const passwordValid = passwordAcceptable(password);
  const confirmValid = confirm.length > 0 && confirm === password;

  const submitName = (e: FormEvent) => {
    e.preventDefault();
    setTouched((t) => ({ ...t, first: true, last: true }));
    if (nameValid) go(1);
  };

  const submitUsername = (e: FormEvent) => {
    e.preventDefault();
    setTouched((t) => ({ ...t, user: true }));
    if (availability.state === "available") go(2);
    else if (availability.state === "taken") setError(ERROR_MESSAGES.username_taken.message);
    else if (availability.state === "error") setError(availability.message);
  };

  const submitCredentials = async (e: FormEvent) => {
    e.preventDefault();
    setTouched((t) => ({ ...t, email: true, pw: true, confirm: true }));
    if (!emailValid || !passwordValid || !confirmValid || !supabase) return;
    setBusy(true);
    setError("");
    const first = firstName.trim();
    const last = lastName.trim();
    const { data, error: err } = await supabase.auth.signUp({
      email: cleanEmail,
      password,
      options: {
        emailRedirectTo: authRedirect("/auth/callback?flow=signup"),
        data: {
          username: username.trim(),
          first_name: first,
          last_name: last || null,
          full_name: [first, last].filter(Boolean).join(" "),
        },
      },
    });
    setBusy(false);
    if (err) {
      const appError = toAppError(err, "auth");
      setError(appError.message);
      if (appError.code === "username_taken") go(1);
      return;
    }
    // With confirmations on, an existing address comes back with no identities.
    if (data.user && (data.user.identities?.length ?? 0) === 0) {
      setError(ERROR_MESSAGES.email_taken.message);
      return;
    }
    // A session right away means email confirmation is switched off in Supabase.
    go(data.session ? 4 : 3);
  };

  const usernameStatus = (() => {
    switch (availability.state) {
      case "checking":
        return <span className="flex items-center gap-1.5 text-[12px] text-[var(--shadow-subtle)]"><Spinner className="size-3" /> Checking…</span>;
      case "available":
        return <span className="text-[12px] font-medium text-[#4ade80]">✓ Available</span>;
      case "taken":
        return <span className="text-[12px] font-medium text-[var(--shadow-danger)]">Taken</span>;
      default:
        return null;
    }
  })();

  let body: ReactNode;
  if (step === 0) {
    body = (
      <form onSubmit={submitName} noValidate className="flex flex-col gap-4">
        <Field label="First name" htmlFor={ids.first} error={touched.first && !NAME_RE.test(firstName.trim()) ? "Enter your first name." : undefined}>
          <TextInput id={ids.first} autoComplete="given-name" autoFocus value={firstName} maxLength={60} onChange={(e) => setFirstName(e.target.value)} invalid={touched.first && !NAME_RE.test(firstName.trim())} />
        </Field>
        <Field label={<>Last name <span className="text-[var(--shadow-subtle)]">(optional)</span></>} htmlFor={ids.last} error={touched.last && lastName.trim() && !NAME_RE.test(lastName.trim()) ? "Use letters, spaces, hyphens or apostrophes." : undefined}>
          <TextInput id={ids.last} autoComplete="family-name" value={lastName} maxLength={60} onChange={(e) => setLastName(e.target.value)} />
        </Field>
        <Nav onBack={undefined} nextLabel="Next" />
      </form>
    );
  } else if (step === 1) {
    body = (
      <form onSubmit={submitUsername} noValidate className="flex flex-col gap-4">
        <Field
          label="Username"
          htmlFor={ids.user}
          status={usernameStatus}
          hint="This is how Shadow will address you. 3–20 letters, numbers or underscores."
          error={availability.state === "invalid" ? availability.message : availability.state === "taken" ? ERROR_MESSAGES.username_taken.message : availability.state === "error" ? availability.message : undefined}
        >
          <TextInput
            id={ids.user}
            autoComplete="username"
            autoCapitalize="none"
            spellCheck={false}
            autoFocus
            value={username}
            maxLength={20}
            onChange={(e) => setUsername(e.target.value.replace(/\s/g, ""))}
            invalid={availability.state === "invalid" || availability.state === "taken"}
            className="font-mono"
          />
        </Field>
        <Nav onBack={() => go(0)} nextDisabled={availability.state !== "available"} />
      </form>
    );
  } else if (step === 2) {
    body = (
      <form onSubmit={submitCredentials} noValidate className="flex flex-col gap-4">
        <Field label="Email" htmlFor={ids.email} error={touched.email && !emailValid ? ERROR_MESSAGES.invalid_email.message : undefined}>
          <TextInput id={ids.email} type="email" inputMode="email" autoComplete="email" autoFocus placeholder="you@example.com" value={email} maxLength={254} onChange={(e) => setEmail(e.target.value)} onBlur={() => setTouched((t) => ({ ...t, email: true }))} invalid={touched.email && !emailValid} />
        </Field>
        <Field label="Password" htmlFor={ids.pw} error={touched.pw && password && !passwordValid ? ERROR_MESSAGES.weak_password.message : undefined}>
          <PasswordInput id={ids.pw} autoComplete="new-password" placeholder="At least 8 characters" value={password} maxLength={128} onChange={(e) => setPassword(e.target.value)} invalid={touched.pw && Boolean(password) && !passwordValid} />
          <PasswordStrengthMeter password={password} />
        </Field>
        <Field label="Confirm password" htmlFor={ids.confirm} error={touched.confirm && confirm && !confirmValid ? ERROR_MESSAGES.password_mismatch.message : undefined}>
          <PasswordInput id={ids.confirm} autoComplete="new-password" placeholder="Type it again" value={confirm} maxLength={128} onChange={(e) => setConfirm(e.target.value)} onBlur={() => setTouched((t) => ({ ...t, confirm: true }))} invalid={touched.confirm && Boolean(confirm) && !confirmValid} />
        </Field>
        <p className="text-[12px] leading-relaxed text-[var(--shadow-subtle)]">
          We'll email you a link to verify this address. No phone number needed.
        </p>
        <Nav onBack={() => go(1)} nextLabel="Create account" busy={busy} nextDisabled={!emailValid || !passwordValid || !confirmValid} />
      </form>
    );
  } else if (step === 3) {
    body = <VerifyEmailPanel email={cleanEmail} password={password} onVerified={() => go(4)} />;
  } else {
    body = (
      <div className="flex flex-col items-center text-center">
        <div className="auth-success-ring mb-5" aria-hidden="true">
          <svg className="size-8" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2">
            <path strokeLinecap="round" strokeLinejoin="round" d="M5 12.5l4.5 4.5L19 7.5" />
          </svg>
        </div>
        <p className="text-[14px] leading-relaxed text-[#cbd5e1]">
          Welcome aboard, <span className="font-semibold text-white">{username.trim()}</span>. Shadow is ready when you are.
        </p>
        <PrimaryButton type="button" className="mt-6 w-full" onClick={() => navigate("/", { replace: true })} disabled={!session}>
          {session ? "Continue to Shadow" : <><Spinner /> Finishing sign-in…</>}
        </PrimaryButton>
        {!session ? (
          <Link to="/login" className="mt-3 text-[12.5px] text-[var(--shadow-cyan)] hover:underline">
            Sign in instead
          </Link>
        ) : null}
      </div>
    );
  }

  const titles = ["Create your account", "Choose a username", "Secure your account", "Verify your email", "Account created"];
  const subtitles = [
    "Let's start with your name.",
    "Pick how Shadow should address you.",
    "Add your email and a strong password.",
    "One last step to activate your account.",
    "Your account is ready.",
  ];

  return (
    <AuthShell
      eyebrow={<StepProgress step={step} labels={STEPS} />}
      title={titles[step]}
      subtitle={subtitles[step]}
      footer={
        step < 3 ? (
          <>
            Already have an account?{" "}
            <Link to="/login" className="font-medium text-[var(--shadow-cyan)] hover:underline">
              Sign in
            </Link>
          </>
        ) : null
      }
    >
      {error ? <AlertBox>{error}</AlertBox> : null}
      <div key={step} className={direction === "forward" ? "auth-step-forward" : "auth-step-back"}>
        {body}
      </div>
    </AuthShell>
  );
}

function Nav({
  onBack,
  nextLabel = "Next",
  nextDisabled,
  busy,
}: {
  onBack?: () => void;
  nextLabel?: string;
  nextDisabled?: boolean;
  busy?: boolean;
}) {
  return (
    <div className="mt-2 flex items-center justify-between gap-3">
      {onBack ? (
        <SecondaryButton type="button" onClick={onBack} disabled={busy}>
          Back
        </SecondaryButton>
      ) : (
        <span />
      )}
      <PrimaryButton type="submit" loading={busy} disabled={nextDisabled} className="min-w-[120px]">
        {nextLabel}
      </PrimaryButton>
    </div>
  );
}
