import api, { API_BASE_URL, type RequestOptions } from './client'
import type { TaskCreated } from './extract'
import { UPLOAD_LIMIT_BYTES, assertFileWithinLimit } from './uploadLimits'

export type PublishExecutionResult = {
  platform: string
  status: string
  message: string
}

export type ProjectPublishAssetResponse = {
  success: boolean
  message: string
  path: string
  url: string
  filename?: string
}

export type ProjectPublishTaskRequest = {
  video_path?: string | null
  selected_video_label?: string | null
  cover_path?: string | null
  title: string
  tags: string[]
  account_ids: string[]
  selected_platforms?: string[]
  publish_mode?: 'now' | 'scheduled'
  publish_at?: string | null
  declaration_type?: string | null
  use_custom_video?: boolean
  custom_video_path?: string | null
  custom_video_url?: string | null
  custom_video_name?: string | null
}

export type ProjectPublishTaskResult = {
  project_name: string
  step_key: string
  video_path: string
  cover_path: string
  title: string
  tags: string[]
  publish_at?: string | null
  selected_video_label?: string | null
  declaration_type?: string | null
  completed_at?: number | null
  results: Record<string, PublishExecutionResult>
}

export type ProjectDesktopPublishPrepareResponse = {
  project_name: string
  step_key: string
  video_path: string
  video_url: string
  cover_path: string
  cover_url: string
  selected_video_label: string
  title: string
  tags: string[]
  account_ids: string[]
  selected_platforms: string[]
  publish_at?: string | null
  declaration_type?: string | null
}

type UploadProgressOptions = Pick<RequestOptions, 'onUploadProgress'>

export type PublishCapability = {
  auto_publish_enabled: boolean
  local_browser_available?: boolean
  message: string
  desktop_download_url?: string | null
  desktop_downloads?: {
    windows_x64?: DesktopDownloadTarget
    macos_arm64?: DesktopDownloadTarget
  }
}

export type DesktopDownloadTarget = {
  platform: 'windows' | 'macos'
  architecture: 'x64' | 'arm64'
  available: boolean
  url: string
  install_mode?: 'manual' | 'automatic'
}

export function resolveProjectPublishCustomVideoUrl(projectName: string, cacheKey?: string | number | null) {
  if (!projectName) return ''
  const base = `${API_BASE_URL}/api/publish/project/${encodeURIComponent(projectName)}/custom-video`
  return cacheKey == null ? base : `${base}?t=${encodeURIComponent(String(cacheKey))}`
}

export async function getPublishCapability() {
  return api.get<PublishCapability>('/api/publish/capability', { timeoutMs: 10000, silentError: true })
}

export async function uploadProjectCustomPublishVideo(projectName: string, file: File, options?: UploadProgressOptions) {
  assertFileWithinLimit(file, UPLOAD_LIMIT_BYTES.publishVideo, '发布视频')
  const formData = new FormData()
  formData.append('file', file)
  return api.postForm<ProjectPublishAssetResponse>(
    `/api/publish/project/${encodeURIComponent(projectName)}/custom-video`,
    formData,
    { timeoutMs: 180000, onUploadProgress: options?.onUploadProgress },
  )
}

export async function createProjectPublishTask(projectName: string, payload: ProjectPublishTaskRequest) {
  return api.post<TaskCreated>(
    `/api/publish/project/${encodeURIComponent(projectName)}/task`,
    payload,
    { timeoutMs: 180000 },
  )
}

export async function prepareProjectDesktopPublish(projectName: string, payload: ProjectPublishTaskRequest) {
  return api.post<ProjectDesktopPublishPrepareResponse>(
    `/api/publish/project/${encodeURIComponent(projectName)}/desktop-prepare`,
    payload,
    { timeoutMs: 60000 },
  )
}

export async function completeProjectDesktopPublish(
  projectName: string,
  payload: ProjectPublishTaskRequest & {
    results: Record<string, PublishExecutionResult>
    completed_at?: number | null
    error?: string | null
  },
) {
  return api.post<ProjectPublishTaskResult>(
    `/api/publish/project/${encodeURIComponent(projectName)}/desktop-result`,
    payload,
    { timeoutMs: 60000, silentError: Boolean(payload.error) },
  )
}
