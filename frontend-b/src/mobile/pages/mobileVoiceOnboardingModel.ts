import { voiceReferenceDurationMessage } from '../../features/voice/voiceReferenceDuration'
import {
  SUPPORTED_REFERENCE_AUDIO_EXTENSIONS,
  audioUploadFormatLabel,
  isSupportedAudioUploadFile,
  validateAudioUploadFile,
} from '../../api/audioUploadFormats'

export const MOBILE_AUDIO_MAX_BYTES = 50 * 1024 * 1024

export const SUPPORTED_AUDIO_EXTENSIONS = new Set(SUPPORTED_REFERENCE_AUDIO_EXTENSIONS)

export type MobileAudioType = 'voice' | 'emotion' | 'bgm'

export type AudioFileDescriptor = {
  name: string
  size: number
  type: string
}

export type AudioTaskStage = 'processing' | 'ready' | 'failed'

export const EMOTION_PRESET_LABELS = ['温柔', '平静', '开心', '严肃', '悲伤'] as const

export function normalizeMobileAudioType(
  value: string | null | undefined,
): MobileAudioType {
  if (value === 'emotion' || value === 'bgm') return value
  return 'voice'
}

export function fileStem(fileName: string) {
  const normalized = String(fileName || '').trim()
  return normalized.replace(/\.[^.]+$/, '').trim() || normalized
}

export function audioFormatLabel(fileName: string) {
  return audioUploadFormatLabel(fileName)
}

export function isSupportedAudioFile(
  file: AudioFileDescriptor,
  type: MobileAudioType = 'voice',
) {
  return isSupportedAudioUploadFile(file, type === 'bgm' ? 'bgm' : 'reference')
}

export function validateAudioFiles(
  type: MobileAudioType,
  files: readonly AudioFileDescriptor[],
): string | null {
  if (!files.length) return type === 'bgm' ? '请至少选择 1 首背景音乐' : '请选择 1 个音频文件'
  if (type !== 'bgm' && files.length !== 1) {
    return type === 'voice' ? '音色素材一次只能处理 1 个音频' : '情感参考一次只能处理 1 个音频'
  }

  for (const file of files) {
    const validation = validateAudioUploadFile(
      file,
      MOBILE_AUDIO_MAX_BYTES,
      type === 'bgm' ? 'bgm' : 'reference',
    )
    if (validation) return validation
  }
  return null
}

export function mobileVoiceReferenceDurationError(
  durationSeconds: number | null | undefined,
): string | null {
  const feedback = voiceReferenceDurationMessage(durationSeconds)
  return feedback?.tone === 'error' ? feedback.text : null
}

export function mobileVoiceReferenceDurationInfo(
  durationSeconds: number | null | undefined,
): string | null {
  const feedback = voiceReferenceDurationMessage(durationSeconds)
  return feedback?.tone === 'info' ? feedback.text : null
}

export function classifyAudioTaskStatus(
  status: string | null | undefined,
): AudioTaskStage {
  const normalized = String(status || '').trim().toLowerCase()
  if (['completed', 'success', 'succeeded'].includes(normalized)) return 'ready'
  if (['failed', 'error', 'cancelled', 'canceled'].includes(normalized)) return 'failed'
  return 'processing'
}

export function resolveEmotionName(customLabel: string, presetLabel: string) {
  return String(customLabel || '').trim() || String(presetLabel || '').trim()
}

export function nextBgmQueueIndex(currentIndex: number, total: number) {
  const next = Math.trunc(currentIndex) + 1
  return next >= 0 && next < Math.max(0, Math.trunc(total)) ? next : null
}

export function normalizeBgmRecoveryTaskIds(value: unknown): string[] | null {
  if (!Array.isArray(value)) return null
  const normalized = value
    .filter((taskId): taskId is string => (
      typeof taskId === 'string'
      && taskId.trim().length > 0
      && taskId.length <= 512
    ))
    .map((taskId) => taskId.trim())
    .slice(0, 1000)
  if (normalized.length !== value.length) return null
  return [...new Set(normalized)]
}

export function appendBgmRecoveryTaskId(
  currentTaskIds: readonly string[],
  nextTaskId: string,
) {
  const normalizedCurrent = normalizeBgmRecoveryTaskIds(currentTaskIds) || []
  const normalizedNext = String(nextTaskId || '').trim()
  if (!normalizedNext || normalizedNext.length > 512) return normalizedCurrent
  return normalizedCurrent.includes(normalizedNext)
    ? normalizedCurrent
    : [...normalizedCurrent, normalizedNext]
}
