import api from './client'
import type { TaskCreated } from './extract'
import { resolveProjectVideoUrl } from './projectMedia'
import type { SubtitleTemplateStyle } from './subtitleTemplate'

export type SubtitleRenderTaskRequest = {
  project_name: string
  step_key?: string
  video_path?: string
  source_generated_at?: number | null
  srt_path?: string
  template_id?: string
  title_text?: string
  style?: SubtitleTemplateStyle
  caption_overrides?: Record<string, Record<string, string | number | boolean>>
}

export type SubtitleGenerateTaskRequest = {
  project_name: string
  step_key?: string
  video_path?: string
  source_generated_at?: number | null
  language?: string
  initial_prompt?: string
}

export type SubtitleGenerateTaskResult = {
  srt_path: string
  segments: Array<Record<string, unknown>>
  source_video_path: string
  source_video_label: string
  source_generated_at?: number | null
}

export type SubtitleRenderTaskResult = {
  video_url: string
  project_video_path: string
  srt_path: string
  source_video_path: string
  source_video_label: string
  source_generated_at?: number | null
  render_engine?: 'hyperframes'
  render_elapsed_ms?: number
  render_metrics?: Record<string, unknown>
}

export type SubtitleCompositionResponse = {
  success: boolean
  html: string
  width: number
  height: number
  fps: number
  duration: number
}

export type SubtitleSegment = {
  text: string
  start: number
  end: number
}

export const generateSubtitleTask = (payload: SubtitleGenerateTaskRequest) => {
  return api.post<TaskCreated>('/subtitle/generate-task', payload, { timeoutMs: 180000 })
}

export const renderSubtitleTask = (payload: SubtitleRenderTaskRequest) => {
  return api.post<TaskCreated>('/subtitle/render-task', payload, { timeoutMs: 180000 })
}

export const buildSubtitlePreviewComposition = (projectName: string, payload: SubtitleRenderTaskRequest) => {
  return api.post<SubtitleCompositionResponse>(
    `/subtitle/project/${encodeURIComponent(projectName)}/preview-composition`,
    payload,
    { timeoutMs: 60000 },
  )
}

export const getSubtitleSegments = (payload: { srt_path: string }) => {
  return api.post<{ srt_path: string; segments: SubtitleSegment[] }>('/subtitle/segments', payload, { timeoutMs: 180000 })
}

export const resolveSubtitleVideoUrl = (value?: string | null, projectName?: string | null) => {
  return resolveProjectVideoUrl(value, projectName)
}

export const extractKeywords = (payload: { project_name?: string; srt_path?: string }) => {
  return api.post<{ keywords: string[] }>('/subtitle/extract-keywords', payload, { timeoutMs: 60000 })
}
