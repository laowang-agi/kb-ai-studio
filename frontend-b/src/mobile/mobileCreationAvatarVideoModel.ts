import type { DigitalHumanItem } from '../api/digitalHuman'
import type { ProjectState, ProjectStepState } from '../api/project'
import type { MetahumanCutTempo, MetahumanMode } from '../api/videoGeneration'
import type { VideoGroupItem } from '../api/videoGroup'
import type { TaskResult } from '../api/tasks'
import { WORKFLOW_STEP_DEFAULTS } from '../config/workflowStepDefaults'
import type { MobileRecoveryContext } from '../features/tasks/mobileRecoveryContext'

export type MobileAvatarVideoMode = MetahumanMode
export type MobileAvatarPasteMethod = 'direct' | 'seamless' | 'mask' | 'mask_nose'

export type MobileAvatarAudioSource = {
  available: boolean
  backendPath: string
  previewPath: string
  generatedAt: number | null
  duration: number | null
  voiceName: string
}

export type MobileAvatarVideoState = {
  mode: MobileAvatarVideoMode
  selectedSingleId: string
  selectedSingleName: string
  selectedGroupId: string
  selectedGroupName: string
  cutTempo: MetahumanCutTempo
  enableGfpgan: boolean
  enableMotion: boolean
  randomTrim: boolean
  pingpongLoop: boolean
  batchSize: number
  pasteMethod: MobileAvatarPasteMethod
  taskId: string
  generatedVideoUrl: string
  projectVideoPath: string
  generatedDuration: number | null
  generatedAt: number | null
  generatedAssetName: string
  generatedStale: boolean
  errorMessage: string
  sourceAudioPath: string
  sourceGeneratedAt: number | null
  needsNormalization: boolean
}

export type MobileAvatarGenerateRequest = {
  project_name: string
  mode: MetahumanMode
  digital_human_id?: string
  video_group_name?: string
  cut_tempo: MetahumanCutTempo
  enable_gfpgan: boolean
  enable_motion: boolean
  random_trim: boolean
  pingpong_loop: boolean
  batch_size: number
  paste_method: MobileAvatarPasteMethod
}

const ACTIVE_TASK_STATUSES = new Set(['pending', 'queued', 'running', 'processing', 'paused'])

export function isActiveMobileStep3Task(
  task: TaskResult<unknown> | null | undefined,
): task is TaskResult<unknown> {
  if (!task || !ACTIVE_TASK_STATUSES.has(String(task.status || '').trim().toLowerCase())) return false
  return String(task.step_key || '').trim() === 'step3_metahuman'
    || ['metahuman_generate', 'metahuman_video_generate'].includes(
      String(task.task_type || '').trim().toLowerCase(),
    )
}

export function buildMobileAvatarOnboardingHref(
  mode: MobileAvatarVideoMode,
  returnTo: string,
) {
  const params = new URLSearchParams({
    mode,
    returnTo,
  })
  return `/avatars/new?${params.toString()}`
}

export function getMobileAvatarAssetAvailabilityLabel({
  loading,
  hasError,
}: {
  loading: boolean
  hasError: boolean
}) {
  if (loading) return '正在同步素材信息'
  if (hasError) return '素材信息加载失败'
  return '素材当前不可用'
}

const DEFAULTS = WORKFLOW_STEP_DEFAULTS.step3_metahuman
const CUT_TEMPOS = new Set<MetahumanCutTempo>(['fast_sales', 'knowledge', 'story', 'news'])
const PASTE_METHODS = new Set<MobileAvatarPasteMethod>(['direct', 'seamless', 'mask', 'mask_nose'])
const GENERATION_INPUT_KEYS: Array<keyof MobileAvatarVideoState> = [
  'mode',
  'selectedSingleId',
  'selectedSingleName',
  'selectedGroupId',
  'selectedGroupName',
  'cutTempo',
  'enableGfpgan',
  'enableMotion',
  'randomTrim',
  'pingpongLoop',
  'batchSize',
  'pasteMethod',
]

export function applyMobileAvatarDraftPatch(
  state: MobileAvatarVideoState,
  patch: Partial<MobileAvatarVideoState>,
): MobileAvatarVideoState {
  const invalidatesResult = Boolean(state.generatedVideoUrl) && GENERATION_INPUT_KEYS.some((key) => (
    key in patch && patch[key] !== state[key]
  ))
  return {
    ...state,
    ...patch,
    generatedStale: invalidatesResult ? true : state.generatedStale,
    errorMessage: '',
  }
}

export function getMobileAvatarAudioSource(project: ProjectState): MobileAvatarAudioSource {
  const step2 = project.steps?.step2_tts ?? { completed: false }
  const sourceIsStale = step2.generated_stale === true
    || text(step2.status).toLowerCase() === 'stale'
  const projectPath = sourceIsStale ? '' : text(step2.project_audio_path)
  const generatedPath = sourceIsStale ? '' : text(step2.generated_audio_url)
  const backendPath = projectPath || generatedPath
  return {
    available: Boolean(backendPath),
    backendPath,
    previewPath: generatedPath,
    generatedAt: positiveTimestamp(step2.generated_at),
    duration: positiveNumber(step2.generated_duration),
    voiceName: text(step2.voice_name),
  }
}

export function restoreMobileAvatarVideoState(project: ProjectState): MobileAvatarVideoState {
  const source = getMobileAvatarAudioSource(project)
  const step3 = project.steps?.step3_metahuman ?? { completed: false, status: 'pending' }
  const mode: MobileAvatarVideoMode = text(step3.mode) === 'multi' ? 'multi' : 'single'
  const restoredVideoUrl = text(step3.generated_video_url)
  const restoredSourcePath = text(step3.source_audio_path)
  const restoredSourceGeneratedAt = positiveTimestamp(step3.source_generated_at)
  const restoredGeneratedAt = positiveTimestamp(step3.generated_at)
  const persistedStatus = text(step3.status).toLowerCase()
  const restoredTaskId = text(step3.task_id)
  const hasStoredOutputState = Boolean(
    restoredVideoUrl
    || (persistedStatus === 'processing' && restoredTaskId),
  )

  const sourcePathChanged = Boolean(
    source.backendPath
    && restoredSourcePath
    && normalizePath(source.backendPath) !== normalizePath(restoredSourcePath),
  )
  const sourceVersionChanged = Boolean(
    source.backendPath
    && hasStoredOutputState
    && source.generatedAt !== null
    && (
      restoredSourceGeneratedAt !== null
        ? restoredSourceGeneratedAt !== source.generatedAt
        : restoredGeneratedAt === null || restoredGeneratedAt < source.generatedAt
    ),
  )
  const sourceRemoved = Boolean(hasStoredOutputState && !source.backendPath)
  const storedResultInvalid = Boolean(
    restoredVideoUrl
    && (
      persistedStatus === 'stale'
      || step3.generated_stale === true
      || step3.completed !== true
    ),
  )
  const sourceChanged = sourcePathChanged || sourceVersionChanged || sourceRemoved
  const keepResult = Boolean(restoredVideoUrl) && !sourceChanged && !storedResultInvalid
  const generatedStale = sourceChanged
    || storedResultInvalid
    || Boolean(step3.generated_stale === true && !restoredVideoUrl)
  const taskId = persistedStatus === 'processing'
    && restoredTaskId
    && !sourceChanged
    && !storedResultInvalid
    ? restoredTaskId
    : ''

  return {
    mode,
    selectedSingleId: text(step3.digital_human_id),
    selectedSingleName: text(step3.digital_human_name),
    selectedGroupId: '',
    selectedGroupName: text(step3.video_group_name),
    cutTempo: cutTempo(step3.cut_tempo),
    enableGfpgan: booleanOrDefault(step3.enable_gfpgan, DEFAULTS.enable_gfpgan),
    enableMotion: booleanOrDefault(step3.enable_motion, DEFAULTS.enable_motion),
    randomTrim: booleanOrDefault(step3.random_trim, DEFAULTS.random_trim),
    pingpongLoop: booleanOrDefault(step3.pingpong_loop, DEFAULTS.pingpong_loop),
    batchSize: boundedInteger(step3.batch_size, DEFAULTS.batch_size, 1, 64),
    pasteMethod: pasteMethod(step3.paste_method),
    taskId,
    generatedVideoUrl: keepResult ? restoredVideoUrl : '',
    projectVideoPath: keepResult ? text(step3.project_video_path) : '',
    generatedDuration: keepResult ? positiveNumber(step3.generated_duration) : null,
    generatedAt: keepResult ? restoredGeneratedAt : null,
    generatedAssetName: keepResult
      ? text(step3.digital_human_name) || text(step3.asset_name) || text(step3.video_group_name)
      : '',
    generatedStale,
    errorMessage: text(step3.error_message),
    sourceAudioPath: source.backendPath,
    sourceGeneratedAt: source.generatedAt,
    needsNormalization: sourceChanged || storedResultInvalid,
  }
}

export function reconcileMobileAvatarVideoSource(
  state: MobileAvatarVideoState,
  source: MobileAvatarAudioSource,
): MobileAvatarVideoState {
  const pathChanged = Boolean(
    state.sourceAudioPath
    && source.backendPath
    && normalizePath(state.sourceAudioPath) !== normalizePath(source.backendPath),
  )
  const versionChanged = Boolean(
    (state.generatedVideoUrl || state.taskId)
    && source.generatedAt !== null
    && state.sourceGeneratedAt !== null
    && source.generatedAt !== state.sourceGeneratedAt,
  )
  const sourceRemoved = Boolean(state.sourceAudioPath && !source.backendPath)
  const stale = pathChanged || versionChanged || sourceRemoved

  return {
    ...state,
    sourceAudioPath: source.backendPath,
    sourceGeneratedAt: source.generatedAt,
    generatedVideoUrl: stale ? '' : state.generatedVideoUrl,
    projectVideoPath: stale ? '' : state.projectVideoPath,
    generatedDuration: stale ? null : state.generatedDuration,
    generatedAt: stale ? null : state.generatedAt,
    generatedAssetName: stale ? '' : state.generatedAssetName,
    generatedStale: stale || state.generatedStale,
    taskId: stale ? '' : state.taskId,
    needsNormalization: stale || state.needsNormalization,
  }
}

export function findSelectedDigitalHuman(
  items: readonly DigitalHumanItem[],
  state: Pick<MobileAvatarVideoState, 'selectedSingleId'>,
): DigitalHumanItem | null {
  return items.find((item) => item.id === state.selectedSingleId) ?? null
}

export function findSelectedVideoGroup(
  items: readonly VideoGroupItem[],
  state: Pick<MobileAvatarVideoState, 'selectedGroupId' | 'selectedGroupName'>,
): VideoGroupItem | null {
  return items.find((item) => (
    item.id === state.selectedGroupId
    || item.name === state.selectedGroupName
  )) ?? null
}

export function buildMobileAvatarVideoStepPayload(state: MobileAvatarVideoState): Record<string, unknown> {
  const hasGeneratedResult = Boolean(state.generatedVideoUrl) && !state.generatedStale
  const hasDraftContent = Boolean(
    state.selectedSingleId
    || state.selectedGroupName
    || state.mode !== DEFAULTS.mode
    || state.cutTempo !== DEFAULTS.cut_tempo
    || state.enableGfpgan !== DEFAULTS.enable_gfpgan
    || state.enableMotion !== DEFAULTS.enable_motion
    || state.randomTrim !== DEFAULTS.random_trim
    || state.pingpongLoop !== DEFAULTS.pingpong_loop
    || state.batchSize !== DEFAULTS.batch_size
    || state.pasteMethod !== DEFAULTS.paste_method
  )
  const status = state.taskId
    ? 'processing'
    : hasGeneratedResult
      ? 'completed'
      : state.generatedStale
        ? 'stale'
        : state.errorMessage
          ? 'error'
          : hasDraftContent
            ? 'draft'
            : 'pending'

  return {
    completed: hasGeneratedResult,
    status,
    task_id: state.taskId,
    task_type: 'metahuman_generate',
    mode: state.mode,
    source_audio_path: state.sourceAudioPath,
    source_generated_at: state.sourceGeneratedAt,
    digital_human_id: state.mode === 'single' ? state.selectedSingleId : '',
    digital_human_name: state.mode === 'single' ? state.selectedSingleName : '',
    video_group_name: state.mode === 'multi' ? state.selectedGroupName : '',
    cut_tempo: state.cutTempo,
    enable_gfpgan: state.enableGfpgan,
    enable_motion: state.enableMotion,
    random_trim: state.randomTrim,
    pingpong_loop: state.pingpongLoop,
    batch_size: state.batchSize,
    paste_method: state.pasteMethod,
    generated_video_url: hasGeneratedResult ? state.generatedVideoUrl : '',
    project_video_path: hasGeneratedResult ? state.projectVideoPath : '',
    generated_duration: hasGeneratedResult ? state.generatedDuration : null,
    generated_at: hasGeneratedResult ? state.generatedAt : null,
    generated_stale: state.generatedStale,
    error_message: state.errorMessage,
  }
}

export function buildMobileAvatarGenerateRequest(
  projectName: string,
  state: MobileAvatarVideoState,
  selectedSingle: DigitalHumanItem | null,
  selectedGroup: VideoGroupItem | null,
): MobileAvatarGenerateRequest | null {
  const name = projectName.trim()
  if (!name) return null
  if (state.mode === 'single' && !selectedSingle) return null
  if (state.mode === 'multi' && !selectedGroup) return null

  return {
    project_name: name,
    mode: state.mode,
    digital_human_id: state.mode === 'single' ? selectedSingle?.id : undefined,
    video_group_name: state.mode === 'multi' ? selectedGroup?.name : undefined,
    cut_tempo: state.cutTempo,
    enable_gfpgan: state.enableGfpgan,
    enable_motion: state.enableMotion,
    random_trim: state.randomTrim,
    pingpong_loop: state.pingpongLoop,
    batch_size: state.batchSize,
    paste_method: state.pasteMethod,
  }
}

export function resolveMobileAvatarRecoveryTaskId(
  project: ProjectState,
  state: MobileAvatarVideoState,
  recovery: MobileRecoveryContext | null | undefined,
): string {
  if (state.taskId) return state.taskId
  if (
    !state.sourceAudioPath
    || state.generatedVideoUrl
    || state.generatedStale
    || state.needsNormalization
    || state.errorMessage
  ) return ''
  if (
    recovery?.feature === 'creation'
    && recovery.phase === 'processing'
    && recovery.project_name === project.project_name
    && recovery.step_key === 'step3_metahuman'
  ) {
    return text(recovery.task_id)
  }
  return ''
}

export function parseMobileAvatarDuration(value: unknown): number | null {
  const direct = positiveNumber(value)
  if (direct !== null) return direct
  const raw = text(value)
  if (!raw) return null
  const parts = raw.split(':').map((part) => Number(part))
  if (parts.length < 2 || parts.length > 3 || parts.some((part) => !Number.isFinite(part) || part < 0)) {
    return null
  }
  const [hours, minutes, seconds] = parts.length === 3 ? parts : [0, parts[0], parts[1]]
  const total = hours * 3600 + minutes * 60 + seconds
  return total > 0 ? total : null
}

function booleanOrDefault(value: unknown, fallback: boolean): boolean {
  return value === undefined || value === null ? fallback : Boolean(value)
}

function boundedInteger(value: unknown, fallback: number, minimum: number, maximum: number): number {
  if (value == null || (typeof value === 'string' && !value.trim())) return fallback
  const parsed = Number(value)
  return Number.isFinite(parsed)
    ? Math.max(minimum, Math.min(maximum, Math.round(parsed)))
    : fallback
}

function cutTempo(value: unknown): MetahumanCutTempo {
  const candidate = text(value) as MetahumanCutTempo
  return CUT_TEMPOS.has(candidate)
    ? candidate
    : DEFAULTS.cut_tempo as MetahumanCutTempo
}

function pasteMethod(value: unknown): MobileAvatarPasteMethod {
  const candidate = text(value) as MobileAvatarPasteMethod
  return PASTE_METHODS.has(candidate)
    ? candidate
    : DEFAULTS.paste_method as MobileAvatarPasteMethod
}

function positiveNumber(value: unknown): number | null {
  if (value == null || (typeof value === 'string' && !value.trim())) return null
  const parsed = Number(value)
  return Number.isFinite(parsed) && parsed > 0 ? parsed : null
}

function positiveTimestamp(value: unknown): number | null {
  return positiveNumber(value)
}

function text(value: unknown): string {
  return typeof value === 'string' ? value.trim() : ''
}

function normalizePath(value: string): string {
  return value.trim().replace(/\\/g, '/').replace(/^https?:\/\/[^/]+/i, '').toLowerCase()
}

export function step3Data(project: ProjectState): ProjectStepState {
  return project.steps?.step3_metahuman ?? { completed: false, status: 'pending' }
}
