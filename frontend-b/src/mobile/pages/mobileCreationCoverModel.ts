import type {
  CoverStyleDraft,
  CoverTextLayout,
  CustomCoverMode,
  ProjectCoverApplyTaskRequest,
  ProjectCoverPreviewRequest,
} from '../../api/cover'
import type {
  CoverTemplate,
} from '../../api/coverTemplate'
import type { ProjectState } from '../../api/project'
import { WORKFLOW_STEP_DEFAULTS } from '../../config/workflowStepDefaults'
import type { MobileRecoveryContext } from '../../features/tasks/mobileRecoveryContext'
import {
  getCoverTextLayoutRenderSignature,
  MAX_COVER_TEXT_LAYER_LENGTH,
  normalizeCoverTextLayout,
  resolvePrimaryCoverLayer,
} from '../../features/cover/coverTextLayout'
import { mergeCoverStyle } from '../../features/cover/coverShared'

export const MOBILE_COVER_STEP_KEY = 'step7_cover'

const DEFAULTS = WORKFLOW_STEP_DEFAULTS.step7_cover
const PROCESSING_STATUSES = new Set([
  'pending',
  'queued',
  'processing',
  'running',
  'generating',
])

export type MobileCoverSource = {
  available: boolean
  videoPath: string
  generatedAt: number | null
  duration: number | null
  label: string
}

export type MobileCoverRenderSettings = {
  custom_cover_path: string
  custom_cover_asset_version: string
  custom_cover_mode: CustomCoverMode
  template_id: string
  composition_template: string
}

export type MobileCoverDraft = {
  coverEnabled: boolean
  generatedTitle: string
  titleText: string
  sourceVideoPath: string
  sourceGeneratedAt: number | null
  sourceDuration: number | null
  sourceVideoLabel: string
  customCoverPath: string
  customCoverAssetVersion: string
  customCoverMode: CustomCoverMode
  style: CoverStyleDraft
  textLayout: CoverTextLayout
  hasProjectTextLayoutSnapshot: boolean
  templateId: string
  compositionTemplate: string
  taskId: string
  persistedStatus: string
  generatedVideoUrl: string
  projectVideoPath: string
  coverImagePath: string
  generatedAt: number | null
  renderEngine: string
  renderTitleText: string
  renderTextLayout: CoverTextLayout | null
  renderSettings: MobileCoverRenderSettings | null
  generatedSignature: string
  resultStale: boolean
  errorMessage: string
  needsNormalization: boolean
}

export function resolveMobileCoverPreviewMode(
  draft: Pick<MobileCoverDraft, 'generatedVideoUrl' | 'taskId'>,
): 'preview' | 'result' {
  // A replacement task writes the same project output. Do not stream the
  // previous file while the backend is atomically replacing it.
  return draft.generatedVideoUrl && !draft.taskId ? 'result' : 'preview'
}

export type MobileCoverTemplateAsset = {
  path: string
  asset_version: string
}

export type MobileCoverValidationIssue = {
  code:
    | 'skip_enabled'
    | 'source_required'
    | 'template_missing'
    | 'template_catalog_loading'
    | 'template_catalog_unavailable'
  message: string
}

export type MobileCoverValidationOptions = {
  templateCatalogPending?: boolean
  templateCatalogUnavailable?: boolean
}

export type MobileCoverMissingTemplateFallback =
  | 'project_cover'
  | 'project_snapshot'
  | null

export function hasUsableMobileCoverTextLayoutSnapshot(
  value: unknown,
): boolean {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return false
  const layout = value as Record<string, unknown>
  if (layout.schema_version !== 2) return false
  if (!layout.canvas || typeof layout.canvas !== 'object' || Array.isArray(layout.canvas)) {
    return false
  }
  if (!Array.isArray(layout.layers)) return false
  return layout.layers.every((layer) => (
    Boolean(layer)
    && typeof layer === 'object'
    && !Array.isArray(layer)
  ))
}

export function resolveMobileCoverSource(project: ProjectState): MobileCoverSource {
  const step3 = record(project.steps?.step3_metahuman)
  const step4 = record(project.steps?.step4_smart_edit)
  const step5 = record(project.steps?.step5_subtitle)
  const step6 = record(project.steps?.step6_bgm)

  const metahuman = stepVideo(step3)
  const smartEdit = stepVideo(step4)
  const subtitle = stepVideo(step5)
  const bgm = stepVideo(step6)

  const smartEditUsable = !Boolean(step4.skip_smart_edit)
    && Boolean(smartEdit.videoPath)
    && videoPathMatchesSource(text(step4.source_video_path), metahuman.videoPath)
    && sourceVersionMatches(step4, metahuman.generatedAt)
  const subtitleExpected = smartEditUsable ? smartEdit : metahuman
  const subtitleUsable = !Boolean(step5.skip_subtitle)
    && Boolean(subtitle.videoPath)
    && videoPathMatchesSource(text(step5.source_video_path), subtitleExpected.videoPath)
    && sourceVersionMatches(step5, subtitleExpected.generatedAt)
  const bgmExpected = subtitleUsable
    ? subtitle
    : smartEditUsable
      ? smartEdit
      : metahuman
  const bgmUsable = !Boolean(step6.skip_bgm)
    && Boolean(bgm.videoPath)
    && videoPathMatchesSource(text(step6.source_video_path), bgmExpected.videoPath)
    && sourceVersionMatches(step6, bgmExpected.generatedAt)

  const selected = bgmUsable
    ? { ...bgm, label: '背景音乐成片' }
    : subtitleUsable
      ? { ...subtitle, label: '字幕成片' }
      : smartEditUsable
        ? { ...smartEdit, label: '智能剪辑成片' }
        : { ...metahuman, label: metahuman.videoPath ? '口播视频' : '' }

  return {
    available: Boolean(selected.videoPath),
    videoPath: selected.videoPath,
    generatedAt: selected.generatedAt,
    duration: selected.duration,
    label: selected.label,
  }
}

export function restoreMobileCoverDraft(
  project: ProjectState,
  recovery?: MobileRecoveryContext | null,
): MobileCoverDraft {
  const source = resolveMobileCoverSource(project)
  const step1 = record(project.steps?.step1_copywriting)
  const step7 = record(project.steps?.[MOBILE_COVER_STEP_KEY])
  const generatedTitle = firstText(step1.generated_title, step1.title)
    .slice(0, MAX_COVER_TEXT_LAYER_LENGTH)
  const coverEnabled = booleanOrDefault(
    step7.cover_enabled,
    Boolean(DEFAULTS.cover_enabled),
  )
  const bindingOverrides = record(step7.binding_overrides)
  const manualTitle = firstText(
    bindingOverrides.generated_title,
    step7.manual_title_text,
    step7.title_text,
  ).slice(0, MAX_COVER_TEXT_LAYER_LENGTH)
  const style = mergeCoverStyle(
    step7.style && typeof step7.style === 'object'
      ? step7.style as Partial<CoverStyleDraft>
      : step7 as Partial<CoverStyleDraft>,
  )
  const textLayout = normalizeCoverTextLayout(
    step7.text_layout,
    style,
    manualTitle,
  )
  const hasProjectTextLayoutSnapshot = hasUsableMobileCoverTextLayoutSnapshot(
    step7.text_layout,
  )
  const titleText = resolvePrimaryCoverLayer(textLayout) ? manualTitle : ''
  const customCoverPath = text(step7.custom_cover_path)
    || String(DEFAULTS.custom_cover_path)
  const customCoverAssetVersion = text(step7.custom_cover_asset_version)
    || String(DEFAULTS.custom_cover_asset_version)
  const customCoverMode = normalizeCustomCoverMode(
    step7.custom_cover_mode ?? DEFAULTS.custom_cover_mode,
  )
  const templateId = text(step7.template_id) || String(DEFAULTS.template_id)
  const compositionTemplate = text(step7.composition_template)
    || String(DEFAULTS.composition_template)
  const currentRenderSettings = createMobileCoverRenderSettings({
    customCoverPath,
    customCoverAssetVersion,
    customCoverMode,
    templateId,
    compositionTemplate,
  })
  const lastRenderSettings = restoreRenderSettings(
    step7.render_settings,
    currentRenderSettings,
  )
  const savedVideoUrl = text(step7.generated_video_url)
  const savedProjectVideoPath = text(step7.project_video_path)
  const hasSavedResult = Boolean(savedVideoUrl || savedProjectVideoPath)
  const savedGeneratedAt = positiveTimestamp(step7.generated_at)
  const savedSourcePath = text(step7.source_video_path)
  const savedSourceGeneratedAt = positiveTimestamp(step7.source_generated_at)
  const savedRenderEngine = text(step7.render_engine)
  const savedRenderTitle = firstText(
    step7.render_title_text,
    step7.title_text,
  ).slice(0, MAX_COVER_TEXT_LAYER_LENGTH)
  const savedRenderTextLayout = normalizeCoverTextLayout(
    step7.render_text_layout ?? step7.text_layout,
    style,
    savedRenderTitle,
  )
  const displayTitle = resolvePrimaryCoverLayer(textLayout)
    ? (titleText || generatedTitle).trim()
    : ''

  const sourceRemoved = Boolean(savedSourcePath && !source.videoPath)
  const sourcePathChanged = Boolean(source.videoPath && savedSourcePath)
    && normalizePath(savedSourcePath) !== normalizePath(source.videoPath)
  const sourceVersionChanged = Boolean(source.videoPath && hasSavedResult)
    && source.generatedAt !== null
    && (
      savedSourceGeneratedAt !== null
        ? savedSourceGeneratedAt !== source.generatedAt
        : savedGeneratedAt === null || savedGeneratedAt < source.generatedAt
    )
  const legacySourceVersionChanged = Boolean(
    source.videoPath
    && !savedSourcePath
    && hasSavedResult
    && source.generatedAt !== null
    && savedGeneratedAt !== null
    && savedGeneratedAt < source.generatedAt,
  )
  const sourceChanged = sourceRemoved
    || sourcePathChanged
    || sourceVersionChanged
    || legacySourceVersionChanged
  const titleChanged = hasSavedResult
    && normalizeTitle(savedRenderTitle) !== normalizeTitle(displayTitle)
  const textLayoutChanged = hasSavedResult
    && getCoverTextLayoutRenderSignature(savedRenderTextLayout)
      !== getCoverTextLayoutRenderSignature(textLayout)
  const renderSettingsChanged = hasSavedResult
    && !renderSettingsMatch(lastRenderSettings, currentRenderSettings)
  const legacyRenderResult = hasSavedResult
    && savedRenderEngine !== 'hyperframes'
  const explicitlyStale = Boolean(
    step7.generated_stale
    || text(step7.status).toLowerCase() === 'stale',
  )
  const renderStateChanged = sourceChanged
    || titleChanged
    || textLayoutChanged
    || renderSettingsChanged
    || legacyRenderResult
    || explicitlyStale
  const retainGeneratedResult = coverEnabled && hasSavedResult
  const keepGeneratedResult = retainGeneratedResult && !renderStateChanged

  const persistedStatus = text(step7.status).toLowerCase()
  let taskId = (
    coverEnabled
    && source.available
    && PROCESSING_STATUSES.has(persistedStatus)
  )
    ? text(step7.task_id)
    : ''
  if (
    !taskId
    && coverEnabled
    && recovery?.feature === 'creation'
    && recovery.phase === 'processing'
    && recovery.project_name === project.project_name
    && recovery.step_key === MOBILE_COVER_STEP_KEY
  ) {
    taskId = text(recovery.task_id)
  }

  const draft: MobileCoverDraft = {
    coverEnabled,
    generatedTitle,
    titleText,
    sourceVideoPath: source.videoPath,
    sourceGeneratedAt: source.generatedAt,
    sourceDuration: source.duration,
    sourceVideoLabel: source.label,
    customCoverPath,
    customCoverAssetVersion,
    customCoverMode,
    style,
    textLayout,
    hasProjectTextLayoutSnapshot,
    templateId,
    compositionTemplate,
    taskId,
    persistedStatus,
    generatedVideoUrl: retainGeneratedResult ? savedVideoUrl : '',
    projectVideoPath: retainGeneratedResult ? savedProjectVideoPath : '',
    coverImagePath: retainGeneratedResult ? text(step7.cover_image_path) : '',
    generatedAt: retainGeneratedResult ? savedGeneratedAt : null,
    renderEngine: retainGeneratedResult ? savedRenderEngine : '',
    renderTitleText: retainGeneratedResult ? savedRenderTitle : '',
    renderTextLayout: retainGeneratedResult ? savedRenderTextLayout : null,
    renderSettings: retainGeneratedResult ? lastRenderSettings : null,
    generatedSignature: '',
    resultStale: hasSavedResult && !keepGeneratedResult && coverEnabled,
    errorMessage: persistedStatus === 'error'
      ? text(step7.error_message)
      : renderStateChanged
        ? ''
        : text(step7.error_message),
    needsNormalization: renderStateChanged
      || Boolean(!coverEnabled && (
        hasSavedResult
        || text(step7.task_id)
      ))
      || Boolean(text(step7.task_id) && !taskId && !keepGeneratedResult),
  }
  draft.generatedSignature = retainGeneratedResult
    ? text(step7.generated_signature)
      || (keepGeneratedResult ? buildMobileCoverRenderSignature(draft) : '')
    : ''
  return draft
}

export function resolveMobileCoverDisplayTitle(draft: MobileCoverDraft): string {
  if (!resolvePrimaryCoverLayer(draft.textLayout)) return ''
  return (draft.titleText || draft.generatedTitle).trim()
}

export function createMobileCoverRenderSettings(
  draft: Pick<
    MobileCoverDraft,
    | 'customCoverPath'
    | 'customCoverAssetVersion'
    | 'customCoverMode'
    | 'templateId'
    | 'compositionTemplate'
  >,
): MobileCoverRenderSettings {
  return {
    custom_cover_path: draft.customCoverPath,
    custom_cover_asset_version: draft.customCoverAssetVersion,
    custom_cover_mode: draft.customCoverMode,
    template_id: draft.templateId,
    composition_template: draft.compositionTemplate,
  }
}

export function buildMobileCoverRenderSignature(
  draft: MobileCoverDraft,
): string {
  return JSON.stringify({
    sourceVideoPath: normalizePath(draft.sourceVideoPath),
    sourceGeneratedAt: draft.sourceGeneratedAt,
    titleText: normalizeTitle(resolveMobileCoverDisplayTitle(draft)),
    textLayout: getCoverTextLayoutRenderSignature(draft.textLayout),
    renderSettings: createMobileCoverRenderSettings(draft),
  })
}

export function isMobileCoverResultStale(draft: MobileCoverDraft): boolean {
  return Boolean(
    draft.resultStale
    || (
      draft.generatedVideoUrl
      && (
        draft.renderEngine !== 'hyperframes'
        || !draft.generatedSignature
        || draft.generatedSignature !== buildMobileCoverRenderSignature(draft)
      )
    ),
  )
}

export function updateMobileCoverDraft(
  draft: MobileCoverDraft,
  patch: Partial<MobileCoverDraft>,
): MobileCoverDraft {
  const beforeSignature = buildMobileCoverRenderSignature(draft)
  const next: MobileCoverDraft = {
    ...draft,
    ...patch,
    titleText: patch.titleText === undefined
      ? draft.titleText
      : patch.titleText.slice(0, MAX_COVER_TEXT_LAYER_LENGTH),
    customCoverMode: patch.customCoverMode === undefined
      ? draft.customCoverMode
      : normalizeCustomCoverMode(patch.customCoverMode),
    errorMessage: patch.errorMessage ?? '',
  }
  const renderChanged = beforeSignature !== buildMobileCoverRenderSignature(next)
  const hadResult = Boolean(draft.generatedVideoUrl || draft.projectVideoPath)

  if (!next.coverEnabled) {
    return {
      ...next,
      taskId: '',
      generatedVideoUrl: '',
      projectVideoPath: '',
      coverImagePath: '',
      generatedAt: null,
      renderEngine: '',
      renderTitleText: '',
      renderTextLayout: null,
      renderSettings: null,
      generatedSignature: '',
      resultStale: false,
    }
  }
  if (!renderChanged) return next
  return {
    ...next,
    resultStale: hadResult || draft.resultStale,
  }
}

export function applyMobileCoverTemplate(
  draft: MobileCoverDraft,
  template: CoverTemplate,
  projectAsset?: MobileCoverTemplateAsset | null,
): MobileCoverDraft {
  const style = mergeCoverStyle(template.style)
  const textLayout = normalizeCoverTextLayout(
    template.textLayout,
    style,
    template.previewTitleText,
  )
  return updateMobileCoverDraft(draft, {
    templateId: template.id,
    compositionTemplate: template.compositionTemplate || 'classic-title',
    style,
    textLayout,
    hasProjectTextLayoutSnapshot: true,
    titleText: resolvePrimaryCoverLayer(textLayout) ? draft.titleText : '',
    customCoverPath: projectAsset?.path || '',
    customCoverAssetVersion: projectAsset?.asset_version || '',
    customCoverMode: normalizeCustomCoverMode(template.customCoverMode),
  })
}

export function buildMobileCoverPreviewRequest(
  draft: MobileCoverDraft,
): ProjectCoverPreviewRequest {
  return {
    ...draft.style,
    title_text: resolveMobileCoverDisplayTitle(draft),
    text_layout: draft.textLayout,
    cover_enabled: draft.coverEnabled,
    source_mode: 'clean_first_frame',
    custom_cover_path: draft.customCoverPath || null,
    custom_cover_asset_version: draft.customCoverAssetVersion,
    custom_cover_mode: draft.customCoverMode,
    template_id: draft.templateId,
    composition_template: draft.compositionTemplate,
  }
}

export function buildMobileCoverApplyRequest(
  draft: MobileCoverDraft,
): ProjectCoverApplyTaskRequest {
  const renderTitleText = resolveMobileCoverDisplayTitle(draft)
  return {
    ...buildMobileCoverPreviewRequest(draft),
    source_video_path: draft.sourceVideoPath,
    manual_title_text: draft.titleText,
    binding_overrides: draft.titleText
      ? { generated_title: draft.titleText }
      : {},
    render_title_text: renderTitleText,
  }
}

export function buildMobileCoverStepUpdates(
  draft: MobileCoverDraft,
  overrides: Record<string, unknown> = {},
): Record<string, unknown> {
  const resultStale = isMobileCoverResultStale(draft)
  const hasGeneratedResult = draft.coverEnabled
    && Boolean(draft.generatedVideoUrl || draft.projectVideoPath)
  const usableResult = hasGeneratedResult
    && draft.renderEngine === 'hyperframes'
    && !resultStale
  const skipped = !draft.coverEnabled && Boolean(draft.sourceVideoPath)
  const processing = Boolean(draft.taskId)
  const completed = skipped || (!processing && usableResult)
  const hasDraftContent = Boolean(
    draft.titleText
    || draft.templateId
    || draft.customCoverPath
    || !draft.coverEnabled
  )
  const renderSettings = hasGeneratedResult
    ? draft.renderSettings || createMobileCoverRenderSettings(draft)
    : null
  const renderTitle = hasGeneratedResult
    ? draft.renderTitleText || resolveMobileCoverDisplayTitle(draft)
    : ''
  const renderLayout = hasGeneratedResult
    ? draft.renderTextLayout || draft.textLayout
    : null

  return {
    completed,
    status: processing
      ? 'processing'
      : completed
        ? 'completed'
        : draft.errorMessage
          ? 'error'
          : resultStale
            ? 'stale'
            : hasDraftContent
              ? 'draft'
              : 'pending',
    task_id: processing ? draft.taskId : '',
    task_type: 'cover_apply',
    cover_enabled: draft.coverEnabled,
    source_mode: 'clean_first_frame',
    source_video_path: draft.sourceVideoPath,
    source_video_label: draft.sourceVideoLabel,
    source_generated_at: draft.sourceGeneratedAt,
    custom_cover_path: draft.customCoverPath,
    custom_cover_asset_version: draft.customCoverAssetVersion,
    custom_cover_mode: draft.customCoverMode,
    style: draft.style,
    text_layout: draft.textLayout,
    title_text: draft.titleText,
    manual_title_text: draft.titleText,
    binding_overrides: draft.titleText
      ? { generated_title: draft.titleText }
      : {},
    template_id: draft.templateId,
    composition_template: draft.compositionTemplate,
    generated_video_url: hasGeneratedResult ? draft.generatedVideoUrl : '',
    project_video_path: hasGeneratedResult ? draft.projectVideoPath : '',
    cover_image_path: hasGeneratedResult ? draft.coverImagePath : '',
    generated_at: hasGeneratedResult ? draft.generatedAt : null,
    render_engine: hasGeneratedResult ? draft.renderEngine : '',
    render_title_text: renderTitle,
    render_text_layout: renderLayout,
    render_settings: renderSettings,
    generated_signature: hasGeneratedResult
      ? resultStale
        ? draft.generatedSignature
        : draft.generatedSignature || buildMobileCoverRenderSignature(draft)
      : '',
    generated_stale: resultStale,
    error_message: draft.errorMessage,
    ...overrides,
  }
}

export function validateMobileCoverApply(
  draft: MobileCoverDraft,
  templates?: readonly CoverTemplate[],
  options: MobileCoverValidationOptions = {},
): MobileCoverValidationIssue | null {
  if (!draft.coverEnabled) {
    return {
      code: 'skip_enabled',
      message: '当前已开启跳过封面设置。',
    }
  }
  if (!draft.sourceVideoPath) {
    return {
      code: 'source_required',
      message: '请先完成上一环节，准备可用的成片视频。',
    }
  }
  if (
    options.templateCatalogPending
    && requiresMobileCoverTemplateCatalog(draft)
  ) {
    return {
      code: 'template_catalog_loading',
      message: '封面模板仍在加载，请稍候；若长时间没有完成，请重试加载。',
    }
  }
  if (
    options.templateCatalogUnavailable
    && requiresMobileCoverTemplateCatalog(draft)
  ) {
    return {
      code: 'template_catalog_unavailable',
      message: '封面模板加载失败，无法确认当前模板是否可用。请先重新加载，成功后重新选择或继续生成。',
    }
  }
  if (
    templates
    && draft.templateId
    && !templates.some((template) => template.id === draft.templateId)
    && !resolveMobileCoverMissingTemplateFallback(draft, templates)
  ) {
    return {
      code: 'template_missing',
      message: '当前封面模板已失效，请重新选择模板后再生成。',
    }
  }
  return null
}

export function requiresMobileCoverTemplateCatalog(
  draft: Pick<
    MobileCoverDraft,
    'templateId' | 'customCoverPath' | 'hasProjectTextLayoutSnapshot'
  >,
): boolean {
  return Boolean(
    draft.templateId.trim()
    && !draft.customCoverPath.trim()
    && !draft.hasProjectTextLayoutSnapshot,
  )
}

export function resolveMobileCoverMissingTemplateFallback(
  draft: Pick<
    MobileCoverDraft,
    'templateId' | 'customCoverPath' | 'hasProjectTextLayoutSnapshot'
  >,
  templates: readonly CoverTemplate[],
): MobileCoverMissingTemplateFallback {
  if (
    !draft.templateId
    || templates.some((template) => template.id === draft.templateId)
  ) return null
  if (draft.customCoverPath.trim()) return 'project_cover'
  if (draft.hasProjectTextLayoutSnapshot) return 'project_snapshot'
  return null
}

export function resolveMobileCoverDefaultTemplate(
  draft: Pick<
    MobileCoverDraft,
    | 'coverEnabled'
    | 'templateId'
    | 'customCoverPath'
    | 'generatedVideoUrl'
    | 'projectVideoPath'
    | 'titleText'
    | 'taskId'
  >,
  templates: readonly CoverTemplate[],
  hasPersistedConfiguration = false,
): CoverTemplate | null {
  if (!isMobileCoverDraftEligibleForDefaultTemplate(
    draft,
    hasPersistedConfiguration,
  )) return null
  return templates.find((template) => template.isDefault) ?? null
}

export function isMobileCoverDraftEligibleForDefaultTemplate(
  draft: Pick<
    MobileCoverDraft,
    | 'coverEnabled'
    | 'templateId'
    | 'customCoverPath'
    | 'generatedVideoUrl'
    | 'projectVideoPath'
    | 'titleText'
    | 'taskId'
  >,
  hasPersistedConfiguration = false,
): boolean {
  return Boolean(
    draft.coverEnabled
    && !hasPersistedConfiguration
    && !draft.templateId.trim()
    && !draft.customCoverPath.trim()
    && !draft.generatedVideoUrl.trim()
    && !draft.projectVideoPath.trim()
    && !draft.titleText.trim()
    && !draft.taskId.trim(),
  )
}

const MOBILE_COVER_PERSISTED_CONFIGURATION_KEYS = [
  'cover_enabled',
  'source_mode',
  'source_video_path',
  'source_video_label',
  'source_generated_at',
  'custom_cover_path',
  'custom_cover_asset_version',
  'custom_cover_mode',
  'style',
  'text_layout',
  'title_text',
  'manual_title_text',
  'binding_overrides',
  'template_id',
  'composition_template',
  'task_id',
  'task_type',
  'generated_video_url',
  'project_video_path',
  'cover_image_path',
  'generated_at',
  'render_engine',
  'render_title_text',
  'render_text_layout',
  'render_settings',
  'generated_signature',
  'generated_stale',
] as const

export function hasMobileCoverPersistedConfiguration(value: unknown): boolean {
  const step = record(value)
  return MOBILE_COVER_PERSISTED_CONFIGURATION_KEYS.some((key) => hasOwn(step, key))
}

export function isMobileCoverTemplateSelectionInvalid(
  draft: Pick<MobileCoverDraft, 'templateId'>,
  templates: readonly CoverTemplate[],
): boolean {
  return Boolean(
    draft.templateId
    && !templates.some((template) => template.id === draft.templateId),
  )
}

export function isMobileCoverTerminalTaskSuperseded(
  terminalTaskId: string,
  serverTaskId: string,
): boolean {
  return Boolean(
    terminalTaskId
    && serverTaskId
    && terminalTaskId !== serverTaskId,
  )
}

export function reconcileMobileCoverTerminalRefresh(
  draft: MobileCoverDraft,
  terminalTaskId: string,
  serverTaskId: string,
  serverStatus: string,
): MobileCoverDraft {
  if (!terminalTaskId.trim()) return draft
  const normalizedTaskId = serverTaskId.trim()
  const normalizedStatus = serverStatus.trim().toLowerCase()
  if (
    normalizedTaskId
    && PROCESSING_STATUSES.has(normalizedStatus)
  ) {
    return {
      ...draft,
      taskId: normalizedTaskId,
      persistedStatus: normalizedStatus,
    }
  }
  return {
    ...draft,
    taskId: '',
    persistedStatus: normalizedStatus || draft.persistedStatus,
  }
}

export function sortMobileCoverTemplates(
  templates: readonly CoverTemplate[],
): CoverTemplate[] {
  return [...templates].sort((left, right) => (
    Number(right.isDefault) - Number(left.isDefault)
    || String(right.updatedAt).localeCompare(String(left.updatedAt))
    || left.name.localeCompare(right.name, 'zh-CN')
  ))
}

function restoreRenderSettings(
  value: unknown,
  fallback: MobileCoverRenderSettings,
): MobileCoverRenderSettings {
  const source = record(value)
  return {
    custom_cover_path: hasOwn(source, 'custom_cover_path')
      ? text(source.custom_cover_path)
      : fallback.custom_cover_path,
    custom_cover_asset_version: hasOwn(source, 'custom_cover_asset_version')
      ? text(source.custom_cover_asset_version)
      : fallback.custom_cover_asset_version,
    custom_cover_mode: normalizeCustomCoverMode(
      source.custom_cover_mode ?? fallback.custom_cover_mode,
    ),
    template_id: hasOwn(source, 'template_id')
      ? text(source.template_id)
      : fallback.template_id,
    composition_template: hasOwn(source, 'composition_template')
      ? text(source.composition_template) || 'classic-title'
      : fallback.composition_template,
  }
}

function renderSettingsMatch(
  left: MobileCoverRenderSettings,
  right: MobileCoverRenderSettings,
): boolean {
  return left.custom_cover_path === right.custom_cover_path
    && left.custom_cover_asset_version === right.custom_cover_asset_version
    && left.custom_cover_mode === right.custom_cover_mode
    && left.template_id === right.template_id
    && left.composition_template === right.composition_template
}

function normalizeCustomCoverMode(value: unknown): CustomCoverMode {
  return value === 'overlay_text' ? 'overlay_text' : 'image_only'
}

function stepVideo(step: Record<string, unknown>) {
  return {
    videoPath: firstText(step.project_video_path, step.generated_video_url),
    generatedAt: positiveTimestamp(step.generated_at),
    duration: positiveNumber(step.generated_duration),
  }
}

function videoPathMatchesSource(sourcePath: string, expectedPath: string) {
  if (!sourcePath) return true
  if (!expectedPath) return false
  const source = normalizePath(sourcePath)
  const expected = normalizePath(expectedPath)
  if (source === expected) return true
  const sourceName = source.split('/').filter(Boolean).pop()
  const expectedName = expected.split('/').filter(Boolean).pop()
  return Boolean(sourceName && expectedName && sourceName === expectedName)
}

function sourceVersionMatches(
  step: Record<string, unknown>,
  expectedGeneratedAt: number | null,
) {
  if (expectedGeneratedAt === null) return true
  const sourceGeneratedAt = positiveTimestamp(step.source_generated_at)
  if (sourceGeneratedAt !== null) {
    return sourceGeneratedAt === expectedGeneratedAt
  }
  const generatedAt = positiveTimestamp(step.generated_at)
  return generatedAt !== null && generatedAt >= expectedGeneratedAt
}

function normalizePath(value: unknown) {
  return text(value)
    .replace(/\\/g, '/')
    .replace(/[?#].*$/, '')
    .toLowerCase()
}

function normalizeTitle(value: unknown) {
  return text(value).replace(/\s+/g, ' ')
}

function firstText(...values: unknown[]) {
  return values.map(text).find(Boolean) ?? ''
}

function text(value: unknown) {
  return typeof value === 'string' ? value.trim() : ''
}

function finiteNumber(value: unknown): number | null {
  if (value === null || value === undefined || value === '') return null
  const parsed = Number(value)
  return Number.isFinite(parsed) ? parsed : null
}

function positiveTimestamp(value: unknown): number | null {
  const parsed = finiteNumber(value)
  return parsed !== null && parsed > 0 ? parsed : null
}

function positiveNumber(value: unknown): number | null {
  const parsed = finiteNumber(value)
  return parsed !== null && parsed > 0 ? parsed : null
}

function booleanOrDefault(value: unknown, fallback: boolean) {
  return value === undefined ? fallback : Boolean(value)
}

function record(value: unknown): Record<string, unknown> {
  return value && typeof value === 'object' && !Array.isArray(value)
    ? value as Record<string, unknown>
    : {}
}

function hasOwn(recordValue: Record<string, unknown>, key: string) {
  return Object.prototype.hasOwnProperty.call(recordValue, key)
}
