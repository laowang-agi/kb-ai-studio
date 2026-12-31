import api, { API_BASE_URL, type RequestOptions } from './client'
import type { TaskCreated } from './extract'
import { resolveProjectVideoUrl } from './projectMedia'
import { UPLOAD_LIMIT_BYTES, assertFileWithinLimit } from './uploadLimits'
import { WORKFLOW_COVER_STYLE_DEFAULTS } from '../config/workflowStepDefaults'

export type CoverSourceMode = 'clean_first_frame'
export type CustomCoverMode = 'image_only' | 'overlay_text'
export type CoverCompositionTemplate = 'classic-title' | 'launch-lockup' | 'aurora-end-card' | string

export type CoverStyleDraft = {
  image_blur_strength: number
  font: string
  font_size: number
  bottom_margin: number
  left_margin: number
  align: string
  angle: number
  letter_spacing: number
  is_vertical: boolean
  position_x: number
  position_y: number
  font_color: string
  stroke_color: string
  stroke_width: number
  shadow_color: string
  shadow_alpha: number
  shadow_depth: number
  shadow_blur: number
  shadow_angle: number
  bg_opacity: number
  bg_color: string
  bg_width_offset: number
  bg_height_offset: number
  bg_radius: number
  italic: boolean
  bold: boolean
}

export type CoverTextBindingContent = {
  type: 'binding'
  key: 'generated_title'
}

export type CoverTextLiteralContent = {
  type: 'literal'
  text: string
}

export type CoverTextLayerStyle = Omit<CoverStyleDraft, 'image_blur_strength'>

export type CoverTextLayer = {
  id: string
  name: string
  role: 'primary' | 'free'
  visible: boolean
  locked: boolean
  content: CoverTextBindingContent | CoverTextLiteralContent
  style: CoverTextLayerStyle
}

/**
 * v2 cover text layout. Layers are stored bottom-to-top; the final array item is
 * the visually topmost layer. image_blur_strength is canvas state and is kept
 * outside text layers even though the legacy CoverStyleDraft still contains it.
 */
export type CoverTextLayout = {
  schema_version: 2
  canvas: {
    image_blur_strength: number
  }
  layers: CoverTextLayer[]
}

export type ProjectCoverPreviewRequest = CoverStyleDraft & {
  title_text: string
  text_layout?: CoverTextLayout
  cover_enabled: boolean
  source_mode: CoverSourceMode
  custom_cover_path?: string | null
  custom_cover_asset_version?: string
  custom_cover_mode: CustomCoverMode
  template_id?: string
  composition_template?: CoverCompositionTemplate
}

export type ProjectCoverApplyTaskRequest = ProjectCoverPreviewRequest & {
  source_video_path?: string | null
  manual_title_text?: string
  render_title_text?: string
  binding_overrides?: Partial<Record<'generated_title', string>>
}

export type ProjectCoverAssetResponse = {
  success: boolean
  message: string
  path: string
  url: string
  asset_version: string
}

export type ProjectCoverApplyTaskResult = {
  video_url: string
  project_video_path: string
  cover_image_path: string
  source_video_path: string
  source_video_label: string
  generated_at?: number
  render_engine?: 'hyperframes'
}

export type ProjectCoverCompositionResponse = {
  success: boolean
  html: string
  width: number
  height: number
  composition_template: string
}

export const DEFAULT_COVER_STYLE: CoverStyleDraft = {
  ...(WORKFLOW_COVER_STYLE_DEFAULTS as CoverStyleDraft),
}

export function resolveProjectDefaultCoverUrl(projectName: string, cacheKey?: string | number | null) {
  if (!projectName) return ''
  const base = `${API_BASE_URL}/api/cover/project/${encodeURIComponent(projectName)}/default-image`
  return cacheKey == null ? base : `${base}?t=${encodeURIComponent(String(cacheKey))}`
}

export function resolveProjectCustomCoverUrl(projectName: string, cacheKey?: string | number | null) {
  if (!projectName) return ''
  const base = `${API_BASE_URL}/api/cover/project/${encodeURIComponent(projectName)}/custom-image`
  return cacheKey == null ? base : `${base}?t=${encodeURIComponent(String(cacheKey))}`
}

export function resolveProjectCoverPreviewUrl(projectName: string, cacheKey?: string | number | null) {
  if (!projectName) return ''
  const base = `${API_BASE_URL}/api/cover/project/${encodeURIComponent(projectName)}/preview-image`
  return cacheKey == null ? base : `${base}?t=${encodeURIComponent(String(cacheKey))}`
}

export function resolveCoverVideoUrl(videoUrl: string, projectName?: string | null) {
  return resolveProjectVideoUrl(videoUrl, projectName)
}

type UploadProgressOptions = Pick<RequestOptions, 'onUploadProgress'>

export async function uploadProjectCustomCover(projectName: string, file: File, options?: UploadProgressOptions) {
  assertFileWithinLimit(file, UPLOAD_LIMIT_BYTES.coverImage, '封面图')
  const formData = new FormData()
  formData.append('file', file)
  return api.postForm<ProjectCoverAssetResponse>(
    `/api/cover/project/${encodeURIComponent(projectName)}/custom-image`,
    formData,
    { timeoutMs: 180000, onUploadProgress: options?.onUploadProgress },
  )
}

export async function copyProjectCoverTemplateImage(projectName: string, templateId: string) {
  return api.post<ProjectCoverAssetResponse>(
    `/api/cover/project/${encodeURIComponent(projectName)}/template-image/${encodeURIComponent(templateId)}`,
    {},
    { timeoutMs: 60000 },
  )
}

export async function generateProjectCoverPreview(projectName: string, payload: ProjectCoverPreviewRequest) {
  return api.post<ProjectCoverAssetResponse>(
    `/api/cover/project/${encodeURIComponent(projectName)}/preview`,
    payload,
    { timeoutMs: 180000 },
  )
}

export async function buildProjectCoverPreviewComposition(projectName: string, payload: ProjectCoverPreviewRequest) {
  return api.post<ProjectCoverCompositionResponse>(
    `/api/cover/project/${encodeURIComponent(projectName)}/preview-composition`,
    payload,
    // The editor already renders an inline retry state. Avoid an additional
    // generic global "服务器错误" toast when the optional renderer is offline.
    { timeoutMs: 60000, silentError: true },
  )
}

export async function applyProjectCoverTask(projectName: string, payload: ProjectCoverApplyTaskRequest) {
  return api.post<TaskCreated>(
    `/api/cover/project/${encodeURIComponent(projectName)}/apply-task`,
    payload,
    { timeoutMs: 180000 },
  )
}
