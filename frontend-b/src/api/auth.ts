import api, {
  clearAuthToken,
  setApiUserId,
  type RequestOptions,
} from './client'

export const LEGAL_AGREEMENT_VERSION = 'kb-ai-legal-v1'
export const BIOMETRIC_CONSENT_DOCUMENT_KEY = 'biometric-consent'

export type AuthUser = {
  id: string
  user_id: string
  username: string
  role: 'user' | 'admin' | string
  status: string
  expires_at: string
  created_at: string
  updated_at: string
  last_login_at: string
  legal_agreement_version?: string
  legal_agreement_accepted_at?: string
  legal_agreement_ip?: string
  legal_agreement_user_agent?: string
  current_legal_agreement_version?: string
  legal_acceptance_required?: boolean
  pending_legal_document_keys?: string[]
}

export type LegalDocumentStatus = {
  document_id: string
  document_key: string
  title: string
  subtitle: string
  version: string
  content_sha256: string
  category: string
  status: string
  effective_at: string
  published_at: string
  content_url: string
  accepted: boolean
  accepted_at: string
}

export type LegalStatusResponse = {
  authenticated: boolean
  current_version: string
  acceptance_required: boolean
  pending_document_keys: string[]
  accepted_at: string
  documents: LegalDocumentStatus[]
}

export type SensitiveConsentRevocationResponse = LegalStatusResponse & {
  deletion_audit_id: string
  deletion_status: 'completed' | 'partial' | string
  deleted_record_count: number
  deleted_file_count: number
  deletion_errors: string[]
}

export type LegalDocumentContent = {
  document_id: string
  document_key: string
  title: string
  subtitle: string
  version: string
  content_sha256: string
  category: string
  status: string
  effective_at: string
  published_at: string
  content_url: string
  content: {
    sections: Array<{ title: string; body: string[] }>
  }
}

export type LegalAgreementDescriptor = Pick<
  LegalDocumentStatus,
  'document_id' | 'document_key' | 'version' | 'content_sha256'
>

export type AuthSessionResponse = {
  user: AuthUser
}

export type AuthMeResponse = {
  authenticated: boolean
  user: AuthUser | null
  auth_required?: boolean
}

export type AuthSessionItem = {
  session_id: string
  is_current: boolean
  device_label: string
  platform: string
  browser: string
  masked_ip: string
  created_at: string
  last_seen_at: string
  expires_at: string
}

export type ActivationCodeRecord = {
  id: string
  code: string
  label: string
  status: string
  user_id: string
  bound_username: string
  created_by: string
  created_by_username: string
  expires_at: string
  used_at: string
  created_at: string
  updated_at: string
  notes: string
}

export type CreatedActivationCode = ActivationCodeRecord & {
  code: string
}

export type AdminTaskRecord = {
  task_id: string
  task_type: string
  status: string
  user_id: string
  username: string
  project_name: string
  step_key: string
  queue_name: string
  priority: number
  queue_position: number
  worker_id: string
  last_worker_id: string
  lease_expires_at: string
  started_at: string
  finished_at: string
  attempts: number
  max_attempts: number
  message: string
  next_message: string
  progress: number
  progress_visible: boolean
  created_at: string
  updated_at: string
  error: string | null
}

export type AdminTaskEvent = {
  id: number
  task_id: string
  user_id: string
  project_name: string
  task_type: string
  event: string
  message: string
  detail: string
  created_at: string
}

export type AdminTaskConsoleLog = {
  task_id: string
  user_id: string
  log: string
  source: string
}

export type TaskMaintenanceState = {
  enabled: boolean
  forced_by_env: boolean
  message: string
  updated_at: string
  active_counts: Record<string, number>
}

export type TaskSchedulerUser = {
  user_id: string
  pending: number
  running: number
  fair_share: number
  virtual_runtime: number
  claimed: number
  completed: number
  runtime_seconds: number
  wait_p50_seconds: number
  wait_p95_seconds: number
  max_consecutive_claims: number
  throttled_submissions: number
  last_claimed_at: string
}

export type TaskRuntimeStat = {
  task_type: string
  samples: number
  ewma_seconds: number
  min_seconds: number
  max_seconds: number
}

export type TaskQueueSchedulerSnapshot = {
  queue_name: string
  capacity: number
  active_users: number
  pending: number
  running: number
  fair_share: number
  wait_p50_seconds: number
  wait_p95_seconds: number
  jain_fairness_index: number
  users: TaskSchedulerUser[]
  runtime_stats: TaskRuntimeStat[]
}

export type TaskSchedulerSnapshot = {
  enabled: boolean
  admission_control_enabled: boolean
  priority_aging_enabled: boolean
  duration_weighted_enabled: boolean
  user_active_limit: number
  submissions_per_minute: number
  workflow_active_item_limit: number
  workflow_gpu_pending_limit: number
  queues: TaskQueueSchedulerSnapshot[]
}

export type AdminOverviewStats = {
  status_counts: Record<string, number>
  today_counts: Record<string, number>
  queue_active_counts: Record<string, number>
  scheduler?: TaskSchedulerSnapshot
}

export async function login(username: string, password: string) {
  const result = await api.post<AuthSessionResponse>('/api/auth/login', { username, password }, { silentError: true })
  saveAuthSession(result)
  return result
}

export async function register(username: string, password: string, activationCode: string, legalAgreementAccepted = false) {
  const legalStatus = await getLegalStatus()
  const currentVersion = String(legalStatus.current_version || '').trim()
  if (!currentVersion) {
    throw new Error('暂时无法获取当前协议版本，请稍后重试。')
  }
  const result = await api.post<AuthSessionResponse>('/api/auth/register', {
    username,
    password,
    activation_code: activationCode,
    legal_agreement_accepted: legalAgreementAccepted,
    legal_agreement_version: currentVersion,
  }, { silentError: true })
  saveAuthSession(result)
  return result
}

export async function getLegalStatus() {
  return api.get<LegalStatusResponse>('/api/auth/legal/status', {
    forceRefresh: true,
    cacheTtlMs: 0,
    silentError: true,
  })
}

export async function getLegalDocument(documentKey: string) {
  return api.get<LegalDocumentContent>(`/api/auth/legal/documents/${encodeURIComponent(documentKey)}`, {
    forceRefresh: true,
    cacheTtlMs: 0,
    silentError: true,
  })
}

export async function acceptLegalAgreements(agreements: LegalAgreementDescriptor[]) {
  return api.post<LegalStatusResponse>('/api/auth/legal/accept', { agreements }, { silentError: true })
}

export async function getSensitiveStatus() {
  return api.get<LegalStatusResponse>('/api/auth/sensitive-consents/status', {
    forceRefresh: true,
    cacheTtlMs: 0,
    silentError: true,
  })
}

export async function getSensitiveDocument(documentKey: string) {
  return api.get<LegalDocumentContent>(`/api/auth/sensitive-consents/documents/${encodeURIComponent(documentKey)}`, {
    forceRefresh: true,
    cacheTtlMs: 0,
    silentError: true,
  })
}

export async function acceptSensitiveConsents(agreements: LegalAgreementDescriptor[]) {
  return api.post<LegalStatusResponse>('/api/auth/sensitive-consents/accept', { agreements }, { silentError: true })
}

export async function revokeSensitiveConsents(agreements: LegalAgreementDescriptor[]) {
  return api.post<SensitiveConsentRevocationResponse>(
    '/api/auth/sensitive-consents/revoke',
    { agreements },
    { silentError: true },
  )
}

export async function getMe(options?: Pick<RequestOptions, 'timeoutMs'>) {
  const result = await api.get<AuthMeResponse>('/api/auth/me', {
    silentError: true,
    ...options,
  })
  if (result.authenticated && result.user) {
    setApiUserId(result.user.user_id || result.user.id)
  }
  return result
}

export async function logout() {
  try {
    await api.post<{ success: boolean }>('/api/auth/logout')
  } finally {
    clearAuthSession()
  }
}

export async function changePassword(payload: { current_password: string; new_password: string }) {
  return api.post<{ success: boolean }>('/api/auth/change-password', payload, { silentError: true })
}

export async function listUsers() {
  return api.get<AuthUser[]>('/api/admin/users')
}

export async function listActivationCodes() {
  return api.get<ActivationCodeRecord[]>('/api/admin/activation-codes')
}

export async function updateUser(userId: string, payload: {
  role?: string
  status?: string
  expires_at?: string
}) {
  return api.patch<AuthUser>(`/api/admin/users/${encodeURIComponent(userId)}`, payload)
}

export async function createActivationCodes(payload: {
  count: number
  label?: string
  valid_days?: number
  expires_at?: string
  notes?: string
}) {
  return api.post<{ codes: CreatedActivationCode[] }>('/api/admin/activation-codes', payload)
}

export async function updateActivationCode(codeId: string, payload: {
  label?: string
  status?: string
  expires_at?: string
  notes?: string
}) {
  return api.patch<ActivationCodeRecord>(`/api/admin/activation-codes/${encodeURIComponent(codeId)}`, payload)
}

export async function deleteActivationCode(codeId: string) {
  return api.delete<{ success: boolean }>(`/api/admin/activation-codes/${encodeURIComponent(codeId)}`)
}

export async function listAdminTasks(params?: {
  limit?: number
  offset?: number
  user_id?: string
  status?: string
  queue?: string
  q?: string
  date_from?: string
  date_to?: string
}) {
  const query = new URLSearchParams()
  if (params?.limit) query.set('limit', String(params.limit))
  if (params?.offset) query.set('offset', String(params.offset))
  if (params?.user_id) query.set('user_id', params.user_id)
  if (params?.status) query.set('status', params.status)
  if (params?.queue) query.set('queue', params.queue)
  if (params?.q) query.set('q', params.q)
  if (params?.date_from) query.set('date_from', params.date_from)
  if (params?.date_to) query.set('date_to', params.date_to)
  const suffix = query.toString() ? `?${query}` : ''
  return api.get<{ tasks: AdminTaskRecord[]; total: number; limit: number; offset: number }>(`/api/admin/tasks${suffix}`)
}

export async function listAdminTaskEvents(taskId: string) {
  return api.get<AdminTaskEvent[]>(`/api/admin/tasks/${encodeURIComponent(taskId)}/events`)
}

export async function getAdminTaskConsoleLog(taskId: string) {
  return api.get<AdminTaskConsoleLog>(`/api/admin/tasks/${encodeURIComponent(taskId)}/console-log`)
}

export async function retryAdminTask(taskId: string) {
  return api.post<AdminTaskRecord>(`/api/admin/tasks/${encodeURIComponent(taskId)}/retry`)
}

export async function cancelAdminTask(taskId: string) {
  return api.post<AdminTaskRecord>(`/api/admin/tasks/${encodeURIComponent(taskId)}/cancel`)
}

export async function listAuthSessions() {
  const response = await api.get<{ sessions: AuthSessionItem[] }>('/api/auth/sessions', {
    forceRefresh: true,
    cacheTtlMs: 0,
    silentError: true,
  })
  return Array.isArray(response.sessions) ? response.sessions : []
}

export async function revokeAuthSession(sessionId: string) {
  return api.delete<{ success: boolean; session_id: string }>(
    `/api/auth/sessions/${encodeURIComponent(sessionId)}`,
    { silentError: true },
  )
}

export type AdminTaskCleanupScope = 'filtered_terminal' | 'all_terminal'

export type AdminTaskCleanupRequest = {
  scope: AdminTaskCleanupScope
  dry_run?: boolean
  user_id?: string
  status?: string
  queue_name?: string
  q?: string
  date_from?: string
  date_to?: string
}

export type AdminTaskCleanupResult = {
  scope: AdminTaskCleanupScope
  dry_run: boolean
  matched_count: number
  matched_event_count: number
  deleted_task_count: number
  deleted_event_count: number
  active_skipped_count: number
  workflow_protected_count: number
  log_files_matched: number
  log_files_deleted: number
  log_files_failed: number
}

export async function cleanupAdminTasks(payload: AdminTaskCleanupRequest) {
  return api.post<AdminTaskCleanupResult>('/api/admin/tasks/cleanup', payload, { silentError: true })
}

export async function getAdminOverview() {
  return api.get<AdminOverviewStats>('/api/admin/overview')
}

export async function getTaskMaintenance() {
  return api.get<TaskMaintenanceState>('/api/admin/task-maintenance')
}

export async function updateTaskMaintenance(payload: { enabled: boolean; message?: string }) {
  return api.post<TaskMaintenanceState>('/api/admin/task-maintenance', payload)
}

export function saveAuthSession(session: AuthSessionResponse) {
  clearAuthToken()
  setApiUserId(session.user.user_id || session.user.id)
}

export function clearAuthSession() {
  clearAuthToken()
  setApiUserId('')
}
