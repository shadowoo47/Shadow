import { useMemo, useState, type FormEvent, type ReactNode } from "react";
import { AlertBox, AuthShell, Field, StepProgress, TextInput, useFieldId } from "../auth/ui";
import { friendlyMessage } from "../lib/errors";
import { Badge, KeyField, OptionCard, SetupNotice, StepActions } from "./parts";
import { SETUP_STEPS, storedStep, storeStep, SUPABASE_STEP } from "./steps";
import { OFFLINE_CATALOG, setupApi, type ProviderOption, type SetupStatus, type ToolOption } from "./setupApi";
import { useSetup } from "./SetupProvider";

type StepProps = {
  status: SetupStatus;
  /** Writes are possible (server reachable, this computer). */
  canWrite: boolean;
  onNext: (next?: SetupStatus) => void;
  onBack?: () => void;
};

/**
 * First-run setup, one screen per step: Brain (LLM) → Voice (TTS) →
 * Hearing (STT) → Tools → Sign-in (Supabase). Every provider step can be
 * skipped; anything skipped can be added later in Power Up.
 */
export default function SetupWizard({ startAt }: { startAt?: number }) {
  const { status, offline, refresh, apply } = useSetup();
  const [step, setStep] = useState(() => startAt ?? storedStep());
  const [direction, setDirection] = useState<"forward" | "back">("forward");
  const canWrite = !offline && status.setup_open;

  const go = (next: number) => {
    setDirection(next > step ? "forward" : "back");
    setStep(next);
    storeStep(next);
  };
  const onNext = (next?: SetupStatus) => {
    if (next) apply(next);
    go(Math.min(step + 1, SUPABASE_STEP));
  };
  const onBack = step > 0 ? () => go(step - 1) : undefined;
  const catalog = status.catalog ?? OFFLINE_CATALOG;
  const props: StepProps = { status, canWrite, onNext, onBack };

  const screens = [
    {
      title: "Connect Shadow's brain",
      subtitle: "Welcome to Shadow. Pick the AI provider that does the thinking and paste its API key. Any provider works, and you can change it later in Power Up.",
      body: <ProviderStep {...props} category="llm" options={catalog.llm} activeId={status.active?.llm} withModel />,
    },
    {
      title: "Choose Shadow's voice",
      subtitle: "How Shadow speaks. Edge-TTS is free and needs no key.",
      body: <ProviderStep {...props} category="tts" options={catalog.tts} activeId={status.active?.tts ?? "edge-tts"} />,
    },
    {
      title: "How Shadow hears you",
      subtitle: "Speech recognition for the microphone. The offline engine runs on this computer once its models are installed.",
      body: <ProviderStep {...props} category="stt" options={catalog.stt} activeId={status.active?.stt ?? "realtimestt"} />,
    },
    {
      title: "Power up the tools",
      subtitle: "Optional keys for routing, live web search, screen analysis and automation. Leave any of them for later.",
      body: <ToolsStep {...props} tools={catalog.tools} />,
    },
    {
      title: "Accounts with Supabase",
      subtitle: "Supabase gives Shadow real accounts: email, Google, GitHub and Discord sign-in. Skip it to use Shadow on this computer without accounts.",
      body: <SupabaseStep {...props} />,
    },
  ];
  const screen = screens[Math.min(step, screens.length - 1)];

  return (
    <AuthShell wide eyebrow={<StepProgress step={step} labels={SETUP_STEPS} />} title={screen.title} subtitle={screen.subtitle}>
      <SetupNotice offline={offline} setupOpen={status.setup_open} onRetry={() => void refresh()} />
      <div key={step} className={direction === "forward" ? "auth-step-forward" : "auth-step-back"}>
        {screen.body}
      </div>
    </AuthShell>
  );
}

/* ------------------------------------------------------------------------ */
/* Brain / Voice / Hearing                                                   */
/* ------------------------------------------------------------------------ */

/** The badge that says what a provider needs. */
function providerBadge(option: ProviderOption): ReactNode {
  if (!option.needs_key) return <Badge tone="info">No key</Badge>;
  return option.configured ? <Badge tone="ok">Key saved</Badge> : <Badge>Needs key</Badge>;
}

function initialChoice(options: ProviderOption[], activeId: string | undefined, category: string): string | null {
  const active = options.find((o) => o.id === activeId);
  // The brain defaults to the local Ollama; don't preselect it on a first run
  // unless it is what the user already chose — the step asks for a provider.
  if (active && (category !== "llm" || (active.configured && active.needs_key))) return active.id;
  if (category !== "llm") return options[0]?.id ?? null;
  return options.find((o) => o.needs_key && o.configured)?.id ?? null;
}

function ProviderStep({
  status,
  canWrite,
  onNext,
  onBack,
  category,
  options,
  activeId,
  withModel = false,
}: StepProps & {
  category: "llm" | "tts" | "stt";
  options: ProviderOption[];
  activeId?: string;
  withModel?: boolean;
}) {
  const [selected, setSelected] = useState<string | null>(() => initialChoice(options, activeId, category));
  const [key, setKey] = useState("");
  const [model, setModel] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const modelId = useFieldId("model");
  const option = options.find((o) => o.id === selected);
  const keyMissing = Boolean(option?.needs_key && !option.configured && !key.trim());

  const choose = (id: string) => {
    setSelected(id);
    setKey("");
    setModel("");
    setError("");
  };

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!option || !canWrite) return;
    setBusy(true);
    setError("");
    try {
      const next = await setupApi.provider({
        category,
        provider_id: option.id,
        key: key.trim() || undefined,
        model: withModel ? model.trim() || undefined : undefined,
      });
      setKey("");
      onNext(next);
    } catch (err) {
      setError(friendlyMessage(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <form onSubmit={submit} noValidate>
      {error ? <AlertBox tone="error">{error}</AlertBox> : null}
      <div role="radiogroup" aria-label="Provider" className="grid gap-2.5 sm:grid-cols-2">
        {options.map((o) => (
          <OptionCard
            key={o.id}
            selected={selected === o.id}
            onSelect={() => choose(o.id)}
            title={o.name}
            description={o.description}
            badge={o.id === activeId && status.catalog ? <Badge tone="info">Active</Badge> : providerBadge(o)}
          />
        ))}
      </div>

      {option && (option.needs_key || withModel) ? (
        <div key={option.id} className="mt-6 flex flex-col gap-4 animate-[authFadeIn_220ms_ease-out_both]">
          {option.needs_key ? <KeyField option={option} value={key} onChange={setKey} disabled={busy} /> : null}
          {withModel ? (
            <Field label="Model (optional)" htmlFor={modelId} hint="Leave empty to use the provider's default model.">
              <TextInput
                id={modelId}
                value={model}
                onChange={(e) => setModel(e.target.value)}
                placeholder={option.default_model || "Default model"}
                autoComplete="off"
                spellCheck={false}
                maxLength={200}
                disabled={busy}
              />
            </Field>
          ) : null}
        </div>
      ) : null}

      <StepActions
        onBack={onBack}
        onSkip={() => onNext()}
        primaryLabel="Save & continue"
        primaryDisabled={!canWrite || !option || keyMissing}
        busy={busy}
      />
    </form>
  );
}

/* ------------------------------------------------------------------------ */
/* Tools                                                                     */
/* ------------------------------------------------------------------------ */

type ToolDraft = { provider: string; key: string };

function ToolsStep({ status, canWrite, onNext, onBack, tools }: StepProps & { tools: ToolOption[] }) {
  const { apply } = useSetup();
  const active = status.active?.functions ?? {};
  const initial = useMemo(() => {
    const drafts: Record<string, ToolDraft> = {};
    for (const tool of tools) {
      const current = tool.providers.find((p) => p.id === active[tool.id]);
      drafts[tool.id] = { provider: (current ?? tool.providers[0])?.id ?? "", key: "" };
    }
    return drafts;
    // Computed once per catalog: later status refreshes must not reset the form.
  }, [tools]);
  const [drafts, setDrafts] = useState<Record<string, ToolDraft>>(initial);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [rowError, setRowError] = useState<{ tool: string; message: string } | null>(null);

  const update = (toolId: string, patch: Partial<ToolDraft>) => {
    setDrafts((prev) => ({ ...prev, [toolId]: { ...prev[toolId], ...patch } }));
    setRowError(null);
  };

  // Rows the user actually changed: a key typed in, or another provider picked.
  const pending = tools.filter((tool) => {
    const d = drafts[tool.id];
    if (!d) return false;
    const changedProvider = tool.id !== "classifier" && d.provider !== (initial[tool.id]?.provider ?? "");
    return Boolean(d.key.trim()) || changedProvider;
  });

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!pending.length) {
      onNext();
      return;
    }
    if (!canWrite) return;
    for (const tool of pending) {
      const d = drafts[tool.id];
      const provider = tool.providers.find((p) => p.id === d.provider);
      if (provider?.needs_key && !provider.configured && !d.key.trim()) {
        setRowError({ tool: tool.id, message: `Add a ${provider.name} key for ${tool.name.toLowerCase()}, or pick a provider whose key is saved.` });
        return;
      }
    }
    setBusy(true);
    setError("");
    let latest: SetupStatus | undefined;
    try {
      for (const tool of pending) {
        const d = drafts[tool.id];
        latest = await setupApi.provider({
          category: tool.id === "classifier" ? "classifier" : "function",
          function: tool.id,
          provider_id: d.provider,
          key: d.key.trim() || undefined,
        });
      }
      onNext(latest);
    } catch (err) {
      if (latest) apply(latest);
      setError(friendlyMessage(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <form onSubmit={submit} noValidate>
      {error ? <AlertBox tone="error">{error}</AlertBox> : null}
      <div className="flex flex-col gap-3">
        {tools.map((tool) => {
          const d = drafts[tool.id] ?? { provider: "", key: "" };
          const provider = tool.providers.find((p) => p.id === d.provider) ?? tool.providers[0];
          return (
            <ToolRow
              key={tool.id}
              tool={tool}
              provider={provider}
              draft={d}
              disabled={busy}
              error={rowError?.tool === tool.id ? rowError.message : ""}
              onProvider={(id) => update(tool.id, { provider: id, key: "" })}
              onKey={(value) => update(tool.id, { key: value })}
            />
          );
        })}
      </div>
      <StepActions
        onBack={onBack}
        onSkip={() => onNext()}
        primaryLabel={pending.length ? "Save & continue" : "Continue"}
        primaryDisabled={!canWrite && pending.length > 0}
        busy={busy}
      />
    </form>
  );
}

function ToolRow({
  tool,
  provider,
  draft,
  disabled,
  error,
  onProvider,
  onKey,
}: {
  tool: ToolOption;
  provider: ProviderOption | undefined;
  draft: ToolDraft;
  disabled: boolean;
  error: string;
  onProvider: (id: string) => void;
  onKey: (value: string) => void;
}) {
  const selectId = useFieldId(`tool-${tool.id}`);
  const ready = Boolean(provider && (!provider.needs_key || provider.configured));
  return (
    <section className="rounded-2xl border border-white/[0.08] bg-white/[0.015] p-4" aria-labelledby={`${selectId}-title`}>
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <h2 id={`${selectId}-title`} className="text-[14px] font-medium text-[var(--shadow-text)]">
            {tool.name}
          </h2>
          <p className="mt-0.5 text-[12.5px] leading-snug text-[var(--shadow-muted)]">{tool.description}</p>
        </div>
        {ready ? <Badge tone="ok">Ready</Badge> : <Badge>Optional</Badge>}
      </div>
      <div className="mt-3.5 flex flex-col gap-3.5">
        {tool.providers.length > 1 ? (
          <Field label="Provider" htmlFor={selectId}>
            <select
              id={selectId}
              value={draft.provider}
              onChange={(e) => onProvider(e.target.value)}
              disabled={disabled}
              className="auth-input h-11 w-full cursor-pointer rounded-xl border border-[rgba(255,255,255,0.10)] bg-[#070b12] px-3 text-[14px] text-[var(--shadow-text)] outline-none transition-[border-color,box-shadow] hover:border-[rgba(255,255,255,0.18)] focus:border-[var(--shadow-cyan)] focus:shadow-[0_0_0_3px_rgba(56,225,255,0.16)]"
            >
              {tool.providers.map((p) => (
                <option key={p.id} value={p.id} className="bg-[#070b12]">
                  {p.name}
                  {p.needs_key && p.configured ? " · key saved" : ""}
                </option>
              ))}
            </select>
          </Field>
        ) : null}
        {provider?.needs_key ? <KeyField option={provider} value={draft.key} onChange={onKey} disabled={disabled} /> : null}
        {error ? (
          <p role="alert" className="text-[12px] leading-snug text-[var(--shadow-danger)]">
            {error}
          </p>
        ) : null}
      </div>
    </section>
  );
}

/* ------------------------------------------------------------------------ */
/* Sign-in (Supabase)                                                        */
/* ------------------------------------------------------------------------ */

function SupabaseStep({ status, canWrite, onBack }: StepProps) {
  const { apply } = useSetup();
  const [url, setUrl] = useState(status.supabase?.url ?? "");
  const [key, setKey] = useState(status.supabase?.publishable_key ?? "");
  const [busy, setBusy] = useState<"save" | "skip" | null>(null);
  const [error, setError] = useState("");
  const [confirmSkip, setConfirmSkip] = useState(false);
  const urlId = useFieldId("supabase-url");
  const keyId = useFieldId("supabase-key");
  const connected = Boolean(status.supabase);

  const save = async (e: FormEvent) => {
    e.preventDefault();
    if (!canWrite) return;
    setBusy("save");
    setError("");
    try {
      await setupApi.saveSupabase(url.trim(), key.trim());
      storeStep(SUPABASE_STEP);
      // Full reload: a new Supabase client, and the server's security policy
      // must allow the project before the browser talks to it.
      window.location.assign("/setup");
    } catch (err) {
      setError(friendlyMessage(err));
      setBusy(null);
    }
  };

  const skip = async () => {
    if (!canWrite) return;
    if (connected && !confirmSkip) {
      setConfirmSkip(true);
      return;
    }
    setBusy("skip");
    setError("");
    try {
      apply(await setupApi.skipSupabase());
    } catch (err) {
      setError(friendlyMessage(err));
      setBusy(null);
    }
  };

  return (
    <form onSubmit={save} noValidate>
      {error ? <AlertBox tone="error">{error}</AlertBox> : null}
      {confirmSkip ? (
        <AlertBox tone="info" title="Use Shadow without accounts?">
          This disconnects Supabase. Shadow then runs in local mode: this browser is paired when setup finishes, and other
          browsers need the local access token. Select “Use without accounts” again to confirm.
        </AlertBox>
      ) : null}
      <div className="flex flex-col gap-4">
        <Field
          label="Project URL"
          htmlFor={urlId}
          status={connected ? <Badge tone="ok">Connected</Badge> : null}
          hint="Supabase dashboard → your project → Project Settings → Data API."
        >
          <TextInput
            id={urlId}
            value={url}
            onChange={(e) => setUrl(e.target.value)}
            placeholder="https://your-project.supabase.co"
            inputMode="url"
            autoComplete="off"
            spellCheck={false}
            maxLength={300}
            disabled={busy !== null}
          />
        </Field>
        <Field
          label="Publishable key"
          htmlFor={keyId}
          hint={
            <>
              Project Settings → API Keys → the <span className="text-[#cbd5e1]">publishable</span> key (sb_publishable_…). It is
              public by design. Never paste the secret key.
            </>
          }
        >
          <TextInput
            id={keyId}
            value={key}
            onChange={(e) => setKey(e.target.value)}
            placeholder="sb_publishable_…"
            autoComplete="off"
            spellCheck={false}
            maxLength={4096}
            className="font-mono text-[13px]"
            disabled={busy !== null}
          />
        </Field>
      </div>
      <StepActions
        onBack={onBack}
        onSkip={() => void skip()}
        skipLabel="Use without accounts"
        skipDisabled={!canWrite}
        primaryLabel={connected ? "Verify & continue" : "Connect & continue"}
        primaryDisabled={!canWrite || !url.trim() || !key.trim()}
        busy={busy !== null}
      />
    </form>
  );
}
