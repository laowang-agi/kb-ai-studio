import api, { API_BASE_URL, LIST_GET_CACHE_TTL_MS, clearApiGetCache, type RequestOptions } from './client'
import { resolveProjectVideoUrl } from './projectMedia'
import { getTaskResult as getSharedTaskResult, type TaskCreated } from './tasks'
import { UPLOAD_LIMIT_BYTES, assertFileWithinLimit } from './uploadLimits'
import { assertAudioUploadFile } from './audioUploadFormats'

export type BgmLibraryItem = {
  id: string
  name: string
  description: string
  audioUrl: string
  sourceAudioFilename: string
  createdAt: string
  updatedAt: string
}

export type { TaskCreated, TaskResult } from './tasks'

export type ProcessBgmReferenceResult = {
  tempAudioId: string
  audioUrl: string
  sourceAudioFilename: string
}

export type GenerateBgmTaskRequest = {
  project_name: string
  video_path?: string
  source_generated_at?: number | null
  random_bgm: boolean
  bgm_library_entry_id?: string
  bgm_volume: number
  original_volume: number
  fade_in?: number
  fade_out?: number
}

export type GenerateBgmTaskResult = {
  video_url: string
  project_video_path: string
  source_video_path: string
  source_video_label: string
  source_generated_at?: number | null
  bgm_library_entry_id: string
  bgm_name: string
  bgm_audio_path: string
}

type UploadProgressOptions = Pick<RequestOptions, 'onUploadProgress'>

export const listBgmLibraryItems = async () => {
  const data = await api.get<{ items: BgmLibraryItem[] }>('/api/bgm-library', { cacheTtlMs: LIST_GET_CACHE_TTL_MS })
  return Array.isArray(data.items) ? data.items : []
}

export const processBgmReferenceAudio = async (payload: { file: File }, options?: UploadProgressOptions) => {
  assertFileWithinLimit(payload.file, UPLOAD_LIMIT_BYTES.bgm, 'BGM')
  assertAudioUploadFile(payload.file, UPLOAD_LIMIT_BYTES.bgm, 'bgm')
  const formData = new FormData()
  formData.append('file', payload.file)
  return api.postForm<TaskCreated>('/api/bgm-library/process-audio', formData, { timeoutMs: 180000, onUploadProgress: options?.onUploadProgress })
}

export const getBgmTaskResult = getSharedTaskResult

export const generateBgmTask = async (payload: GenerateBgmTaskRequest) => {
  return api.post<TaskCreated>('/api/bgm/task', payload, { timeoutMs: 180000 })
}

export const createBgmLibraryItem = async (payload: {
  name: string
  description: string
  tempAudioId: string
}) => {
  const result = await api.post<{ success: boolean; message: string; item: BgmLibraryItem }>('/api/bgm-library', payload, { timeoutMs: 120000 })
  clearApiGetCache('/api/bgm-library')
  return result
}

export const uploadBgmLibraryItem = async (payload: {
  file: File
  name: string
  description: string
}, options?: UploadProgressOptions) => {
  assertFileWithinLimit(payload.file, UPLOAD_LIMIT_BYTES.bgm, 'BGM')
  assertAudioUploadFile(payload.file, UPLOAD_LIMIT_BYTES.bgm, 'bgm')
  const formData = new FormData()
  formData.append('file', payload.file)
  formData.append('name', payload.name)
  formData.append('description', payload.description)
  const result = await api.postForm<{ success: boolean; message: string; item: BgmLibraryItem }>('/api/bgm-library/upload', formData, {
    timeoutMs: 180000,
    onUploadProgress: options?.onUploadProgress,
  })
  clearApiGetCache('/api/bgm-library')
  return result
}

export const updateBgmLibraryItem = async (
  itemId: string,
  payload: {
    name: string
    description: string
  },
) => {
  const result = await api.put<{ success: boolean; message: string; item: BgmLibraryItem }>(`/api/bgm-library/${encodeURIComponent(itemId)}`, payload, {
    timeoutMs: 120000,
  })
  clearApiGetCache('/api/bgm-library')
  return result
}

export const deleteBgmLibraryItem = async (itemId: string) => {
  const result = await api.delete<{ success: boolean; message: string }>(`/api/bgm-library/${encodeURIComponent(itemId)}`)
  clearApiGetCache('/api/bgm-library')
  return result
}

export const clearBgmLibraryItems = async () => {
  const result = await api.delete<{ success: boolean; message: string }>('/api/bgm-library/clear', { timeoutMs: 120000 })
  clearApiGetCache('/api/bgm-library')
  return result
}

export const discardTempBgmAudio = async (tempAudioId: string) => {
  const safeId = tempAudioId.trim()
  if (!safeId) return
  await api.delete<{ success: boolean; message: string }>(
    `/api/bgm-library/temp-audio/${encodeURIComponent(safeId)}`,
    { silentError: true },
  ).catch(() => undefined)
}

export function resolveBgmLibraryAudioUrl(audioUrl: string) {
  if (!audioUrl) return ''
  if (audioUrl.startsWith('http://') || audioUrl.startsWith('https://')) return audioUrl
  return `${API_BASE_URL}${audioUrl}`
}

export function resolveBgmVideoUrl(videoUrl: string, projectName?: string | null) {
  return resolveProjectVideoUrl(videoUrl, projectName)
}
