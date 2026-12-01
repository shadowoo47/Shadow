import { useState, type FormEvent } from "react";
import { useNavigate } from "react-router";
import { config } from "../../lib/config";
import { ERROR_MESSAGES, friendlyMessage } from "../../lib/errors";
import { supabase } from "../../lib/supabase";
import { useAuth } from "../AuthProvider";
import { useUsernameAvailability } from "../useUsernameAvailability";
import { AlertBox, AuthShell, Field, PrimaryButton, SecondaryButton, Spinner, TextInput, useFieldId } from "../ui";

/**
 * One short step for new Google / GitHub / Discord users: confirm the
 * username Shadow will use (default from DEFAULT_USERNAME).
 */
export default function OnboardingPage() {
  const { user, profile, profileError, refreshProfile, signOut } = useAuth();
  const navigate = useNavigate();
  const [username, setUsername] = useState(profile?.username || config.defaultUsername);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(profileError === "db_not_ready" ? ERROR_MESSAGES.db_not_ready.message : "");
  const availability = useUsernameAvailability(username);
  const fieldId = useFieldId("username");
  const meta = (user?.user_metadata ?? {}) as Record<string, unknown>;
  const displayName = String(meta.full_name || meta.name || meta.user_name || user?.email || "").slice(0, 80);
  const avatar = typeof meta.avatar_url === "string" && meta.avatar_url.startsWith("https://") ? meta.avatar_url : "";

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!supabase || !user) return;
    if (availability.state !== "available") {
      if (availability.state === "taken") setError(ERROR_MESSAGES.username_taken.message);
      return;
    }
    setBusy(true);
    setError("");
    const values = { username: username.trim() };
    // The sign-up trigger normally created the row; create it if it didn't.
    const { error: err } = profile
      ? await supabase.from("profiles").update(values).eq("id", user.id)
      : await supabase.from("profiles").insert({ id: user.id, ...values, full_name: displayName || null, avatar_url: avatar || null });
    if (err) {
      setBusy(false);
      setError(friendlyMessage(err, "profile"));
      return;
    }
    await refreshProfile();
    setBusy(false);
    navigate("/", { replace: true });
  };

  return (
    <AuthShell
      title="One last thing"
      subtitle="Confirm how Shadow should address you. You can keep the default."
      footer={
        <button type="button" onClick={() => void signOut()} className="cursor-pointer font-medium text-[var(--shadow-cyan)] hover:underline">
          Use a different account
        </button>
      }
    >
      {displayName ? (
        <div className="mb-5 flex items-center gap-3 rounded-2xl border border-white/[0.06] bg-white/[0.02] p-3">
          {avatar ? (
            <img src={avatar} alt="" referrerPolicy="no-referrer" className="size-10 rounded-full object-cover" />
          ) : (
            <span className="flex size-10 items-center justify-center rounded-full bg-[rgba(56,225,255,0.12)] font-semibold text-[var(--shadow-cyan)]">
              {displayName.slice(0, 1).toUpperCase()}
            </span>
          )}
          <div className="min-w-0">
            <p className="truncate text-[14px] font-medium text-white">{displayName}</p>
            {user?.email ? <p className="truncate text-[12px] text-[var(--shadow-subtle)]">{user.email}</p> : null}
          </div>
        </div>
      ) : null}
      {error ? <AlertBox>{error}</AlertBox> : null}
      <form onSubmit={submit} noValidate className="flex flex-col gap-4">
        <Field
          label="Username"
          htmlFor={fieldId}
          status={
            availability.state === "checking" ? (
              <span className="flex items-center gap-1.5 text-[12px] text-[var(--shadow-subtle)]"><Spinner className="size-3" /> Checking…</span>
            ) : availability.state === "available" ? (
              <span className="text-[12px] font-medium text-[#4ade80]">✓ Available</span>
            ) : null
          }
          hint="3–20 letters, numbers or underscores."
          error={availability.state === "invalid" ? availability.message : availability.state === "taken" ? ERROR_MESSAGES.username_taken.message : availability.state === "error" ? availability.message : undefined}
        >
          <TextInput
            id={fieldId}
            autoFocus
            autoCapitalize="none"
            spellCheck={false}
            value={username}
            maxLength={20}
            onChange={(e) => setUsername(e.target.value.replace(/\s/g, ""))}
            invalid={availability.state === "invalid" || availability.state === "taken"}
            className="font-mono"
          />
        </Field>
        <div className="mt-1 flex gap-3">
          <SecondaryButton type="button" onClick={() => setUsername(config.defaultUsername)} disabled={busy || username === config.defaultUsername}>
            Use “{config.defaultUsername}”
          </SecondaryButton>
          <PrimaryButton type="submit" loading={busy} disabled={availability.state !== "available"} className="flex-1">
            Continue
          </PrimaryButton>
        </div>
      </form>
    </AuthShell>
  );
}
