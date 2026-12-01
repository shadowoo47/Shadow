import { useCallback, useEffect, useState } from "react";
import { useNavigate } from "react-router";
import { AlertBox, AuthShell, PrimaryButton, SecondaryButton, Spinner, StepProgress } from "../auth/ui";
import { config } from "../lib/config";
import { friendlyMessage, toAppError } from "../lib/errors";
import { supabase } from "../lib/supabase";
import { Badge, CopyField, ExternalLink } from "./parts";
import { SETUP_STEPS, storeStep, SUPABASE_STEP } from "./steps";
import { setupApi } from "./setupApi";
import { useSetup } from "./SetupProvider";

type DbState = "checking" | "ready" | "missing" | "unknown";

/** Supabase is connected: create the first account (or log in), with a checklist. */
export default function AccountStep() {
  const { status, apply } = useSetup();
  const navigate = useNavigate();
  const [db, setDb] = useState<DbState>("checking");
  const [sqlState, setSqlState] = useState<"idle" | "copying" | "copied" | "error">("idle");
  const [sqlError, setSqlError] = useState("");
  const [leaving, setLeaving] = useState(false);

  const projectUrl = status.supabase?.url ?? "";
  const host = projectUrl.replace(/^https?:\/\//, "");
  const ref = /^([a-z0-9]+)\.supabase\.co$/i.exec(host)?.[1] ?? "";
  const dashboard = ref ? `https://supabase.com/dashboard/project/${ref}` : "";
  const origin = config.siteUrl;

  const checkDatabase = useCallback(async () => {
    if (!supabase) return;
    setDb("checking");
    const { error } = await supabase.rpc("username_available", { candidate: config.defaultUsername });
    if (!error) setDb("ready");
    else setDb(toAppError(error).code === "db_not_ready" ? "missing" : "unknown");
  }, []);

  useEffect(() => {
    void checkDatabase();
  }, [checkDatabase]);

  const copySql = async () => {
    setSqlState("copying");
    setSqlError("");
    try {
      const sql = await setupApi.supabaseSql();
      await navigator.clipboard.writeText(sql);
      setSqlState("copied");
      window.setTimeout(() => setSqlState("idle"), 2000);
    } catch (err) {
      setSqlState("error");
      setSqlError(err instanceof Error && err.name === "AppError" ? friendlyMessage(err) : "Copying was blocked. Open supabase/migrations/0001_profiles.sql in the project instead.");
    }
  };

  const chooseAnotherProject = async () => {
    setLeaving(true);
    try {
      apply(await setupApi.backToProviders());
      storeStep(SUPABASE_STEP);
    } catch {
      setLeaving(false);
    }
  };

  return (
    <AuthShell
      wide
      eyebrow={<StepProgress step={SUPABASE_STEP} labels={SETUP_STEPS} />}
      title="Create your Shadow account"
      subtitle={
        <>
          Sign-in is connected to <span className="font-mono text-[#cbd5e1]">{host}</span>. Create the first account, or log in
          if you already have one. The system prompt comes right after.
        </>
      }
      footer={
        <button type="button" onClick={() => void chooseAnotherProject()} disabled={leaving} className="cursor-pointer font-medium text-[var(--shadow-cyan)] underline-offset-4 hover:underline disabled:opacity-50">
          Use a different Supabase project
        </button>
      }
    >
      {db === "missing" ? (
        <AlertBox tone="info" title="Run the database SQL first">
          Sign-up checks usernames against your Supabase database, which isn't set up yet. Use “Copy SQL” below, run it in
          the Supabase SQL editor, then select “Check again”.
        </AlertBox>
      ) : null}
      <div className="grid gap-3 sm:grid-cols-2">
        <PrimaryButton type="button" onClick={() => navigate("/signup")} disabled={db === "missing" || db === "checking"}>
          Create account
        </PrimaryButton>
        <SecondaryButton type="button" onClick={() => navigate("/login")}>
          I have an account
        </SecondaryButton>
      </div>

      <div className="mt-7 rounded-2xl border border-white/[0.08] bg-white/[0.015]">
        <p className="border-b border-white/[0.06] px-4 py-3 font-mono text-[10.5px] uppercase tracking-[0.2em] text-[var(--shadow-subtle)]">
          Finish connecting Supabase
        </p>
        <ol className="flex flex-col divide-y divide-white/[0.06]">
          <li className="px-4 py-4">
            <div className="flex items-center justify-between gap-3">
              <p className="text-[13.5px] font-medium text-[var(--shadow-text)]">1 · Database tables</p>
              {db === "checking" ? (
                <span className="flex items-center gap-1.5 text-[12px] text-[var(--shadow-muted)]">
                  <Spinner className="size-3" /> Checking
                </span>
              ) : db === "ready" ? (
                <Badge tone="ok">Ready</Badge>
              ) : db === "missing" ? (
                <Badge tone="warn">Run the SQL</Badge>
              ) : (
                <Badge>Couldn't check</Badge>
              )}
            </div>
            {db !== "ready" ? (
              <div className="mt-2 text-[12.5px] leading-relaxed text-[var(--shadow-muted)]">
                <p>
                  Run the setup SQL once in the Supabase SQL editor. It creates the profiles table, the username check and the
                  sign-up trigger.
                </p>
                <div className="mt-3 flex flex-wrap items-center gap-x-4 gap-y-2">
                  <SecondaryButton type="button" onClick={() => void copySql()} loading={sqlState === "copying"} className="h-9 px-3.5 text-[13px]">
                    {sqlState === "copied" ? "SQL copied" : "Copy SQL"}
                  </SecondaryButton>
                  {dashboard ? <ExternalLink href={`${dashboard}/sql/new`}>Open SQL editor</ExternalLink> : null}
                  <button type="button" onClick={() => void checkDatabase()} className="cursor-pointer font-medium text-[var(--shadow-cyan)] underline-offset-4 hover:underline">
                    Check again
                  </button>
                </div>
                {sqlState === "error" ? <p className="mt-2 text-[12px] text-[var(--shadow-danger)]">{sqlError}</p> : null}
              </div>
            ) : null}
          </li>
          <li className="px-4 py-4">
            <p className="text-[13.5px] font-medium text-[var(--shadow-text)]">2 · Redirect URLs</p>
            <p className="mt-1 text-[12.5px] leading-relaxed text-[var(--shadow-muted)]">
              In Authentication → URL Configuration, set the Site URL and add both redirect URLs, so email links and social
              sign-in come back here.{" "}
              {dashboard ? <ExternalLink href={`${dashboard}/auth/url-configuration`}>Open URL settings</ExternalLink> : null}
            </p>
            <div className="mt-3 flex flex-col gap-2.5">
              <CopyField label="Site URL" value={origin} />
              <CopyField label="Redirect URL · sign-in" value={`${origin}/auth/callback`} />
              <CopyField label="Redirect URL · password reset" value={`${origin}/reset-password`} />
            </div>
          </li>
          <li className="px-4 py-4">
            <p className="text-[13.5px] font-medium text-[var(--shadow-text)]">3 · Google, GitHub and Discord (optional)</p>
            <p className="mt-1 text-[12.5px] leading-relaxed text-[var(--shadow-muted)]">
              Email sign-in works now. Each social button works once that provider is enabled in Authentication → Providers,
              using this callback URL in the provider's app settings.{" "}
              {dashboard ? <ExternalLink href={`${dashboard}/auth/providers`}>Open providers</ExternalLink> : null}
            </p>
            <div className="mt-3">
              <CopyField label="OAuth callback URL" value={`${projectUrl}/auth/v1/callback`} />
            </div>
          </li>
        </ol>
      </div>
    </AuthShell>
  );
}
