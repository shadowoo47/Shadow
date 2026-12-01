import { forwardRef, useId, useState, type ButtonHTMLAttributes, type InputHTMLAttributes, type ReactNode } from "react";
import type { Provider } from "@supabase/supabase-js";
import { authRedirect } from "../lib/config";
import { friendlyMessage } from "../lib/errors";
import { supabase } from "../lib/supabase";
import { passwordStrength } from "./passwordStrength";

/* ------------------------------------------------------------------------ */
/* Shell                                                                     */
/* ------------------------------------------------------------------------ */

export function AuthShell({
  title,
  subtitle,
  children,
  footer,
  eyebrow,
  wide = false,
}: {
  title: ReactNode;
  subtitle?: ReactNode;
  children: ReactNode;
  footer?: ReactNode;
  eyebrow?: ReactNode;
  /** Wider card for the setup steps (provider lists, the prompt editor). */
  wide?: boolean;
}) {
  return (
    // The page itself never scrolls (index.html locks the body for the
    // dashboard), so this shell is the scroll container. `my-auto` centres the
    // card when it fits and lets it scroll from the top when it is taller.
    <div className="auth-backdrop relative flex h-[100dvh] w-full justify-center overflow-y-auto overscroll-contain px-4 py-10 sm:py-12">
      <div className="auth-grid pointer-events-none fixed inset-0" aria-hidden="true" />
      <div
        className={`relative z-10 my-auto h-fit w-full animate-[authCardIn_420ms_cubic-bezier(0.22,1,0.36,1)_both] ${
          wide ? "max-w-[600px]" : "max-w-[440px]"
        }`}
      >
        <div className="mb-7 flex flex-col items-center gap-3 text-center">
          <div className="auth-orb" aria-hidden="true">
            <span />
          </div>
          <span className="font-mono text-[11px] font-medium uppercase tracking-[0.38em] text-[var(--shadow-cyan)]">
            Shadow
          </span>
        </div>
        <main className="rounded-[22px] border border-[rgba(56,225,255,0.16)] bg-[rgba(9,12,19,0.82)] p-6 shadow-[0_24px_80px_rgba(0,0,0,0.55),0_0_0_1px_rgba(255,255,255,0.02)_inset] backdrop-blur-xl sm:p-8">
          {eyebrow ? <div className="mb-4">{eyebrow}</div> : null}
          <h1 className="text-[22px] font-semibold tracking-[-0.01em] text-[var(--shadow-text)] sm:text-[24px]">{title}</h1>
          {subtitle ? <p className="mt-1.5 text-[13.5px] leading-relaxed text-[var(--shadow-muted)]">{subtitle}</p> : null}
          <div className="mt-6">{children}</div>
        </main>
        {footer ? <div className="mt-6 text-center text-[13px] text-[var(--shadow-muted)]">{footer}</div> : null}
      </div>
    </div>
  );
}

export function FullScreenLoader({ label = "Starting Shadow…" }: { label?: string }) {
  return (
    <div className="auth-backdrop flex h-[100dvh] w-full flex-col items-center justify-center gap-5" role="status" aria-live="polite">
      <div className="auth-orb" aria-hidden="true">
        <span />
      </div>
      <p className="flex items-center gap-2 font-mono text-[11px] uppercase tracking-[0.3em] text-[var(--shadow-muted)]">
        <Spinner className="size-3" /> {label}
      </p>
    </div>
  );
}

/* ------------------------------------------------------------------------ */
/* Form controls                                                             */
/* ------------------------------------------------------------------------ */

export function Field({
  label,
  htmlFor,
  hint,
  error,
  status,
  children,
}: {
  label: ReactNode;
  htmlFor: string;
  hint?: ReactNode;
  error?: ReactNode;
  status?: ReactNode;
  children: ReactNode;
}) {
  return (
    <div className="flex flex-col gap-1.5">
      <div className="flex items-center justify-between gap-2">
        <label htmlFor={htmlFor} className="text-[12.5px] font-medium text-[#cbd5e1]">
          {label}
        </label>
        {status}
      </div>
      {children}
      {error ? (
        <p id={`${htmlFor}-error`} role="alert" className="text-[12px] leading-snug text-[var(--shadow-danger)]">
          {error}
        </p>
      ) : hint ? (
        <p id={`${htmlFor}-hint`} className="text-[12px] leading-snug text-[var(--shadow-subtle)]">
          {hint}
        </p>
      ) : null}
    </div>
  );
}

type InputProps = InputHTMLAttributes<HTMLInputElement> & { invalid?: boolean; trailing?: ReactNode };

export const TextInput = forwardRef<HTMLInputElement, InputProps>(function TextInput(
  { invalid, trailing, className = "", ...props },
  ref,
) {
  return (
    <div className="relative">
      <input
        ref={ref}
        aria-invalid={invalid || undefined}
        className={`auth-input h-11 w-full rounded-xl border bg-[#070b12] px-3.5 text-[14px] text-[var(--shadow-text)] outline-none transition-[border-color,box-shadow] duration-150 placeholder:text-[#4b5b6b] ${
          invalid
            ? "border-[rgba(255,143,143,0.55)] focus:shadow-[0_0_0_3px_rgba(255,143,143,0.15)]"
            : "border-[rgba(255,255,255,0.10)] hover:border-[rgba(255,255,255,0.18)] focus:border-[var(--shadow-cyan)] focus:shadow-[0_0_0_3px_rgba(56,225,255,0.16)]"
        } ${trailing ? "pr-11" : ""} ${className}`}
        {...props}
      />
      {trailing ? <div className="absolute inset-y-0 right-1.5 flex items-center">{trailing}</div> : null}
    </div>
  );
});

export function PasswordInput(props: Omit<InputProps, "type" | "trailing">) {
  const [visible, setVisible] = useState(false);
  return (
    <TextInput
      {...props}
      type={visible ? "text" : "password"}
      trailing={
        <button
          type="button"
          onClick={() => setVisible((v) => !v)}
          className="flex size-8 cursor-pointer items-center justify-center rounded-lg text-[var(--shadow-subtle)] transition-colors hover:bg-white/5 hover:text-[var(--shadow-text)]"
          aria-label={visible ? "Hide password" : "Show password"}
          aria-pressed={visible}
        >
          {visible ? (
            <svg className="size-[18px]" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" aria-hidden="true">
              <path strokeLinecap="round" strokeLinejoin="round" d="M3 3l18 18M10.6 10.6a2 2 0 002.8 2.8M9.9 5.1A9.8 9.8 0 0112 5c5 0 8.5 4.5 9.5 7-.4 1-1.2 2.3-2.4 3.5M6.6 6.6C4.7 7.9 3.3 9.8 2.5 12c1 2.5 4.5 7 9.5 7 1.7 0 3.2-.5 4.5-1.2" />
            </svg>
          ) : (
            <svg className="size-[18px]" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" aria-hidden="true">
              <path strokeLinecap="round" strokeLinejoin="round" d="M2.5 12C3.5 9.5 7 5 12 5s8.5 4.5 9.5 7c-1 2.5-4.5 7-9.5 7s-8.5-4.5-9.5-7z" />
              <circle cx="12" cy="12" r="2.8" />
            </svg>
          )}
        </button>
      }
    />
  );
}

export function PasswordStrengthMeter({ password }: { password: string }) {
  const { score, label, hints } = passwordStrength(password);
  const colors = ["#ff8f8f", "#ff8f8f", "#f5b84b", "#7dd3fc", "#4ade80"];
  return (
    <div className="mt-2" aria-live="polite">
      <div className="flex gap-1.5" role="meter" aria-label="Password strength" aria-valuemin={0} aria-valuemax={4} aria-valuenow={score}>
        {[1, 2, 3, 4].map((i) => (
          <span
            key={i}
            className="h-1 flex-1 rounded-full transition-colors duration-300"
            style={{ background: password && score >= i ? colors[score] : "rgba(255,255,255,0.08)" }}
          />
        ))}
      </div>
      {password ? (
        <p className="mt-1.5 text-[12px]" style={{ color: colors[score] }}>
          {label}
          {hints[0] ? <span className="text-[var(--shadow-subtle)]"> · {hints[0]}</span> : null}
        </p>
      ) : null}
    </div>
  );
}

/* ------------------------------------------------------------------------ */
/* Buttons, alerts, misc                                                     */
/* ------------------------------------------------------------------------ */

export function Spinner({ className = "size-4" }: { className?: string }) {
  return <span className={`${className} inline-block animate-spin rounded-full border-2 border-current border-t-transparent`} aria-hidden="true" />;
}

type ButtonProps = ButtonHTMLAttributes<HTMLButtonElement> & { loading?: boolean };

export function PrimaryButton({ loading, children, className = "", disabled, ...props }: ButtonProps) {
  return (
    <button
      {...props}
      disabled={disabled || loading}
      className={`inline-flex h-11 cursor-pointer items-center justify-center gap-2 rounded-xl bg-[var(--shadow-cyan)] px-5 text-[14px] font-semibold text-[#05070c] shadow-[0_0_22px_rgba(56,225,255,0.28)] transition-all duration-150 hover:bg-[#6ae9ff] hover:shadow-[0_0_28px_rgba(56,225,255,0.4)] active:scale-[0.98] disabled:cursor-not-allowed disabled:opacity-45 disabled:shadow-none disabled:active:scale-100 ${className}`}
    >
      {loading ? <Spinner /> : null}
      {children}
    </button>
  );
}

export function SecondaryButton({ loading, children, className = "", disabled, ...props }: ButtonProps) {
  return (
    <button
      {...props}
      disabled={disabled || loading}
      className={`inline-flex h-11 cursor-pointer items-center justify-center gap-2 rounded-xl border border-[rgba(255,255,255,0.12)] bg-transparent px-5 text-[14px] font-medium text-[#cbd5e1] transition-all duration-150 hover:border-[rgba(255,255,255,0.22)] hover:bg-white/[0.04] hover:text-white active:scale-[0.98] disabled:cursor-not-allowed disabled:opacity-45 ${className}`}
    >
      {loading ? <Spinner /> : null}
      {children}
    </button>
  );
}

export function AlertBox({ tone = "error", title, children }: { tone?: "error" | "info" | "success"; title?: ReactNode; children?: ReactNode }) {
  const styles = {
    error: "border-[rgba(255,143,143,0.35)] bg-[rgba(255,99,99,0.07)] text-[#ffc2c2]",
    info: "border-[rgba(56,225,255,0.3)] bg-[rgba(56,225,255,0.07)] text-[#bfefff]",
    success: "border-[rgba(74,222,128,0.35)] bg-[rgba(74,222,128,0.07)] text-[#bbf7d0]",
  }[tone];
  return (
    <div role={tone === "error" ? "alert" : "status"} className={`mb-5 rounded-xl border px-3.5 py-3 text-[13px] leading-relaxed animate-[authFadeIn_220ms_ease-out_both] ${styles}`}>
      {title ? <p className="font-semibold">{title}</p> : null}
      {children ? <div className={title ? "mt-0.5 opacity-90" : ""}>{children}</div> : null}
    </div>
  );
}

export function Divider({ label }: { label: string }) {
  return (
    <div className="my-5 flex items-center gap-3 text-[11px] uppercase tracking-[0.18em] text-[var(--shadow-subtle)]">
      <span className="h-px flex-1 bg-white/[0.08]" />
      {label}
      <span className="h-px flex-1 bg-white/[0.08]" />
    </div>
  );
}

export function StepProgress({ step, labels }: { step: number; labels: string[] }) {
  const total = labels.length;
  return (
    <div>
      <div className="flex gap-1.5" aria-hidden="true">
        {labels.map((label, i) => (
          <span
            key={label}
            className={`h-1 flex-1 rounded-full transition-all duration-500 ${
              i < step ? "bg-[var(--shadow-cyan)]" : i === step ? "bg-[var(--shadow-cyan)] shadow-[0_0_10px_rgba(56,225,255,0.6)]" : "bg-white/[0.08]"
            }`}
          />
        ))}
      </div>
      <p className="mt-2.5 font-mono text-[10.5px] uppercase tracking-[0.2em] text-[var(--shadow-subtle)]" aria-live="polite">
        Step {Math.min(step + 1, total)} of {total} · <span className="text-[var(--shadow-cyan)]">{labels[Math.min(step, total - 1)]}</span>
      </p>
    </div>
  );
}

export function useFieldId(prefix: string): string {
  return `${prefix}-${useId().replace(/:/g, "")}`;
}

/* ------------------------------------------------------------------------ */
/* OAuth                                                                     */
/* ------------------------------------------------------------------------ */

const OAUTH_PROVIDERS: { id: Provider; label: string; icon: ReactNode }[] = [
  {
    id: "google",
    label: "Google",
    icon: (
      <svg className="size-[18px]" viewBox="0 0 24 24" aria-hidden="true">
        <path fill="#4285F4" d="M22.6 12.3c0-.8-.1-1.5-.2-2.3H12v4.3h5.9a5 5 0 01-2.2 3.3v2.7h3.6c2.1-1.9 3.3-4.8 3.3-8z" />
        <path fill="#34A853" d="M12 23c3 0 5.5-1 7.3-2.7l-3.6-2.7c-1 .7-2.2 1.1-3.7 1.1-2.8 0-5.2-1.9-6.1-4.5H2.2v2.8A11 11 0 0012 23z" />
        <path fill="#FBBC05" d="M5.9 14.2a6.6 6.6 0 010-4.3V7.1H2.2a11 11 0 000 9.9l3.7-2.8z" />
        <path fill="#EA4335" d="M12 5.4c1.6 0 3 .6 4.2 1.6l3.1-3.1A11 11 0 002.2 7.1l3.7 2.8C6.8 7.3 9.2 5.4 12 5.4z" />
      </svg>
    ),
  },
  {
    id: "github",
    label: "GitHub",
    icon: (
      <svg className="size-[18px]" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
        <path d="M12 .5a11.5 11.5 0 00-3.6 22.4c.6.1.8-.3.8-.6v-2c-3.2.7-3.9-1.5-3.9-1.5-.5-1.3-1.3-1.7-1.3-1.7-1-.7.1-.7.1-.7 1.2.1 1.8 1.2 1.8 1.2 1 1.8 2.8 1.3 3.5 1 .1-.8.4-1.3.7-1.6-2.6-.3-5.3-1.3-5.3-5.7 0-1.3.5-2.3 1.2-3.1-.1-.3-.5-1.5.1-3.1 0 0 1-.3 3.2 1.2a11 11 0 015.8 0c2.2-1.5 3.2-1.2 3.2-1.2.6 1.6.2 2.8.1 3.1.8.8 1.2 1.8 1.2 3.1 0 4.4-2.7 5.4-5.3 5.7.4.4.8 1.1.8 2.2v3.2c0 .3.2.7.8.6A11.5 11.5 0 0012 .5z" />
      </svg>
    ),
  },
  {
    id: "discord",
    label: "Discord",
    icon: (
      <svg className="size-[18px]" viewBox="0 0 24 24" fill="#5865F2" aria-hidden="true">
        <path d="M20.3 4.4A19.8 19.8 0 0015.4 3l-.6 1.3a18.4 18.4 0 00-5.6 0L8.6 3a19.7 19.7 0 00-4.9 1.4C.6 9 .1 13.5.3 18a19.9 19.9 0 006 3l1.3-2a12.9 12.9 0 01-2-1c.2-.1.3-.2.5-.4a14.2 14.2 0 0012 0l.5.4c-.6.4-1.3.7-2 1l1.3 2a19.8 19.8 0 006-3c.4-5.2-.7-9.7-3-13.6zM8.5 15.3c-1.2 0-2.2-1.1-2.2-2.4s1-2.4 2.2-2.4 2.2 1.1 2.2 2.4-1 2.4-2.2 2.4zm7 0c-1.2 0-2.2-1.1-2.2-2.4s1-2.4 2.2-2.4 2.2 1.1 2.2 2.4-1 2.4-2.2 2.4z" />
      </svg>
    ),
  },
];

export function OAuthButtons({ onError, disabled }: { onError: (message: string) => void; disabled?: boolean }) {
  const [pending, setPending] = useState<Provider | null>(null);

  const start = async (provider: Provider) => {
    if (!supabase) return;
    setPending(provider);
    onError("");
    const { error } = await supabase.auth.signInWithOAuth({
      provider,
      options: {
        redirectTo: authRedirect("/auth/callback"),
        queryParams: provider === "google" ? { prompt: "select_account" } : undefined,
      },
    });
    if (error) {
      setPending(null);
      onError(friendlyMessage(error, "auth"));
    }
    // On success the browser leaves for the provider; nothing else to do.
  };

  return (
    <div className="flex flex-col gap-2.5">
      {OAUTH_PROVIDERS.map((p) => (
        <SecondaryButton
          key={p.id}
          type="button"
          onClick={() => void start(p.id)}
          disabled={disabled || (pending !== null && pending !== p.id)}
          loading={pending === p.id}
          className="w-full justify-center"
        >
          {pending === p.id ? null : p.icon}
          Continue with {p.label}
        </SecondaryButton>
      ))}
    </div>
  );
}
