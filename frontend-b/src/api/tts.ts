import api, { API_BASE_URL, type RequestOptions } from './client'
import type { TaskCreated } from './extract'

type UploadProgressOptions = Pick<RequestOptions, 'onUploadProgress'>

export type TTSEngine = 'indextts2' | 'cosyvoice3'
export type TTSModeV3 = 'zero_shot'

export type TTSLanguageOption = {
  code: string
  id?: string
  name: string
  english_name?: string
  common?: boolean
}

export type TTSResponse = {
  audio_url: string
  engine: string
  duration?: number | null
  project_audio_path?: string | null
}

export async function cloneVoiceV2Upload(formData: FormData, options?: UploadProgressOptions) {
  return api.postForm<TTSResponse>('/api/tts/v2/clone-upload', formData, {
    timeoutMs: 300000,
    onUploadProgress: options?.onUploadProgress,
  })
}

export async function cloneVoiceV2FromLibrary(payload: {
  voice_id: string
  project_name?: string
  text: string
  speaking_speed: number
  volume?: number
  emo_vector?: number[]
  emotion_reference_id?: string
  emo_alpha: number
  low_vram?: boolean
}) {
  return api.post<TaskCreated>('/api/tts/v2/library-clone-task', payload, { timeoutMs: 300000 })
}

export async function cloneVoiceV3Upload(formData: FormData, options?: UploadProgressOptions) {
  return api.postForm<TTSResponse>('/api/tts/v3/clone-upload', formData, {
    timeoutMs: 300000,
    onUploadProgress: options?.onUploadProgress,
  })
}

export async function getSupportedLanguages() {
  const data = await api.get<{ languages: TTSLanguageOption[] }>('/api/tts/v3/languages')
  return Array.isArray(data.languages) ? data.languages : []
}

export async function cloneVoiceV3FromLibrary(payload: {
  voice_id?: string
  project_name?: string
  text: string
  prompt_text?: string
  speed: number
  volume?: number
  mode?: TTSModeV3
  language?: string
}) {
  return api.post<TaskCreated>('/api/tts/v3/library-clone-task', payload, { timeoutMs: 300000 })
}

export function resolveAudioUrl(audioUrl: string) {
  if (!audioUrl) return ''
  if (audioUrl.startsWith('http://') || audioUrl.startsWith('https://')) return audioUrl
  return `${API_BASE_URL}${audioUrl}`
}
