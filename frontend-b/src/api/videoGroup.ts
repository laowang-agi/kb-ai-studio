import api, { API_BASE_URL, type RequestOptions } from './client'
import type { TaskCreated } from './extract'
import { UPLOAD_LIMIT_BYTES, assertFilesWithinLimit } from './uploadLimits'

export type VideoGroupVideo = {
  index: number
  filename: string
  path: string
  thumbnail_url: string | null
  duration: number
  resolution: string
  fps: number | null
  orientation: string
  file_size: number | null
}

export type VideoGroupItem = {
  id: string
  name: string
  status: string
  video_count: number
  videos: VideoGroupVideo[]
  total_duration: number
  total_file_size: number
  created_at: string
}

export async function listVideoGroups() {
  const data = await api.get<{ total: number; groups: VideoGroupItem[] }>('/api/video-groups/list')
  return Array.isArray(data.groups) ? data.groups : []
}

export async function getVideoGroup(name: string) {
  const data = await api.get<{ success: boolean; message: string; data: VideoGroupItem | null }>(`/api/video-groups/${encodeURIComponent(name)}`)
  return data.data
}

export async function updateVideoGroup(name: string, payload: { name: string }) {
  return api.put<{ success: boolean; message: string; data: VideoGroupItem | null }>(`/api/video-groups/${encodeURIComponent(name)}`, payload, { timeoutMs: 120000 })
}

type UploadProgressOptions = Pick<RequestOptions, 'onUploadProgress'>

export async function prepareVideoGroup(files: File[], options?: UploadProgressOptions) {
  assertFilesWithinLimit(files, UPLOAD_LIMIT_BYTES.videoGroupVideo, '视频组素材')
  const formData = new FormData()
  files.forEach((file) => formData.append('videos', file))
  return api.postForm<TaskCreated>('/api/video-groups/prepare-upload-task', formData, {
    timeoutMs: 900000,
    onUploadProgress: options?.onUploadProgress,
  })
}

export async function commitVideoGroup(payload: {
  temp_group_id: string
  group_name: string
  keep_indices: number[]
}) {
  return api.post<{ success: boolean; message: string; data: VideoGroupItem | null }>('/api/video-groups/commit-upload', payload, { timeoutMs: 300000 })
}

export async function createVideoGroupFromUpload(payload: {
  name: string
  files: File[]
}, options?: UploadProgressOptions) {
  assertFilesWithinLimit(payload.files, UPLOAD_LIMIT_BYTES.videoGroupVideo, '视频组素材')
  const formData = new FormData()
  formData.append('name', payload.name)
  payload.files.forEach((file) => formData.append('videos', file))
  return api.postForm<{ success: boolean; message: string; data: VideoGroupItem | null }>('/api/video-groups/upload', formData, {
    timeoutMs: 300000,
    onUploadProgress: options?.onUploadProgress,
  })
}

export async function deleteVideoGroup(name: string) {
  return api.delete<{ success: boolean; message: string }>(`/api/video-groups/${encodeURIComponent(name)}`, { timeoutMs: 120000 })
}

export async function clearVideoGroups() {
  return api.delete<{ success: boolean; message: string }>('/api/video-groups/clear', { timeoutMs: 120000 })
}

export async function discardPreparedVideoGroup(tempGroupId: string) {
  const safeId = tempGroupId.trim()
  if (!safeId) return
  await api.delete<{ success: boolean; message: string }>(
    `/api/video-groups/temp/${encodeURIComponent(safeId)}`,
    { silentError: true },
  ).catch(() => undefined)
}

export function resolveVideoGroupThumbnailUrl(url: string | null) {
  if (!url) return ''
  if (url.startsWith('http://') || url.startsWith('https://')) return url
  return `${API_BASE_URL}${url}`
}
