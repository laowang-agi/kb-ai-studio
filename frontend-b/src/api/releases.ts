import api from './client'
import type { TaskCreated } from './tasks'

export type ReleaseStatus = 'draft' | 'validated' | 'published' | 'paused' | 'replaced'
export type ReleaseChannel = 'stable' | 'beta'
export type ReleaseUpdatePolicy = 'optional' | 'recommended' | 'required'
export type ReleaseForceScope = 'local_features' | 'client'
export type ReleaseActorType = 'admin' | 'codex' | 'ci'
export type DesktopPlatform = 'windows' | 'macos'
export type DesktopArchitecture = 'x64' | 'arm64'

export type ReleaseEntryScope =
  | 'all'
  | 'frontend'
  | 'backend'
  | 'desktop'
  | 'performance'
  | 'security'
  | 'maintenance'

export type ProductReleaseEntry = {
  id?: string
  release_id?: string
  section_title: string
  section_type: string
  scope: ReleaseEntryScope
  title: string
  detail: string
  section_order?: number
  entry_order?: number
}

export type DesktopReleaseArtifact = {
  id?: string
  release_id?: string
  desktop_version: string
  platform: DesktopPlatform
  architecture: DesktopArchitecture
  installer_path?: string
  installer_filename: string
  installer_size: number
  installer_sha256: string
  installer_sha512: string
  installer_url: string
  blockmap_path?: string
  blockmap_size: number
  blockmap_sha512: string
  blockmap_url: string
  metadata_path?: string
  metadata_url: string
  signature_status: 'unknown' | 'unsigned' | 'valid' | 'invalid'
  trust_mode?: 'authenticode' | 'detached_ed25519' | 'manual_unsigned'
  auto_update_supported?: boolean
  unsigned_approval_required?: boolean
  signer_subject?: string
  desktop_commit?: string
  validation?: Record<string, unknown>
  created_at?: string
  updated_at?: string
  published_at?: string
  product_version?: string
  product_title?: string
}

export type ProductRelease = {
  id: string
  version: string
  display_version: string
  title: string
  summary: string
  status: ReleaseStatus
  channel: ReleaseChannel
  update_policy: ReleaseUpdatePolicy
  min_supported_desktop_version: string
  force_after: string
  force_scope: ReleaseForceScope
  staging_percentage: number
  online_commit: string
  desktop_commit?: string
  contains_desktop_update: boolean
  release_date: string
  created_at: string
  updated_at: string
  validated_at: string
  published_at: string
  paused_at: string
  replaced_at?: string
  withdrawn_at?: string
  entries: ProductReleaseEntry[]
  desktop_release: DesktopReleaseArtifact | null
  desktop_releases?: DesktopReleaseArtifact[]
  validation?: Record<string, unknown>
  created_by_actor_type?: string
  created_by_actor_name?: string
}

export type ReleaseDraftPayload = {
  version: string
  display_version?: string
  title: string
  summary?: string
  channel?: ReleaseChannel
  update_policy?: ReleaseUpdatePolicy
  min_supported_desktop_version?: string
  force_after?: string
  force_scope?: ReleaseForceScope
  staging_percentage?: number
  online_commit?: string
  desktop_commit?: string
  contains_desktop_update?: boolean
  entries?: ProductReleaseEntry[]
  actor_type?: ReleaseActorType
  reason?: string
}

export type DesktopArtifactPayload = {
  desktop_version: string
  platform?: DesktopPlatform
  architecture?: DesktopArchitecture
  installer_path: string
  installer_filename?: string
  installer_size?: number
  installer_sha256?: string
  installer_sha512?: string
  installer_url?: string
  blockmap_path?: string
  blockmap_size?: number
  blockmap_sha512?: string
  blockmap_url?: string
  metadata_path?: string
  metadata_url?: string
  signature_status?: DesktopReleaseArtifact['signature_status']
  signer_subject?: string
  desktop_commit?: string
  actor_type?: ReleaseActorType
  reason?: string
}

export type ReleaseListResponse = {
  items: ProductRelease[]
  total: number
  page: number
  page_size: number
}

export type ReleaseAudit = {
  id: string
  release_id: string
  actor_type: string
  actor_id: string
  actor_name: string
  action: string
  reason: string
  before: Record<string, unknown>
  after: Record<string, unknown>
  ip_address: string
  user_agent: string
  git_commit: string
  created_at: string
}

export type ReleaseAuditListResponse = {
  items: ReleaseAudit[]
  total: number
  page: number
  page_size: number
}

export type DesktopUpdateEventName =
  | 'update_detected'
  | 'download_started'
  | 'download_completed'
  | 'install_succeeded'
  | 'install_failed'

export type DesktopUpdateEvent = {
  id: string
  installation_id_hash: string
  from_version: string
  to_version: string
  event: DesktopUpdateEventName
  error_code: string
  error_summary: string
  occurred_at: string
  created_at: string
}

export type DesktopUpdateEventListResponse = {
  items: DesktopUpdateEvent[]
  total: number
  page: number
  page_size: number
  counts: Partial<Record<DesktopUpdateEventName, number>>
  installation_success_rate: number | null
}

export type PublicCurrentReleaseResponse = {
  release: ProductRelease | null
  latest_desktop_release: DesktopReleaseArtifact | null
}

export type ReleaseUpdatePolicyResponse = {
  available: boolean
  online_update_available: boolean
  desktop_update_available: boolean
  manual_download_available?: boolean
  reason: string
  configured_policy: ReleaseUpdatePolicy
  effective_policy: ReleaseUpdatePolicy
  required: boolean
  force_due: boolean
  force_after: string
  force_scope: ReleaseForceScope
  min_supported_desktop_version: string
  below_minimum: boolean
  minimum_version_rollout_override?: boolean
  staging_percentage: number
  staging_eligible: boolean
  target_product_version: string
  target_desktop_version: string
  target_platform?: DesktopPlatform
  target_architecture?: DesktopArchitecture
  desktop_release: DesktopReleaseArtifact | null
  current_release: ProductRelease | null
}

export function getCurrentRelease(
  channel: ReleaseChannel = 'stable',
  target: { platform?: DesktopPlatform; architecture?: DesktopArchitecture } = {},
) {
  const query = new URLSearchParams({
    channel,
    platform: target.platform || 'windows',
    architecture: target.architecture || 'x64',
  })
  return api.get<PublicCurrentReleaseResponse>(`/api/releases/current?${query.toString()}`, {
    forceRefresh: true,
    silentError: true,
  })
}

export function getReleaseUpdatePolicy(params: {
  desktopVersion?: string
  productVersion?: string
  installationId?: string
  channel?: ReleaseChannel
  platform?: DesktopPlatform
  architecture?: DesktopArchitecture
}) {
  const query = new URLSearchParams({
    desktop_version: params.desktopVersion || '',
    product_version: params.productVersion || '',
    installation_id: params.installationId || '',
    channel: params.channel || 'stable',
    platform: params.platform || 'windows',
    architecture: params.architecture || 'x64',
  })
  return api.get<ReleaseUpdatePolicyResponse>(`/api/releases/policy?${query.toString()}`, {
    forceRefresh: true,
    silentError: true,
  })
}

export function recordDesktopUpdateEvent(payload: {
  installation_id: string
  from_version?: string
  to_version?: string
  event: DesktopUpdateEventName
  error_code?: string
  error_summary?: string
  occurred_at?: string
}) {
  return api.post<{ id: string; accepted: boolean }>('/api/releases/events', payload, {
    silentError: true,
  })
}

export function listAdminReleases(params: {
  page?: number
  pageSize?: number
  status?: string
  channel?: string
} = {}) {
  const query = new URLSearchParams({
    page: String(params.page || 1),
    page_size: String(params.pageSize || 50),
  })
  if (params.status) query.set('status', params.status)
  if (params.channel) query.set('channel', params.channel)
  return api.get<ReleaseListResponse>(`/api/admin/releases?${query.toString()}`, { forceRefresh: true })
}

export function getAdminRelease(releaseId: string) {
  return api.get<ProductRelease>(`/api/admin/releases/${encodeURIComponent(releaseId)}`, { forceRefresh: true })
}

export function createAdminRelease(payload: ReleaseDraftPayload) {
  return api.post<ProductRelease>('/api/admin/releases', payload)
}

export function updateAdminRelease(releaseId: string, payload: Partial<ReleaseDraftPayload>) {
  return api.patch<ProductRelease>(`/api/admin/releases/${encodeURIComponent(releaseId)}`, payload)
}

export function deleteAdminRelease(releaseId: string, reason = '') {
  const query = reason ? `?reason=${encodeURIComponent(reason)}` : ''
  return api.delete<void>(`/api/admin/releases/${encodeURIComponent(releaseId)}${query}`)
}

export function setAdminDesktopArtifact(releaseId: string, payload: DesktopArtifactPayload) {
  return api.put<ProductRelease>(`/api/admin/releases/${encodeURIComponent(releaseId)}/desktop-artifact`, payload)
}

export function removeAdminDesktopArtifact(
  releaseId: string,
  reason = '',
  target: { platform?: DesktopPlatform; architecture?: DesktopArchitecture } = {},
) {
  const query = new URLSearchParams({
    platform: target.platform || 'windows',
    architecture: target.architecture || 'x64',
  })
  if (reason) query.set('reason', reason)
  return api.delete<ProductRelease>(`/api/admin/releases/${encodeURIComponent(releaseId)}/desktop-artifact?${query.toString()}`)
}

function releaseAction(
  releaseId: string,
  action: 'validate' | 'reopen' | 'publish' | 'pause' | 'resume',
  reason: string,
  approveUnsignedDesktopVersion = '',
) {
  return api.post<ProductRelease>(`/api/admin/releases/${encodeURIComponent(releaseId)}/${action}`, {
    actor_type: 'admin',
    reason,
    approve_unsigned_desktop_version: approveUnsignedDesktopVersion,
  }, action === 'validate' ? { timeoutMs: 120_000 } : undefined)
}

export const validateAdminRelease = (releaseId: string, reason = '', approveUnsignedDesktopVersion = '') => releaseAction(releaseId, 'validate', reason, approveUnsignedDesktopVersion)
export function createValidateAdminReleaseTask(releaseId: string, reason = '', approveUnsignedDesktopVersion = '') {
  return api.post<TaskCreated>(`/api/admin/releases/${encodeURIComponent(releaseId)}/validate-task`, {
    actor_type: 'admin',
    reason,
    approve_unsigned_desktop_version: approveUnsignedDesktopVersion,
  })
}
export const reopenAdminRelease = (releaseId: string, reason = '') => releaseAction(releaseId, 'reopen', reason)
export const publishAdminRelease = (releaseId: string, reason = '', approveUnsignedDesktopVersion = '') => releaseAction(releaseId, 'publish', reason, approveUnsignedDesktopVersion)
export const pauseAdminRelease = (releaseId: string, reason = '') => releaseAction(releaseId, 'pause', reason)
export const resumeAdminRelease = (releaseId: string, reason = '') => releaseAction(releaseId, 'resume', reason)

export function updateAdminReleaseRollout(
  releaseId: string,
  payload: Partial<Pick<ReleaseDraftPayload,
    'update_policy' | 'min_supported_desktop_version' | 'force_after' | 'force_scope' | 'staging_percentage' | 'reason'>>,
) {
  return api.patch<ProductRelease>(`/api/admin/releases/${encodeURIComponent(releaseId)}/rollout`, {
    ...payload,
    actor_type: 'admin',
  })
}

export function listAdminReleaseAudits(releaseId = '') {
  const query = new URLSearchParams({ page: '1', page_size: '100' })
  if (releaseId) query.set('release_id', releaseId)
  return api.get<ReleaseAuditListResponse>(`/api/admin/releases/audits?${query.toString()}`, { forceRefresh: true })
}

export function listAdminDesktopUpdateEvents(toVersion = '') {
  const query = new URLSearchParams({ page: '1', page_size: '100' })
  if (toVersion) query.set('to_version', toVersion)
  return api.get<DesktopUpdateEventListResponse>(`/api/admin/releases/update-events?${query.toString()}`, { forceRefresh: true })
}
