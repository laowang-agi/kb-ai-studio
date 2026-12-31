import api, { API_BASE_URL } from './client'

export type AdminUserWorksUser = {
  id: string
  username: string
  role: string
  status: string
  created_at: string
  last_login_at: string
  work_count: number
  is_legacy: boolean
}

export type AdminUserWorksUserPage = {
  items: AdminUserWorksUser[]
  total: number
  page: number
  page_size: number
  total_pages: number
}

export type AdminUserWorkStatus = 'all' | 'published' | 'unpublished'

export type AdminUserWork = {
  project_id: string
  project_name: string
  created_at: string
  updated_at: string
  completed_steps: number
  total_steps: number
  status_label: string
  current_step: number
  project_status?: string
  batch_running?: boolean
  step_statuses: Record<string, boolean>
  has_cover: boolean
  has_final_video: boolean
  final_video_duration_seconds: number | null
  publish_title: string
  publish_tags: string[]
  cover_thumbnail_url: string | null
  final_video_url: string | null
}

export type AdminUserWorksPage = {
  user: Pick<AdminUserWorksUser, 'id' | 'username' | 'role' | 'status' | 'is_legacy'>
  items: AdminUserWork[]
  total: number
  page: number
  page_size: number
  total_pages: number
  counts: {
    all: number
    published: number
    unpublished: number
  }
}

export async function listAdminUserWorksUsers(params: {
  q?: string
  page?: number
  pageSize?: number
} = {}) {
  const query = new URLSearchParams()
  if (params.q?.trim()) query.set('q', params.q.trim())
  query.set('page', String(positiveInteger(params.page, 1)))
  query.set('page_size', String(positiveInteger(params.pageSize, 20)))
  return api.get<AdminUserWorksUserPage>(`/api/admin/user-works/users?${query}`, {
    forceRefresh: true,
    cacheTtlMs: 0,
    silentError: true,
  })
}

export async function listAdminUserWorks(params: {
  userId: string
  page?: number
  pageSize?: number
  status?: AdminUserWorkStatus
  search?: string
}) {
  const query = new URLSearchParams()
  query.set('user_id', params.userId)
  query.set('page', String(positiveInteger(params.page, 1)))
  query.set('page_size', String(positiveInteger(params.pageSize, 20)))
  query.set('status', params.status || 'all')
  if (params.search?.trim()) query.set('search', params.search.trim())
  return api.get<AdminUserWorksPage>(`/api/admin/user-works?${query}`, {
    forceRefresh: true,
    cacheTtlMs: 0,
    silentError: true,
  })
}

export function resolveAdminUserWorkMediaUrl(path: string | null | undefined, cacheKey?: string | number | null) {
  const normalized = String(path || '').trim()
  if (!/^\/api\/admin\/user-works\/media\/[^/?#]+\/(?:cover-thumbnail|final-video)$/.test(normalized)) return ''
  const base = `${API_BASE_URL}${normalized}`
  return cacheKey == null ? base : `${base}?t=${encodeURIComponent(String(cacheKey))}`
}

function positiveInteger(value: number | undefined, fallback: number) {
  return Number.isInteger(value) && Number(value) > 0 ? Number(value) : fallback
}
