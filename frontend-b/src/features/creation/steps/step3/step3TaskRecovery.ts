import type { TaskResult } from '../../../../api/tasks'

const ACTIVE_TASK_STATUSES = new Set(['pending', 'queued', 'running', 'processing'])

export function isActiveTask<T>(task: TaskResult<T> | null | undefined): boolean {
  return Boolean(task && ACTIVE_TASK_STATUSES.has(String(task.status || '').trim().toLowerCase()))
}

export function isActiveStep3Task<T>(task: TaskResult<T> | null | undefined): task is TaskResult<T> {
  if (!task || !isActiveTask(task)) return false
  const stepKey = String(task.step_key || '').trim().toLowerCase()
  const taskType = String(task.task_type || '').trim().toLowerCase()
  return stepKey === 'step3_metahuman'
    || taskType === 'metahuman_generate'
    || taskType === 'metahuman_video_generate'
}

type SelectStep3RecoveryTaskOptions<T> = {
  persistedTaskId?: string | null
  persistedStatus?: string | null
  exactTask?: TaskResult<T> | null
  activeTask?: TaskResult<T> | null
}

/**
 * A persisted processing marker is only trustworthy while its exact task is
 * still active.  This prevents a deleted/terminal task id from reopening the
 * page-level busy overlay forever.  The project-active lookup is the fallback
 * for a newer task submitted by another tab.
 */
export function selectStep3RecoveryTask<T>({
  persistedTaskId,
  persistedStatus,
  exactTask,
  activeTask,
}: SelectStep3RecoveryTaskOptions<T>): TaskResult<T> | null {
  const expectedTaskId = String(persistedTaskId || '').trim()
  const stepStatus = String(persistedStatus || '').trim().toLowerCase()
  if (
    stepStatus === 'processing'
    && expectedTaskId
    && String(exactTask?.task_id || '').trim() === expectedTaskId
    && isActiveStep3Task(exactTask)
  ) {
    return exactTask
  }
  return isActiveStep3Task(activeTask) ? activeTask : null
}

export function isMetahumanTaskActiveConflict(error: unknown): boolean {
  if (!error || typeof error !== 'object') return false
  const candidate = error as { status?: unknown; code?: unknown }
  return candidate.status === 409 && (
    candidate.code === 'metahuman_task_active'
    || candidate.code === 'metahuman_generation_conflict'
  )
}
