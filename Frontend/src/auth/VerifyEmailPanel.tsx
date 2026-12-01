import { useEffect, useRef, useState } from "react";
import { authRedirect } from "../lib/config";
import { friendlyMessage } from "../lib/errors";
import { supabase } from "../lib/supabase";
import { AlertBox, Field, PrimaryButton, SecondaryButton, TextInput, useFieldId } from "./ui";

const RESEND_COOLDOWN_S = 60;

/**
 * "Check your inbox" step. Supabase sends the confirmation email (link, and a
 * 6-digit code when the email template includes {{ .Token }}); the account
 * stays inactive until it is confirmed.
 *
 * `onVerified` fires when a session appears (link opened in this browser, a
 * code entered here, or — when the password is known — a successful sign-in).
 */
export function VerifyEmailPanel({
  email,
  password,
  onVerified,
  initialCooldown = RESEND_COOLDOWN_S,
}: {
  email: string;
  password?: string;
  onVerified: () => void;
  initialCooldown?: number;
}) {
  const [cooldown, setCooldown] = useState(initialCooldown);
  const [code, setCode] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState<"code" | "check" | "resend" | null>(null);
  const doneRef = useRef(false);
  const codeId = useFieldId("code");

  const finish = () => {
    if (doneRef.current) return;
    doneRef.current = true;
    onVerified();
  };

  // Resend cooldown ticker.
  useEffect(() => {
    if (cooldown <= 0) return;
    const id = window.setInterval(() => setCooldown((c) => Math.max(0, c - 1)), 1000);
    return () => window.clearInterval(id);
  }, [cooldown > 0]); // eslint-disable-line react-hooks/exhaustive-deps

  // The link may be opened in another tab of this browser: the session then
  // arrives here through the shared auth storage.
  useEffect(() => {
    if (!supabase) return;
    const { data } = supabase.auth.onAuthStateChange((_event, session) => {
      if (session?.user?.email_confirmed_at) finish();
    });
    return () => data.subscription.unsubscribe();
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  const resend = async () => {
    if (!supabase || cooldown > 0) return;
    setBusy("resend");
    setError("");
    setNotice("");
    const { error: err } = await supabase.auth.resend({
      type: "signup",
      email,
      options: { emailRedirectTo: authRedirect("/auth/callback?flow=signup") },
    });
    setBusy(null);
    if (err) {
      setError(friendlyMessage(err, "auth"));
      return;
    }
    setNotice("A new email is on its way.");
    setCooldown(RESEND_COOLDOWN_S);
  };

  const verifyCode = async () => {
    if (!supabase) return;
    const token = code.replace(/\s/g, "");
    if (!/^\d{6,10}$/.test(token)) {
      setError("Enter the code from the email (numbers only).");
      return;
    }
    setBusy("code");
    setError("");
    const { error: err } = await supabase.auth.verifyOtp({ email, token, type: "email" });
    setBusy(null);
    if (err) {
      setError(friendlyMessage(err, "auth"));
      return;
    }
    finish();
  };

  const checkVerified = async () => {
    if (!supabase || !password) return;
    setBusy("check");
    setError("");
    const { error: err } = await supabase.auth.signInWithPassword({ email, password });
    setBusy(null);
    if (err) {
      setError(friendlyMessage(err, "auth"));
      return;
    }
    finish();
  };

  return (
    <div>
      <div className="mb-5 flex items-start gap-3 rounded-2xl border border-[rgba(56,225,255,0.18)] bg-[rgba(56,225,255,0.05)] p-4">
        <span className="mt-0.5 flex size-9 shrink-0 items-center justify-center rounded-xl bg-[rgba(56,225,255,0.12)] text-[var(--shadow-cyan)]">
          <svg className="size-5" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" aria-hidden="true">
            <rect x="3" y="5" width="18" height="14" rx="2.5" />
            <path strokeLinecap="round" strokeLinejoin="round" d="M4 7l8 6 8-6" />
          </svg>
        </span>
        <p className="text-[13.5px] leading-relaxed text-[#cbd5e1]">
          We sent a verification email to <span className="font-semibold text-white break-all">{email}</span>. Open the link
          in it to activate your account. Your account stays inactive until you do.
        </p>
      </div>

      {error ? <AlertBox>{error}</AlertBox> : null}
      {notice ? <AlertBox tone="success">{notice}</AlertBox> : null}

      <Field label="Got a code instead?" htmlFor={codeId} hint="Some emails include a 6-digit code you can enter here.">
        <div className="flex gap-2">
          <TextInput
            id={codeId}
            inputMode="numeric"
            autoComplete="one-time-code"
            placeholder="123456"
            maxLength={10}
            value={code}
            onChange={(e) => setCode(e.target.value.replace(/[^\d\s]/g, ""))}
            onKeyDown={(e) => e.key === "Enter" && void verifyCode()}
            className="font-mono tracking-[0.3em]"
          />
          <SecondaryButton type="button" onClick={() => void verifyCode()} loading={busy === "code"} disabled={!code.trim()}>
            Verify
          </SecondaryButton>
        </div>
      </Field>

      <div className="mt-6 flex flex-col gap-2.5">
        {password ? (
          <PrimaryButton type="button" onClick={() => void checkVerified()} loading={busy === "check"} className="w-full">
            I've verified my email
          </PrimaryButton>
        ) : null}
        <SecondaryButton type="button" onClick={() => void resend()} disabled={cooldown > 0} loading={busy === "resend"} className="w-full">
          {cooldown > 0 ? `Resend email in ${cooldown}s` : "Resend verification email"}
        </SecondaryButton>
      </div>
    </div>
  );
}
