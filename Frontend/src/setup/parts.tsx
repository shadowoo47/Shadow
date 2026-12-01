import { useState, type ReactNode, type TextareaHTMLAttributes } from "react";
import { AlertBox, Field, PasswordInput, PrimaryButton, SecondaryButton, useFieldId } from "../auth/ui";
import type { ProviderOption } from "./setupApi";

export function Badge({ tone = "muted", children }: { tone?: "ok" | "info" | "warn" | "muted"; children: ReactNode }) {
  const styles = {
    ok: "border-[rgba(74,222,128,0.35)] bg-[rgba(74,222,128,0.08)] text-[var(--shadow-success)]",
    info: "border-[rgba(56,225,255,0.3)] bg-[rgba(56,225,255,0.07)] text-[var(--shadow-cyan)]",
    warn: "border-[rgba(245,184,75,0.35)] bg-[rgba(245,184,75,0.08)] text-[#f5b84b]",
    muted: "border-white/[0.1] bg-white/[0.03] text-[var(--shadow-muted)]",
  }[tone];
  return (
    <span className={`inline-flex h-5 shrink-0 items-center rounded-md border px-1.5 font-mono text-[9.5px] font-semibold uppercase tracking-[0.08em] ${styles}`}>
      {children}
    </span>
  );
}

/** A selectable card in a radio group. */
export function OptionCard({
  selected,
  onSelect,
  title,
  description,
  badge,
  disabled,
}: {
  selected: boolean;
  onSelect: () => void;
  title: ReactNode;
  description?: ReactNode;
  badge?: ReactNode;
  disabled?: boolean;
}) {
  return (
    <button
      type="button"
      role="radio"
      aria-checked={selected}
      disabled={disabled}
      onClick={onSelect}
      className={`group flex w-full cursor-pointer items-start gap-3 rounded-2xl border p-3.5 text-left transition-all duration-200 disabled:cursor-not-allowed disabled:opacity-50 ${
        selected
          ? "border-[var(--shadow-cyan)] bg-[rgba(56,225,255,0.07)] shadow-[0_0_0_3px_rgba(56,225,255,0.12)]"
          : "border-white/[0.08] bg-white/[0.015] hover:border-white/[0.18] hover:bg-white/[0.035]"
      }`}
    >
      <span
        aria-hidden="true"
        className={`mt-[3px] flex size-4 shrink-0 items-center justify-center rounded-full border transition-colors ${
          selected ? "border-[var(--shadow-cyan)]" : "border-white/25 group-hover:border-white/40"
        }`}
      >
        <span className={`size-2 rounded-full bg-[var(--shadow-cyan)] transition-transform duration-200 ${selected ? "scale-100" : "scale-0"}`} />
      </span>
      <span className="min-w-0 flex-1">
        <span className="flex items-center justify-between gap-2">
          <span className="truncate text-[14px] font-medium text-[var(--shadow-text)]">{title}</span>
          {badge}
        </span>
        {description ? <span className="mt-1 block text-[12.5px] leading-snug text-[var(--shadow-muted)]">{description}</span> : null}
      </span>
    </button>
  );
}

export function ExternalLink({ href, children }: { href: string; children: ReactNode }) {
  return (
    <a
      href={href}
      target="_blank"
      rel="noopener noreferrer"
      className="inline-flex items-center gap-1 font-medium text-[var(--shadow-cyan)] underline-offset-4 hover:underline"
    >
      {children}
      <svg className="size-3" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" aria-hidden="true">
        <path strokeLinecap="round" strokeLinejoin="round" d="M7 17L17 7M9 7h8v8" />
      </svg>
    </a>
  );
}

/** API key entry for one provider. The key goes straight to the server. */
export function KeyField({
  option,
  value,
  onChange,
  disabled,
}: {
  option: ProviderOption;
  value: string;
  onChange: (value: string) => void;
  disabled?: boolean;
}) {
  const id = useFieldId(`key-${option.id}`);
  return (
    <Field
      label={`${option.name} API key`}
      htmlFor={id}
      status={option.configured ? <Badge tone="ok">Saved</Badge> : null}
      hint={
        <>
          Stored on your Shadow server in <code className="font-mono">.env.local</code>, never in the browser.
          {option.key_url ? (
            <>
              {" "}
              <ExternalLink href={option.key_url}>Get a key</ExternalLink>
            </>
          ) : null}
        </>
      }
    >
      <PasswordInput
        id={id}
        value={value}
        onChange={(e) => onChange(e.target.value)}
        autoComplete="off"
        spellCheck={false}
        disabled={disabled}
        placeholder={option.configured ? "Saved. Paste a new key to replace it" : `Paste your ${option.name} key`}
        aria-describedby={`${id}-hint`}
      />
    </Field>
  );
}

/** A read-only value with a copy button (redirect URLs and the like). */
export function CopyField({ label, value }: { label: string; value: string }) {
  const [copied, setCopied] = useState(false);
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(value);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1600);
    } catch {
      /* clipboard blocked: the value stays selectable */
    }
  };
  return (
    <div className="flex flex-col gap-1">
      <span className="text-[11.5px] text-[var(--shadow-subtle)]">{label}</span>
      <div className="flex items-center gap-2 rounded-xl border border-white/[0.08] bg-[#070b12] py-1.5 pl-3 pr-1.5">
        <code className="min-w-0 flex-1 truncate font-mono text-[12px] text-[#cbd5e1] select-all">{value}</code>
        <button
          type="button"
          onClick={() => void copy()}
          className="h-7 shrink-0 cursor-pointer rounded-lg px-2.5 font-mono text-[10.5px] font-semibold uppercase tracking-wider text-[var(--shadow-cyan)] transition-colors hover:bg-[rgba(56,225,255,0.1)]"
          aria-label={`Copy ${label}`}
        >
          {copied ? "Copied" : "Copy"}
        </button>
      </div>
    </div>
  );
}

/** Why the setup screens are read-only right now (server down / wrong computer). */
export function SetupNotice({ offline, setupOpen, onRetry }: { offline: boolean; setupOpen: boolean; onRetry: () => void }) {
  if (offline) {
    return (
      <AlertBox tone="info" title="Shadow's server isn't running">
        Start it with <code className="font-mono">npm run dev</code>. This page connects on its own once it's up; you can look
        through the steps meanwhile.{" "}
        <button type="button" onClick={onRetry} className="cursor-pointer font-semibold underline underline-offset-4">
          Retry now
        </button>
      </AlertBox>
    );
  }
  if (!setupOpen) {
    return (
      <AlertBox tone="info" title="Finish setup on the Shadow computer">
        For safety, first-run setup only works on the computer running Shadow. Open{" "}
        <code className="font-mono">http://localhost:8443</code> there.
      </AlertBox>
    );
  }
  return null;
}

/** Back · Skip · primary action, the same on every step. */
export function StepActions({
  onBack,
  onSkip,
  skipLabel = "Skip for now",
  primaryLabel,
  onPrimary,
  primaryDisabled,
  busy,
  skipDisabled,
}: {
  onBack?: () => void;
  onSkip?: () => void;
  skipLabel?: string;
  primaryLabel: string;
  onPrimary?: () => void;
  primaryDisabled?: boolean;
  busy?: boolean;
  skipDisabled?: boolean;
}) {
  return (
    <div className="mt-7 flex flex-col-reverse gap-3 sm:flex-row sm:items-center">
      {onBack ? (
        <SecondaryButton type="button" onClick={onBack} disabled={busy} className="sm:w-auto">
          Back
        </SecondaryButton>
      ) : null}
      <div className="hidden flex-1 sm:block" />
      {onSkip ? (
        <button
          type="button"
          onClick={onSkip}
          disabled={busy || skipDisabled}
          className="h-11 cursor-pointer whitespace-nowrap rounded-xl px-4 text-[13.5px] font-medium text-[var(--shadow-muted)] transition-colors hover:bg-white/[0.04] hover:text-white disabled:cursor-not-allowed disabled:opacity-40"
        >
          {skipLabel}
        </button>
      ) : null}
      <PrimaryButton type={onPrimary ? "button" : "submit"} onClick={onPrimary} loading={busy} disabled={primaryDisabled} className="sm:min-w-[170px]">
        {primaryLabel}
      </PrimaryButton>
    </div>
  );
}

export function TextArea({ className = "", ...props }: TextareaHTMLAttributes<HTMLTextAreaElement>) {
  return (
    <textarea
      {...props}
      className={`auth-input min-h-[220px] w-full resize-y rounded-xl border border-[rgba(255,255,255,0.10)] bg-[#070b12] px-3.5 py-3 text-[13.5px] leading-relaxed text-[var(--shadow-text)] outline-none transition-[border-color,box-shadow] duration-150 placeholder:text-[#4b5b6b] hover:border-[rgba(255,255,255,0.18)] focus:border-[var(--shadow-cyan)] focus:shadow-[0_0_0_3px_rgba(56,225,255,0.16)] ${className}`}
    />
  );
}
