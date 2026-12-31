import api, { API_BASE_URL, LIST_GET_CACHE_TTL_MS, clearApiGetCache, type RequestOptions } from './client'
import { getTaskResult as getSharedTaskResult, type TaskCreated } from './tasks'
import { UPLOAD_LIMIT_BYTES, assertFileWithinLimit } from './uploadLimits'
import { assertAudioUploadFile } from './audioUploadFormats'

export type VoiceLibraryItem = {
  id: string
  name: string
  referenceText: string
  audioUrl: string
  sourceAudioFilename: string
  supportedEngines: string[]
  purificationEnabled: boolean
  recognitionEnabled: boolean
  createdAt: string
  updatedAt: string
}

export type { TaskCreated, TaskResult } from './tasks'

export type ProcessVoiceReferenceResult = {
  tempAudioId: string
  audioUrl: string
  recognizedText: string
  sourceAudioFilename: string
  purificationEnabled: boolean
  recognitionEnabled: boolean
  sourceDurationSeconds?: number
  preparedDurationSeconds?: number
  referenceOptimized?: boolean
}

export const listVoiceLibraryItems = async () => {
  const data = await api.get<{ items: VoiceLibraryItem[] }>('/api/voice-library', { cacheTtlMs: LIST_GET_CACHE_TTL_MS })
  return Array.isArray(data.items) ? data.items : []
}

type UploadProgressOptions = Pick<RequestOptions, 'onUploadProgress'>

export const processVoiceReferenceAudio = async (payload: {
  file: File
  enhanceAudio: boolean
  recognizeText: boolean
}, options?: UploadProgressOptions) => {
  assertFileWithinLimit(payload.file, UPLOAD_LIMIT_BYTES.audio, '音频')
  assertAudioUploadFile(payload.file, UPLOAD_LIMIT_BYTES.audio)
  const formData = new FormData()
  formData.append('file', payload.file)
  formData.append('enhance_audio', String(payload.enhanceAudio))
  formData.append('recognize_text', String(payload.recognizeText))
  return api.postForm<TaskCreated>('/api/voice-library/process-audio', formData, { timeoutMs: 180000, onUploadProgress: options?.onUploadProgress })
}

export const getTaskResult = getSharedTaskResult

export const createVoiceLibraryItem = async (payload: {
  name: string
  referenceText: string
  tempAudioId: string
}) => {
  const result = await api.post<{ success: boolean; message: string; item: VoiceLibraryItem }>('/api/voice-library', payload, { timeoutMs: 120000 })
  clearApiGetCache('/api/voice-library')
  return result
}

export const updateVoiceLibraryItem = async (
  itemId: string,
  payload: {
    name: string
    referenceText: string
  },
) => {
  const result = await api.put<{ success: boolean; message: string; item: VoiceLibraryItem }>(`/api/voice-library/${encodeURIComponent(itemId)}`, payload, { timeoutMs: 120000 })
  clearApiGetCache('/api/voice-library')
  return result
}

export const deleteVoiceLibraryItem = async (itemId: string) => {
  const result = await api.delete<{ success: boolean; message: string }>(`/api/voice-library/${encodeURIComponent(itemId)}`)
  clearApiGetCache('/api/voice-library')
  return result
}

export const clearVoiceLibraryItems = async () => {
  const result = await api.delete<{ success: boolean; message: string }>('/api/voice-library/clear', { timeoutMs: 120000 })
  clearApiGetCache('/api/voice-library')
  return result
}

export const discardTempVoiceAudio = async (tempAudioId: string) => {
  const safeId = tempAudioId.trim()
  if (!safeId) return
  await api.delete<{ success: boolean; message: string }>(
    `/api/voice-library/temp-audio/${encodeURIComponent(safeId)}`,
    { silentError: true },
  ).catch(() => undefined)
}

export function resolveVoiceLibraryAudioUrl(audioUrl: string) {
  if (!audioUrl) return ''
  if (audioUrl.startsWith('http://') || audioUrl.startsWith('https://')) return audioUrl
  return `${API_BASE_URL}${audioUrl}`
}
