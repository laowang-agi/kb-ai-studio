import api, { API_BASE_URL, type RequestOptions } from './client'
import { UPLOAD_LIMIT_BYTES, assertFileWithinLimit } from './uploadLimits'
import type { TaskCreated } from './extract'

type UploadProgressOptions = Pick<RequestOptions, 'onUploadProgress' | 'silentError'>

export type NamedTemplate = {
  name: string
  content: string
}

export type BenchmarkLibraryItem = {
  id: string
  name: string
  platform: string
  sourceCreatorUrl: string
  titles: string[]
  updatedAt: string
}

export type StyleTemplateItem = {
  id: string
  name: string
  sourceLink: string
  prompt: string
  notes: string
  sourceText: string
  platform: string
  updatedAt: string
}

export type PublishPlatform = {
  key: string
  name: string
}

export type PublishAccount = {
  id: string
  platform: string
  account_name: string
  status: string
}

export type PublishAccountLoginSession = {
  session_id: string
  platform: string
  account_name: string
  status: 'starting' | 'qr_ready' | 'desktop_required' | 'success' | 'failed' | 'expired' | 'cancelled' | string
  message: string
  qr_image_data_url: string
  supported_embedded: boolean
  poll_interval_ms: number
  account_id?: string | null
}

export type PublishAccountLoginMode = 'embedded' | 'desktop'

export type PublishAccountLoginSessionCreate = {
  platform: string
  account_name: string
  account_id?: string
  login_mode?: PublishAccountLoginMode
}

export type PublishAccountDesktopHandoff = {
  session_id: string
  platform_key: string
  account_name: string
  handoff_token: string
  expires_in_seconds: number
}

export type MaterialItem = {
  id?: string
  material_id?: string
  file_name?: string
  filename?: string
  title?: string
  description?: string
  visual_description?: string
  analysis_status?: string
  status?: string
  duration?: string
  resolution?: string
  file_size?: string
  uploaded_at?: string
  keywords?: string
  analysis_error?: string
  analysis_last_error?: string
  analysis_last_failed_at?: string
  analysis_model?: string
  quality_check?: string
  text_ocr?: string
}

export type MaterialStats = {
  total: number
  completed: number
  failed: number
  pending: number
  analyzing: number
  unknown: number
}

export type MaterialLimits = {
  currentCount: number
  maxCount: number
  remaining: number
  maxDurationSeconds: number
  maxFileBytes: number
}

export type ProviderOption = {
  key: string
  label: string
}

export type TextProviderConfig = {
  api_key: string
  base_url: string
  default_model: string
}

export type VisionProviderConfig = {
  api_key: string
  model: string
  base_url: string
}

export type GeneralSettings = {
  product_brand: string
  text_platform: string
  text_platforms: ProviderOption[]
  text_configs: Record<string, TextProviderConfig>
  vision_platform: string
  vision_platforms: ProviderOption[]
  vision_configs: Record<string, VisionProviderConfig>
}

export type ModelConfigSummaryStatus = 'ready' | 'incomplete' | 'not_configured'

export type ModelProviderSummary = {
  provider: string
  provider_name: string
  model: string
  configured: boolean
  available: boolean
  status: ModelConfigSummaryStatus
}

export type GeneralSettingsSummary = {
  text: ModelProviderSummary
  vision: ModelProviderSummary
}

export type AppBranding = {
  product_brand: string
  copyright_text: string
}

export const DEFAULT_PRODUCT_BRAND = 'KB-口播系统'

export const listRewriteTemplateNames = async () => {
  const data = await api.get<{ templates: string[] }>('/rewrite/templates')
  return data.templates ?? []
}

export const getRewriteTemplate = async (name: string) => {
  return api.get<NamedTemplate>(`/rewrite/templates/${encodeURIComponent(name)}`)
}

export const saveRewriteTemplate = async (template: NamedTemplate) => {
  return api.post<{ message: string }>('/rewrite/templates', template)
}

export const restoreRewriteSystemTemplate = async () => {
  return api.post<NamedTemplate & { message: string }>('/rewrite/templates/system-default/restore', {})
}

export const deleteRewriteTemplate = async (name: string) => {
  return api.delete<{ message: string }>(`/rewrite/templates/${encodeURIComponent(name)}`)
}

export const listTitleTemplateNames = async () => {
  const data = await api.get<{ templates: string[] }>('/title/templates')
  return data.templates ?? []
}

export const getTitleTemplate = async (name: string) => {
  return api.get<NamedTemplate>(`/title/templates/${encodeURIComponent(name)}`)
}

export const saveTitleTemplate = async (template: NamedTemplate) => {
  return api.post<{ message: string }>('/title/templates', template)
}

export const restoreTitleSystemTemplate = async () => {
  return api.post<NamedTemplate & { message: string }>('/title/templates/system-default/restore', {})
}

export const deleteTitleTemplate = async (name: string) => {
  return api.delete<{ message: string }>(`/title/templates/${encodeURIComponent(name)}`)
}

export const listForbiddenWordTemplateNames = async () => {
  const data = await api.get<{ templates: string[] }>('/forbidden-word/templates')
  return data.templates ?? []
}

export const getForbiddenWordTemplate = async (name: string) => {
  return api.get<NamedTemplate>(`/forbidden-word/templates/${encodeURIComponent(name)}`)
}

export const saveForbiddenWordTemplate = async (template: NamedTemplate) => {
  return api.post<{ message: string }>('/forbidden-word/templates', template)
}

export const restoreForbiddenWordSystemTemplate = async () => {
  return api.post<NamedTemplate & { message: string }>('/forbidden-word/templates/system-default/restore', {})
}

export const deleteForbiddenWordTemplate = async (name: string) => {
  return api.delete<{ message: string }>(`/forbidden-word/templates/${encodeURIComponent(name)}`)
}

export const listForbiddenWordDictionary = async () => {
  const data = await api.get<{ words: string[] }>('/forbidden-word/dictionary')
  return data.words ?? []
}

export const replaceForbiddenWordDictionary = async (words: string[]) => {
  const data = await api.post<{ words: string[] }>('/forbidden-word/dictionary', { words })
  return data.words ?? []
}


export const listTopicTemplateNames = async (type: 'ideas' | 'copy' = 'ideas') => {
  const data = await api.get<{ templates: string[] }>(`/topic/templates?type=${type}`)
  return data.templates ?? []
}

export const getTopicTemplate = async (name: string, type: 'ideas' | 'copy' = 'ideas') => {
  return api.get<NamedTemplate>(`/topic/templates/${encodeURIComponent(name)}?type=${type}`)
}

export const saveTopicTemplate = async (template: NamedTemplate, type: 'ideas' | 'copy' = 'ideas') => {
  return api.post<{ message: string }>(`/topic/templates?type=${type}`, template)
}

export const deleteTopicTemplate = async (name: string, type: 'ideas' | 'copy' = 'ideas') => {
  return api.delete<{ message: string }>(`/topic/templates/${encodeURIComponent(name)}?type=${type}`)
}

export const listBenchmarkLibraries = async () => {
  const data = await api.get<{ libraries: BenchmarkLibraryItem[] }>('/api/benchmark/libraries')
  return data.libraries ?? []
}

export const listStyleTemplates = async () => {
  const data = await api.get<{ templates: StyleTemplateItem[] }>('/api/style-templates')
  return data.templates ?? []
}

export const listPublishPlatforms = async () => {
  const data = await api.get<{ platforms: PublishPlatform[] }>('/api/publish/platforms')
  return data.platforms ?? []
}

export const getGeneralSettings = async () => {
  return api.get<GeneralSettings>('/api/general-settings')
}

export const getGeneralSettingsSummary = async () => {
  return api.get<GeneralSettingsSummary>('/api/general-settings/summary', {
    forceRefresh: true,
    cacheTtlMs: 0,
  })
}

export const getAppBranding = async () => {
  return api.get<AppBranding>('/api/general-settings/branding', { timeoutMs: 5000, silentError: true })
}

export const saveGeneralSettings = async (payload: GeneralSettings) => {
  return api.post<GeneralSettings>('/api/general-settings', payload)
}

export const listTextModels = async (payload: { platform: string; api_key?: string; base_url?: string }) => {
  return api.post<{ models: string[] }>('/api/general-settings/text-models', payload)
}

export const testTextConnection = async (payload: { platform: string; api_key?: string; base_url?: string }) => {
  return api.post<{ success: boolean; message: string }>('/api/general-settings/test-text', payload)
}

export const testVisionConnection = async (payload: { platform: string; api_key?: string; base_url?: string; model?: string }) => {
  return api.post<{ success: boolean; message: string }>('/api/general-settings/test-vision', payload)
}

export const listPublishAccounts = async () => {
  const data = await api.get<{ accounts: PublishAccount[] }>('/api/publish/accounts')
  return Array.isArray(data.accounts) ? data.accounts : []
}

export const addPublishAccount = async (payload: { platform: string; account_name: string }) => {
  return api.post<{ success: boolean; message: string }>('/api/publish/accounts', payload)
}

export const startPublishAccountLoginSession = async (payload: PublishAccountLoginSessionCreate) => {
  return api.post<PublishAccountLoginSession>(
    '/api/publish/accounts/login-session',
    payload,
    { timeoutMs: 20000 },
  )
}

export const getPublishAccountLoginSession = async (sessionId: string) => {
  return api.get<PublishAccountLoginSession>(
    `/api/publish/accounts/login-session/${encodeURIComponent(sessionId)}`,
    { timeoutMs: 15000 },
  )
}

export const cancelPublishAccountLoginSession = async (sessionId: string) => {
  return api.delete<{ success: boolean; message: string }>(
    `/api/publish/accounts/login-session/${encodeURIComponent(sessionId)}`,
    { timeoutMs: 15000 },
  )
}

export const openPublishAccountLoginSessionInBrowser = async (sessionId: string) => {
  return api.post<{ success: boolean; message: string }>(
    `/api/publish/accounts/login-session/${encodeURIComponent(sessionId)}/open-browser`,
    {},
    { timeoutMs: 15000 },
  )
}

export const finalizePublishAccountLoginSession = async (sessionId: string) => {
  return api.post<PublishAccountLoginSession>(
    `/api/publish/accounts/login-session/${encodeURIComponent(sessionId)}/finalize`,
    {},
    { timeoutMs: 20000 },
  )
}

export const deletePublishAccount = async (accountId: string) => {
  return api.delete<{ success: boolean; message: string }>(`/api/publish/accounts/${accountId}`)
}

export const clearPublishAccounts = async () => {
  return api.delete<{ success: boolean; message: string }>('/api/publish/accounts')
}

export const reauthorizePublishAccount = async (accountId: string) => {
  return api.post<{ success: boolean; message: string }>(`/api/publish/accounts/${accountId}/reauthorize`, {})
}

export const viewPublishAccountWorks = async (accountId: string) => {
  return api.post<{ success: boolean; message: string }>(`/api/publish/accounts/${accountId}/view-works`, {})
}

export const validatePublishAccounts = async (accountIds: string[]) => {
  const timeoutMs = Math.max(90_000, Math.max(1, accountIds.length) * 25_000)
  return api.post<{ results: Array<{ account_name: string; platform: string; status: string; message: string }> }>(
    '/api/publish/validate',
    { account_ids: accountIds },
    { timeoutMs },
  )
}

export const listMaterialLibraries = async () => {
  const data = await api.get<{ libraries: string[] }>('/materials/libraries')
  return data.libraries ?? []
}

export const createMaterialLibrary = async (name: string) => {
  return api.post<{ success: boolean; message: string }>('/materials/libraries', { name })
}

export const deleteMaterialLibrary = async (name: string) => {
  return api.delete<{ success: boolean; message: string }>(`/materials/libraries/${encodeURIComponent(name)}`)
}

export const clearMaterialLibrary = async (name: string) => {
  return api.post<{ success: boolean; message: string }>(`/materials/libraries/${encodeURIComponent(name)}/clear`, {})
}

export const listMaterials = async (libraryName: string) => {
  const data = await api.get<{ materials: MaterialItem[]; stats?: MaterialStats }>(`/materials/${encodeURIComponent(libraryName)}`)
  return data.materials ?? []
}

export const listMaterialsWithStats = async (libraryName: string) => {
  const data = await api.get<{ materials: MaterialItem[]; stats?: MaterialStats; limits?: MaterialLimits }>(`/materials/${encodeURIComponent(libraryName)}`)
  return {
    materials: data.materials ?? [],
    stats: data.stats ?? null,
    limits: data.limits ?? null,
  }
}

export const uploadMaterial = async (libraryName: string, file: File, options?: UploadProgressOptions) => {
  assertFileWithinLimit(file, UPLOAD_LIMIT_BYTES.pipMaterial, '画中画素材')
  const formData = new FormData()
  formData.append('file', file)
  return api.postForm<{ success: boolean; message: string; material?: MaterialItem }>(
    `/materials/upload?library_name=${encodeURIComponent(libraryName)}`,
    formData,
    {
      timeoutMs: 120000,
      onUploadProgress: options?.onUploadProgress,
      silentError: options?.silentError,
    },
  )
}

export const issuePublishAccountDesktopHandoff = async (sessionId: string) => {
  return api.post<PublishAccountDesktopHandoff>(
    `/api/publish/accounts/login-session/${encodeURIComponent(sessionId)}/desktop-handoff`,
    {},
    { timeoutMs: 15000 },
  )
}

export const analyzeMaterial = async (
  libraryName: string,
  materialId: string,
  options?: { platform?: string; api_key?: string; model?: string },
) => {
  return api.post<{ success: boolean; message: string }>('/materials/analyze', {
    library_name: libraryName,
    material_id: materialId,
    platform: options?.platform,
    api_key: options?.api_key,
    model: options?.model,
  }, { timeoutMs: 300000 })
}

export const analyzeMaterialTask = async (
  libraryName: string,
  materialId: string,
  options?: { platform?: string; api_key?: string; model?: string },
) => {
  return api.post<TaskCreated>('/materials/analyze-task', {
    library_name: libraryName,
    material_id: materialId,
    platform: options?.platform,
    api_key: options?.api_key,
    model: options?.model,
  }, { timeoutMs: 300000 })
}

export const deleteMaterial = async (libraryName: string, materialId: string) => {
  return api.delete<{ success: boolean; message: string }>(`/materials/${encodeURIComponent(libraryName)}/${encodeURIComponent(materialId)}`)
}

export const resolveMaterialFileUrl = (libraryName: string, materialId: string) => {
  if (!libraryName || !materialId) return ''
  return `${API_BASE_URL}/materials/${encodeURIComponent(libraryName)}/${encodeURIComponent(materialId)}/file`
}
