import { localAudioPreviewMode } from '../../api/audioUploadFormats'

export const VOICE_REFERENCE_MIN_SECONDS = 3
export const VOICE_REFERENCE_MAX_SECONDS = 10
export const VOICE_REFERENCE_TARGET_SECONDS = 9

export const VOICE_REFERENCE_GUIDANCE =
  '建议上传 5–10 秒清晰单人人声；少于 3 秒无法使用，超过 10 秒将自动优化为约 9 秒。'

export type VoiceReferenceDurationRule = 'unknown' | 'too-short' | 'ready' | 'will-optimize'

export function classifyVoiceReferenceDuration(durationSeconds: number | null | undefined): VoiceReferenceDurationRule {
  if (!Number.isFinite(durationSeconds) || Number(durationSeconds) <= 0) return 'unknown'
  if (Number(durationSeconds) < VOICE_REFERENCE_MIN_SECONDS) return 'too-short'
  if (Number(durationSeconds) > VOICE_REFERENCE_MAX_SECONDS) return 'will-optimize'
  return 'ready'
}

export function formatVoiceReferenceSeconds(durationSeconds: number) {
  const rounded = Math.round(durationSeconds * 10) / 10
  return Number.isInteger(rounded) ? String(rounded) : rounded.toFixed(1)
}

export function voiceReferenceDurationMessage(durationSeconds: number | null | undefined) {
  const rule = classifyVoiceReferenceDuration(durationSeconds)
  if (rule === 'too-short') {
    return {
      tone: 'error' as const,
      text: `参考音频仅 ${formatVoiceReferenceSeconds(Number(durationSeconds))} 秒，至少需要 ${VOICE_REFERENCE_MIN_SECONDS} 秒清晰单人人声。`,
    }
  }
  if (rule === 'will-optimize') {
    return {
      tone: 'info' as const,
      text: `参考音频约 ${formatVoiceReferenceSeconds(Number(durationSeconds))} 秒，上传后将自动截取并优化为约 ${VOICE_REFERENCE_TARGET_SECONDS} 秒。`,
    }
  }
  return null
}

export function optimizedVoiceReferenceMessage(sourceSeconds: number, preparedSeconds: number) {
  return `原音频 ${formatVoiceReferenceSeconds(sourceSeconds)} 秒，已自动优化为 ${formatVoiceReferenceSeconds(preparedSeconds)} 秒参考片段。`
}

export function readAudioFileDuration(file: File, timeoutMs = 15_000): Promise<number | null> {
  if (localAudioPreviewMode(file) === 'server-conversion') {
    return Promise.resolve(null)
  }
  return new Promise((resolve) => {
    const objectUrl = URL.createObjectURL(file)
    const audio = new Audio()
    let settled = false

    const finish = (duration: number | null) => {
      if (settled) return
      settled = true
      globalThis.clearTimeout(timeoutId)
      audio.removeAttribute('src')
      audio.load()
      URL.revokeObjectURL(objectUrl)
      resolve(duration)
    }

    const timeoutId = globalThis.setTimeout(() => finish(null), timeoutMs)
    audio.preload = 'metadata'
    audio.onloadedmetadata = () => {
      const duration = audio.duration
      finish(Number.isFinite(duration) && duration > 0 ? duration : null)
    }
    audio.onerror = () => finish(null)
    audio.src = objectUrl
  })
}
