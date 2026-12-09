import type { CSSProperties } from 'react'

export type SubtitlePreviewLayerOptionsLike = {
  contentStyle?: CSSProperties
  contentKey?: string | number
}

type TimedPreviewLayerArgs = {
  enabled: boolean
  isPlaying: boolean
  animationName: string | undefined
  playbackSeed: number
  currentTime: number
  startTime: number
  durationSec: number
  keyPrefix: string
  animationDurationMs: number
}

type SubtitlePreviewSegmentLike = {
  start: number
  end: number
}

const HF_CAPTION_ENTER_SETTLE_SECONDS = 0.52
const HF_CAPTION_EXIT_SECONDS = 0.12
export const HF_CAPTION_CUE_LEAD_SECONDS = 0.08

export function resolveSubtitleAnimationReplayTime(
  segments: SubtitlePreviewSegmentLike[],
  currentTime: number,
): number {
  if (!segments.length) return 0

  const time = Math.max(0, Number(currentTime) || 0)
  const active = segments.find((segment) => time >= segment.start && time <= segment.end)
  const upcoming = segments.find((segment) => segment.start >= time)
  const target = active ?? upcoming ?? segments[segments.length - 1]
  return Math.max(0, (Number(target?.start) || 0) - HF_CAPTION_CUE_LEAD_SECONDS)
}

export function getSubtitlePreviewAnimationStyle(
  animationName: string | undefined,
  durationMs: number,
): CSSProperties | undefined {
  const animation = String(animationName || 'none')
  const base: CSSProperties = {
    animationFillMode: 'both',
    animationDuration: `${durationMs}ms`,
    animationTimingFunction: animation === 'bounce' ? 'cubic-bezier(0.22, 1.2, 0.36, 1)' : 'ease-out',
    willChange: 'transform, opacity, filter',
  }

  switch (animation) {
    case 'fade':
      return { ...base, animationName: 'subtitlePreviewFade' }
    case 'float':
      return { ...base, animationName: 'subtitlePreviewFloat' }
    case 'scale':
      return { ...base, animationName: 'subtitlePreviewScale' }
    case 'blur':
      return { ...base, animationName: 'subtitlePreviewBlur' }
    case 'bounce':
      return { ...base, animationName: 'subtitlePreviewBounce' }
    case 'slide':
      return { ...base, animationName: 'subtitlePreviewSlide' }
    default:
      return undefined
  }
}

export function isSubtitlePreviewInWindow(
  currentTime: number,
  startTime: number,
  durationSec: number,
): boolean {
  return currentTime >= startTime && currentTime < startTime + durationSec
}

export function resolveSubtitlePausedPreviewTime(
  currentTime: number,
  segment: SubtitlePreviewSegmentLike | null,
  animationName: string,
): number {
  const time = Math.max(0, Number(currentTime) || 0)
  if (!segment) return time

  const start = Math.max(0, Number(segment.start) || 0)
  const end = Math.max(start, Number(segment.end) || start)
  const duration = end - start
  if (duration <= 1 / 30) return start

  const exitPadding = Math.min(HF_CAPTION_EXIT_SECONDS + 0.02, duration * 0.25)
  const latestReadableTime = Math.max(start, end - exitPadding)
  if (animationName === 'typewriter') return latestReadableTime

  const enterPadding = animationName === 'none'
    ? Math.min(1 / 30, duration * 0.1)
    : Math.min(HF_CAPTION_ENTER_SETTLE_SECONDS, duration * 0.4)
  const earliestReadableTime = Math.min(latestReadableTime, start + enterPadding)
  return Math.min(latestReadableTime, Math.max(earliestReadableTime, time))
}

export function resolveTimedSubtitlePreviewLayer({
  enabled,
  isPlaying,
  animationName,
  playbackSeed,
  currentTime,
  startTime,
  durationSec,
  keyPrefix,
  animationDurationMs,
}: TimedPreviewLayerArgs): {
  isVisible: boolean
  layerOptions?: SubtitlePreviewLayerOptionsLike
} {
  if (!enabled) {
    return { isVisible: false, layerOptions: undefined }
  }

  const visibleDuringPlayback = isSubtitlePreviewInWindow(currentTime, startTime, durationSec)
  const isVisible = isPlaying ? visibleDuringPlayback : true
  if (!isVisible) {
    return { isVisible: false, layerOptions: undefined }
  }

  const animation = String(animationName || 'none')
  if (!isPlaying || animation === 'none') {
    return { isVisible: true, layerOptions: undefined }
  }

  return {
    isVisible: true,
    layerOptions: {
      contentKey: `${keyPrefix}-${playbackSeed}-${animation}-${Math.floor(startTime * 10)}-${Math.floor(durationSec * 10)}`,
      contentStyle: getSubtitlePreviewAnimationStyle(animation, animationDurationMs),
    },
  }
}
