import api, { API_BASE_URL, getAuthHeaders, type RequestOptions } from './client'
import type { CoverCompositionTemplate, CoverSourceMode, CoverStyleDraft, CoverTextLayout, CustomCoverMode } from './cover'
import { UPLOAD_LIMIT_BYTES, assertFileWithinLimit } from './uploadLimits'
import {
  normalizeTemplateLibrary,
  type TemplateLibraryResponse,
  type TemplateQuota,
} from './templateQuota'

type UploadProgressOptions = Pick<RequestOptions, 'onUploadProgress'>

export type CoverTemplate = {
  id: string
  name: string
  description: string
  style: CoverStyleDraft
  layoutVersion?: number
  textLayout?: CoverTextLayout
  sourceMode: CoverSourceMode | 'custom_image'
  customCoverMode: CustomCoverMode
  coverImagePath: string
  previewTitleText: string
  previewClassName: string
  compositionTemplate: CoverCompositionTemplate
  isSystem?: boolean
  isDefault: boolean
  updatedAt: string
}

export type SaveCoverTemplateFromWorkflowPayload = {
  template_id: string
  project_name: string
  template_name: string
  description?: string
  style: CoverStyleDraft
  layoutVersion?: number
  textLayout?: CoverTextLayout
  source_mode: CoverSourceMode
  custom_cover_path?: string | null
  custom_cover_mode: CustomCoverMode
  title_text?: string
  preview_class_name?: string
  composition_template?: CoverCompositionTemplate
  is_default?: boolean
}

export type CoverTemplatePreviewCompositionRequest = {
  style: CoverStyleDraft
  text_layout?: CoverTextLayout
  title_text: string
  base_image_url: string
  composition_template: CoverCompositionTemplate
  overlay_text: boolean
  width?: number
  height?: number
}

export type CoverTemplatePreviewCompositionResponse = {
  success: boolean
  html: string
  width: number
  height: number
  composition_template: string
}

export const getCoverTemplateLibrary = async (): Promise<{
  templates: CoverTemplate[]
  quota: TemplateQuota
}> => {
  const data = await api.get<TemplateLibraryResponse<CoverTemplate>>('/api/cover-templates')
  return normalizeTemplateLibrary(data)
}

export const listCoverTemplates = async (): Promise<CoverTemplate[]> => {
  return (await getCoverTemplateLibrary()).templates
}

function normalizeCoverTemplatePreviewImageUrl(value: string) {
  const source = String(value || '').trim()
  if (source.startsWith('data:image/') || source.startsWith('/api/cover-templates/')) return source
  try {
    const parsed = new URL(source, API_BASE_URL)
    if (parsed.pathname.startsWith('/api/cover-templates/')) return `${parsed.pathname}${parsed.search}`
  } catch {
    // The backend performs the final allow-list validation.
  }
  return source
}

export const buildCoverTemplatePreviewComposition = async (payload: CoverTemplatePreviewCompositionRequest) => {
  return api.post<CoverTemplatePreviewCompositionResponse>(
    '/api/cover-templates/preview-composition',
    { ...payload, base_image_url: normalizeCoverTemplatePreviewImageUrl(payload.base_image_url) },
    // Template cards provide their own inline fallback and retry control.
    // Avoid a duplicate page-level "服务器错误" toast when the optional
    // Hyperframes preview renderer is temporarily unavailable.
    { timeoutMs: 60000, silentError: true },
  )
}

export const getCoverTemplate = async (templateId: string) => {
  return api.get<CoverTemplate>(`/api/cover-templates/${encodeURIComponent(templateId)}`)
}

export const createCoverTemplate = async (template: CoverTemplate) => {
  return api.post<{ success: boolean; message: string; template: CoverTemplate }>(
    '/api/cover-templates',
    { template },
  )
}

export const saveCoverTemplateFromWorkflow = async (payload: SaveCoverTemplateFromWorkflowPayload) => {
  return api.post<{ success: boolean; message: string; template: CoverTemplate }>(
    '/api/cover-templates/from-workflow',
    payload,
    { timeoutMs: 180000 },
  )
}

export const updateCoverTemplate = async (template: CoverTemplate) => {
  return api.put<{ success: boolean; message: string; template: CoverTemplate }>(
    `/api/cover-templates/${encodeURIComponent(template.id)}`,
    { template },
  )
}

export const uploadCoverTemplateImage = async (templateId: string, file: File, options?: UploadProgressOptions) => {
  assertFileWithinLimit(file, UPLOAD_LIMIT_BYTES.coverImage, '封面图')
  const formData = new FormData()
  formData.append('file', file)
  return api.postForm<{ success: boolean; message: string; path: string }>(
    `/api/cover-templates/${encodeURIComponent(templateId)}/cover-image`,
    formData,
    { timeoutMs: 180000, onUploadProgress: options?.onUploadProgress },
  )
}

export const exportCoverTemplatePackage = async (): Promise<Blob> => {
  const controller = new AbortController()
  const timeout = window.setTimeout(() => controller.abort(), 120000)
  const headers = getAuthHeaders()
  try {
    const response = await fetch(`${API_BASE_URL}/api/cover-templates/package/export`, {
      headers,
      signal: controller.signal,
      credentials: 'include',
    })
    if (!response.ok) {
      const data = await response.json().catch(() => null)
      throw new Error(data?.detail || data?.message || '封面模板导出失败')
    }
    return response.blob()
  } catch (error) {
    if (error instanceof DOMException && error.name === 'AbortError') throw new Error('封面模板导出超时，请稍后重试')
    throw error
  } finally {
    window.clearTimeout(timeout)
  }
}

export const importCoverTemplatePackage = async (file: File, options?: UploadProgressOptions) => {
  const formData = new FormData()
  formData.append('file', file)
  return api.postForm<{ success: boolean; message: string; imported: number; templates: CoverTemplate[] }>(
    '/api/cover-templates/package/import',
    formData,
    { timeoutMs: 120000, onUploadProgress: options?.onUploadProgress },
  )
}

export const deleteCoverTemplate = async (templateId: string) => {
  return api.delete<{ success: boolean; message: string }>(`/api/cover-templates/${encodeURIComponent(templateId)}`)
}

export const clearCoverTemplates = async () => {
  return api.delete<{ success: boolean; message: string }>('/api/cover-templates/clear')
}

export const setDefaultCoverTemplate = async (templateId: string) => {
  return api.post<{ success: boolean; message: string; template_id: string }>(
    `/api/cover-templates/${encodeURIComponent(templateId)}/set-default`,
    {},
  )
}

export function resolveCoverTemplateImageUrl(templateId: string, cacheKey?: string | number | null) {
  if (!templateId) return ''
  const base = `${API_BASE_URL}/api/cover-templates/${encodeURIComponent(templateId)}/cover-image`
  return cacheKey == null ? base : `${base}?t=${encodeURIComponent(String(cacheKey))}`
}
