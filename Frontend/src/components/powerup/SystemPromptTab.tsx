import { useEffect, useState } from "react";
import { friendlyMessage } from "../../lib/errors";
import { powerupApi } from "../../setup/setupApi";

const MAX_CHARS = 20000;

/** Power Up → System prompt: Shadow's persona (SYSTEM_PROMPT in .env.local, server side). */
export function SystemPromptTab({ onSaved }: { onSaved?: (chars: number) => void }) {
  const [saved, setSaved] = useState("");
  const [text, setText] = useState("");
  const [busy, setBusy] = useState<"load" | "save" | null>("load");
  const [message, setMessage] = useState<{ ok: boolean; text: string } | null>(null);

  useEffect(() => {
    let active = true;
    powerupApi
      .getSystemPrompt()
      .then((res) => {
        if (!active) return;
        setSaved(res.text);
        setText(res.text);
      })
      .catch((err) => active && setMessage({ ok: false, text: friendlyMessage(err) }))
      .finally(() => active && setBusy(null));
    return () => {
      active = false;
    };
  }, []);

  const dirty = text.trim() !== saved.trim();

  const save = async () => {
    setBusy("save");
    setMessage(null);
    try {
      const res = await powerupApi.saveSystemPrompt(text);
      setSaved(res.text);
      setText(res.text);
      onSaved?.(res.chars);
      setMessage({ ok: true, text: `Saved (${res.chars.toLocaleString()} characters). Shadow uses it from the next message.` });
    } catch (err) {
      setMessage({ ok: false, text: friendlyMessage(err) });
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className="flex h-full min-h-[320px] flex-col gap-2.5 rounded-xl border border-[rgba(56,189,248,0.16)] bg-[#0c1320] p-3">
      <div className="flex items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <span className={`size-2 rounded-full ${saved ? "bg-[#22c55e]" : "bg-[#eab308]"}`} />
          <span className="font-mono text-xs font-bold uppercase tracking-wider text-[#f0f6fc]">System prompt</span>
        </div>
        <span className={`font-mono text-[10px] ${text.length > MAX_CHARS ? "text-[#ef4444]" : "text-[#5d6f80]"}`}>
          {text.length.toLocaleString()} / {MAX_CHARS.toLocaleString()}
        </span>
      </div>
      <p className="text-[11px] leading-relaxed text-[#718498]">
        Shadow's persona and rules, stored on the server in <code className="text-[#38e1ff]">.env.local</code> as SYSTEM_PROMPT.{" "}
        <code className="text-[#38e1ff]">{"{{username}}"}</code> becomes the user's name.
      </p>
      <textarea
        value={text}
        onChange={(e) => setText(e.target.value)}
        maxLength={MAX_CHARS}
        spellCheck={false}
        disabled={busy !== null}
        aria-label="System prompt"
        placeholder={busy === "load" ? "Loading…" : "Paste Shadow's system prompt"}
        className="min-h-[220px] flex-1 resize-y rounded-lg border border-[rgba(255,255,255,0.08)] bg-[#070b12] px-2.5 py-2 text-[12px] leading-relaxed text-[#e8f1f7] placeholder:text-[#425466] focus:border-[#38e1ff] focus:outline-none disabled:opacity-60"
      />
      {message ? (
        <div className={`rounded-lg border px-2.5 py-1.5 text-[11px] ${message.ok ? "border-[rgba(34,197,94,0.4)] bg-[rgba(34,197,94,0.1)] text-[#22c55e]" : "border-[rgba(239,68,68,0.4)] bg-[rgba(239,68,68,0.1)] text-[#ef4444]"}`} role={message.ok ? "status" : "alert"}>
          {message.text}
        </div>
      ) : null}
      <div className="flex items-center gap-2">
        <button
          type="button"
          onClick={() => void save()}
          disabled={busy !== null || !dirty || !text.trim()}
          className="rounded-lg border border-[rgba(56,225,255,0.3)] bg-[#142338] px-3 py-1.5 font-mono text-[10.5px] font-bold uppercase text-[#38e1ff] hover:bg-[#1c304d] cursor-pointer disabled:cursor-not-allowed disabled:opacity-40"
        >
          {busy === "save" ? "Saving…" : "Save prompt"}
        </button>
        {dirty && saved ? (
          <button type="button" onClick={() => setText(saved)} disabled={busy !== null} className="rounded-lg px-3 py-1.5 font-mono text-[10.5px] uppercase text-[#8ea3b5] hover:text-white cursor-pointer">
            Revert
          </button>
        ) : null}
      </div>
    </div>
  );
}
