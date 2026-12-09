import api from './client'

export type TaskCreated = {
  task_id: string
  status: string
  task_type?: string
  project_name?: string
  step_key?: string
}

export type TaskStatus = 'pending' | 'running' | 'completed' | 'failed' | string

export type TaskResult<T> = {
  task_id: string
  task_type: string
  user_id?: string
  project_name?: string
  step_key?: string
  queue_name?: string
  priority?: number
  queue_position?: number
  queue_ahead?: number
  status: TaskStatus
  message?: string
  next_message?: string
  progress?: number
  progress_visible?: boolean
  created_at: string
  updated_at?: string | null
  result?: T | null
  error?: string | null
  error_code?: string
}

export type TaskEvent = {
  id: number
  task_id: string
  user_id: string
  project_name: string
  step_key?: string
  task_type: string
  queue_name?: string
  worker_id?: string
  event: string
  message: string
  detail: string
  level?: string
  stage?: string
  fields?: Record<string, unknown>
  created_at: string
}

export type TaskConsoleLog = {
  task_id: string
  user_id: string
  log: string
  source: string
}

export type TaskDiagnostics = {
  task_id: string
  user_id: string
  task_type: string
  task_label: string
  status: string
  project_name: string
  step_key: string
  queue_name: string
  worker_id: string
  attempts: number
  max_attempts: number
  created_at: string
  updated_at: string
  error: string
  error_code: string
  diagnostics: string
  technical_log: string
}

export type UserConsoleLog = {
  user_id: string
  log: string
  source: string
}

type TaskReadOptions = {
  timeoutMs?: number
  signal?: AbortSignal
  silentError?: boolean
}

export const getTaskResult = async <T>(taskId: string, options?: TaskReadOptions) => {
  return api.get<TaskResult<T>>(`/tasks/${encodeURIComponent(taskId)}`, {
    timeoutMs: options?.timeoutMs ?? 180000,
    signal: options?.signal,
    silentError: options?.silentError,
  })
}

export const getProjectActiveTask = async <T>(projectName: string, options?: TaskReadOptions) => {
  return api.get<TaskResult<T>>(`/projects/${encodeURIComponent(projectName)}/active-task`, {
    timeoutMs: options?.timeoutMs ?? 30000,
    signal: options?.signal,
    silentError: options?.silentError,
  })
}

export const listMyTasks = async (params?: { limit?: number; status?: string }) => {
  const query = new URLSearchParams()
  if (params?.limit) query.set('limit', String(params.limit))
  if (params?.status) query.set('status', params.status)
  const suffix = query.toString() ? `?${query}` : ''
  return api.get<{ tasks: TaskResult<unknown>[] }>(`/tasks${suffix}`, { timeoutMs: 30000 })
}

export const getTaskEvents = async (taskId: string, options?: TaskReadOptions) => {
  return api.get<TaskEvent[]>(`/tasks/${encodeURIComponent(taskId)}/events`, {
    timeoutMs: options?.timeoutMs ?? 30000,
    signal: options?.signal,
  })
}

export const getTaskConsoleLog = async (taskId: string) => {
  return api.get<TaskConsoleLog>(`/tasks/${encodeURIComponent(taskId)}/console-log`, { timeoutMs: 30000 })
}

export const getTaskDiagnostics = async (taskId: string) => {
  return api.get<TaskDiagnostics>(`/tasks/${encodeURIComponent(taskId)}/diagnostics`, { timeoutMs: 30000 })
}

export const getUserBackendOutput = async (params?: { friendly?: boolean }, options?: TaskReadOptions) => {
  const query = new URLSearchParams()
  if (typeof params?.friendly === 'boolean') query.set('friendly', params.friendly ? 'true' : 'false')
  const suffix = query.toString() ? `?${query}` : ''
  return api.get<UserConsoleLog>(`/api/backend-output${suffix}`, {
    timeoutMs: options?.timeoutMs ?? 30000,
    signal: options?.signal,
  })
}

export const clearUserBackendOutput = async () => {
  return api.delete<{ message: string }>('/api/backend-output', { timeoutMs: 30000 })
}
