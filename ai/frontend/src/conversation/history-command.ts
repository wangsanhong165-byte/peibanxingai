export interface HistoryCommandEffect {
  activeUid: string
  clearMessages: boolean
  messages: unknown[] | null
  refreshHistories: boolean
}

/** Longest name a history may carry (mirrors the backend's 60-char cap). */
export const HISTORY_TITLE_MAX = 60

/**
 * Normalise a user-typed history name.
 *
 * Returns '' for "no name", which the panel treats as "fall back to the snippet" and the
 * backend treats as "clear the stored title" — so the same string drives both sides.
 */
export function normalizeHistoryTitle(raw: unknown): string {
  const collapsed = String(raw ?? '')
    .replace(/\s+/g, ' ')
    .trim()
  return collapsed.slice(0, HISTORY_TITLE_MAX)
}

export function resolveHistoryCommand(
  action: string,
  data: Record<string, unknown>,
): HistoryCommandEffect | null {
  if (action === 'load_history') {
    return {
      activeUid: String(data.history_uid ?? ''),
      clearMessages: false,
      messages: Array.isArray(data.messages) ? data.messages : [],
      refreshHistories: false,
    }
  }
  if (action === 'create_history') {
    return {
      activeUid: String(data.history_uid ?? ''),
      clearMessages: true,
      messages: null,
      refreshHistories: true,
    }
  }
  return null
}
