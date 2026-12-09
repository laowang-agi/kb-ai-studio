import api from './client'

export type WorkflowRunStatus = 'active' | 'paused' | 'completed' | 'cancelled' | 'failed' | string
export type WorkflowItemStatus = 'pending' | 'running' | 'paused' | 'failed' | 'completed' | 'cancelled' | string

export type WorkflowItem = {
  item_id: string
  run_id: string
  project_name: string
  copy_text: string
  generated_title?: string | null
  ordinal?: number
  item_index?: number
  current_step: number
  current_phase?: string | null
  status: WorkflowItemStatus
  failed_step?: number | null
  error_summary?: string | null
  current_task_id?: string | null
  task_status?: string | null
  task_type?: string | null
  queue_name?: string | null
  task_message?: string | null
  task_progress?: number | null
  queue_position?: number | null
  queue_ahead?: number | null
  can_retry?: boolean
  can_edit_copy?: boolean
  can_pause?: boolean
  can_resume?: boolean
  version: number
  takeover_requested?: boolean
  pause_requested?: boolean
  task_bound_at?: string | null
  task_started_at?: string | null
  paused_at?: string | null
  completed_at?: string | null
  cancelled_at?: string | null
  failed_at?: string | null
  created_at?: string
  updated_at?: string
}

export type WorkflowRun = {
  run_id: string
  status: WorkflowRunStatus
  name?: string | null
  source_project_name?: string | null
  item_total: number
  item_done: number
  item_failed: number
  item_paused?: number
  cancel_requested?: boolean
  failed_at?: string | null
  archived?: boolean
  archived_at?: string | null
  can_archive?: boolean
  can_delete_record?: boolean
  cancelled_at?: string | null
  version: number
  created_at: string
  updated_at?: string
  completed_at?: string | null
  items: WorkflowItem[]
}

export type WorkflowPreflightIssue = {
  code?: string
  step?: string | null
  message: string
  field?: string | null
  item_index?: number | null
  severity?: 'error' | 'warning' | string
}

export type WorkflowPreflightResult = {
  valid: boolean
  errors: WorkflowPreflightIssue[]
  warnings: WorkflowPreflightIssue[]
}

export type WorkflowMutationResult = {
  message?: string
  run?: WorkflowRun
  item?: WorkflowItem
  status?: string
  takeover_pending?: boolean
  deleted?: boolean
  archived?: boolean
}

export type WorkflowListGroup = 'active' | 'failed' | 'completed' | 'cancelled' | 'history' | 'all'

export type WorkflowCounts = {
  active: number
  paused?: number
  failed: number
  completed: number
  cancelled: number
  history: number
}

export type WorkflowListPage = {
  runs: WorkflowRun[]
  total: number
  page: number
  page_size: number
  has_more: boolean
  counts: WorkflowCounts
}

export type WorkflowExecutionEvent = {
  id: number | string
  event: string
  message: string
  stage?: string | null
  created_at: string
  progress?: number | null
}

export type WorkflowExecutionTask = {
  task_id: string
  task_type: string
  step_index: number
  step_key?: string | null
  phase?: string | null
  status: string
  queue_name?: string | null
  worker_id?: string | null
  message?: string | null
  created_at: string
  started_at?: string | null
  finished_at?: string | null
  events: WorkflowExecutionEvent[]
}

export type WorkflowExecutionLog = {
  item_id: string
  run_id: string
  project_name: string
  status: string
  current_step: number
  current_phase?: string | null
  error_summary?: string | null
  recovery_pending: boolean
  excluded_internal_tasks?: number
  tasks: WorkflowExecutionTask[]
}

function normalizeMutationResult(response: WorkflowMutationResult | WorkflowItem): WorkflowMutationResult {
  if ('item_id' in response) {
    return {
      item: response,
      status: response.status,
      takeover_pending: Boolean(response.takeover_requested && response.status !== 'cancelled'),
    }
  }
  return response
}

type WorkflowListResponse = Partial<WorkflowListPage> | WorkflowRun[]

const EMPTY_WORKFLOW_COUNTS: WorkflowCounts = {
  active: 0,
  failed: 0,
  completed: 0,
  cancelled: 0,
  history: 0,
}

function normalizeIssue(issue: unknown): WorkflowPreflightIssue {
  if (typeof issue === 'string') return { message: issue }
  if (issue && typeof issue === 'object') {
    const value = issue as Record<string, unknown>
    return {
      code: typeof value.code === 'string' ? value.code : undefined,
      step: typeof value.step === 'string' ? value.step : null,
      message: String(value.message || value.detail || value.error || '校验未通过'),
      field: typeof value.field === 'string' ? value.field : null,
      item_index: typeof value.item_index === 'number' ? value.item_index : null,
      severity: typeof value.severity === 'string' ? value.severity : undefined,
    }
  }
  return { message: '校验未通过' }
}

export async function preflightWorkflow(input: {
  source_project_name: string
  client_request_id: string
}): Promise<WorkflowPreflightResult> {
  const response = await api.post<{
    valid?: boolean
    ok?: boolean
    errors?: unknown[]
    warnings?: unknown[]
  }>('/workflows/preflight', input, { timeoutMs: 120000, silentError: true })
  const errors = (response.errors ?? []).map(normalizeIssue)
  const warnings = (response.warnings ?? []).map(normalizeIssue)
  return {
    valid: response.valid ?? response.ok ?? errors.length === 0,
    errors,
    warnings,
  }
}

export async function createWorkflowRun(input: {
  source_project_name: string
  client_request_id: string
}): Promise<WorkflowRun> {
  const response = await api.post<WorkflowRun | { run: WorkflowRun }>('/workflows', input, { timeoutMs: 120000 })
  return 'run' in response ? response.run : response
}

export async function listWorkflows(input: {
  group?: WorkflowListGroup
  page?: number
  pageSize?: number
  query?: string
  signal?: AbortSignal
} = {}): Promise<WorkflowListPage> {
  const group = input.group ?? 'active'
  const page = Math.max(1, Math.trunc(input.page ?? 1))
  const pageSize = Math.max(1, Math.min(100, Math.trunc(input.pageSize ?? 20)))
  const search = new URLSearchParams({
    group,
    page: String(page),
    page_size: String(pageSize),
  })
  const query = input.query?.trim()
  if (query) search.set('query', query)

  const response = await api.get<WorkflowListResponse>(`/workflows?${search.toString()}`, {
    signal: input.signal,
    forceRefresh: true,
    silentError: true,
  })
  if (Array.isArray(response)) {
    return {
      runs: response,
      total: response.length,
      page,
      page_size: pageSize,
      has_more: false,
      counts: EMPTY_WORKFLOW_COUNTS,
    }
  }
  const runs = response.runs ?? []
  return {
    runs,
    total: Number(response.total ?? runs.length),
    page: Number(response.page ?? page),
    page_size: Number(response.page_size ?? pageSize),
    has_more: Boolean(response.has_more),
    counts: { ...EMPTY_WORKFLOW_COUNTS, ...(response.counts ?? {}) },
  }
}

export function getWorkflowExecutionLog(
  runId: string,
  itemId: string,
  signal?: AbortSignal,
): Promise<WorkflowExecutionLog> {
  return api.get<WorkflowExecutionLog>(
    `/workflows/${encodeURIComponent(runId)}/items/${encodeURIComponent(itemId)}/execution-log`,
    {
      signal,
      forceRefresh: true,
      silentError: true,
      timeoutMs: 30000,
    },
  )
}

export async function getWorkflowRun(runId: string): Promise<WorkflowRun> {
  const response = await api.get<WorkflowRun | { run: WorkflowRun }>(
    `/workflows/${encodeURIComponent(runId)}`,
    { forceRefresh: true, silentError: true },
  )
  return 'run' in response ? response.run : response
}

export function cancelWorkflowRun(runId: string): Promise<WorkflowMutationResult> {
  return api.post<WorkflowMutationResult>(`/workflows/${encodeURIComponent(runId)}/cancel`, undefined, { silentError: true })
}

export async function retryWorkflowItem(runId: string, itemId: string, expectedVersion: number): Promise<WorkflowMutationResult> {
  const response = await api.post<WorkflowMutationResult | WorkflowItem>(
    `/workflows/${encodeURIComponent(runId)}/items/${encodeURIComponent(itemId)}/retry`,
    { expected_version: expectedVersion },
    { silentError: true },
  )
  return normalizeMutationResult(response)
}

export async function cancelWorkflowItem(runId: string, itemId: string, expectedVersion: number): Promise<WorkflowMutationResult> {
  const response = await api.post<WorkflowMutationResult | WorkflowItem>(
    `/workflows/${encodeURIComponent(runId)}/items/${encodeURIComponent(itemId)}/cancel`,
    { expected_version: expectedVersion },
    { silentError: true },
  )
  return normalizeMutationResult(response)
}

export async function pauseWorkflowItem(runId: string, itemId: string, expectedVersion: number): Promise<WorkflowMutationResult> {
  const response = await api.post<WorkflowMutationResult | WorkflowItem>(
    `/workflows/${encodeURIComponent(runId)}/items/${encodeURIComponent(itemId)}/pause`,
    { expected_version: expectedVersion },
    { silentError: true },
  )
  return normalizeMutationResult(response)
}

export async function resumeWorkflowItem(runId: string, itemId: string, expectedVersion: number): Promise<WorkflowMutationResult> {
  const response = await api.post<WorkflowMutationResult | WorkflowItem>(
    `/workflows/${encodeURIComponent(runId)}/items/${encodeURIComponent(itemId)}/resume`,
    { expected_version: expectedVersion },
    { silentError: true },
  )
  return normalizeMutationResult(response)
}

export function archiveWorkflowRun(runId: string, expectedVersion: number): Promise<WorkflowMutationResult> {
  return api.post<WorkflowMutationResult>(
    `/workflows/${encodeURIComponent(runId)}/archive`,
    { expected_version: expectedVersion },
    { silentError: true },
  )
}

export function deleteWorkflowRunRecord(runId: string, expectedVersion: number): Promise<WorkflowMutationResult> {
  return api.post<WorkflowMutationResult>(
    `/workflows/${encodeURIComponent(runId)}/delete-record`,
    { expected_version: expectedVersion },
    { silentError: true },
  )
}

export async function retryPausedWorkflowItem(
  runId: string,
  itemId: string,
  copyText: string,
  expectedVersion: number,
): Promise<WorkflowMutationResult> {
  const response = await api.post<WorkflowMutationResult | WorkflowItem>(
    `/workflows/${encodeURIComponent(runId)}/items/${encodeURIComponent(itemId)}/copy-retry`,
    {
      copy_text: copyText,
      expected_version: expectedVersion,
    },
  )
  return normalizeMutationResult(response)
}

export async function takeoverWorkflowItem(runId: string, itemId: string, expectedVersion: number): Promise<WorkflowMutationResult> {
  const response = await api.post<WorkflowMutationResult | WorkflowItem>(
    `/workflows/${encodeURIComponent(runId)}/items/${encodeURIComponent(itemId)}/takeover`,
    { expected_version: expectedVersion },
  )
  return normalizeMutationResult(response)
}
