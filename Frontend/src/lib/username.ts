/** Username rules shared by sign-up, onboarding and the way Shadow speaks. */

export const USERNAME_MIN = 3;
export const USERNAME_MAX = 20;
export const USERNAME_RE = /^[A-Za-z0-9_]{3,20}$/;

export type UsernameProblem = "too_short" | "too_long" | "bad_chars" | null;

export function usernameProblem(value: string): UsernameProblem {
  const v = value.trim();
  if (v.length < USERNAME_MIN) return "too_short";
  if (v.length > USERNAME_MAX) return "too_long";
  if (!USERNAME_RE.test(v)) return "bad_chars";
  return null;
}

export const USERNAME_HINTS: Record<Exclude<UsernameProblem, null>, string> = {
  too_short: "Use at least 3 characters.",
  too_long: "Use 20 characters or fewer.",
  bad_chars: "Use only letters, numbers and underscores.",
};

const ADDRESS_RE = /(?<![A-Za-z'])(sir|Sir|SIR)(?=\s*(?:[.,!?;:\u2026)\]]|$))/g;

/**
 * Swap the butler's "sir" for the user's name in a canned line
 * ("One moment, sir." → "One moment, Tony."). Mirrors NLUI/app_config.address.
 */
export function addressAs(text: string, username: string): string {
  if (!text || !USERNAME_RE.test(username) || username.toLowerCase() === "sir") return text;
  return text.replace(ADDRESS_RE, (word) =>
    word[0] === word[0].toUpperCase() && username[0] === username[0].toLowerCase()
      ? username[0].toUpperCase() + username.slice(1)
      : username,
  );
}
