/** Setup step bookkeeping shared by the setup screens. */

/** Progress labels shared by every setup screen. */
export const SETUP_STEPS = ["Brain", "Voice", "Hearing", "Tools", "Sign-in", "Personality"];
export const SUPABASE_STEP = 4;
export const PERSONA_STEP = 5;

const STEP_KEY = "shadow.setup.step";

/** The wizard step to return to after a reload (kept for this tab only). */
export function storedStep(): number {
  try {
    const n = Number(sessionStorage.getItem(STEP_KEY));
    return Number.isInteger(n) && n >= 0 && n <= SUPABASE_STEP ? n : 0;
  } catch {
    return 0;
  }
}

export function storeStep(step: number): void {
  try {
    sessionStorage.setItem(STEP_KEY, String(step));
  } catch {
    /* storage unavailable */
  }
}
