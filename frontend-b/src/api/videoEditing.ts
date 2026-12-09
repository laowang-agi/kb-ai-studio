import api, { type RequestOptions } from './client'
import type { TaskCreated } from './extract'
import { resolveProjectVideoUrl } from './projectMedia'
import { UPLOAD_LIMIT_BYTES, assertFileWithinLimit } from './uploadLimits'

type UploadProgressOptions = Pick<RequestOptions, 'onUploadProgress'>

export type SmartEditingTaskRequest = {
  project_name: string
  reference_text?: string
  enable_silence_trim: boolean
  silence_threshold: number
  min_silence_duration: number
  keep_silence: number
  source_video_path?: string
  source_generated_at?: number | null
  enable_pip: boolean
  library_name?: string
  platform?: 'deepseek'
  deep_match: boolean
  pip_mode?: 'auto' | 'manual'
  manual_matches?: Array<{
    segment_id: string
    text: string
    start: number
    end: number
    gap_after?: number
    material_id: string
    material_path?: string
    material_source?: string
    pip_position?: 'top' | 'center' | 'bottom'
  }>
}

export type SmartEditManualTimelineTaskRequest = {
  project_name: string
  signature?: string
  reference_text?: string
  enable_silence_trim: boolean
  silence_threshold: number
  min_silence_duration: number
  keep_silence: number
}

export type SmartEditManualTimelineSegment = {
  segment_id: string
  text: string
  start: number
  end: number
  gap_after?: number
}

export type SmartEditManualTimelineTaskResult = {
  signature?: string
  segments: SmartEditManualTimelineSegment[]
  srt_path?: string
  timeline_video_path?: string
  final_duration?: number | null
  processing_steps?: string[]
}

export type SmartEditingTaskResult = {
  video_url: string
  project_video_path: string
  srt_path?: string
  trimmed_video_path?: string
  pip_video_path?: string
  final_duration?: number | null
  silence_trim_applied: boolean
  pip_applied: boolean
  pip_status?: 'disabled' | 'skipped' | 'success' | 'error' | string
  pip_error_message?: string
  pip_matches_count?: number
  matches_count?: number
  processing_steps?: string[]
}

export type SmartEditStaleTaskKind = 'smart_editing' | 'manual_timeline'

export type SmartEditStaleTaskReconcileResponse = {
  reconciled: boolean
  project: import('./project').ProjectState
}

export type ManualPipProjectMaterial = {
  id: string
  material_id: string
  file_name?: string
  filename?: string
  title?: string
  file_path: string
  thumbnail_path?: string
  video_url?: string
  thumbnail_url?: string
  source?: 'project' | string
}

export const generateSmartEditingTask = (payload: SmartEditingTaskRequest) => {
  return api.post<TaskCreated>('/api/video-editing/smart-editing-task', payload, { timeoutMs: 180000 })
}

export const generateSmartEditManualTimelineTask = (payload: SmartEditManualTimelineTaskRequest) => {
  return api.post<TaskCreated>('/api/video-editing/manual-timeline-task', payload, { timeoutMs: 180000 })
}

export const reconcileStaleSmartEditTask = (
  projectName: string,
  taskId: string,
  taskKind: SmartEditStaleTaskKind,
  errorMessage: string,
) => {
  return api.post<SmartEditStaleTaskReconcileResponse>(
    '/api/video-editing/reconcile-stale-task',
    {
      project_name: projectName,
      task_id: taskId,
      task_kind: taskKind,
      error_message: errorMessage,
    },
    { silentError: true },
  )
}

export const uploadManualPipProjectMaterial = (projectName: string, file: File, options?: UploadProgressOptions) => {
  assertFileWithinLimit(file, UPLOAD_LIMIT_BYTES.pipMaterial, '画中画素材')
  const formData = new FormData()
  formData.append('file', file)
  return api.postForm<{ success: boolean; message: string; material?: ManualPipProjectMaterial }>(
    `/api/video-editing/manual-pip-material/upload?project_name=${encodeURIComponent(projectName)}`,
    formData,
    { timeoutMs: 120000, onUploadProgress: options?.onUploadProgress },
  )
}

export const resolveSmartEditVideoUrl = (value?: string | null, projectName?: string | null) => {
  return resolveProjectVideoUrl(value, projectName)
}
