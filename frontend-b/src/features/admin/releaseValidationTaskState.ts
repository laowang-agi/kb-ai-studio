import type { TaskResult } from '../../api/tasks'

const RELEASE_VALIDATION_TASK_KEY = 'kb_admin_release_validation_task'
const RELEASE_VALIDATION_MAX_AGE_MS = 24 * 60 * 60 * 1000

export type PendingReleaseValidation = {
  taskId: string
  releaseId: string
  startedAt: string
}

export type ReleaseValidationStartDecision =
  | { kind: 'start' }
  | { kind: 'resume'; pending: PendingReleaseValidation }
  | { kind: 'blocked'; pending: PendingReleaseValidation }

export type ReleaseValidationTaskDecision<T> =
  | { kind: 'pending' }
  | { kind: 'completed'; result: T }
  | { kind: 'failed'; error: string }

export function parsePendingReleaseValidation(
  raw: string,
  nowMs = Date.now(),
): PendingReleaseValidation | null {
  try {
    const parsed = JSON.parse(String(raw || 'null')) as Partial<PendingReleaseValidation> | null
    const taskId = String(parsed?.taskId || '').trim()
    const releaseId = String(parsed?.releaseId || '').trim()
    const startedAt = String(parsed?.startedAt || '').trim()
    const startedAtMs = Date.parse(startedAt)
    if (!taskId || !releaseId || !startedAt || !Number.isFinite(startedAtMs)) return null
    if (startedAtMs - nowMs > 5 * 60 * 1000) return null
    if (nowMs - startedAtMs > RELEASE_VALIDATION_MAX_AGE_MS) return null
    return { taskId, releaseId, startedAt }
  } catch {
    return null
  }
}

export function serializePendingReleaseValidation(value: PendingReleaseValidation) {
  return JSON.stringify({
    taskId: value.taskId.trim(),
    releaseId: value.releaseId.trim(),
    startedAt: value.startedAt.trim(),
  })
}

export function decideReleaseValidationStart(
  pending: PendingReleaseValidation | null,
  releaseId: string,
): ReleaseValidationStartDecision {
  if (!pending) return { kind: 'start' }
  if (pending.releaseId === releaseId) return { kind: 'resume', pending }
  return { kind: 'blocked', pending }
}

export function decideReleaseValidationTask<T>(
  task: Pick<TaskResult<T>, 'status' | 'result' | 'error'>,
): ReleaseValidationTaskDecision<T> {
  if (task.status === 'completed') {
    if (task.result) return { kind: 'completed', result: task.result }
    return { kind: 'failed', error: '发布校验任务已完成，但没有返回版本结果' }
  }
  if (task.status === 'failed' || task.status === 'cancelled') {
    return { kind: 'failed', error: task.error || '发布产物校验失败' }
  }
  return { kind: 'pending' }
}

export function readPendingReleaseValidation(): PendingReleaseValidation | null {
  try {
    const raw = String(localStorage.getItem(RELEASE_VALIDATION_TASK_KEY) || '')
    const pending = parsePendingReleaseValidation(raw)
    if (!pending && raw) localStorage.removeItem(RELEASE_VALIDATION_TASK_KEY)
    return pending
  } catch {
    return null
  }
}

export function savePendingReleaseValidation(value: PendingReleaseValidation) {
  try {
    localStorage.setItem(RELEASE_VALIDATION_TASK_KEY, serializePendingReleaseValidation(value))
  } catch {
    // The active page still polls the task; persistence is best effort.
  }
}

export function clearPendingReleaseValidation(expectedTaskId = '') {
  try {
    if (expectedTaskId) {
      const current = parsePendingReleaseValidation(
        String(localStorage.getItem(RELEASE_VALIDATION_TASK_KEY) || ''),
      )
      if (current && current.taskId !== expectedTaskId) return
    }
    localStorage.removeItem(RELEASE_VALIDATION_TASK_KEY)
  } catch {
    // Cleanup is best effort in restricted storage contexts.
  }
}

export const releaseValidationStorageKey = RELEASE_VALIDATION_TASK_KEY
