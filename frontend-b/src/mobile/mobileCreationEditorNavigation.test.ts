import { describe, expect, it } from 'vitest'

import {
  MOBILE_CREATION_EDITOR_HISTORY_KEY,
  buildMobileCreationEditorHistoryState,
  clearMobileCreationEditorHistoryState,
  isMobileCreationEditorHistoryEntry,
} from './mobileCreationEditorNavigation'

describe('mobile creation editor history policy', () => {
  const entry = { projectName: 'demo', step: 3 }

  it('adds an editor marker without discarding existing route state', () => {
    expect(buildMobileCreationEditorHistoryState({ returnTo: '/home' }, entry))
      .toEqual({
        returnTo: '/home',
        [MOBILE_CREATION_EDITOR_HISTORY_KEY]: entry,
      })
  })

  it('only pops history for the exact editor entry opened by the studio', () => {
    const state = buildMobileCreationEditorHistoryState(null, entry)
    expect(isMobileCreationEditorHistoryEntry(state, entry)).toBe(true)
    expect(isMobileCreationEditorHistoryEntry(state, {
      projectName: 'other',
      step: 3,
    })).toBe(false)
    expect(isMobileCreationEditorHistoryEntry(state, {
      projectName: 'demo',
      step: 4,
    })).toBe(false)
  })

  it('fails closed for direct deep links and malformed state', () => {
    expect(isMobileCreationEditorHistoryEntry(null, entry)).toBe(false)
    expect(isMobileCreationEditorHistoryEntry({
      [MOBILE_CREATION_EDITOR_HISTORY_KEY]: true,
    }, entry)).toBe(false)
  })

  it('removes an old editor marker when creation opens a different project', () => {
    expect(clearMobileCreationEditorHistoryState({
      returnTo: '/home',
      [MOBILE_CREATION_EDITOR_HISTORY_KEY]: entry,
    })).toEqual({ returnTo: '/home' })
    expect(clearMobileCreationEditorHistoryState(null)).toEqual({})
  })
})
