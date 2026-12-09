import type { ProjectState } from '../../api/project'
import type {
  ManualPipProjectMaterial,
  SmartEditingTaskRequest,
} from '../../api/videoEditing'
import { WORKFLOW_STEP_DEFAULTS } from '../../config/workflowStepDefaults'

export type MobileSmartEditPipMode = 'auto' | 'manual'
export type MobilePipPosition = 'top' | 'center' | 'bottom'
export type MobileSmartEditStatus = 'idle' | 'processing' | 'success' | 'error'

export type MobileManualPipSegment = {
  id: string
  legacyId: string
  segmentHash: string
  text: string
  start: number
  end: number
  gapAfter?: number
  materialId: string
  materialPath: string
  materialSource: string
  position: MobilePipPosition
}

export type MobileSmartEditDraft = {
  skip: boolean
  enableSilenceTrim: boolean
  silenceThreshold: number
  minSilenceDuration: number
  keepSilence: number
  enablePip: boolean
  libraryName: string
  pipMode: MobileSmartEditPipMode
  deepMatch: boolean
  manualTimelineTaskId: string
  manualTimelineSource: string
  manualTimelineSignature: string
  manualSegments: MobileManualPipSegment[]
  manualProjectMaterials: ManualPipProjectMaterial[]
}

export type MobileSmartEditSource = {
  referenceText: string
  ttsSourceText: string
  videoRaw: string
  projectVideoPath: string
  sourcePath: string
  duration: number | null
  generatedAt: number | null
  hasVideo: boolean
  copyMatches: boolean
  changedSinceResult: boolean
}

export type MobileSmartEditResult = {
  videoRaw: string
  projectVideoPath: string
  duration: number | null
  generatedAt: number | null
  srtPath: string
  trimmedVideoPath: string
  pipVideoPath: string
  pipStatus: string
  pipErrorMessage: string
  pipMatchesCount: number
  processingSteps: string[]
}

export type MobileSmartEditState = {
  draft: MobileSmartEditDraft
  source: MobileSmartEditSource
  result: MobileSmartEditResult
  taskId: string
  status: MobileSmartEditStatus
  errorMessage: string
}

const DEFAULTS = WORKFLOW_STEP_DEFAULTS.step4_smart_edit

export function readMobileSmartEditState(project: ProjectState): MobileSmartEditState {
  const step1 = record(project.steps?.step1_copywriting)
  const step2 = record(project.steps?.step2_tts)
  const step3 = record(project.steps?.step3_metahuman)
  const step4 = record(project.steps?.step4_smart_edit)
  const referenceText = firstText(
    step1.final_copy_text,
    step1.rewrite_text,
    step1.original_text,
    step1.custom_text,
  )
  const ttsSourceText = text(step2.source_text)
  const metahumanUsable = isMetahumanOutputUsable(step2, step3)
  const videoRaw = metahumanUsable ? text(step3.generated_video_url) : ''
  const projectVideoPath = metahumanUsable ? text(step3.project_video_path) : ''
  const sourcePath = projectVideoPath || videoRaw
  const generatedAt = metahumanUsable ? finiteNumber(step3.generated_at) : null
  const storedSourcePath = text(step4.source_video_path)
  const storedSourceGeneratedAt = finiteNumber(step4.source_generated_at)
  const storedResultGeneratedAt = finiteNumber(step4.generated_at)
  const hasStoredResult = Boolean(
    text(step4.generated_video_url)
    || text(step4.project_video_path),
  )
  const hasStoredOutputState = hasStoredResult || Boolean(
    text(step4.task_id)
    || text(step4.manual_timeline_task_id),
  )
  const changedSinceResult = sourceChanged({
    currentPath: sourcePath,
    currentGeneratedAt: generatedAt,
    storedPath: storedSourcePath,
    storedSourceGeneratedAt,
    storedResultGeneratedAt,
    hasStoredResult: hasStoredOutputState,
  })

  const enableSilenceTrim = step4.enable_silence_trim === undefined
    ? Boolean(DEFAULTS.enable_silence_trim)
    : Boolean(step4.enable_silence_trim)
  const silenceThreshold = clampNumber(
    step4.silence_threshold,
    -60,
    -20,
    Number(DEFAULTS.silence_threshold),
  )
  const minSilenceDuration = clampNumber(
    step4.min_silence_duration,
    0.1,
    2,
    Number(DEFAULTS.min_silence_duration),
  )
  const keepSilence = clampNumber(
    step4.keep_silence,
    0,
    1,
    Number(DEFAULTS.keep_silence),
  )
  const signature = buildMobileManualTimelineSignature({
    projectName: project.project_name,
    referenceText,
    sourceVideoRaw: videoRaw,
    sourceProjectVideoPath: projectVideoPath,
    enableSilenceTrim,
    silenceThreshold,
    minSilenceDuration,
    keepSilence,
  })
  const storedSignature = text(step4.manual_timeline_signature)
  const timelineValid = !changedSinceResult
    && Boolean(storedSignature)
    && storedSignature === signature
  const manualTimelineSource = timelineValid
    ? text(step4.manual_timeline_source)
    : ''
  const manualTimelineTaskId = (
    manualTimelineSource === 'processing'
      ? text(step4.manual_timeline_task_id)
      : ''
  )
  const manualSegments = timelineValid
    ? parseMobileManualSegments(
        Array.isArray(step4.manual_timeline_segments)
          ? step4.manual_timeline_segments
          : step4.manual_matches,
      )
    : []
  const skip = changedSinceResult ? false : Boolean(step4.skip_smart_edit)
  const resultVideoRaw = (skip || changedSinceResult)
    ? ''
    : text(step4.generated_video_url)
  const resultProjectPath = (skip || changedSinceResult)
    ? ''
    : text(step4.project_video_path)
  const taskId = (
    !changedSinceResult
    && text(step4.status).toLowerCase() === 'processing'
  )
    ? text(step4.task_id)
    : ''
  const status = taskId
    ? 'processing'
    : Boolean(skip && sourcePath) || Boolean(resultVideoRaw || resultProjectPath)
      ? 'success'
      : text(step4.status).toLowerCase() === 'error'
        ? 'error'
        : 'idle'

  return {
    draft: {
      skip,
      enableSilenceTrim,
      silenceThreshold,
      minSilenceDuration,
      keepSilence,
      enablePip: changedSinceResult
        ? false
        : step4.enable_pip === undefined
          ? Boolean(DEFAULTS.enable_pip)
          : Boolean(step4.enable_pip),
      libraryName: changedSinceResult ? '' : text(step4.library_name),
      pipMode: changedSinceResult ? 'auto' : normalizePipMode(step4.pip_mode),
      deepMatch: changedSinceResult ? false : Boolean(step4.deep_match),
      manualTimelineTaskId,
      manualTimelineSource,
      manualTimelineSignature: timelineValid ? storedSignature : '',
      manualSegments,
      manualProjectMaterials: parseProjectMaterials(
        timelineValid ? step4.manual_project_materials : [],
      ),
    },
    source: {
      referenceText,
      ttsSourceText,
      videoRaw,
      projectVideoPath,
      sourcePath,
      duration: metahumanUsable ? positiveNumber(step3.generated_duration) : null,
      generatedAt,
      hasVideo: Boolean(sourcePath),
      copyMatches: referencesMatch(referenceText, ttsSourceText),
      changedSinceResult,
    },
    result: {
      videoRaw: resultVideoRaw,
      projectVideoPath: resultProjectPath,
      duration: (skip || changedSinceResult)
        ? null
        : positiveNumber(step4.generated_duration),
      generatedAt: (skip || changedSinceResult)
        ? null
        : storedResultGeneratedAt,
      srtPath: changedSinceResult ? '' : text(step4.srt_path),
      trimmedVideoPath: changedSinceResult ? '' : text(step4.trimmed_video_path),
      pipVideoPath: changedSinceResult ? '' : text(step4.pip_video_path),
      pipStatus: changedSinceResult ? 'disabled' : text(step4.pip_status) || 'disabled',
      pipErrorMessage: changedSinceResult ? '' : text(step4.pip_error_message),
      pipMatchesCount: nonNegativeInteger(step4.pip_matches_count),
      processingSteps: changedSinceResult ? [] : stringArray(step4.processing_steps),
    },
    taskId,
    status,
    errorMessage: changedSinceResult
      ? ''
      : (
        manualTimelineSource === 'error'
          ? text(step4.manual_timeline_error)
          : ''
      ) || text(step4.error_message),
  }
}

export function buildMobileSmartEditUpdates(
  state: MobileSmartEditState,
): Record<string, unknown> {
  const { draft, source, result } = state
  const skipCompleted = draft.skip && source.hasVideo
  const generatedCompleted = Boolean(
    !draft.skip && (result.videoRaw || result.projectVideoPath),
  )
  const completed = skipCompleted || generatedCompleted
  const hasDraftContent = (
    draft.skip
    || draft.enablePip !== Boolean(DEFAULTS.enable_pip)
    || draft.enableSilenceTrim !== Boolean(DEFAULTS.enable_silence_trim)
    || draft.silenceThreshold !== Number(DEFAULTS.silence_threshold)
    || draft.minSilenceDuration !== Number(DEFAULTS.min_silence_duration)
    || draft.keepSilence !== Number(DEFAULTS.keep_silence)
    || Boolean(draft.libraryName)
    || draft.pipMode !== DEFAULTS.pip_mode
    || draft.deepMatch
    || configuredManualSegmentCount(draft.manualSegments) > 0
  )

  return {
    completed,
    status: completed
      ? 'completed'
      : state.taskId ? 'processing'
        : hasDraftContent ? 'draft' : 'pending',
    skip_smart_edit: draft.skip,
    enable_silence_trim: draft.skip ? false : draft.enableSilenceTrim,
    silence_threshold: draft.silenceThreshold,
    min_silence_duration: draft.minSilenceDuration,
    keep_silence: draft.keepSilence,
    source_video_path: source.sourcePath,
    source_generated_at: source.generatedAt,
    enable_pip: draft.skip ? false : draft.enablePip,
    library_name: draft.libraryName,
    platform: 'deepseek',
    pip_mode: draft.pipMode,
    deep_match: (
      !draft.skip
      && draft.enablePip
      && draft.pipMode === 'auto'
      && draft.deepMatch
    ),
    manual_timeline_task_id: draft.manualTimelineTaskId,
    manual_timeline_source: draft.manualTimelineSource,
    manual_timeline_signature: draft.manualTimelineSignature,
    manual_timeline_segments: serializeMobileManualSegments(draft.manualSegments),
    manual_matches: serializeMobileManualSegments(
      draft.manualSegments.filter((segment) => segment.materialId),
    ),
    manual_project_materials: draft.manualProjectMaterials,
    task_id: state.taskId,
    generated_video_url: skipCompleted ? source.videoRaw : result.videoRaw,
    generated_duration: skipCompleted ? source.duration : result.duration,
    project_video_path: skipCompleted
      ? source.projectVideoPath
      : result.projectVideoPath,
    srt_path: result.srtPath,
    trimmed_video_path: result.trimmedVideoPath,
    pip_video_path: result.pipVideoPath,
    pip_status: result.pipStatus,
    pip_error_message: result.pipErrorMessage,
    pip_matches_count: result.pipMatchesCount,
    generated_at: skipCompleted ? source.generatedAt : result.generatedAt,
    processing_steps: result.processingSteps,
    error_message: state.errorMessage,
  }
}

export function invalidateMobileSmartEditResult(
  state: MobileSmartEditState,
): MobileSmartEditState {
  if (!state.result.videoRaw && !state.result.projectVideoPath) return state
  return {
    ...state,
    result: {
      videoRaw: '',
      projectVideoPath: '',
      duration: null,
      generatedAt: null,
      srtPath: '',
      trimmedVideoPath: '',
      pipVideoPath: '',
      pipStatus: 'disabled',
      pipErrorMessage: '',
      pipMatchesCount: 0,
      processingSteps: [],
    },
    status: state.taskId ? 'processing' : 'idle',
    errorMessage: '',
  }
}

export function buildMobileSmartEditTaskRequest(
  projectName: string,
  state: MobileSmartEditState,
): SmartEditingTaskRequest {
  const { draft, source } = state
  return {
    project_name: projectName,
    reference_text: source.referenceText || undefined,
    enable_silence_trim: draft.enableSilenceTrim,
    silence_threshold: draft.silenceThreshold,
    min_silence_duration: draft.minSilenceDuration,
    keep_silence: draft.keepSilence,
    source_video_path: source.sourcePath,
    source_generated_at: source.generatedAt,
    enable_pip: draft.enablePip,
    library_name: draft.enablePip
      ? draft.libraryName || undefined
      : undefined,
    platform: 'deepseek',
    deep_match: draft.enablePip
      && draft.pipMode === 'auto'
      && draft.deepMatch,
    pip_mode: draft.pipMode,
    manual_matches: draft.enablePip && draft.pipMode === 'manual'
      ? serializeMobileManualSegments(
          draft.manualSegments.filter((segment) => segment.materialId),
        )
      : undefined,
  }
}

export function validateMobileSmartEditGeneration(
  state: MobileSmartEditState,
): string | null {
  if (state.draft.skip) return '当前已开启跳过智能剪辑'
  if (!state.source.hasVideo) return '请先完成第 3 步生成口播视频'
  if (!state.source.copyMatches) {
    return '当前最终文案与配音文案不一致，请先重新生成配音和口播视频'
  }
  if (state.taskId) return '智能剪辑任务仍在处理中'
  if (
    state.draft.enablePip
    && state.draft.pipMode === 'auto'
    && !state.draft.libraryName
  ) {
    return '开启自动画中画时，请先选择素材库'
  }
  if (
    state.draft.enablePip
    && state.draft.pipMode === 'manual'
    && configuredManualSegmentCount(state.draft.manualSegments) === 0
  ) {
    return '手动画中画至少需要为一句口播选择素材'
  }
  if (
    state.draft.enablePip
    && state.draft.pipMode === 'manual'
  ) {
    const configuredSegments = state.draft.manualSegments.filter(
      (segment) => Boolean(segment.materialId),
    )
    if (
      configuredSegments.some((segment) => segment.materialSource === 'library')
      && !state.draft.libraryName
    ) {
      return '所选素材库不可用，请重新选择画中画素材'
    }
    if (
      configuredSegments.some((segment) => (
        segment.materialSource === 'project' && !segment.materialPath
      ))
    ) {
      return '所选项目素材不可用，请重新上传画中画素材'
    }
  }
  return null
}

export function smartEditDraftFingerprint(draft: MobileSmartEditDraft): string {
  return JSON.stringify({
    ...draft,
    manualSegments: serializeMobileManualSegments(draft.manualSegments),
  })
}

export function buildMobileManualTimelineSignature(payload: {
  projectName: string
  referenceText: string
  sourceVideoRaw: string
  sourceProjectVideoPath: string
  enableSilenceTrim: boolean
  silenceThreshold: number
  minSilenceDuration: number
  keepSilence: number
}): string {
  return JSON.stringify(payload)
}

export function parseMobileManualSegments(value: unknown): MobileManualPipSegment[] {
  if (!Array.isArray(value)) return []
  return value.flatMap((item, index) => {
    const segment = record(item)
    const content = text(segment.text)
    if (!content) return []
    const start = nonNegativeNumber(segment.start)
    const end = Math.max(start, nonNegativeNumber(segment.end))
    const gapAfter = finiteNumber(segment.gap_after ?? segment.gapAfter)
    return [{
      id: text(segment.segment_id) || text(segment.id) || `seg_${index + 1}`,
      legacyId: text(segment.legacy_segment_id) || text(segment.legacyId),
      segmentHash: text(segment.segment_hash) || text(segment.segmentHash),
      text: content,
      start,
      end,
      ...(gapAfter !== null ? { gapAfter } : {}),
      materialId: text(segment.material_id) || text(segment.materialId),
      materialPath: text(segment.material_path) || text(segment.materialPath),
      materialSource: text(segment.material_source) || text(segment.materialSource),
      position: normalizePipPosition(
        segment.pip_position ?? segment.position,
      ),
    }]
  })
}

export function serializeMobileManualSegments(
  segments: readonly MobileManualPipSegment[],
): Array<{
  segment_id: string
  legacy_segment_id: string
  segment_hash: string
  text: string
  start: number
  end: number
  gap_after?: number
  material_id: string
  material_path: string
  material_source: string
  pip_position: MobilePipPosition
}> {
  return segments.map((segment) => ({
    segment_id: segment.id,
    legacy_segment_id: segment.legacyId,
    segment_hash: segment.segmentHash,
    text: segment.text,
    start: segment.start,
    end: segment.end,
    ...(segment.gapAfter !== undefined ? { gap_after: segment.gapAfter } : {}),
    material_id: segment.materialId,
    material_path: segment.materialPath,
    material_source: segment.materialSource,
    pip_position: segment.position,
  }))
}

export function updateMobileManualSegment(
  segments: readonly MobileManualPipSegment[],
  segmentId: string,
  patch: Partial<MobileManualPipSegment>,
): MobileManualPipSegment[] {
  return segments.map((segment) => (
    segment.id === segmentId ? { ...segment, ...patch } : segment
  ))
}

export function changeMobileSmartEditLibrary(
  draft: MobileSmartEditDraft,
  libraryName: string,
): { draft: MobileSmartEditDraft; clearedLibraryMatches: number } {
  const nextLibraryName = libraryName.trim()
  if (nextLibraryName === draft.libraryName) {
    return { draft, clearedLibraryMatches: 0 }
  }

  let clearedLibraryMatches = 0
  const manualSegments = draft.manualSegments.map((segment) => {
    if (segment.materialSource !== 'library' || !segment.materialId) return segment
    clearedLibraryMatches += 1
    return {
      ...segment,
      materialId: '',
      materialPath: '',
      materialSource: '',
    }
  })

  return {
    draft: {
      ...draft,
      libraryName: nextLibraryName,
      manualSegments,
    },
    clearedLibraryMatches,
  }
}

export function mergeMobileManualSegments(
  incoming: readonly MobileManualPipSegment[],
  existing: readonly MobileManualPipSegment[],
): MobileManualPipSegment[] {
  return incoming.map((segment) => {
    const retained = existing.find((item) => (
      item.id === segment.id
      || (
        normalizeReference(item.text) === normalizeReference(segment.text)
        && Math.abs(item.start - segment.start) < 0.15
        && Math.abs(item.end - segment.end) < 0.15
      )
    ))
    if (!retained?.materialId) return segment
    return {
      ...segment,
      materialId: retained.materialId,
      materialPath: retained.materialPath,
      materialSource: retained.materialSource,
      position: retained.position,
    }
  })
}

export function configuredManualSegmentCount(
  segments: readonly MobileManualPipSegment[],
): number {
  return segments.filter((segment) => Boolean(segment.materialId)).length
}

export function classifySmartEditTaskStatus(
  status: unknown,
): 'processing' | 'completed' | 'failed' | 'unknown' {
  const value = text(status).toLowerCase()
  if (value === 'pending' || value === 'running' || value === 'processing') {
    return 'processing'
  }
  if (value === 'completed' || value === 'success' || value === 'succeeded') {
    return 'completed'
  }
  if (value === 'failed' || value === 'error' || value === 'cancelled') {
    return 'failed'
  }
  return 'unknown'
}

export function referencesMatch(left: unknown, right: unknown): boolean {
  const normalizedLeft = normalizeReference(left)
  const normalizedRight = normalizeReference(right)
  return !normalizedLeft || !normalizedRight || normalizedLeft === normalizedRight
}

function sourceChanged({
  currentPath,
  currentGeneratedAt,
  storedPath,
  storedSourceGeneratedAt,
  storedResultGeneratedAt,
  hasStoredResult,
}: {
  currentPath: string
  currentGeneratedAt: number | null
  storedPath: string
  storedSourceGeneratedAt: number | null
  storedResultGeneratedAt: number | null
  hasStoredResult: boolean
}): boolean {
  const sourceRemoved = Boolean(storedPath && !currentPath && hasStoredResult)
  const pathChanged = Boolean(currentPath && storedPath)
    && normalizePath(currentPath) !== normalizePath(storedPath)
  const versionChanged = Boolean(currentPath && storedPath)
    && currentGeneratedAt !== null
    && (
      storedSourceGeneratedAt !== null
        ? storedSourceGeneratedAt !== currentGeneratedAt
        : storedResultGeneratedAt === null
          || storedResultGeneratedAt < currentGeneratedAt
    )
  const legacyVersionChanged = Boolean(currentPath && !storedPath && hasStoredResult)
    && currentGeneratedAt !== null
    && storedResultGeneratedAt !== null
    && storedResultGeneratedAt < currentGeneratedAt
  return sourceRemoved || pathChanged || versionChanged || legacyVersionChanged
}

function isMetahumanOutputUsable(
  step2: Record<string, unknown>,
  step3: Record<string, unknown>,
): boolean {
  const outputPath = text(step3.project_video_path) || text(step3.generated_video_url)
  if (!outputPath) return false

  const ttsStatus = text(step2.status).toLowerCase()
  const metahumanStatus = text(step3.status).toLowerCase()
  if (
    step2.generated_stale === true
    || ttsStatus === 'stale'
    || (
      step2.completed !== true
      && ['pending', 'queued', 'running', 'processing'].includes(ttsStatus)
    )
    || step3.generated_stale === true
    || metahumanStatus === 'stale'
    || (
      step3.completed !== true
      && ['pending', 'queued', 'running', 'processing'].includes(metahumanStatus)
    )
    || step3.completed === false
  ) return false

  const currentAudioPath = text(step2.project_audio_path) || text(step2.generated_audio_url)
  const storedAudioPath = text(step3.source_audio_path)
  if (
    currentAudioPath
    && storedAudioPath
    && normalizePath(currentAudioPath) !== normalizePath(storedAudioPath)
  ) return false

  const currentAudioGeneratedAt = finiteNumber(step2.generated_at)
  const storedAudioGeneratedAt = finiteNumber(step3.source_generated_at)
  const metahumanGeneratedAt = finiteNumber(step3.generated_at)
  if (currentAudioPath && currentAudioGeneratedAt !== null) {
    if (storedAudioGeneratedAt !== null) {
      return storedAudioGeneratedAt === currentAudioGeneratedAt
    }
    if (metahumanGeneratedAt === null || metahumanGeneratedAt < currentAudioGeneratedAt) {
      return false
    }
  }
  return true
}

function parseProjectMaterials(value: unknown): ManualPipProjectMaterial[] {
  if (!Array.isArray(value)) return []
  return value.flatMap((item) => {
    const material = record(item)
    const id = text(material.id) || text(material.material_id)
    if (!id) return []
    return [{
      id,
      material_id: text(material.material_id) || id,
      file_name: optionalText(material.file_name),
      filename: optionalText(material.filename),
      title: optionalText(material.title),
      file_path: text(material.file_path),
      thumbnail_path: optionalText(material.thumbnail_path),
      video_url: optionalText(material.video_url),
      thumbnail_url: optionalText(material.thumbnail_url),
      source: text(material.source) || 'project',
    }]
  })
}

function normalizePipMode(value: unknown): MobileSmartEditPipMode {
  return value === 'manual' ? 'manual' : 'auto'
}

function normalizePipPosition(value: unknown): MobilePipPosition {
  if (value === 'top' || value === 'bottom') return value
  return 'center'
}

function normalizeReference(value: unknown): string {
  return text(value)
    .replace(/\s+/g, '')
    .replace(/[，。！？、；：,.!?;:"'“”‘’（）()[\]{}<>《》【】]/g, '')
    .toLowerCase()
}

function normalizePath(value: string): string {
  return value.trim().replace(/\\/g, '/').toLowerCase()
}

function firstText(...values: unknown[]): string {
  return values.map(text).find(Boolean) ?? ''
}

function text(value: unknown): string {
  return typeof value === 'string' ? value.trim() : ''
}

function optionalText(value: unknown): string | undefined {
  const valueText = text(value)
  return valueText || undefined
}

function stringArray(value: unknown): string[] {
  return Array.isArray(value) ? value.map(text).filter(Boolean) : []
}

function finiteNumber(value: unknown): number | null {
  if (value === null || value === undefined || value === '') return null
  const parsed = Number(value)
  return Number.isFinite(parsed) ? parsed : null
}

function nonNegativeNumber(value: unknown): number {
  const parsed = finiteNumber(value)
  return parsed === null ? 0 : Math.max(0, parsed)
}

function positiveNumber(value: unknown): number | null {
  const parsed = finiteNumber(value)
  return parsed !== null && parsed > 0 ? parsed : null
}

function nonNegativeInteger(value: unknown): number {
  return Math.max(0, Math.floor(nonNegativeNumber(value)))
}

function clampNumber(
  value: unknown,
  minimum: number,
  maximum: number,
  fallback: number,
): number {
  const parsed = finiteNumber(value)
  return parsed === null
    ? fallback
    : Math.max(minimum, Math.min(maximum, parsed))
}

function record(value: unknown): Record<string, unknown> {
  return value && typeof value === 'object' && !Array.isArray(value)
    ? value as Record<string, unknown>
    : {}
}
