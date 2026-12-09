import api from './client'

export type ContentSafetyEffectiveSource = 'deployment_default' | 'database_override' | string
export type ContentSafetyScanStatus = 'passed' | 'blocked' | 'error' | 'skipped' | string
export type ContentSafetyRuntimeDevice = 'cpu' | 'cuda' | 'auto'

export type ContentSafetyFrameConfig = {
  short: number
  medium: number
  long: number
}

export type ContentSafetyConfirmationConfig = {
  model: string
  revision?: string
  device: string
  threshold: number
}

export type ContentSafetyConfig = {
  deployment_default: boolean
  override_enabled: boolean | null
  enabled: boolean
  effective_source: ContentSafetyEffectiveSource
  model: string
  revision?: string
  device: string
  threshold: number
  screening_threshold?: number
  final_threshold?: number
  decision_policy?: string
  confirmation?: ContentSafetyConfirmationConfig | null
  frames: ContentSafetyFrameConfig
  override_updated_at?: string
  last_changed_at?: string
  last_changed_by?: string
  last_change_reason?: string
  last_change_action?: string
  deployment_device_default?: ContentSafetyRuntimeDevice | string
  device_override?: ContentSafetyRuntimeDevice | null
  effective_device?: ContentSafetyRuntimeDevice | string
  deployment_gpu_idle_release_seconds?: number
  gpu_idle_release_seconds_override?: number | null
  gpu_idle_release_seconds?: number
  runtime_policy_source?: ContentSafetyEffectiveSource
}

export type ContentSafetyRuntimePolicyUpdate = {
  device: ContentSafetyRuntimeDevice | null
  gpu_idle_release_seconds: number | null
  reason?: string
}

export type ContentSafetyStatsBucket = {
  value: string
  count: number
}

export type ContentSafetyStats = {
  total: number
  passed: number
  blocked: number
  error: number
  blocked_rate: number
  average_duration_sec: number
  last_scan_at: string
  by_status: ContentSafetyStatsBucket[]
  by_source: ContentSafetyStatsBucket[]
  by_media: ContentSafetyStatsBucket[]
  date_from: string
  date_to: string
}

export type ContentSafetyScan = {
  id: string
  user_id: string
  source_type: string
  source_id: string
  media_type: string
  file_name: string
  status: ContentSafetyScanStatus
  model_name: string
  device: string
  threshold: number
  score: number
  label: string
  sampled_frames: number
  duration_sec: number
  error: string
  created_at: string
}

export type ContentSafetyFrameResult = {
  frame_index: number
  frame_position?: number
  score: number
  label: string
  scores: Record<string, number>
  primary_candidate?: boolean
  confirmation_score?: number | null
  confirmation_label?: string
  confirmation_scores?: Record<string, number>
  confirmed?: boolean
}

export type ContentSafetyStageDetails = {
  model_name?: string
  revision?: string
  device?: string
  threshold?: number
  score?: number
  label?: string
  score_formula?: string
  candidate_frames?: number[]
  confirmed_frames?: number[]
  reviewed_frames?: number
  duration_sec?: number
  frames?: ContentSafetyFrameResult[]
}

export type ContentSafetyScanDetails = {
  frame_count?: number
  fps?: number
  duration?: number
  sample_positions?: number[]
  score?: number
  label?: string
  score_formula?: string
  width?: number
  height?: number
  frames?: ContentSafetyFrameResult[]
  status?: ContentSafetyScanStatus
  blocked?: boolean
  decision_policy?: string
  decision_reason?: string
  score_stage?: 'screening' | 'confirmation' | string
  failed_stage?: string
  screening_threshold?: number
  final_threshold?: number
  primary?: ContentSafetyStageDetails | null
  confirmation?: ContentSafetyStageDetails | null
}

export type ContentSafetyScanDetail = ContentSafetyScan & {
  details: ContentSafetyScanDetails
  frame_probabilities: ContentSafetyFrameResult[]
}

export type ContentSafetyScanList = {
  items: ContentSafetyScan[]
  total: number
  page: number
  page_size: number
  pages: number
}

export type ContentSafetyScanQuery = {
  page: number
  page_size: number
  status?: string
  source?: string
  media?: string
  user?: string
  q?: string
  date_from?: string
  date_to?: string
}

export type ContentSafetyCleanupFilters = {
  status?: string
  source?: string
  media?: string
  user?: string
  q?: string
  date_from?: string
  date_to?: string
}

export type ContentSafetyCleanupRequest = {
  scope: 'filtered' | 'all'
  filters: ContentSafetyCleanupFilters
  dry_run?: boolean
}

export type ContentSafetyCleanupResult = {
  scope: 'filtered' | 'all'
  dry_run: boolean
  matched_count: number
  deleted_count: number
}

export async function getAdminContentSafetyConfig() {
  return api.get<ContentSafetyConfig>('/api/admin/content-safety/config', {
    forceRefresh: true,
    silentError: true,
  })
}

export async function updateAdminContentSafetyConfig(payload: { enabled: boolean | null; reason?: string }) {
  return api.patch<ContentSafetyConfig>('/api/admin/content-safety/config', payload, { silentError: true })
}

export async function updateAdminContentSafetyRuntimePolicy(payload: ContentSafetyRuntimePolicyUpdate) {
  return api.patch<ContentSafetyConfig>('/api/admin/content-safety/runtime-policy', payload, {
    silentError: true,
  })
}

export async function getAdminContentSafetyStats(params?: { date_from?: string; date_to?: string }) {
  const query = buildQuery(params)
  return api.get<ContentSafetyStats>(`/api/admin/content-safety/stats${query}`, {
    forceRefresh: true,
    silentError: true,
  })
}

export async function listAdminContentSafetyScans(params: ContentSafetyScanQuery) {
  const query = buildQuery(params)
  return api.get<ContentSafetyScanList>(`/api/admin/content-safety/scans${query}`, {
    forceRefresh: true,
    silentError: true,
  })
}

export async function getAdminContentSafetyScan(scanId: string) {
  return api.get<ContentSafetyScanDetail>(
    `/api/admin/content-safety/scans/${encodeURIComponent(scanId)}`,
    { forceRefresh: true, silentError: true },
  )
}

export async function cleanupAdminContentSafetyScans(payload: ContentSafetyCleanupRequest) {
  return api.post<ContentSafetyCleanupResult>('/api/admin/content-safety/scans/cleanup', payload, {
    silentError: true,
  })
}

function buildQuery(params?: Record<string, string | number | boolean | null | undefined>) {
  if (!params) return ''
  const search = new URLSearchParams()
  Object.entries(params).forEach(([key, value]) => {
    if (value === undefined || value === null || value === '') return
    search.set(key, String(value))
  })
  const query = search.toString()
  return query ? `?${query}` : ''
}
