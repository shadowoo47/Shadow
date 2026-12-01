import { useEffect, useState } from "react";
import { setLocalToken } from "../../auth";
import { useAuth } from "../../auth/AuthProvider";
import { friendlyMessage } from "../../lib/errors";
import { supabase } from "../../lib/supabase";
import { powerupApi, type PowerUpSupabase } from "../../setup/setupApi";

const input =
  "w-full rounded-lg border border-[rgba(255,255,255,0.08)] bg-[#070b12] px-2.5 py-1.5 font-mono text-xs text-[#e8f1f7] placeholder:text-[#425466] focus:border-[#38e1ff] focus:outline-none disabled:opacity-50";
const label = "mb-1 block font-mono text-[10px] uppercase tracking-wider text-[#8ea3b5]";

/**
 * Power Up → Sign-in: the Supabase project behind accounts, or local mode
 * (no accounts, paired browsers). Values are public (URL + publishable key)
 * and saved on the server in .env.local.
 */
export function SignInTab() {
  const auth = useAuth();
  const [data, setData] = useState<PowerUpSupabase | null>(null);
  const [url, setUrl] = useState("");
  const [key, setKey] = useState("");
  const [busy, setBusy] = useState<"load" | "save" | "disable" | null>("load");
  const [message, setMessage] = useState<{ ok: boolean; text: string } | null>(null);
  const [confirmDisable, setConfirmDisable] = useState(false);

  useEffect(() => {
    let active = true;
    powerupApi
      .getSupabase()
      .then((res) => {
        if (!active) return;
        setData(res);
        setUrl(res.url);
        setKey(res.publishable_key);
      })
      .catch((err) => active && setMessage({ ok: false, text: friendlyMessage(err) }))
      .finally(() => active && setBusy(null));
    return () => {
      active = false;
    };
  }, []);

  const unchanged = Boolean(data?.configured && url.trim() === data.url && key.trim() === data.publishable_key);

  const save = async () => {
    setBusy("save");
    setMessage(null);
    try {
      const res = await powerupApi.saveSupabase(url.trim(), key.trim());
      if (unchanged) {
        setData(res);
        setMessage({ ok: true, text: "Verified: Supabase answered with this URL and key." });
        setBusy(null);
        return;
      }
      // New project (or accounts switched on): reload and sign in to it.
      setMessage({ ok: true, text: "Connected. Reloading so you can sign in…" });
      if (supabase) await supabase.auth.signOut({ scope: "local" }).catch(() => {});
      window.setTimeout(() => window.location.assign("/"), 700);
    } catch (err) {
      setMessage({ ok: false, text: friendlyMessage(err) });
      setBusy(null);
    }
  };

  const disable = async () => {
    if (!confirmDisable) {
      setConfirmDisable(true);
      return;
    }
    setBusy("disable");
    setMessage(null);
    try {
      const res = await powerupApi.disableSupabase();
      // Stay signed in on this browser: local mode uses the local access token.
      if (res.local_token) setLocalToken(res.local_token);
      if (supabase) await supabase.auth.signOut({ scope: "local" }).catch(() => {});
      setMessage({ ok: true, text: "Accounts turned off. Reloading in local mode…" });
      window.setTimeout(() => window.location.assign("/"), 700);
    } catch (err) {
      setMessage({ ok: false, text: friendlyMessage(err) });
      setBusy(null);
    }
  };

  const local = (data?.auth_mode ?? auth.mode) === "local";

  return (
    <div className="space-y-3 rounded-xl border border-[rgba(56,189,248,0.16)] bg-[#0c1320] p-3">
      <div className="flex items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <span className={`size-2 rounded-full ${local ? "bg-[#eab308]" : "bg-[#22c55e]"}`} />
          <span className="font-mono text-xs font-bold uppercase tracking-wider text-[#f0f6fc]">Sign-in</span>
          <span className="rounded border border-[rgba(56,225,255,0.4)] bg-[rgba(56,225,255,0.08)] px-1.5 font-mono text-[9px] uppercase tracking-wider text-[#38e1ff]">
            {local ? "Local mode · no accounts" : "Supabase accounts"}
          </span>
        </div>
      </div>
      <p className="text-[11px] leading-relaxed text-[#718498]">
        {local
          ? "Shadow runs without accounts: browsers are paired with the local access token (.runtime/api_token). Connect a Supabase project to add email, Google, GitHub and Discord sign-in."
          : "Accounts come from your Supabase project. Changing the project signs everyone out; turning accounts off switches Shadow to local mode."}
      </p>

      <label className="block">
        <span className={label}>Project URL (VITE_SUPABASE_URL)</span>
        <input className={input} value={url} onChange={(e) => setUrl(e.target.value)} placeholder="https://your-project.supabase.co" autoComplete="off" spellCheck={false} maxLength={300} disabled={busy !== null} />
      </label>
      <label className="block">
        <span className={label}>Publishable key (VITE_SUPABASE_PUBLISHABLE_KEY)</span>
        <input className={input} value={key} onChange={(e) => setKey(e.target.value)} placeholder="sb_publishable_…" autoComplete="off" spellCheck={false} maxLength={4096} disabled={busy !== null} />
        <span className="mt-1 block text-[10px] text-[#5d6f80]">Public by design. Never paste the secret or service-role key.</span>
      </label>

      {message ? (
        <div className={`rounded-lg border px-2.5 py-1.5 text-[11px] ${message.ok ? "border-[rgba(34,197,94,0.4)] bg-[rgba(34,197,94,0.1)] text-[#22c55e]" : "border-[rgba(239,68,68,0.4)] bg-[rgba(239,68,68,0.1)] text-[#ef4444]"}`} role={message.ok ? "status" : "alert"}>
          {message.text}
        </div>
      ) : null}
      {confirmDisable ? (
        <div className="rounded-lg border border-[rgba(234,179,8,0.4)] bg-[rgba(234,179,8,0.08)] px-2.5 py-1.5 text-[11px] text-[#eab308]">
          Turn off accounts? Everyone is signed out; this browser stays in through the local access token. Select the button again to confirm.
        </div>
      ) : null}

      <div className="flex flex-wrap items-center gap-2">
        <button
          type="button"
          onClick={() => void save()}
          disabled={busy !== null || !url.trim() || !key.trim()}
          className="rounded-lg border border-[rgba(56,225,255,0.3)] bg-[#142338] px-3 py-1.5 font-mono text-[10.5px] font-bold uppercase text-[#38e1ff] hover:bg-[#1c304d] cursor-pointer disabled:cursor-not-allowed disabled:opacity-40"
        >
          {busy === "save" ? "Verifying…" : unchanged ? "Verify" : local ? "Connect Supabase" : "Verify & save"}
        </button>
        {!local ? (
          <button
            type="button"
            onClick={() => void disable()}
            disabled={busy !== null}
            className="rounded-lg border border-[rgba(239,68,68,0.35)] px-3 py-1.5 font-mono text-[10.5px] font-bold uppercase text-[#f87171] hover:bg-[rgba(239,68,68,0.1)] cursor-pointer disabled:cursor-not-allowed disabled:opacity-40"
          >
            {busy === "disable" ? "Turning off…" : confirmDisable ? "Confirm: turn off accounts" : "Turn off accounts"}
          </button>
        ) : null}
      </div>
    </div>
  );
}
