import { describe, expect, it } from 'vitest'

import {
  decideReleaseValidationStart,
  decideReleaseValidationTask,
  parsePendingReleaseValidation,
  serializePendingReleaseValidation,
  type PendingReleaseValidation,
} from './releaseValidationTaskState'

const pending: PendingReleaseValidation = {
  taskId: 'task-123',
  releaseId: 'release-456',
  startedAt: '2026-07-19T00:00:00.000Z',
}

describe('pending release validation persistence', () => {
  it('round-trips a valid task record', () => {
    expect(parsePendingReleaseValidation(
      serializePendingReleaseValidation(pending),
      Date.parse('2026-07-19T01:00:00.000Z'),
    )).toEqual(pending)
  })

  it('rejects malformed and expired records', () => {
    expect(parsePendingReleaseValidation('{bad-json')).toBeNull()
    expect(parsePendingReleaseValidation(
      serializePendingReleaseValidation(pending),
      Date.parse('2026-07-20T00:00:00.001Z'),
    )).toBeNull()
    expect(parsePendingReleaseValidation(
      serializePendingReleaseValidation(pending),
      Date.parse('2026-07-18T23:54:59.999Z'),
    )).toBeNull()
  })

  it('resumes the same release and blocks replacing another active record', () => {
    expect(decideReleaseValidationStart(pending, 'release-456')).toEqual({ kind: 'resume', pending })
    expect(decideReleaseValidationStart(pending, 'release-other')).toEqual({ kind: 'blocked', pending })
    expect(decideReleaseValidationStart(null, 'release-other')).toEqual({ kind: 'start' })
  })
})

describe('release validation task recovery decisions', () => {
  it('keeps polling queued and running tasks', () => {
    expect(decideReleaseValidationTask({ status: 'pending', result: null, error: null })).toEqual({ kind: 'pending' })
    expect(decideReleaseValidationTask({ status: 'running', result: null, error: null })).toEqual({ kind: 'pending' })
  })

  it('returns a completed result and rejects missing results', () => {
    const result = { id: 'release-456' }
    expect(decideReleaseValidationTask({ status: 'completed', result, error: null }))
      .toEqual({ kind: 'completed', result })
    expect(decideReleaseValidationTask({ status: 'completed', result: null, error: null }))
      .toEqual({ kind: 'failed', error: '发布校验任务已完成，但没有返回版本结果' })
  })

  it('preserves a terminal task error', () => {
    expect(decideReleaseValidationTask({ status: 'failed', result: null, error: '签名无效' }))
      .toEqual({ kind: 'failed', error: '签名无效' })
  })
})
