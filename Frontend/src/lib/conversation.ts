/**
 * Stable per-tab conversation id.
 *
 * The dashboard mints a new session_id per message; the backend's
 * confirmation gate ("delete that folder?" → "yes") needs an id that
 * survives from the question to the answer, so it keys on this one.
 * sessionStorage keeps it per tab and drops it when the tab closes.
 */
export function getConversationId(): string {
  const KEY = "shadow.conversation_id";
  try {
    let id = sessionStorage.getItem(KEY);
    if (!id) {
      id = `conv-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
      sessionStorage.setItem(KEY, id);
    }
    return id;
  } catch {
    return "conv-volatile";
  }
}
