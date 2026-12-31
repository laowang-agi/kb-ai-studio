import type {
  BgmLibraryItem,
  GenerateBgmTaskRequest,
} from '../api/bgmLibrary'
import type { ProjectState } from '../api/project'
import { WORKFLOW_STEP_DEFAULTS } from '../config/workflowStepDefaults'
import type { MobileRecoveryContext } from '../features/tasks/mobileRecoveryContext'
import { getMobileSubtitleSource } from './pages/mobileCreationSubtitleModel'

export type MobileBgmStatus = 'idle' | 'processing' | 'success' | 'error'

export type MobileBgmSource = {
  path: string
  previewPath: string
  label: string
  generatedAt: number | null
  duration: number | null
  hasVideo: boolean
}

export type MobileBgmDraft = {
  skip: boolean
  useRandom: boolean
  selectedId: string
  selectedName: string
  selectedAudioPath: string
  volume: number
  fadeIn: number
  fadeOut: number
}

export type MobileBgmResult = {
  videoUrl: string
  projectVideoPath: string
  generatedAt: number | null
  bgmEntryId: string
  bgmName: string
  bgmAudioPath: string
}

export type MobileBgmState = {
  source: MobileBgmSource
  draft: MobileBgmDraft
  result: MobileBgmResult
  resultStale: boolean
  taskId: string
  status: MobileBgmStatus
  errorMessage: string
  needsNormalization: boolean
}

const DEFAULTS = WORKFLOW_STEP_DEFAULTS.step6_bgm
const EMPTY_RESULT: MobileBgmResult = {
  videoUrl: '',
  projectVideoPath: '',
  generatedAt: null,
  bgmEntryId: '',
  bgmName: '',
  bgmAudioPath: '',
}

export function resolveMobileBgmSource(project: ProjectState): MobileBgmSource {
  const step3 = record(project.steps?.step3_metahuman)
  const step4 = record(project.steps?.step4_smart_edit)
  const step5 = record(project.steps?.step5_subtitle)

  const metahuman = stepVideo(step3)
  const smartEdit = stepVideo(step4)
  const subtitle = stepVideo(step5)

  const upstream = getMobileSubtitleSource(project)
  const upstreamRaw = upstream.label === '智能剪辑成片' ? smartEdit : metahuman
  const upstreamVideo = {
    ...upstreamRaw,
    path: upstream.videoPath,
    previewPath: upstream.videoPath ? upstreamRaw.previewPath : '',
    generatedAt: upstream.generatedAt,
    duration: upstream.videoPath ? upstreamRaw.duration : null,
    label: upstream.label === '智能剪辑成片' ? '智能剪辑' : '生成口播',
  }
  const subtitleUsable = !Boolean(step5.skip_subtitle)
    && step5.generated_stale !== true
    && text(step5.status).toLowerCase() !== 'stale'
    && Boolean(subtitle.path)
    && videoPathMatchesSource(text(step5.source_video_path), upstreamVideo.path)
    && sourceVersionMatches(step5, upstreamVideo.generatedAt)
  const source = subtitleUsable
    ? { ...subtitle, label: '字幕成片' }
    : {
        ...upstreamVideo,
        label: upstreamVideo.path ? upstreamVideo.label : '',
      }

  return {
    path: source.path,
    previewPath: source.previewPath,
    label: source.label,
    generatedAt: source.generatedAt,
    duration: source.duration,
    hasVideo: Boolean(source.path),
  }
}

export function readMobileBgmState(project: ProjectState): MobileBgmState {
  const source = resolveMobileBgmSource(project)
  const step6 = record(project.steps?.step6_bgm)
  const useRandom = step6.use_random_bgm === undefined
    ? step6.random_bgm === undefined
      ? Boolean(DEFAULTS.use_random_bgm)
      : Boolean(step6.random_bgm)
    : Boolean(step6.use_random_bgm)
  const hasManualSelection = !useRandom && Boolean(text(step6.bgm_library_entry_id))
  const storedVideoUrl = text(step6.generated_video_url)
  const storedProjectVideoPath = text(step6.project_video_path)
  const hasStoredResult = Boolean(storedVideoUrl || storedProjectVideoPath)
  const hasStoredTask = text(step6.status).toLowerCase() === 'processing'
    && Boolean(text(step6.task_id))
  const hasStoredOutputState = hasStoredResult || hasStoredTask
  const storedSourcePath = text(step6.source_video_path)
  const storedSourceGeneratedAt = finiteNumber(step6.source_generated_at)
  const storedGeneratedAt = finiteNumber(step6.generated_at)
  const sourcePathChanged = Boolean(source.path && storedSourcePath)
    && !videoPathMatchesSource(storedSourcePath, source.path)
  const sourceVersionChanged = Boolean(source.path && hasStoredOutputState)
    && source.generatedAt !== null
    && (
      storedSourceGeneratedAt !== null
        ? storedSourceGeneratedAt !== source.generatedAt
        : storedGeneratedAt === null || storedGeneratedAt < source.generatedAt
    )
  const sourceRemoved = Boolean(storedSourcePath && !source.path)
  const sourceChanged = sourcePathChanged || sourceVersionChanged || sourceRemoved
  const storedResultInvalid = hasStoredResult && (
    Boolean(step6.skip_bgm)
    || step6.completed !== true
    || Boolean(step6.generated_stale)
  )
  const keepResult = hasStoredResult && !sourceChanged && !storedResultInvalid
  const processingTaskId = (
    !Boolean(step6.skip_bgm)
    && source.hasVideo
    && !sourceChanged
    && !hasStoredResult
    && text(step6.status).toLowerCase() === 'processing'
  )
    ? text(step6.task_id)
    : ''
  const errorMessage = sourceChanged ? '' : text(step6.error_message)
  const skip = Boolean(step6.skip_bgm)
  const resultStale = Boolean(step6.generated_stale)
    || Boolean(sourceChanged && hasStoredOutputState)
    || Boolean(hasStoredResult && !keepResult && !skip)

  return {
    source,
    draft: {
      skip,
      useRandom,
      selectedId: hasManualSelection ? text(step6.bgm_library_entry_id) : '',
      selectedName: hasManualSelection ? text(step6.bgm_name) : '',
      selectedAudioPath: hasManualSelection ? text(step6.bgm_audio_path) : '',
      volume: clampNumber(step6.bgm_volume, 0, 5, Number(DEFAULTS.bgm_volume)),
      fadeIn: nonNegativeNumber(step6.fade_in),
      fadeOut: nonNegativeNumber(step6.fade_out),
    },
    result: keepResult
      ? {
          videoUrl: storedVideoUrl,
          projectVideoPath: storedProjectVideoPath,
          generatedAt: storedGeneratedAt,
          bgmEntryId: text(step6.bgm_library_entry_id),
          bgmName: text(step6.bgm_name),
          bgmAudioPath: text(step6.bgm_audio_path),
        }
      : { ...EMPTY_RESULT },
    resultStale,
    taskId: processingTaskId,
    status: processingTaskId
      ? 'processing'
      : (skip && source.hasVideo) || keepResult
        ? 'success'
        : errorMessage
          ? 'error'
          : 'idle',
    errorMessage,
    needsNormalization: sourceChanged || storedResultInvalid,
  }
}

export function reconcileMobileBgmSource(
  state: MobileBgmState,
  source: MobileBgmSource,
): MobileBgmState {
  const pathChanged = (
    Boolean(state.source.path || source.path)
    && (
      !state.source.path
      || !source.path
      || !videoPathMatchesSource(state.source.path, source.path)
    )
  )
  const versionChanged = state.source.generatedAt !== source.generatedAt
  if (!pathChanged && !versionChanged) return state

  const invalidatedResult = Boolean(
    state.result.videoUrl
    || state.result.projectVideoPath
    || state.taskId,
  )
  return {
    ...state,
    source,
    result: { ...EMPTY_RESULT },
    resultStale: invalidatedResult || state.resultStale,
    taskId: '',
    status: state.draft.skip && source.hasVideo ? 'success' : 'idle',
    errorMessage: '',
    needsNormalization: true,
  }
}

export function updateMobileBgmDraft(
  state: MobileBgmState,
  patch: Partial<MobileBgmDraft>,
): MobileBgmState {
  const nextDraft = { ...state.draft, ...patch }
  const hadResult = Boolean(state.result.videoUrl || state.result.projectVideoPath)
  return {
    ...state,
    draft: nextDraft,
    result: hadResult ? { ...EMPTY_RESULT } : state.result,
    resultStale: nextDraft.skip ? false : hadResult || state.resultStale,
    status: nextDraft.skip && state.source.hasVideo ? 'success' : 'idle',
    errorMessage: '',
    needsNormalization: state.needsNormalization,
  }
}

export function prepareMobileBgmTaskState(state: MobileBgmState): MobileBgmState {
  return {
    ...state,
    draft: { ...state.draft, skip: false },
    result: { ...EMPTY_RESULT },
    resultStale: false,
    taskId: '',
    status: 'idle',
    errorMessage: '',
    needsNormalization: false,
  }
}

export function findMobileBgmSelection(
  items: readonly BgmLibraryItem[],
  state: MobileBgmState,
): BgmLibraryItem | null {
  return items.find((item) => item.id === state.draft.selectedId) ?? null
}

export function buildMobileBgmUpdates(state: MobileBgmState): Record<string, unknown> {
  const skipCompleted = state.draft.skip && state.source.hasVideo
  const hasGeneratedResult = !state.draft.skip
    && !state.resultStale
    && Boolean(state.result.videoUrl || state.result.projectVideoPath)
  const completed = skipCompleted || hasGeneratedResult
  const hasDraftContent = Boolean(
    state.draft.skip
    || state.draft.useRandom !== Boolean(DEFAULTS.use_random_bgm)
    || state.draft.selectedId
    || state.draft.volume !== Number(DEFAULTS.bgm_volume)
    || state.draft.fadeIn
    || state.draft.fadeOut
  )
  const persistedEntryId = state.draft.useRandom
    ? hasGeneratedResult ? state.result.bgmEntryId : ''
    : state.draft.selectedId
  const persistedName = state.draft.useRandom
    ? hasGeneratedResult ? state.result.bgmName : ''
    : state.draft.selectedName
  const persistedAudioPath = state.draft.useRandom
    ? hasGeneratedResult ? state.result.bgmAudioPath : ''
    : state.draft.selectedAudioPath

  return {
    completed,
    status: state.taskId
      ? 'processing'
      : completed
        ? 'completed'
        : state.resultStale
          ? 'stale'
          : state.errorMessage
            ? 'error'
            : hasDraftContent
              ? 'draft'
              : 'pending',
    task_id: state.taskId,
    task_type: 'bgm_generate',
    skip_bgm: state.draft.skip,
    use_random_bgm: state.draft.useRandom,
    random_bgm: state.draft.useRandom,
    bgm_library_entry_id: persistedEntryId,
    bgm_name: persistedName,
    bgm_audio_path: persistedAudioPath,
    bgm_volume: state.draft.volume,
    original_volume: 1,
    fade_in: state.draft.fadeIn,
    fade_out: state.draft.fadeOut,
    source_video_path: state.source.path,
    source_video_label: state.source.label,
    source_generated_at: state.source.generatedAt,
    generated_video_url: hasGeneratedResult ? state.result.videoUrl : '',
    project_video_path: hasGeneratedResult ? state.result.projectVideoPath : '',
    generated_at: hasGeneratedResult ? state.result.generatedAt : null,
    generated_stale: state.resultStale,
    error_message: state.errorMessage,
  }
}

export function validateMobileBgmGeneration(
  state: MobileBgmState,
  selectedItem: BgmLibraryItem | null,
  libraryCount: number,
): string | null {
  if (state.draft.skip) return '当前已开启跳过背景音乐'
  if (!state.source.hasVideo) return '请先完成上游视频步骤'
  if (state.taskId) return '背景音乐任务仍在处理中'
  if (libraryCount <= 0) return '背景音乐库为空，请先添加音乐'
  if (!state.draft.useRandom && !selectedItem) return '请选择一首仍然可用的背景音乐'
  return null
}

export function buildMobileBgmTaskRequest(
  projectName: string,
  state: MobileBgmState,
  selectedItem: BgmLibraryItem | null,
  libraryCount: number,
): GenerateBgmTaskRequest | null {
  if (!projectName.trim()) return null
  if (validateMobileBgmGeneration(state, selectedItem, libraryCount)) return null
  return {
    project_name: projectName.trim(),
    video_path: state.source.path,
    random_bgm: state.draft.useRandom,
    bgm_library_entry_id: state.draft.useRandom ? undefined : selectedItem?.id,
    bgm_volume: state.draft.volume,
    original_volume: 1,
    fade_in: state.draft.fadeIn,
    fade_out: state.draft.fadeOut,
  }
}

export function resolveMobileBgmRecoveryTaskId(
  project: ProjectState,
  state: MobileBgmState,
  recovery: MobileRecoveryContext | null | undefined,
): string {
  if (state.taskId) return state.taskId
  if (
    state.draft.skip
    || state.result.videoUrl
    || state.resultStale
    || state.needsNormalization
    || state.errorMessage
  ) return ''
  if (
    recovery?.feature === 'creation'
    && recovery.phase === 'processing'
    && recovery.project_name === project.project_name
    && recovery.step_key === 'step6_bgm'
  ) {
    return text(recovery.task_id)
  }
  return ''
}

export function classifyMobileBgmTaskStatus(
  value: unknown,
): 'processing' | 'completed' | 'failed' | 'unknown' {
  const status = text(value).toLowerCase()
  if (['pending', 'queued', 'running', 'processing', 'paused'].includes(status)) {
    return 'processing'
  }
  if (['completed', 'success', 'succeeded'].includes(status)) return 'completed'
  if (['failed', 'error', 'cancelled', 'canceled'].includes(status)) return 'failed'
  return 'unknown'
}

function stepVideo(step: Record<string, unknown>) {
  const videoUrl = text(step.generated_video_url)
  const projectVideoPath = text(step.project_video_path)
  return {
    path: projectVideoPath || videoUrl,
    previewPath: videoUrl || projectVideoPath,
    generatedAt: finiteNumber(step.generated_at),
    duration: positiveNumber(step.generated_duration),
    label: '',
  }
}

function videoPathMatchesSource(sourcePath: string, expectedPath: string): boolean {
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
): boolean {
  if (expectedGeneratedAt === null) return true
  const sourceGeneratedAt = finiteNumber(step.source_generated_at)
  if (sourceGeneratedAt !== null) return sourceGeneratedAt === expectedGeneratedAt
  const generatedAt = finiteNumber(step.generated_at)
  return generatedAt !== null && generatedAt >= expectedGeneratedAt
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

function nonNegativeNumber(value: unknown): number {
  const parsed = finiteNumber(value)
  return parsed === null ? 0 : Math.max(0, parsed)
}

function positiveNumber(value: unknown): number | null {
  const parsed = finiteNumber(value)
  return parsed !== null && parsed > 0 ? parsed : null
}

function finiteNumber(value: unknown): number | null {
  if (value == null || (typeof value === 'string' && !value.trim())) return null
  const parsed = Number(value)
  return Number.isFinite(parsed) ? parsed : null
}

function record(value: unknown): Record<string, unknown> {
  return value && typeof value === 'object' && !Array.isArray(value)
    ? value as Record<string, unknown>
    : {}
}

function text(value: unknown): string {
  return typeof value === 'string' ? value.trim() : ''
}

function normalizePath(value: string): string {
  return value
    .trim()
    .replace(/\\/g, '/')
    .replace(/[?#].*$/, '')
    .replace(/^https?:\/\/[^/]+/i, '')
    .toLowerCase()
}
