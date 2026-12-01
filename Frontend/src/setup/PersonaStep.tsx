import { useState, type FormEvent } from "react";
import { useNavigate } from "react-router";
import { useAuth } from "../auth/AuthProvider";
import { AlertBox, AuthShell, Field, PrimaryButton, StepProgress, useFieldId } from "../auth/ui";
import { friendlyMessage } from "../lib/errors";
import { StepActions, TextArea } from "./parts";
import { PERSONA_STEP, SETUP_STEPS, storeStep, SUPABASE_STEP } from "./steps";
import { setupApi, type SetupStatus } from "./setupApi";
import { useSetup } from "./SetupProvider";

const MAX_CHARS = 20000;

/** Last step: paste the AI system prompt (persona), then finish setup. */
export default function PersonaStep() {
  const { status, apply } = useSetup();
  const auth = useAuth();
  const navigate = useNavigate();
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [finished, setFinished] = useState<SetupStatus | null>(null);
  const fieldId = useFieldId("system-prompt");
  const existing = status.system_prompt;
  const local = status.auth_mode === "local";
  const trimmed = text.trim();

  const finish = async (e: FormEvent) => {
    e.preventDefault();
    if (!trimmed && !existing?.configured) return;
    setBusy(true);
    setError("");
    try {
      if (trimmed) await setupApi.saveSystemPrompt(trimmed);
      else await setupApi.keepSystemPrompt();
      const done = await setupApi.complete();
      // Local mode: the server pairs this browser right away, so a reload on
      // the next screen cannot lock it out.
      if (done.local_token) auth.pairLocal(done.local_token);
      setFinished(done);
    } catch (err) {
      setError(friendlyMessage(err));
    } finally {
      setBusy(false);
    }
  };

  const back = async () => {
    setBusy(true);
    try {
      storeStep(SUPABASE_STEP);
      apply(await setupApi.backToProviders());
    } catch (err) {
      setError(friendlyMessage(err));
      setBusy(false);
    }
  };

  if (finished) {
    return (
      <AuthShell wide title="Shadow is ready" subtitle="Setup is complete. Every key and setting can be changed later in Power Up.">
        <div className="flex flex-col items-center text-center">
          <div className="auth-success-ring mb-5" aria-hidden="true">
            <svg className="size-8" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2">
              <path strokeLinecap="round" strokeLinejoin="round" d="M5 12.5l4.5 4.5L19 7.5" />
            </svg>
          </div>
          <p className="max-w-md text-[13.5px] leading-relaxed text-[#cbd5e1]">
            {local
              ? "This browser is paired with your Shadow. To use another browser, paste the local access token from .runtime/api_token there."
              : "Your account is set up. Shadow will greet you by your username."}
          </p>
          <PrimaryButton
            type="button"
            className="mt-7 w-full sm:w-auto sm:min-w-[220px]"
            onClick={() => {
              apply(finished);
              navigate("/", { replace: true });
            }}
          >
            Open Shadow
          </PrimaryButton>
        </div>
      </AuthShell>
    );
  }

  return (
    <AuthShell
      wide
      eyebrow={<StepProgress step={PERSONA_STEP} labels={SETUP_STEPS} />}
      title="Give Shadow its personality"
      subtitle="Paste the AI system prompt: who Shadow is, how it talks and the rules it follows. It is stored on your Shadow server in .env.local, and you can edit it later in Power Up."
    >
      <form onSubmit={finish} noValidate>
        {error ? <AlertBox tone="error">{error}</AlertBox> : null}
        {existing?.configured ? (
          <AlertBox tone="info" title="A system prompt is already set">
            It has {existing.chars.toLocaleString()} characters. Paste a new one to replace it, or finish with the current one.
          </AlertBox>
        ) : null}
        <Field
          label="System prompt"
          htmlFor={fieldId}
          status={
            <span className={`font-mono text-[11px] ${text.length > MAX_CHARS ? "text-[var(--shadow-danger)]" : "text-[var(--shadow-subtle)]"}`}>
              {text.length.toLocaleString()} / {MAX_CHARS.toLocaleString()}
            </span>
          }
          hint={
            <>
              Tip: <code className="font-mono">{"{{username}}"}</code> is replaced with the user's name (default “sir”).
            </>
          }
        >
          <TextArea
            id={fieldId}
            value={text}
            onChange={(e) => setText(e.target.value)}
            maxLength={MAX_CHARS}
            spellCheck={false}
            disabled={busy}
            placeholder={"You are SHADOW, a calm and dry-witted assistant.\nAddress the user as {{username}}.\n…"}
            aria-describedby={`${fieldId}-hint`}
          />
        </Field>
        <StepActions
          onBack={local ? () => void back() : undefined}
          primaryLabel={trimmed || !existing?.configured ? "Finish setup" : "Keep it & finish"}
          primaryDisabled={!trimmed && !existing?.configured}
          busy={busy}
        />
      </form>
    </AuthShell>
  );
}
