import api, { API_BASE_URL, type RequestOptions } from './client'
import type { TaskCreated } from './extract'
import { UPLOAD_LIMIT_BYTES, UPLOAD_LIMIT_COUNTS, assertFileCountWithinLimit, assertFileWithinLimit, assertFilesWithinLimit } from './uploadLimits'

export type DigitalHumanItem = {
  id: string
  name: string
  description: string | null
  tags: string[]
  status: string
  original_filename: string | null
  video_path: string
  thumbnail_path: string | null
  duration: number | null
  resolution: string | null
  fps: number | null
  file_size: number | null
  created_at: string
  updated_at: string
}

export type PreparedDigitalHumanItem = {
  temp_id: string
  original_name: string
  suggested_name: string
  thumbnail_url: string
  duration: number | null
  resolution: string | null
  fps: number | null
  file_size: number | null
}

type DigitalHumanResponse = {
  success: boolean
  message: string
  data: DigitalHumanItem | null
}

export async function listDigitalHumans() {
  const data = await api.get<{ total: number; digital_humans: DigitalHumanItem[] }>('/api/digital-humans/list')
  return Array.isArray(data.digital_humans) ? data.digital_humans : []
}

export async function getDigitalHuman(itemId: string) {
  return api.get<DigitalHumanItem>(`/api/digital-humans/${encodeURIComponent(itemId)}`)
}

type UploadProgressOptions = Pick<RequestOptions, 'onUploadProgress'>

export async function prepareDigitalHumans(files: File[], options?: UploadProgressOptions) {
  assertFileCountWithinLimit(files, UPLOAD_LIMIT_COUNTS.digitalHumanVideos, '数字人素材')
  assertFilesWithinLimit(files, UPLOAD_LIMIT_BYTES.digitalHumanVideo, '数字人素材')
  const formData = new FormData()
  files.forEach((file) => formData.append('videos', file))
  return api.postForm<TaskCreated>('/api/digital-humans/prepare-upload-task', formData, {
    timeoutMs: 900000,
    onUploadProgress: options?.onUploadProgress,
  })
}

export async function commitDigitalHumans(items: Array<{ temp_id: string; name: string; tags: string[]; description?: string }>) {
  return api.post<{ total: number; digital_humans: DigitalHumanItem[] }>('/api/digital-humans/commit-upload', { items }, { timeoutMs: 300000 })
}

export async function discardPreparedDigitalHuman(tempId: string) {
  return api.delete<{ success: boolean; message: string }>(
    `/api/digital-humans/temp/${encodeURIComponent(tempId)}`,
    { timeoutMs: 120000, silentError: true },
  )
}

export async function discardPreparedDigitalHumans(tempIds: string[]) {
  const uniqueIds = Array.from(new Set(tempIds.map((id) => id.trim()).filter(Boolean)))
  await Promise.allSettled(uniqueIds.map((tempId) => discardPreparedDigitalHuman(tempId)))
}

export async function createDigitalHuman(payload: {
  file: File
  name: string
  description: string
}, options?: UploadProgressOptions) {
  assertFileWithinLimit(payload.file, UPLOAD_LIMIT_BYTES.digitalHumanVideo, '数字人素材')
  const formData = new FormData()
  formData.append('video', payload.file)
  formData.append('name', payload.name)
  formData.append('description', payload.description)
  return api.postForm<DigitalHumanResponse>('/api/digital-humans/upload', formData, {
    timeoutMs: 300000,
    onUploadProgress: options?.onUploadProgress,
  })
}

export async function createDigitalHumansBatch(payload: {
  files: File[]
  names: string[]
  description: string
}, options?: UploadProgressOptions) {
  assertFileCountWithinLimit(payload.files, UPLOAD_LIMIT_COUNTS.digitalHumanVideos, '数字人素材')
  assertFilesWithinLimit(payload.files, UPLOAD_LIMIT_BYTES.digitalHumanVideo, '数字人素材')
  const formData = new FormData()
  payload.files.forEach((file) => formData.append('videos', file))
  formData.append('names_json', JSON.stringify(payload.names))
  formData.append('description', payload.description)
  return api.postForm<{
    success: boolean
    created_count: number
    error_count: number
    items: DigitalHumanItem[]
    errors: Array<{ file: string; error: string }>
    message: string
  }>('/api/digital-humans/upload-batch', formData, {
    timeoutMs: 300000,
    onUploadProgress: options?.onUploadProgress,
  })
}

export async function updateDigitalHuman(
  itemId: string,
  payload: {
    name: string
    description: string
  },
) {
  return api.put<DigitalHumanResponse>(`/api/digital-humans/${encodeURIComponent(itemId)}`, payload, { timeoutMs: 120000 })
}

export async function deleteDigitalHuman(itemId: string) {
  return api.delete<{ success: boolean; message: string }>(`/api/digital-humans/${encodeURIComponent(itemId)}`, { timeoutMs: 120000 })
}

export async function clearDigitalHumans() {
  return api.delete<{ success: boolean; message: string }>('/api/digital-humans/clear', { timeoutMs: 120000 })
}

export function resolveDigitalHumanThumbnailUrl(itemId: string) {
  return `${API_BASE_URL}/api/digital-humans/${encodeURIComponent(itemId)}/thumbnail`
}

export function resolvePreparedDigitalHumanThumbnailUrl(tempId: string) {
  return `${API_BASE_URL}/api/digital-humans/temp/${encodeURIComponent(tempId)}/thumbnail`
}

export function resolveDigitalHumanVideoUrl(itemId: string) {
  return `${API_BASE_URL}/api/digital-humans/${encodeURIComponent(itemId)}/video`
}
