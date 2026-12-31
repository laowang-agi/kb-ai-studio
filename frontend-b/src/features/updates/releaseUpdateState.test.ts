import { beforeEach, describe, expect, it, vi } from 'vitest'

import {
  postponeUpdateKey,
  readPostponedUpdateKey,
} from './releaseUpdateState'

function memoryStorage() {
  const values = new Map<string, string>()
  return {
    getItem: (key: string) => values.get(key) ?? null,
    setItem: (key: string, value: string) => values.set(key, String(value)),
    removeItem: (key: string) => values.delete(key),
    clear: () => values.clear(),
    key: (index: number) => Array.from(values.keys())[index] ?? null,
    get length() { return values.size },
  }
}

describe('postponed product update persistence', () => {
  beforeEach(() => {
    vi.stubGlobal('localStorage', memoryStorage())
  })

  it('survives a page reload for the same target version', () => {
    expect(postponeUpdateKey('desktop:2.0.0|product:2.0.0', 60_000, 1_000))
      .toBe('desktop:2.0.0|product:2.0.0')
    expect(readPostponedUpdateKey(30_000)).toBe('desktop:2.0.0|product:2.0.0')
  })

  it('expires after its TTL so the update is shown again', () => {
    postponeUpdateKey('desktop:2.0.0', 60_000, 1_000)
    expect(readPostponedUpdateKey(61_001)).toBe('')
    expect(readPostponedUpdateKey(61_002)).toBe('')
  })
})
