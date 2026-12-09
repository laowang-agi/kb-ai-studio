import type { EmotionReferenceItem } from '../../api/emotionReference'
import type { ProjectState, ProjectStepState } from '../../api/project'
import type { TTSEngine, TTSModeV3 } from '../../api/tts'
import type { VoiceLibraryItem } from '../../api/voiceLibrary'
import {
  createWorkflowStepInitialSettings,
  normalizeWorkflowTtsEngine,
} from '../../config/workflowStepDefaults'
import { friendlyTtsTaskError } from '../../features/tasks/friendlyTtsError'

export const MOBILE_TTS_STEP_KEY = 'step2_tts'

const STEP_DEFAULTS = createWorkflowStepInitialSettings(MOBILE_TTS_STEP_KEY)
export const MOBILE_TTS_DEFAULTS = {
  engine: STEP_DEFAULTS.engine as TTSEngine,
  speakingSpeed: Number(STEP_DEFAULTS.speaking_speed),
  volume: Number(STEP_DEFAULTS.volume),
  emotionAlpha: Number(STEP_DEFAULTS.emotion_alpha),
  emotionVector: [...STEP_DEFAULTS.emotion_vector].map(Number),
  v3Mode: STEP_DEFAULTS.v3_mode as TTSModeV3,
} as const
const PROCESSING_STATUSES = new Set([
  'pending',
  'queued',
  'processing',
  'running',
  'generating',
])

export type MobileEmotionControlMode =
  | 'same_as_voice'
  | 'emotion_audio'
  | 'emotion_params'

export type MobileTtsDraft = {
  sourceText: string
  engine: TTSEngine
  voiceId: string
  voiceName: string
  speakingSpeed: number
  volume: number
  emotionControlMode: MobileEmotionControlMode
  emotionAlpha: number
  emotionReferenceId: string
  emotionVector: number[]
  promptText: string
  v3Mode: TTSModeV3
  v3Language: string
  instructText: string
  dialect: string
  generatedAudioUrl: string
  generatedEngine: string
  generatedDuration: number | null
  projectAudioPath: string
  generatedAt: number | null
  generatedSignature: string
  taskId: string
  persistedStatus: string
  errorMessage: string
}

export type MobileTtsValidationIssue = {
  code:
    | 'source_required'
    | 'voice_required'
    | 'voice_unavailable'
    | 'voice_engine_unsupported'
    | 'voice_reference_text_required'
    | 'emotion_reference_required'
    | 'emotion_reference_unavailable'
  message: string
}

export function readMobileTtsSourceText(project: ProjectState) {
  const step1 = record(project.steps?.step1_copywriting)
  return text(step1?.final_copy_text)
    || text(step1?.rewrite_text)
    || text(step1?.original_text)
    || text(step1?.custom_text)
}

export function createMobileTtsDraft(project: ProjectState): MobileTtsDraft {
  const step2 = record(project.steps?.[MOBILE_TTS_STEP_KEY])
  const sourceText = readMobileTtsSourceText(project) || text(step2?.source_text)
  const savedSourceText = text(step2?.source_text)
  const sourceChanged = Boolean(
    normalizeSignatureText(sourceText)
    && normalizeSignatureText(savedSourceText)
    && normalizeSignatureText(sourceText) !== normalizeSignatureText(savedSourceText),
  )
  const hasSavedEngine = Boolean(text(step2?.engine))
  const engine = isLikelyNonChineseText(sourceText) && (!hasSavedEngine || sourceChanged)
    ? 'cosyvoice3'
    : normalizeMobileTtsEngine(step2?.engine)
  const persistedStatus = text(step2?.status).toLowerCase()
  const persistedTaskId = text(step2?.task_id)
  const taskId = !sourceChanged
    && persistedTaskId
    && PROCESSING_STATUSES.has(persistedStatus)
    ? persistedTaskId
    : ''
  const generatedAudioUrl = sourceChanged ? '' : text(step2?.generated_audio_url)

  const draft: MobileTtsDraft = {
    sourceText,
    engine,
    voiceId: text(step2?.voice_id) || String(STEP_DEFAULTS.voice_id),
    voiceName: text(step2?.voice_name),
    speakingSpeed: normalizeSpeakingSpeed(step2?.speaking_speed),
    volume: normalizeMobileTtsVolume(step2?.volume),
    emotionControlMode: normalizeEmotionControlMode(step2?.emotion_control_mode),
    emotionAlpha: normalizeEmotionAlpha(step2?.emotion_alpha),
    emotionReferenceId: text(step2?.emotion_reference_id)
      || String(STEP_DEFAULTS.emotion_reference_id),
    emotionVector: normalizeEmotionVector(step2?.emotion_vector),
    promptText: text(step2?.prompt_text) || String(STEP_DEFAULTS.prompt_text),
    v3Mode: normalizeV3Mode(step2?.v3_mode),
    v3Language: text(step2?.v3_language)
      || text(step2?.language)
      || String(STEP_DEFAULTS.v3_language),
    instructText: text(step2?.instruct_text) || String(STEP_DEFAULTS.instruct_text),
    dialect: text(step2?.dialect) || String(STEP_DEFAULTS.dialect),
    generatedAudioUrl,
    generatedEngine: sourceChanged ? '' : text(step2?.generated_engine),
    generatedDuration: sourceChanged ? null : parseTtsDurationSeconds(step2?.generated_duration),
    projectAudioPath: sourceChanged ? '' : text(step2?.project_audio_path),
    generatedAt: sourceChanged ? null : finiteNumber(step2?.generated_at),
    generatedSignature: '',
    taskId,
    persistedStatus,
    errorMessage: sourceChanged || !text(step2?.error_message)
      ? ''
      : friendlyTtsTaskError(step2?.error_message),
  }
  const generatedSignature = sourceChanged ? '' : text(step2?.generated_signature)
  const serverResultIsCurrent = Boolean(
    generatedAudioUrl
    && persistedStatus === 'completed'
    && step2?.generated_stale !== true,
  )
  draft.generatedSignature = serverResultIsCurrent
    ? buildMobileTtsSignature(draft)
    : generatedSignature || (generatedAudioUrl ? buildMobileTtsSignature(draft) : '')
  return draft
}

export function resolveMobileTtsGenerationDraft(
  draft: MobileTtsDraft,
  voices: readonly VoiceLibraryItem[],
) {
  if (draft.engine !== 'cosyvoice3' || draft.promptText.trim()) return draft
  const referenceText = voices.find((voice) => voice.id === draft.voiceId)
    ?.referenceText
    .trim()
  return referenceText ? { ...draft, promptText: referenceText } : draft
}

export function buildMobileTtsSignature(draft: MobileTtsDraft) {
  const usesV3 = draft.engine === 'cosyvoice3'
  return JSON.stringify({
    sourceText: normalizeSignatureText(draft.sourceText),
    engine: draft.engine,
    voiceId: draft.voiceId,
    speakingSpeed: draft.speakingSpeed,
    volume: draft.volume,
    emotionControlMode: draft.engine === 'indextts2'
      ? draft.emotionControlMode
      : '',
    emotionAlpha: draft.engine === 'indextts2'
      && draft.emotionControlMode !== 'same_as_voice'
      ? draft.emotionAlpha
      : Number(STEP_DEFAULTS.emotion_alpha),
    emotionReferenceId: draft.engine === 'indextts2'
      && draft.emotionControlMode === 'emotion_audio'
      ? draft.emotionReferenceId
      : '',
    emotionVector: draft.engine === 'indextts2'
      && draft.emotionControlMode === 'emotion_params'
      ? draft.emotionVector
      : [],
    promptText: usesV3 ? normalizeSignatureText(draft.promptText) : '',
    v3Mode: usesV3 ? draft.v3Mode : '',
    v3Language: usesV3 ? draft.v3Language.trim() : '',
    dialect: usesV3 ? draft.dialect.trim() : '',
    instructText: usesV3 ? draft.instructText.trim() : '',
  })
}

export function buildMobileTtsStepUpdates(
  draft: MobileTtsDraft,
  overrides: Record<string, unknown> = {},
) {
  const currentSignature = buildMobileTtsSignature(draft)
  const hasGeneratedResult = Boolean(draft.generatedAudioUrl)
  const generatedStale = Boolean(
    hasGeneratedResult
    && draft.generatedSignature
    && draft.generatedSignature !== currentSignature,
  )
  const hasDraftContent = Boolean(
    draft.sourceText.trim()
    || draft.voiceId
    || draft.emotionReferenceId
    || draft.v3Language
    || draft.speakingSpeed !== Number(STEP_DEFAULTS.speaking_speed)
    || draft.volume !== Number(STEP_DEFAULTS.volume)
    || draft.emotionControlMode !== STEP_DEFAULTS.emotion_control_mode
    || draft.emotionAlpha !== Number(STEP_DEFAULTS.emotion_alpha)
    || draft.emotionVector.some((value) => value !== 0),
  )
  const completed = hasGeneratedResult && !generatedStale && !draft.taskId
  const status = draft.taskId
    ? 'processing'
    : generatedStale
      ? 'stale'
      : completed
        ? 'completed'
        : hasDraftContent
          ? 'draft'
          : 'pending'

  return {
    completed,
    status,
    engine: draft.engine,
    source_text: draft.sourceText,
    voice_id: draft.voiceId,
    voice_name: draft.voiceName,
    speaking_speed: draft.speakingSpeed,
    volume: draft.volume,
    emotion_control_mode: draft.emotionControlMode,
    emotion_alpha: draft.emotionAlpha,
    emotion_reference_id: draft.emotionReferenceId,
    emotion_vector: [...draft.emotionVector],
    prompt_text: draft.promptText,
    v3_mode: draft.v3Mode,
    v3_language: draft.v3Language,
    instruct_text: draft.instructText,
    dialect: draft.dialect,
    generated_audio_url: draft.generatedAudioUrl,
    generated_engine: draft.generatedEngine,
    generated_duration: draft.generatedDuration,
    project_audio_path: draft.projectAudioPath,
    generated_at: draft.generatedAt,
    generated_signature: draft.generatedSignature,
    generated_stale: generatedStale,
    task_id: draft.taskId,
    error_message: draft.errorMessage,
    ...overrides,
  }
}

export function validateMobileTtsDraft(
  draft: MobileTtsDraft,
  voices: readonly VoiceLibraryItem[],
  emotions: readonly EmotionReferenceItem[],
): MobileTtsValidationIssue | null {
  if (!draft.sourceText.trim()) {
    return {
      code: 'source_required',
      message: '请先在上一步确认最终口播文案。',
    }
  }
  if (!draft.voiceId) {
    return {
      code: 'voice_required',
      message: '请选择一个可用于当前方案的音色。',
    }
  }
  const voice = voices.find((item) => item.id === draft.voiceId)
  if (!voice || !voice.audioUrl) {
    return {
      code: 'voice_unavailable',
      message: '所选音色不存在或参考音频不可用，请重新选择。',
    }
  }
  if (!voice.supportedEngines.includes(draft.engine)) {
    return {
      code: 'voice_engine_unsupported',
      message: '所选音色不支持当前 TTS 方案，请重新选择。',
    }
  }
  if (draft.engine === 'cosyvoice3' && draft.v3Mode === 'zero_shot' && !voice.referenceText.trim()) {
    return {
      code: 'voice_reference_text_required',
      message: '该音色缺少参考文案，无法用于方案二的参考克隆。',
    }
  }
  if (draft.engine === 'indextts2' && draft.emotionControlMode === 'emotion_audio') {
    if (!draft.emotionReferenceId) {
      return {
        code: 'emotion_reference_required',
        message: '情感参考模式需要先选择一段情感音频。',
      }
    }
    const emotion = emotions.find((item) => item.id === draft.emotionReferenceId)
    if (!emotion || !emotion.audioUrl) {
      return {
        code: 'emotion_reference_unavailable',
        message: '所选情感参考不存在或音频不可用，请重新选择。',
      }
    }
  }
  return null
}

export function filterVoicesForMobileTts(
  voices: readonly VoiceLibraryItem[],
  engine: TTSEngine,
) {
  return voices.filter((voice) => voice.supportedEngines.includes(engine))
}

export function isLikelyNonChineseText(value: string) {
  const source = value.replace(/\s/g, '')
  if (!source) return false
  if (/[\u3040-\u30ff\uac00-\ud7af]/.test(source)) return true
  const chineseCount = (source.match(/[\u4e00-\u9fff]/g) ?? []).length
  const latinOrCyrillicCount = (source.match(/[A-Za-zÀ-žА-яЁё]/g) ?? []).length
  if (latinOrCyrillicCount < 8) return false
  return chineseCount / source.length < 0.15
}

export function normalizeMobileTtsEngine(value: unknown): TTSEngine {
  return normalizeWorkflowTtsEngine(value)
}

export function normalizeMobileTtsVolume(value: unknown) {
  const raw = finiteNumber(value)
  if (raw == null) return Number(STEP_DEFAULTS.volume)
  const normalized = raw > 5 ? raw / 100 : raw
  return clamp(normalized, 0, 5)
}

export function parseTtsDurationSeconds(value: unknown): number | null {
  const numeric = finiteNumber(value)
  if (numeric != null) return numeric
  if (typeof value !== 'string') return null
  const parts = value.trim().split(':').map(Number)
  if (!parts.length || parts.some((part) => !Number.isFinite(part))) return null
  if (parts.length === 3) return parts[0] * 3600 + parts[1] * 60 + parts[2]
  if (parts.length === 2) return parts[0] * 60 + parts[1]
  return null
}

export function formatMobileTtsDuration(value: number | null) {
  if (value == null || !Number.isFinite(value) || value <= 0) return ''
  const seconds = Math.max(1, Math.round(value))
  const minutes = Math.floor(seconds / 60)
  return `${minutes}:${String(seconds % 60).padStart(2, '0')}`
}

function normalizeSpeakingSpeed(value: unknown) {
  return clamp(
    finiteNumber(value) ?? Number(STEP_DEFAULTS.speaking_speed),
    0.1,
    2,
  )
}

function normalizeEmotionAlpha(value: unknown) {
  return clamp(
    finiteNumber(value) ?? Number(STEP_DEFAULTS.emotion_alpha),
    0,
    1,
  )
}

function normalizeEmotionControlMode(value: unknown): MobileEmotionControlMode {
  return value === 'emotion_audio' || value === 'emotion_params'
    ? value
    : 'same_as_voice'
}

function normalizeEmotionVector(value: unknown) {
  const defaults = [...STEP_DEFAULTS.emotion_vector].map(Number)
  if (!Array.isArray(value) || value.length !== defaults.length) return defaults
  return value.map((item, index) => clamp(
    finiteNumber(item) ?? defaults[index] ?? 0,
    0,
    1,
  ))
}

function normalizeV3Mode(value: unknown): TTSModeV3 {
  return value === 'zero_shot' ? value : 'zero_shot'
}

function normalizeSignatureText(value: string) {
  return value.replace(/\s+/g, ' ').trim()
}

function record(value: ProjectStepState | unknown): Record<string, unknown> | null {
  return value && typeof value === 'object' && !Array.isArray(value)
    ? value as Record<string, unknown>
    : null
}

function text(value: unknown) {
  return typeof value === 'string' ? value.trim() : ''
}

function finiteNumber(value: unknown): number | null {
  if (value == null || (typeof value === 'string' && !value.trim())) return null
  const parsed = Number(value)
  return Number.isFinite(parsed) ? parsed : null
}

function clamp(value: number, min: number, max: number) {
  return Math.min(max, Math.max(min, value))
}
