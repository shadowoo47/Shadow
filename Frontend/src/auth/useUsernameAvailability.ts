import { useEffect, useRef, useState } from "react";
import { toAppError } from "../lib/errors";
import { supabase } from "../lib/supabase";
import { usernameProblem, USERNAME_HINTS } from "../lib/username";

export type Availability =
  | { state: "idle" }
  | { state: "invalid"; message: string }
  | { state: "checking" }
  | { state: "available" }
  | { state: "taken" }
  | { state: "error"; message: string };

/**
 * Live username check: format first (instant), then a debounced call to the
 * `username_available` database function. Stale answers are ignored.
 */
export function useUsernameAvailability(value: string, delayMs = 400): Availability {
  const [result, setResult] = useState<Availability>({ state: "idle" });
  const latest = useRef(0);

  useEffect(() => {
    const candidate = value.trim();
    const request = ++latest.current;
    if (!candidate) {
      setResult({ state: "idle" });
      return;
    }
    const problem = usernameProblem(candidate);
    if (problem) {
      setResult({ state: "invalid", message: USERNAME_HINTS[problem] });
      return;
    }
    if (!supabase) {
      setResult({ state: "error", message: toAppError({ code: "auth_not_configured" }).message });
      return;
    }
    setResult({ state: "checking" });
    const timer = window.setTimeout(async () => {
      try {
        const { data, error } = await supabase!.rpc("username_available", { candidate });
        if (request !== latest.current) return;
        if (error) {
          setResult({ state: "error", message: toAppError(error, "profile").message });
          return;
        }
        setResult(data === true ? { state: "available" } : { state: "taken" });
      } catch (err) {
        if (request === latest.current) setResult({ state: "error", message: toAppError(err, "profile").message });
      }
    }, delayMs);
    return () => window.clearTimeout(timer);
  }, [value, delayMs]);

  return result;
}
