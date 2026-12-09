export const MOBILE_CREATION_EDITOR_HISTORY_KEY = 'mobileCreationEditorEntry'

export type MobileCreationEditorHistoryEntry = {
  projectName: string
  step: number
}

export function buildMobileCreationEditorHistoryState(
  currentState: unknown,
  entry: MobileCreationEditorHistoryEntry,
): Record<string, unknown> {
  const base = (
    currentState
    && typeof currentState === 'object'
    && !Array.isArray(currentState)
  )
    ? currentState as Record<string, unknown>
    : {}

  return {
    ...base,
    [MOBILE_CREATION_EDITOR_HISTORY_KEY]: entry,
  }
}

export function clearMobileCreationEditorHistoryState(
  currentState: unknown,
): Record<string, unknown> {
  if (
    !currentState
    || typeof currentState !== 'object'
    || Array.isArray(currentState)
  ) {
    return {}
  }
  const next = { ...currentState as Record<string, unknown> }
  delete next[MOBILE_CREATION_EDITOR_HISTORY_KEY]
  return next
}

export function isMobileCreationEditorHistoryEntry(
  state: unknown,
  entry: MobileCreationEditorHistoryEntry,
): boolean {
  if (!state || typeof state !== 'object' || Array.isArray(state)) return false
  const candidate = (state as Record<string, unknown>)[
    MOBILE_CREATION_EDITOR_HISTORY_KEY
  ]
  if (!candidate || typeof candidate !== 'object' || Array.isArray(candidate)) {
    return false
  }
  const record = candidate as Record<string, unknown>
  return (
    record.projectName === entry.projectName
    && record.step === entry.step
  )
}
