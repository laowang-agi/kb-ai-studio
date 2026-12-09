import { describe, expect, it } from 'vitest'

import {
  MOBILE_RECOVERY_CONTEXT_VERSION,
  clearFeature,
  clearUser,
  listUser,
  read,
  write,
  type MobileRecoveryContext,
} from './mobileRecoveryContext'

class MemoryStorage implements Storage {
  private readonly values = new Map<string, string>()

  get length() {
    return this.values.size
  }

  clear(): void {
    this.values.clear()
  }

  getItem(key: string): string | null {
    return this.values.get(key) ?? null
  }

  key(index: number): string | null {
    return Array.from(this.values.keys())[index] ?? null
  }

  removeItem(key: string): void {
    this.values.delete(key)
  }

  setItem(key: string, value: string): void {
    this.values.set(key, String(value))
  }
}

class ThrowingStorage implements Storage {
  get length(): number {
    throw new Error('storage unavailable')
  }

  clear(): void {
    throw new Error('storage unavailable')
  }

  getItem(): string | null {
    throw new Error('storage unavailable')
  }

  key(): string | null {
    throw new Error('storage unavailable')
  }

  removeItem(): void {
    throw new Error('storage unavailable')
  }

  setItem(): void {
    throw new Error('storage unavailable')
  }
}

function recoveryContext(
  overrides: Partial<MobileRecoveryContext> = {},
): MobileRecoveryContext {
  return {
    version: MOBILE_RECOVERY_CONTEXT_VERSION,
    user_id: 'user-a',
    feature: 'voice',
    phase: 'processing',
    task_id: 'task-1',
    updated_at: '2026-07-24T12:30:00.000Z',
    ...overrides,
  }
}

describe('mobileRecoveryContext', () => {
  it('writes only the recovery pointer fields and reads the same context', () => {
    const storage = new MemoryStorage()
    const context = recoveryContext({
      draft_id: 'draft-1',
      project_name: 'project-1',
      step_key: 'voice-upload',
    })

    expect(write(context, storage)).toBe(true)
    expect(read('user-a', 'voice', storage)).toEqual(context)

    const key = storage.key(0)
    expect(key).not.toBeNull()
    expect(JSON.parse(storage.getItem(key as string) as string)).toEqual(context)
  })

  it('uses an encoded, stable key for arbitrary Unicode user ids', () => {
    const storage = new MemoryStorage()
    const userId = "user:/?#[]@!$&'()*+,;=%中文"

    expect(write(recoveryContext({ user_id: userId }), storage)).toBe(true)
    expect(storage.key(0)).toBe(
      'kb-ai:mobile-recovery:v1:user%3A%2F%3F%23%5B%5D%40%21%24%26%27%28%29%2A%2B%2C%3B%3D%25%E4%B8%AD%E6%96%87:voice',
    )
    expect(read(userId, 'voice', storage)?.user_id).toBe(userId)
  })

  it('partitions pointers by both user and feature', () => {
    const storage = new MemoryStorage()
    write(recoveryContext({ user_id: 'user-a', feature: 'voice', task_id: 'voice-a' }), storage)
    write(recoveryContext({ user_id: 'user-a', feature: 'avatar_single', task_id: 'avatar-a' }), storage)
    write(recoveryContext({ user_id: 'user-b', feature: 'voice', task_id: 'voice-b' }), storage)

    expect(listUser('user-a', storage).map((item) => item.task_id)).toEqual([
      'avatar-a',
      'voice-a',
    ])
    expect(listUser('user-b', storage).map((item) => item.task_id)).toEqual(['voice-b'])
    expect(read('user-a', 'voice', storage)?.task_id).toBe('voice-a')
    expect(read('user-b', 'voice', storage)?.task_id).toBe('voice-b')
  })

  it('supports AI-template parsing tasks as user-scoped recovery pointers', () => {
    const storage = new MemoryStorage()
    const style = recoveryContext({
      feature: 'style_template',
      task_id: 'style-task',
      draft_id: 'style-a',
    })
    const benchmark = recoveryContext({
      feature: 'benchmark_template',
      task_id: 'benchmark-task',
      draft_id: 'new',
    })

    expect(write(style, storage)).toBe(true)
    expect(write(benchmark, storage)).toBe(true)
    expect(read('user-a', 'style_template', storage)).toEqual(style)
    expect(read('user-a', 'benchmark_template', storage)).toEqual(benchmark)
  })

  it('clears one feature without touching another feature or user', () => {
    const storage = new MemoryStorage()
    write(recoveryContext({ user_id: 'user-a', feature: 'voice' }), storage)
    write(recoveryContext({ user_id: 'user-a', feature: 'emotion' }), storage)
    write(recoveryContext({ user_id: 'user-b', feature: 'voice' }), storage)

    clearFeature('user-a', 'voice', storage)

    expect(read('user-a', 'voice', storage)).toBeNull()
    expect(read('user-a', 'emotion', storage)).not.toBeNull()
    expect(read('user-b', 'voice', storage)).not.toBeNull()
  })

  it('clears every feature for one user without crossing users', () => {
    const storage = new MemoryStorage()
    write(recoveryContext({ user_id: 'user-a', feature: 'voice' }), storage)
    write(recoveryContext({ user_id: 'user-a', feature: 'material' }), storage)
    write(recoveryContext({ user_id: 'user-b', feature: 'voice' }), storage)

    clearUser('user-a', storage)

    expect(listUser('user-a', storage)).toEqual([])
    expect(listUser('user-b', storage)).toHaveLength(1)
  })

  it.each([
    ['damaged JSON', '{broken'],
    ['an old version', JSON.stringify({ ...recoveryContext(), version: 0 })],
    ['another user payload', JSON.stringify(recoveryContext({ user_id: 'user-b' }))],
    ['another feature payload', JSON.stringify(recoveryContext({ feature: 'emotion' }))],
  ])('ignores and removes %s', (_label, raw) => {
    const storage = new MemoryStorage()
    write(recoveryContext(), storage)
    const key = storage.key(0) as string
    storage.setItem(key, raw)

    expect(read('user-a', 'voice', storage)).toBeNull()
    expect(storage.getItem(key)).toBeNull()
  })

  it.each(['password', 'activation_code', 'api_key', 'file', 'raw_input'])(
    'rejects the forbidden extra field %s instead of persisting it',
    (field) => {
      const storage = new MemoryStorage()
      const unsafe = {
        ...recoveryContext(),
        [field]: field === 'file' ? { name: 'raw-voice.wav' } : 'secret-or-raw-value',
      } as MobileRecoveryContext

      expect(write(unsafe, storage)).toBe(false)
      expect(storage.length).toBe(0)
    },
  )

  it('rejects invalid versions, features, phases, dates and optional ids', () => {
    const invalidContexts = [
      { ...recoveryContext(), version: 2 },
      { ...recoveryContext(), feature: 'unknown' },
      { ...recoveryContext(), phase: 'uploading' },
      { ...recoveryContext(), updated_at: 'not-a-date' },
      { ...recoveryContext(), task_id: '' },
    ] as MobileRecoveryContext[]

    invalidContexts.forEach((context) => {
      const storage = new MemoryStorage()
      expect(write(context, storage)).toBe(false)
      expect(storage.length).toBe(0)
    })
  })

  it('treats unavailable storage as best-effort without throwing', () => {
    const storage = new ThrowingStorage()

    expect(write(recoveryContext(), storage)).toBe(false)
    expect(read('user-a', 'voice', storage)).toBeNull()
    expect(listUser('user-a', storage)).toEqual([])
    expect(() => clearFeature('user-a', 'voice', storage)).not.toThrow()
    expect(() => clearUser('user-a', storage)).not.toThrow()
  })
})
