import api, { API_BASE_URL, LIST_GET_CACHE_TTL_MS, clearApiGetCache, type RequestOptions } from './client'
import { UPLOAD_LIMIT_BYTES, assertFileWithinLimit } from './uploadLimits'
import { assertAudioUploadFile } from './audioUploadFormats'

export type EmotionReferenceItem = {
  id: string
  name: string
  description: string
  audioUrl: string
  sourceAudioFilename: string
  purificationEnabled: boolean
  createdAt: string
  updatedAt: string
}

export type ProcessEmotionReferenceResult = {
  tempAudioId: string
  audioUrl: string
  sourceAudioFilename: string
  purificationEnabled: boolean
}

export const listEmotionReferenceItems = async () => {
  const data = await api.get<{ items: EmotionReferenceItem[] }>('/api/emotion-reference', { cacheTtlMs: LIST_GET_CACHE_TTL_MS })
  return Array.isArray(data.items) ? data.items : []
}

type UploadProgressOptions = Pick<RequestOptions, 'onUploadProgress'>

export const processEmotionReferenceAudio = async (payload: {
  file: File
  enhanceAudio: boolean
}, options?: UploadProgressOptions) => {
  assertFileWithinLimit(payload.file, UPLOAD_LIMIT_BYTES.audio, '音频')
  assertAudioUploadFile(payload.file, UPLOAD_LIMIT_BYTES.audio)
  const formData = new FormData()
  formData.append('file', payload.file)
  formData.append('enhance_audio', String(payload.enhanceAudio))
  return api.postForm<{ task_id: string; status: string }>('/api/emotion-reference/process-audio', formData, {
    timeoutMs: 180000,
    onUploadProgress: options?.onUploadProgress,
  })
}

export const createEmotionReferenceItem = async (payload: {
  name: string
  description: string
  tempAudioId: string
}) => {
  const result = await api.post<{ success: boolean; message: string; item: EmotionReferenceItem }>('/api/emotion-reference', payload, { timeoutMs: 120000 })
  clearApiGetCache('/api/emotion-reference')
  return result
}

export const updateEmotionReferenceItem = async (
  itemId: string,
  payload: {
    name: string
    description: string
  },
) => {
  const result = await api.put<{ success: boolean; message: string; item: EmotionReferenceItem }>(`/api/emotion-reference/${encodeURIComponent(itemId)}`, payload, { timeoutMs: 120000 })
  clearApiGetCache('/api/emotion-reference')
  return result
}

export const deleteEmotionReferenceItem = async (itemId: string) => {
  const result = await api.delete<{ success: boolean; message: string }>(`/api/emotion-reference/${encodeURIComponent(itemId)}`)
  clearApiGetCache('/api/emotion-reference')
  return result
}

export const clearEmotionReferenceItems = async () => {
  const result = await api.delete<{ success: boolean; message: string }>('/api/emotion-reference/clear', { timeoutMs: 120000 })
  clearApiGetCache('/api/emotion-reference')
  return result
}

export const discardTempEmotionAudio = async (tempAudioId: string) => {
  const safeId = tempAudioId.trim()
  if (!safeId) return
  await api.delete<{ success: boolean; message: string }>(
    `/api/emotion-reference/temp-audio/${encodeURIComponent(safeId)}`,
    { silentError: true },
  ).catch(() => undefined)
}

export function resolveEmotionReferenceAudioUrl(audioUrl: string) {
  if (!audioUrl) return ''
  if (audioUrl.startsWith('http://') || audioUrl.startsWith('https://')) return audioUrl
  return `${API_BASE_URL}${audioUrl}`
}
