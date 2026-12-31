import type { ProjectState, ProjectStepState } from '../../api/project'
import type {
  FontInfo,
  SubtitleTemplate,
  SubtitleTemplateStyle,
} from '../../api/subtitleTemplate'
import { createWorkflowStepInitialSettings } from '../../config/workflowStepDefaults'
import type { MobileRecoveryContext } from '../../features/tasks/mobileRecoveryContext'
import { mergeSubtitleStyle } from '../../features/subtitle/subtitleShared'
import { applyMainSubtitleHighlightConstraints } from '../../features/subtitle/subtitleStyleRuntime'
import { readMobileSmartEditState } from './mobileCreationSmartEditModel'

export const MOBILE_SUBTITLE_STEP_KEY = 'step5_subtitle'

const STEP_DEFAULTS = createWorkflowStepInitialSettings(MOBILE_SUBTITLE_STEP_KEY)
const PROCESSING_STATUSES = new Set([
  'pending',
  'queued',
  'processing',
  'running',
  'generating',
])
const MOBILE_SUBTITLE_SIGNATURE_VERSION = 'v2:'
const SUBTITLE_FONT_SIGNATURE_FIELDS = new Set([
  'font_name',
  'title_font_name',
  'keyword_font_name',
])

export type MobileSubtitleSource = {
  available: boolean
  videoPath: string
  generatedAt: number | null
  label: string
  inheritedSrtPath: string
}

export type MobileSubtitleDraft = {
  skip: boolean
  templateId: string
  style: SubtitleTemplateStyle
  captionOverrides: Record<string, Record<string, string | number | boolean>>
  titleText: string
  sourceVideoPath: string
  sourceGeneratedAt: number | null
  sourceVideoLabel: string
  sourceSrtPath: string
  sourceSrtTaskId: string
  sourceSrtStatus: string
  sourceSrtError: string
  renderTaskId: string
  persistedStatus: string
  generatedVideoUrl: string
  projectVideoPath: string
  generatedAt: number | null
  renderEngine: string
  generatedSignature: string
  errorMessage: string
  needsNormalization: boolean
}

export type MobileSubtitleValidationIssue = {
  code: 'source_required' | 'srt_required'
  message: string
}

export function getMobileSubtitleSource(project: ProjectState): MobileSubtitleSource {
  const smartEditState = readMobileSmartEditState(project)
  const metahumanPath = smartEditState.source.projectVideoPath
    || smartEditState.source.videoRaw
  const metahumanGeneratedAt = smartEditState.source.generatedAt
  const smartEditPath = smartEditState.result.projectVideoPath
    || smartEditState.result.videoRaw
  const smartEditGeneratedAt = smartEditState.result.generatedAt
  const smartEditUsable = !smartEditState.draft.skip
    && smartEditState.status === 'success'
    && Boolean(smartEditPath)

  const videoPath = smartEditUsable ? smartEditPath : metahumanPath
  return {
    available: Boolean(videoPath),
    videoPath,
    generatedAt: smartEditUsable ? smartEditGeneratedAt : metahumanGeneratedAt,
    label: smartEditUsable ? '智能剪辑成片' : '口播视频',
    inheritedSrtPath: smartEditUsable ? smartEditState.result.srtPath : '',
  }
}

export function restoreMobileSubtitleDraft(
  project: ProjectState,
  recovery?: MobileRecoveryContext | null,
): MobileSubtitleDraft {
  const source = getMobileSubtitleSource(project)
  const step1 = record(project.steps?.step1_copywriting)
  const step5 = record(project.steps?.[MOBILE_SUBTITLE_STEP_KEY])
  const titleText = text(step1?.generated_title) || text(step1?.title)
  const skip = booleanOrDefault(step5?.skip_subtitle, STEP_DEFAULTS.skip_subtitle)
  const persistedStatus = text(step5?.status).toLowerCase()
  const savedSourcePath = text(step5?.source_video_path)
  const savedSourceGeneratedAt = positiveTimestamp(step5?.source_generated_at)
  const savedGeneratedAt = positiveTimestamp(step5?.generated_at)
  const savedVideoUrl = text(step5?.generated_video_url)
  const savedRenderEngine = text(step5?.render_engine)
  const savedTitle = text(step5?.title_text)
  const hasSavedSourceState = Boolean(
    savedSourcePath
    || text(step5?.source_srt_path)
    || savedVideoUrl
    || text(step5?.task_id)
    || text(step5?.source_srt_task_id),
  )
  const sourceRemoved = hasSavedSourceState && !source.videoPath
  const sourcePathChanged = Boolean(savedSourcePath && source.videoPath)
    && !videoPathMatchesSource(savedSourcePath, source.videoPath)
  const sourceVersionChanged = Boolean(
    source.videoPath
    && hasSavedSourceState
    && source.generatedAt !== null
    && (
      savedSourceGeneratedAt !== null
        ? savedSourceGeneratedAt !== source.generatedAt
        : savedGeneratedAt === null || savedGeneratedAt < source.generatedAt
    ),
  )
  const sourceChanged = sourceRemoved || sourcePathChanged || sourceVersionChanged
  const titleChanged = Boolean(savedVideoUrl)
    && normalizeText(savedTitle) !== normalizeText(titleText)
  const legacyRenderResult = Boolean(savedVideoUrl)
    && savedRenderEngine !== 'hyperframes'
  const renderStateChanged = sourceChanged || titleChanged || legacyRenderResult
  const keepGeneratedResult = Boolean(savedVideoUrl)
    && !skip
    && !renderStateChanged

  const nextSrtPath = !skip && !sourceChanged
    ? text(step5?.source_srt_path) || source.inheritedSrtPath
    : source.inheritedSrtPath
  const savedSourceStatus = text(step5?.source_srt_status).toLowerCase()
  let sourceSrtStatus = nextSrtPath
    ? 'success'
    : savedSourceStatus || 'idle'
  let sourceSrtTaskId = !skip
    && !sourceChanged
    && PROCESSING_STATUSES.has(savedSourceStatus)
    ? text(step5?.source_srt_task_id)
    : ''
  let renderTaskId = !skip
    && !renderStateChanged
    && !savedVideoUrl
    && PROCESSING_STATUSES.has(persistedStatus)
    ? text(step5?.task_id)
    : ''

  if (
    !sourceSrtTaskId
    && !renderTaskId
    && !skip
    && !renderStateChanged
    && recovery?.feature === 'creation'
    && recovery.phase === 'processing'
    && recovery.project_name === project.project_name
    && recovery.step_key === MOBILE_SUBTITLE_STEP_KEY
    && recovery.task_id
  ) {
    if (nextSrtPath) renderTaskId = recovery.task_id
    else sourceSrtTaskId = recovery.task_id
  }
  if (sourceSrtTaskId) sourceSrtStatus = 'processing'

  const restoredStyle = mergeSubtitleStyle(
    step5?.style && typeof step5.style === 'object'
      ? step5.style as Partial<SubtitleTemplateStyle>
      : undefined,
  )
  const draft: MobileSubtitleDraft = {
    skip,
    templateId: text(step5?.template_id) || String(STEP_DEFAULTS.template_id),
    style: sourceChanged
      ? mergeSubtitleStyle({ ...restoredStyle, keywords: [] })
      : restoredStyle,
    captionOverrides: captionOverrides(step5?.caption_overrides),
    titleText,
    sourceVideoPath: source.videoPath,
    sourceGeneratedAt: source.generatedAt,
    sourceVideoLabel: source.label,
    sourceSrtPath: nextSrtPath,
    sourceSrtTaskId,
    sourceSrtStatus,
    sourceSrtError: sourceChanged ? '' : text(step5?.source_srt_error),
    renderTaskId,
    persistedStatus,
    generatedVideoUrl: keepGeneratedResult ? savedVideoUrl : '',
    projectVideoPath: keepGeneratedResult ? text(step5?.project_video_path) : '',
    generatedAt: keepGeneratedResult ? savedGeneratedAt : null,
    renderEngine: keepGeneratedResult ? 'hyperframes' : '',
    generatedSignature: '',
    errorMessage: renderStateChanged ? '' : text(step5?.error_message),
    needsNormalization: renderStateChanged
      || Boolean(skip && (
        savedVideoUrl
        || text(step5?.task_id)
        || text(step5?.source_srt_task_id)
      ))
      || Boolean(text(step5?.task_id) && !renderTaskId && !keepGeneratedResult)
      || Boolean(text(step5?.source_srt_task_id) && !sourceSrtTaskId),
  }
  const savedSignature = text(step5?.generated_signature)
  draft.generatedSignature = keepGeneratedResult
    ? savedSignature || buildMobileSubtitleRenderSignature(draft)
    : ''
  return draft
}

export function buildMobileSubtitleRenderSignature(
  draft: MobileSubtitleDraft,
  fontList: readonly FontInfo[] = [],
) {
  const value = canonicalizeSubtitleSignatureValue({
    titleText: normalizeText(draft.titleText),
    sourceVideoPath: normalizePath(draft.sourceVideoPath),
    sourceGeneratedAt: draft.sourceGeneratedAt,
    sourceSrtPath: normalizePath(draft.sourceSrtPath),
    style: draft.style,
    captionOverrides: draft.captionOverrides,
  }, fontList)
  return `${MOBILE_SUBTITLE_SIGNATURE_VERSION}${JSON.stringify(stableValue(value))}`
}

export function isMobileSubtitleResultStale(
  draft: MobileSubtitleDraft,
  fontList: readonly FontInfo[] = [],
) {
  const currentSignature = buildMobileSubtitleRenderSignature(draft, fontList)
  return Boolean(
    draft.generatedVideoUrl
    && (
      draft.renderEngine !== 'hyperframes'
      || (
        draft.generatedSignature
        && !mobileSubtitleSignaturesMatch(
          draft.generatedSignature,
          currentSignature,
          fontList,
        )
      )
    ),
  )
}

export function buildMobileSubtitleStepUpdates(
  draft: MobileSubtitleDraft,
  overrides: Record<string, unknown> = {},
  fontList: readonly FontInfo[] = [],
) {
  const currentSignature = buildMobileSubtitleRenderSignature(draft, fontList)
  const resultStale = isMobileSubtitleResultStale(draft, fontList)
  const hasGeneratedResult = Boolean(draft.generatedVideoUrl)
    && draft.renderEngine === 'hyperframes'
    && !draft.skip
  const usableResult = hasGeneratedResult && !resultStale
  const processing = Boolean(draft.sourceSrtTaskId || draft.renderTaskId)
  const completed = draft.skip || usableResult
  const status = processing
    ? 'processing'
    : completed
      ? 'completed'
      : resultStale
        ? 'stale'
        : draft.errorMessage || draft.sourceSrtStatus === 'error'
          ? 'error'
          : draft.sourceSrtPath
            ? 'ready'
            : draft.sourceVideoPath
              ? 'draft'
              : 'pending'

  return {
    completed,
    status,
    task_id: draft.renderTaskId,
    task_type: draft.renderTaskId
      ? 'subtitle_render'
      : draft.sourceSrtTaskId
        ? 'subtitle_generate'
        : '',
    skip_subtitle: draft.skip,
    template_id: draft.templateId,
    title_text: draft.titleText,
    style: mergeSubtitleStyle(draft.style),
    caption_overrides: cloneCaptionOverrides(draft.captionOverrides),
    source_video_path: draft.sourceVideoPath,
    source_generated_at: draft.sourceGeneratedAt,
    source_video_label: draft.sourceVideoLabel,
    source_srt_path: draft.sourceSrtPath,
    source_srt_task_id: draft.sourceSrtTaskId,
    source_srt_status: draft.sourceSrtStatus,
    source_srt_error: draft.sourceSrtError,
    generated_video_url: hasGeneratedResult ? draft.generatedVideoUrl : '',
    project_video_path: hasGeneratedResult ? draft.projectVideoPath : '',
    generated_at: hasGeneratedResult ? draft.generatedAt : null,
    render_engine: hasGeneratedResult || draft.renderTaskId ? 'hyperframes' : '',
    generated_signature: hasGeneratedResult
      ? resultStale
        ? draft.generatedSignature
        : currentSignature
      : '',
    generated_stale: resultStale,
    error_message: draft.errorMessage,
    ...overrides,
  }
}

export function applyMobileSubtitleTemplate(
  draft: MobileSubtitleDraft,
  template: SubtitleTemplate,
): MobileSubtitleDraft {
  const currentKeywords = Array.isArray(draft.style.keywords)
    ? [...draft.style.keywords]
    : []
  return {
    ...draft,
    templateId: template.id,
    style: mergeSubtitleStyle({
      ...template.style,
      keywords: currentKeywords,
    }),
    errorMessage: '',
  }
}

export function validateMobileSubtitleSource(
  draft: MobileSubtitleDraft,
): MobileSubtitleValidationIssue | null {
  if (!draft.sourceVideoPath) {
    return {
      code: 'source_required',
      message: '请先完成第 3 步口播视频。',
    }
  }
  return null
}

export function validateMobileSubtitleRender(
  draft: MobileSubtitleDraft,
): MobileSubtitleValidationIssue | null {
  const sourceIssue = validateMobileSubtitleSource(draft)
  if (sourceIssue) return sourceIssue
  if (!draft.sourceSrtPath || draft.sourceSrtStatus !== 'success') {
    return {
      code: 'srt_required',
      message: '请先完成字幕文本识别。',
    }
  }
  return null
}

export function sortMobileSubtitleTemplates(
  templates: readonly SubtitleTemplate[],
) {
  return [...templates].sort((left, right) => (
    Number(right.isDefault) - Number(left.isDefault)
    || String(right.updatedAt).localeCompare(String(left.updatedAt))
  ))
}

export function shouldExtractMobileSubtitleKeywords({
  enabled,
  keywords,
  sourceSrtPath,
  sourceSrtStatus,
  segmentCount,
  segmentsLoading,
  extracting,
}: {
  enabled: boolean
  keywords: readonly string[]
  sourceSrtPath: string
  sourceSrtStatus: string
  segmentCount: number
  segmentsLoading: boolean
  extracting: boolean
}) {
  return Boolean(
    enabled
    && keywords.length === 0
    && sourceSrtPath
    && sourceSrtStatus === 'success'
    && segmentCount > 0
    && !segmentsLoading
    && !extracting
  )
}

export function normalizeMobileSubtitleKeywords(value: unknown) {
  if (!Array.isArray(value)) return []
  const seen = new Set<string>()
  return value.flatMap((item) => {
    const keyword = typeof item === 'string' ? item.trim() : ''
    if (!keyword || seen.has(keyword)) return []
    seen.add(keyword)
    return [keyword]
  })
}

export function mobileSubtitleFontSizeControlMax(value: unknown) {
  const fontSize = Number(value)
  const safeFontSize = Number.isFinite(fontSize) && fontSize > 0
    ? fontSize
    : 60
  return Math.max(200, Math.ceil(safeFontSize / 20) * 20)
}

function captionOverrides(value: unknown) {
  if (!value || typeof value !== 'object' || Array.isArray(value)) {
    return cloneCaptionOverrides(
      STEP_DEFAULTS.caption_overrides as Record<
        string,
        Record<string, string | number | boolean>
      >,
    )
  }
  return cloneCaptionOverrides(
    value as Record<string, Record<string, string | number | boolean>>,
  )
}

function cloneCaptionOverrides(
  value: Record<string, Record<string, string | number | boolean>>,
) {
  return Object.fromEntries(
    Object.entries(value).map(([key, fields]) => [
      key,
      fields && typeof fields === 'object' && !Array.isArray(fields)
        ? { ...fields }
        : {},
    ]),
  )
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

function stableValue(value: unknown): unknown {
  if (Array.isArray(value)) return value.map(stableValue)
  if (!value || typeof value !== 'object') return value
  return Object.fromEntries(
    Object.keys(value as Record<string, unknown>)
      .sort()
      .map((key) => [
        key,
        stableValue((value as Record<string, unknown>)[key]),
      ]),
  )
}

function mobileSubtitleSignaturesMatch(
  savedSignature: string,
  currentSignature: string,
  fontList: readonly FontInfo[],
) {
  const savedValue = parseSubtitleSignature(savedSignature)
  const currentValue = parseSubtitleSignature(currentSignature)
  if (!savedValue || !currentValue) return savedSignature === currentSignature

  const savedCanonical = canonicalizeSubtitleSignatureValue(savedValue, fontList)
  const currentCanonical = canonicalizeSubtitleSignatureValue(currentValue, fontList)
  if (stableJson(savedCanonical) === stableJson(currentCanonical)) return true

  // Font family labels and exact font-file IDs are both persisted by existing
  // clients. If font metadata is unavailable, defer invalidation rather than
  // discard an otherwise valid rendered result.
  if (
    stableJson(withoutSubtitleFontIdentifiers(savedCanonical))
    !== stableJson(withoutSubtitleFontIdentifiers(currentCanonical))
  ) {
    return false
  }
  return subtitleFontIdentifiersCompatible(savedValue, currentValue, fontList)
}

function parseSubtitleSignature(signature: string): Record<string, unknown> | null {
  const payload = signature.startsWith(MOBILE_SUBTITLE_SIGNATURE_VERSION)
    ? signature.slice(MOBILE_SUBTITLE_SIGNATURE_VERSION.length)
    : signature
  try {
    const parsed = JSON.parse(payload)
    return parsed && typeof parsed === 'object' && !Array.isArray(parsed)
      ? parsed as Record<string, unknown>
      : null
  } catch {
    return null
  }
}

function canonicalizeSubtitleSignatureValue(
  value: Record<string, unknown>,
  fontList: readonly FontInfo[],
) {
  const { templateId: _templateId, ...renderValue } = value
  const styleValue = value.style
  if (!styleValue || typeof styleValue !== 'object' || Array.isArray(styleValue)) {
    return renderValue
  }
  const style = applyMainSubtitleHighlightConstraints(
    mergeSubtitleStyle(styleValue as Partial<SubtitleTemplateStyle>),
  )
  const normalizedStyle = fontList.length
    ? normalizeSignatureStyleFonts(style, fontList)
    : style
  return {
    ...renderValue,
    style: normalizedStyle,
  }
}

function withoutSubtitleFontIdentifiers(value: unknown): unknown {
  if (Array.isArray(value)) return value.map(withoutSubtitleFontIdentifiers)
  if (!value || typeof value !== 'object') return value
  return Object.fromEntries(
    Object.entries(value as Record<string, unknown>)
      .filter(([key]) => !SUBTITLE_FONT_SIGNATURE_FIELDS.has(key))
      .map(([key, item]) => [key, withoutSubtitleFontIdentifiers(item)]),
  )
}

function subtitleFontIdentifiersCompatible(
  savedValue: Record<string, unknown>,
  currentValue: Record<string, unknown>,
  fontList: readonly FontInfo[],
) {
  const savedStyle = record(savedValue.style)
  const currentStyle = record(currentValue.style)
  if (!savedStyle || !currentStyle) return fontList.length === 0

  const roles = [
    ['font_name', 'bold'],
    ['title_font_name', 'title_bold'],
    ['keyword_font_name', 'keyword_bold'],
  ] as const
  for (const [fontField, boldField] of roles) {
    const savedFont = text(savedStyle[fontField])
    const currentFont = text(currentStyle[fontField])
    if (normalizeFontText(savedFont) === normalizeFontText(currentFont)) continue
    if (!fontList.length) continue
    if (
      !isKnownSubtitleFont(fontList, savedFont)
      || !isKnownSubtitleFont(fontList, currentFont)
    ) {
      return false
    }
    const savedNormalized = normalizeSignatureStyleFonts(
      mergeSubtitleStyle(savedStyle as Partial<SubtitleTemplateStyle>),
      fontList,
    )
    const currentNormalized = normalizeSignatureStyleFonts(
      mergeSubtitleStyle(currentStyle as Partial<SubtitleTemplateStyle>),
      fontList,
    )
    if (
      normalizeFontText(savedNormalized[fontField])
      !== normalizeFontText(currentNormalized[fontField])
      || Boolean(savedStyle[boldField]) !== Boolean(currentStyle[boldField])
    ) {
      return false
    }
  }
  return true
}

function isKnownSubtitleFont(
  fontList: readonly FontInfo[],
  fontName: string,
) {
  const normalized = normalizeFontText(fontName)
  if (!normalized) return false
  return fontList.some((font) => [
    font.display_name,
    font.file_name,
    font.family,
    ...(font.files || []).flatMap((file) => [file.id, file.display_name]),
  ].some((candidate) => normalizeFontText(String(candidate || '')) === normalized))
}

function normalizeSignatureStyleFonts(
  style: SubtitleTemplateStyle,
  fontList: readonly FontInfo[],
): SubtitleTemplateStyle {
  return {
    ...style,
    font_name: resolveSignatureFontIdentifier(
      fontList,
      style.font_name,
      Boolean(style.bold),
    ),
    title_font_name: resolveSignatureFontIdentifier(
      fontList,
      style.title_font_name,
      Boolean(style.title_bold),
    ),
    keyword_font_name: resolveSignatureFontIdentifier(
      fontList,
      style.keyword_font_name,
      Boolean(style.keyword_bold ?? style.bold),
    ),
  }
}

function resolveSignatureFontIdentifier(
  fontList: readonly FontInfo[],
  requestedFont: string | null | undefined,
  bold: boolean,
) {
  const requested = String(requestedFont || '').trim()
  const normalized = normalizeFontText(requested)
  if (!normalized) return requested
  for (const font of fontList) {
    const exactFile = (font.files || []).find(
      (file) => normalizeFontText(file.id) === normalized,
    )
    if (exactFile?.id) return exactFile.id
  }
  for (const font of fontList) {
    const displayFiles = (font.files || []).filter(
      (file) => normalizeFontText(String(file.display_name || '')) === normalized,
    )
    const displayFile = closestSignatureFontFile(displayFiles, bold)
    if (displayFile?.id) return displayFile.id
  }
  const family = fontList.find((font) => [
    font.display_name,
    font.file_name,
    font.family,
  ].some((candidate) => normalizeFontText(String(candidate || '')) === normalized))
  const representative = closestSignatureFontFile(family?.files || [], bold)
  return representative?.id || requested
}

function closestSignatureFontFile(
  files: readonly NonNullable<FontInfo['files']>[number][],
  bold: boolean,
) {
  const targetWeight = bold ? 700 : 400
  return [...files].sort((left, right) => (
    Math.abs(Number(left.weight || 400) - targetWeight)
    - Math.abs(Number(right.weight || 400) - targetWeight)
    || String(left.id).localeCompare(String(right.id))
  ))[0]
}

function normalizeFontText(value: unknown) {
  return String(value || '').trim().toLocaleLowerCase()
}

function stableJson(value: unknown) {
  return JSON.stringify(stableValue(value))
}

function record(
  value: ProjectStepState | unknown,
): Record<string, unknown> | null {
  return value && typeof value === 'object' && !Array.isArray(value)
    ? value as Record<string, unknown>
    : null
}

function normalizeText(value: string) {
  return value.trim().replace(/\s+/g, ' ')
}

function normalizePath(value: string) {
  return value
    .trim()
    .replace(/\\/g, '/')
    .replace(/^https?:\/\/[^/]+/i, '')
    .replace(/[?#].*$/, '')
    .toLowerCase()
}

function positiveTimestamp(value: unknown): number | null {
  if (value == null || (typeof value === 'string' && !value.trim())) return null
  const parsed = Number(value)
  return Number.isFinite(parsed) && parsed > 0 ? parsed : null
}

function booleanOrDefault(value: unknown, fallback: boolean) {
  return value === undefined || value === null ? fallback : Boolean(value)
}

function text(value: unknown) {
  return typeof value === 'string' ? value.trim() : ''
}
