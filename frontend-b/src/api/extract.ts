import api, { type RequestOptions } from './client'
import { getTaskResult, type TaskCreated } from './tasks'
import { UPLOAD_LIMIT_BYTES, assertFileWithinLimit } from './uploadLimits'
import { assertAudioUploadFile } from './audioUploadFormats'

export { getTaskResult }
export type { TaskCreated, TaskResult } from './tasks'

export type ExtractResult = {
  text: string
  source_type: 'audio' | 'video' | 'link'
  platform?: string | null
  video_path?: string | null
  enhance_audio?: boolean
  file_paths?: Record<string, string>
  video_info?: Record<string, unknown> | null
  source_file_path?: string
}

type UploadProgressOptions = Pick<RequestOptions, 'onUploadProgress'>

export const extractTextFromLink = async (payload: {
  url: string
  enhanceAudio?: boolean
  projectName?: string
}) => {
  const formData = new FormData()
  formData.append('url', payload.url)
  formData.append('enhance_audio', String(payload.enhanceAudio ?? true))
  if (payload.projectName) formData.append('project_name', payload.projectName)
  return api.postForm<TaskCreated>('/extract/link', formData, { timeoutMs: 180000 })
}

export const extractTextFromVideo = async (payload: {
  file?: File
  filePath?: string
  enhanceAudio?: boolean
  projectName?: string
}, options?: UploadProgressOptions) => {
  assertFileWithinLimit(payload.file, UPLOAD_LIMIT_BYTES.extractVideo, '文案提取视频')
  const formData = new FormData()
  if (payload.file) {
    formData.append('file', payload.file)
  } else if (payload.filePath) {
    formData.append('file_path', payload.filePath)
  }
  formData.append('enhance_audio', String(payload.enhanceAudio ?? true))
  if (payload.projectName) formData.append('project_name', payload.projectName)
  return api.postForm<TaskCreated>('/extract/video', formData, { timeoutMs: 180000, onUploadProgress: options?.onUploadProgress })
}

export const extractTextFromAudio = async (payload: {
  file?: File
  filePath?: string
  enhanceAudio?: boolean
  projectName?: string
}, options?: UploadProgressOptions) => {
  assertFileWithinLimit(payload.file, UPLOAD_LIMIT_BYTES.audio, '音频')
  if (payload.file) assertAudioUploadFile(payload.file, UPLOAD_LIMIT_BYTES.audio)
  const formData = new FormData()
  if (payload.file) {
    formData.append('file', payload.file)
  } else if (payload.filePath) {
    formData.append('file_path', payload.filePath)
  }
  formData.append('enhance_audio', String(payload.enhanceAudio ?? false))
  if (payload.projectName) formData.append('project_name', payload.projectName)
  return api.postForm<TaskCreated>('/extract/audio', formData, { timeoutMs: 180000, onUploadProgress: options?.onUploadProgress })
}

export const rewriteText = async (payload: {
  text: string
  template?: string
  model?: string
  project_name?: string
  step_key?: string
  purpose?: 'topic_ideas' | 'topic_copy'
  generation_token?: string
}) => {
  return api.post<TaskCreated>('/rewrite', payload, { timeoutMs: 180000 })
}
