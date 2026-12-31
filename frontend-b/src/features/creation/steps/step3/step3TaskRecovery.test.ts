import { describe, expect, it } from 'vitest'
import type { TaskResult } from '../../../../api/tasks'
import {
  isActiveStep3Task,
  isActiveTask,
  isMetahumanTaskActiveConflict,
  selectStep3RecoveryTask,
} from './step3TaskRecovery'

function task(overrides: Partial<TaskResult<unknown>> = {}): TaskResult<unknown> {
  return {
    task_id: 'task-1',
    task_type: 'metahuman_generate',
    status: 'running',
    created_at: '2026-08-12T00:00:00Z',
    ...overrides,
  }
}

describe('step3 task recovery', () => {
  it('recovers an active metahuman task left by another tab', () => {
    expect(isActiveStep3Task(task({ step_key: 'step3_metahuman' }))).toBe(true)
    expect(isActiveStep3Task(task({ step_key: '', task_type: 'metahuman_video_generate', status: 'pending' }))).toBe(true)
  })

  it('does not mistake a terminal task for an active generation', () => {
    expect(isActiveTask(task({ status: 'failed' }))).toBe(false)
    expect(isActiveStep3Task(task({ status: 'completed' }))).toBe(false)
  })

  it('keeps another active workflow step separate from manual step3 generation', () => {
    const other = task({ task_type: 'subtitle_render', step_key: 'step5_subtitle', status: 'running' })
    expect(isActiveTask(other)).toBe(true)
    expect(isActiveStep3Task(other)).toBe(false)
  })

  it('only resumes a persisted processing marker when the exact task is active', () => {
    const active = task({ task_id: 'persisted-task', status: 'running' })
    expect(selectStep3RecoveryTask({
      persistedTaskId: 'persisted-task',
      persistedStatus: 'processing',
      exactTask: active,
    })).toBe(active)

    expect(selectStep3RecoveryTask({
      persistedTaskId: 'persisted-task',
      persistedStatus: 'processing',
      exactTask: task({ task_id: 'persisted-task', status: 'failed' }),
    })).toBeNull()

    expect(selectStep3RecoveryTask({
      persistedTaskId: 'persisted-task',
      persistedStatus: 'processing',
      exactTask: null,
    })).toBeNull()
  })

  it('prefers a newer active step3 task discovered for the project', () => {
    const newer = task({ task_id: 'newer-task', status: 'pending' })
    expect(selectStep3RecoveryTask({
      persistedTaskId: 'deleted-task',
      persistedStatus: 'processing',
      exactTask: null,
      activeTask: newer,
    })).toBe(newer)
  })

  it('recognizes only the structured active metahuman save conflict', () => {
    expect(isMetahumanTaskActiveConflict({
      status: 409,
      code: 'metahuman_task_active',
    })).toBe(true)
    expect(isMetahumanTaskActiveConflict({
      status: 409,
      code: 'batch_project_locked',
    })).toBe(false)
    expect(isMetahumanTaskActiveConflict({
      status: 409,
      code: 'metahuman_generation_conflict',
    })).toBe(true)
    expect(isMetahumanTaskActiveConflict(new Error('口播视频正在生成'))).toBe(false)
  })
})
