import api, { API_BASE_URL, type RequestOptions } from './client'
import type { TaskCreated } from './extract'
import { UPLOAD_LIMIT_BYTES, assertFileWithinLimit } from './uploadLimits'
import { assertAudioUploadFile } from './audioUploadFormats'

export type MetahumanMode = 'single' | 'multi'
export type MetahumanCutTempo = 'fast_sales' | 'knowledge' | 'story' | 'news'

export type UploadedMetahumanDriverAudio = {
  audio_id: string
  audio_url: string
  filename: string
  file_size: number
  duration: number
}

export async function generateMetahumanVideoTask(payload: {
  project_name: string
  mode: MetahumanMode
  digital_human_id?: string
  video_group_name?: string
  cut_tempo?: MetahumanCutTempo
  enable_gfpgan?: boolean
  enable_motion?: boolean
  random_trim?: boolean
  pingpong_loop?: boolean
  batch_size?: number
  paste_method?: 'direct' | 'seamless' | 'mask' | 'mask_nose'
}) {
  return api.post<TaskCreated>('/api/video-generation/generate-task', payload, { timeoutMs: 300000 })
}

export async function generateMetahumanUploadTask(payload: {
  audioId?: string
  audioFile?: File
  mode: MetahumanMode
  digital_human_id?: string
  video_group_name?: string
  cut_tempo?: MetahumanCutTempo
  enable_gfpgan?: boolean
  enable_motion?: boolean
  random_trim?: boolean
  pingpong_loop?: boolean
  batch_size?: number
  paste_method?: 'direct' | 'seamless' | 'mask' | 'mask_nose'
}) {
  const formData = new FormData()
  if (payload.audioId) {
    formData.append('audio_id', payload.audioId)
  } else if (payload.audioFile) {
    assertFileWithinLimit(payload.audioFile, UPLOAD_LIMIT_BYTES.metahumanDriverAudio, '驱动音频')
    assertAudioUploadFile(payload.audioFile, UPLOAD_LIMIT_BYTES.metahumanDriverAudio)
    formData.append('audio_file', payload.audioFile)
  } else {
    throw new Error('请先上传驱动音频')
  }
  formData.append('mode', payload.mode)
  if (payload.digital_human_id) formData.append('digital_human_id', payload.digital_human_id)
  if (payload.video_group_name) formData.append('video_group_name', payload.video_group_name)
  if (payload.cut_tempo) formData.append('cut_tempo', payload.cut_tempo)
  formData.append('enable_gfpgan', String(payload.enable_gfpgan ?? false))
  formData.append('enable_motion', String(payload.enable_motion ?? false))
  formData.append('random_trim', String(payload.random_trim ?? false))
  formData.append('pingpong_loop', String(payload.pingpong_loop ?? false))
  formData.append('batch_size', String(payload.batch_size ?? 16))
  formData.append('paste_method', payload.paste_method ?? 'direct')
  return api.postForm<TaskCreated>('/api/video-generation/generate-upload-task', formData, { timeoutMs: 300000 })
}

export async function uploadMetahumanDriverAudio(file: File, options?: RequestOptions) {
  assertFileWithinLimit(file, UPLOAD_LIMIT_BYTES.metahumanDriverAudio, '驱动音频')
  assertAudioUploadFile(file, UPLOAD_LIMIT_BYTES.metahumanDriverAudio)
  const formData = new FormData()
  formData.append('audio_file', file)
  return api.postForm<UploadedMetahumanDriverAudio>('/api/video-generation/driver-audio', formData, {
    timeoutMs: 900000,
    ...options,
  })
}

export function resolveGeneratedVideoUrl(videoUrl: string) {
  if (!videoUrl) return ''
  if (videoUrl.startsWith('http://') || videoUrl.startsWith('https://')) return videoUrl
  return `${API_BASE_URL}${videoUrl}`
}

export function resolveDriverAudioUrl(audioUrl: string) {
  if (!audioUrl) return ''
  if (audioUrl.startsWith('http://') || audioUrl.startsWith('https://')) return audioUrl
  return `${API_BASE_URL}${audioUrl}`
}
