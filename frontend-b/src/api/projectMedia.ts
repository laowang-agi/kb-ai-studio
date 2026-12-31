import { API_BASE_URL } from './client'

const PROJECT_VIDEO_ENDPOINTS = [
  { marker: '/03_', endpoint: '/api/video-generation/project-video' },
  { marker: '/04_', endpoint: '/api/video-editing/project-video' },
  { marker: '/05_', endpoint: '/subtitle/project-video' },
  { marker: '/06_', endpoint: '/api/bgm/project-video' },
  { marker: '/07_', endpoint: '/api/cover/project-video' },
]

function normalizeMediaPath(value: string) {
  return value.replace(/\\/g, '/').replace(/[?#].*$/, '').trim()
}

function extractProjectNameFromPath(path: string) {
  const userScopedMatch = path.match(/\/projects\/_users\/[^/]+\/([^/]+)\//)
  if (userScopedMatch) {
    return decodeURIComponent(userScopedMatch[1]).replace(/-[0-9a-f]{8}$/i, '')
  }
  const match = path.match(/\/projects\/([^/]+)\//)
  return match ? decodeURIComponent(match[1]) : ''
}

function isLocalProjectPath(path: string) {
  return /^[a-zA-Z]:\//.test(path) || path.includes('/backend/data/projects/')
}

export function resolveProjectVideoUrl(value?: string | null, projectName?: string | null) {
  if (!value) return ''
  if (/^https?:\/\//i.test(value)) return value

  const normalized = normalizeMediaPath(value)
  const localProjectPath = isLocalProjectPath(normalized)
  const filename = normalized.split('/').filter(Boolean).pop()
  const resolvedProjectName = (projectName || '').trim() || extractProjectNameFromPath(normalized)

  if (localProjectPath && resolvedProjectName && filename) {
    const match = PROJECT_VIDEO_ENDPOINTS.find(item => normalized.includes(item.marker))
    if (match) {
      return `${API_BASE_URL}${match.endpoint}/${encodeURIComponent(resolvedProjectName)}/${encodeURIComponent(filename)}`
    }
  }

  if (value.startsWith('/')) return `${API_BASE_URL}${value}`
  return `${API_BASE_URL}/${value.replace(/^\/+/, '')}`
}
