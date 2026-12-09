import api, { API_BASE_URL, getAuthHeaders, type RequestOptions } from './client'
import type { TaskCreated } from './extract'
import {
  normalizeTemplateLibrary,
  type TemplateLibraryResponse,
  type TemplateQuota,
} from './templateQuota'

type UploadProgressOptions = Pick<RequestOptions, 'onUploadProgress'>

export type SubtitleTemplateStyle = {
  font_name: string
  font_size: number
  margin_bottom: number
  margin_lr: number
  font_color: string
  stroke_color: string
  stroke_width: number
  italic: boolean
  bold: boolean
  underline?: boolean
  keyword_enable: boolean
  keywords: string[]
  shadow_color?: string
  shadow_alpha?: number
  shadow_depth?: number
  shadow_blur?: number
  shadow_angle?: number
  bg_opacity?: number
  bg_color?: string
  bg_padding?: number // deprecated, kept for backward compat
  bg_width_offset?: number
  bg_height_offset?: number
  bg_radius?: number
  align?: string
  position_x?: number
  position_y?: number
  is_vertical?: boolean
  angle?: number
  letter_spacing?: number
  line_spacing?: number
  smart_wrap?: boolean
  animation?: string
  highlight_scale?: number
  // 标题字幕 (Top Fixed Title)
  title_enable?: boolean
  title_font_name?: string
  title_font_size?: number
  title_font_color?: string
  title_stroke_color?: string
  title_stroke_width?: number
  title_bold?: boolean
  title_italic?: boolean
  title_shadow_color?: string
  title_shadow_alpha?: number
  title_shadow_depth?: number
  title_shadow_blur?: number
  title_shadow_angle?: number
  title_bg_opacity?: number
  title_bg_color?: string
  title_bg_padding?: number
  title_bg_width_offset?: number
  title_bg_height_offset?: number
  title_bg_radius?: number
  title_align?: string
  title_position_x?: number
  title_position_y?: number
  title_angle?: number
  title_letter_spacing?: number
  title_start_time?: number
  title_duration?: number
  title_animation?: string
  title_is_vertical?: boolean

  // 关键词扩展样式
  keyword_font_name?: string | null
  keyword_font_size?: number | null
  keyword_font_color?: string | null
  keyword_stroke_color?: string | null
  keyword_stroke_width?: number | null
  keyword_italic?: boolean
  keyword_bold?: boolean
  keyword_shadow_color?: string | null
  keyword_shadow_alpha?: number | null
  keyword_shadow_depth?: number | null
  keyword_shadow_blur?: number | null
  keyword_shadow_angle?: number | null
  keyword_bg_opacity?: number | null
  keyword_bg_color?: string | null
  keyword_bg_padding?: number | null
  keyword_bg_width_offset?: number | null
  keyword_bg_height_offset?: number | null
  keyword_bg_radius?: number | null
}

export type SubtitleTemplate = {
  id: string
  name: string
  description: string
  style: SubtitleTemplateStyle
  previewMode?: 'standard' | 'project_snapshot'
  previewVideoPath?: string
  previewCoverPath?: string
  previewSrtPath?: string
  previewTitleText?: string
  previewDurationSec?: number
  isSystem?: boolean
  isDefault: boolean
  updatedAt: string
}

export type SaveSubtitleTemplateFromWorkflowTaskRequest = {
  template_id?: string
  project_name: string
  step_key?: string
  template_name: string
  description?: string
  style: SubtitleTemplateStyle
  source_video_path: string
  source_srt_path: string
  title_text?: string
}

export type SubtitleTemplatePreviewCompositionResponse = {
  success: boolean
  html: string
  width: number
  height: number
  fps: number
  duration: number
}

export type SubtitleTemplatePreviewCompositionRequest = {
  template_id?: string
  preview_mode: 'standard' | 'project_snapshot'
  style: SubtitleTemplateStyle
  title_text?: string
}

export const getSubtitleTemplateLibrary = async (): Promise<{
  templates: SubtitleTemplate[]
  quota: TemplateQuota
}> => {
  const data = await api.get<TemplateLibraryResponse<SubtitleTemplate>>('/api/subtitle-templates')
  return normalizeTemplateLibrary(data)
}

export const listSubtitleTemplates = async (): Promise<SubtitleTemplate[]> => {
  return (await getSubtitleTemplateLibrary()).templates
}

export const getSubtitleTemplate = async (templateId: string) => {
  return api.get<SubtitleTemplate>(`/api/subtitle-templates/${encodeURIComponent(templateId)}`)
}

export const createSubtitleTemplate = async (template: SubtitleTemplate) => {
  return api.post<{ success: boolean; message: string; template: SubtitleTemplate }>(
    '/api/subtitle-templates',
    { template },
  )
}

export const saveSubtitleTemplateFromWorkflowTask = async (payload: SaveSubtitleTemplateFromWorkflowTaskRequest) => {
  return api.post<TaskCreated>('/api/subtitle-templates/save-from-workflow-task', payload, { timeoutMs: 180000 })
}

export const buildSubtitleTemplatePreviewComposition = async (payload: SubtitleTemplatePreviewCompositionRequest) => {
  return api.post<SubtitleTemplatePreviewCompositionResponse>(
    '/api/subtitle-templates/preview-composition',
    payload,
    { timeoutMs: 60000 },
  )
}

export const updateSubtitleTemplate = async (template: SubtitleTemplate) => {
  return api.put<{ success: boolean; message: string; template: SubtitleTemplate }>(
    `/api/subtitle-templates/${encodeURIComponent(template.id)}`,
    { template },
  )
}

export const deleteSubtitleTemplate = async (templateId: string) => {
  return api.delete<{ success: boolean; message: string }>(`/api/subtitle-templates/${encodeURIComponent(templateId)}`)
}

export const clearSubtitleTemplates = async () => {
  return api.delete<{ success: boolean; message: string }>('/api/subtitle-templates/clear', { timeoutMs: 120000 })
}

export const setDefaultSubtitleTemplate = async (templateId: string) => {
  return api.post<{ success: boolean; message: string; template_id: string }>(
    `/api/subtitle-templates/${encodeURIComponent(templateId)}/set-default`,
    {},
  )
}

export const exportSubtitleTemplatePackage = async (): Promise<Blob> => {
  const controller = new AbortController()
  const timeout = window.setTimeout(() => controller.abort(), 120000)
  const headers = getAuthHeaders()

  try {
    const response = await fetch(`${API_BASE_URL}/api/subtitle-templates/package/export`, {
      headers,
      signal: controller.signal,
      credentials: 'include',
    })
    if (!response.ok) {
      const data = await response.json().catch(() => null)
      throw new Error(data?.detail || data?.message || '字幕模板导出失败')
    }
    return response.blob()
  } catch (error: unknown) {
    if (error instanceof DOMException && error.name === 'AbortError') {
      throw new Error('字幕模板导出超时，请稍后重试')
    }
    throw error
  } finally {
    window.clearTimeout(timeout)
  }
}

export const importSubtitleTemplatePackage = async (file: File, options?: UploadProgressOptions) => {
  const formData = new FormData()
  formData.append('file', file)
  return api.postForm<{ success: boolean; message: string; imported: number; templates: SubtitleTemplate[] }>(
    '/api/subtitle-templates/package/import',
    formData,
    { timeoutMs: 120000, onUploadProgress: options?.onUploadProgress },
  )
}

export type FontFileInfo = {
  id: string
  display_name?: string
  weight?: number
  style?: string
  url?: string
}

export type FontInfo = {
  display_name: string
  file_name: string
  family?: string
  source?: 'project' | 'system'
  supports_cjk?: boolean
  files?: FontFileInfo[]
}

const DEFAULT_SUBTITLE_FALLBACK_FONT_FAMILY = 'Alibaba PuHuiTi 3.0'
let subtitleFallbackFontFamily = DEFAULT_SUBTITLE_FALLBACK_FONT_FAMILY

export const getSubtitleFallbackFontFamily = () => subtitleFallbackFontFamily || DEFAULT_SUBTITLE_FALLBACK_FONT_FAMILY

export const listSubtitleFonts = async (): Promise<FontInfo[]> => {
  const data = await api.get<{ fonts: FontInfo[]; fallback_family?: string }>('/subtitle/fonts')
  subtitleFallbackFontFamily = String(data.fallback_family || DEFAULT_SUBTITLE_FALLBACK_FONT_FAMILY).trim() || DEFAULT_SUBTITLE_FALLBACK_FONT_FAMILY
  return Array.isArray(data.fonts) ? data.fonts : []
}

export const STANDARD_SUBTITLE_TEMPLATE_PREVIEW_ASSET_VERSION = 'greenscreen-v2'
export const STANDARD_SUBTITLE_TEMPLATE_PREVIEW_VIDEO_URL = `${API_BASE_URL}/api/subtitle-templates/preview-video?v=${STANDARD_SUBTITLE_TEMPLATE_PREVIEW_ASSET_VERSION}`
export const STANDARD_SUBTITLE_TEMPLATE_PREVIEW_COVER_URL = `${API_BASE_URL}/api/subtitle-templates/preview-cover?v=${STANDARD_SUBTITLE_TEMPLATE_PREVIEW_ASSET_VERSION}`
export const STANDARD_SUBTITLE_TEMPLATE_PREVIEW_SRT_PATH = 'media/generated/subtitle_templates/__system__/greenscreen_demo_9x16.srt'

export const resolveSubtitleTemplatePreviewVideoUrl = (template?: Pick<SubtitleTemplate, 'id' | 'previewMode' | 'previewVideoPath'> | null) => {
  if (template?.previewMode === 'project_snapshot' && template.previewVideoPath) {
    return `${API_BASE_URL}/api/subtitle-templates/${encodeURIComponent(template.id)}/preview-video`
  }
  return STANDARD_SUBTITLE_TEMPLATE_PREVIEW_VIDEO_URL
}

export const resolveSubtitleTemplatePreviewCoverUrl = (template?: Pick<SubtitleTemplate, 'id' | 'previewMode' | 'previewCoverPath'> | null) => {
  if (template?.previewMode === 'project_snapshot' && template.previewCoverPath) {
    return `${API_BASE_URL}/api/subtitle-templates/${encodeURIComponent(template.id)}/preview-cover`
  }
  return STANDARD_SUBTITLE_TEMPLATE_PREVIEW_COVER_URL
}
