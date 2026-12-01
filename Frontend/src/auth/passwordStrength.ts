/** Lightweight password strength estimate for the sign-up meter. */

export type Strength = { score: 0 | 1 | 2 | 3 | 4; label: string; hints: string[] };

const COMMON = /^(password|qwerty|letmein|welcome|admin|iloveyou|shadow|123456|abc123|111111)/i;

export const PASSWORD_MIN = 8;

export function passwordStrength(password: string): Strength {
  const hints: string[] = [];
  if (!password) return { score: 0, label: "", hints: [`Use at least ${PASSWORD_MIN} characters.`] };
  let points = 0;
  if (password.length >= PASSWORD_MIN) points++;
  else hints.push(`Use at least ${PASSWORD_MIN} characters.`);
  if (password.length >= 12) points++;
  const classes = [/[a-z]/, /[A-Z]/, /\d/, /[^A-Za-z0-9]/].filter((re) => re.test(password)).length;
  if (classes >= 3) points++;
  else hints.push("Mix upper- and lower-case letters, numbers and symbols.");
  if (classes === 4 && password.length >= 10) points++;
  if (COMMON.test(password) || /(.)\1{3,}/.test(password)) {
    points = Math.min(points, 1);
    hints.push("Avoid common words and repeated characters.");
  }
  const score = Math.max(0, Math.min(4, points)) as Strength["score"];
  const label = ["Too weak", "Weak", "Fair", "Good", "Strong"][score];
  return { score, label, hints };
}

/** Minimum accepted at sign-up and reset: 8+ chars and at least "Fair". */
export function passwordAcceptable(password: string): boolean {
  return password.length >= PASSWORD_MIN && passwordStrength(password).score >= 2;
}
