export type MobileMediaResultPresentation = {
  label: string
  canPlay: boolean
  canContinue: boolean
  tone: 'neutral' | 'success' | 'warning' | 'danger' | 'progress'
}

type MobileMediaResultInput = {
  hasResult: boolean
  stale: boolean
  busy: boolean
  failed?: boolean
}

export function getMobileMediaResultPresentation({
  hasResult,
  stale,
  busy,
  failed = false,
}: MobileMediaResultInput): MobileMediaResultPresentation {
  if (busy) {
    return {
      label: '生成中',
      canPlay: false,
      canContinue: false,
      tone: 'progress',
    }
  }
  if (failed) {
    return {
      label: '生成失败',
      canPlay: false,
      canContinue: false,
      tone: 'danger',
    }
  }
  if (stale) {
    return {
      label: '需重新生成',
      canPlay: hasResult,
      canContinue: false,
      tone: 'warning',
    }
  }
  if (hasResult) {
    return {
      label: '已生成',
      canPlay: true,
      canContinue: true,
      tone: 'success',
    }
  }
  return {
    label: '待生成',
    canPlay: false,
    canContinue: false,
    tone: 'neutral',
  }
}

export function mediaTimeFromPointer(
  clientX: number,
  left: number,
  width: number,
  duration: number,
) {
  if (!Number.isFinite(duration) || duration <= 0 || !Number.isFinite(width) || width <= 0) {
    return 0
  }
  const ratio = Math.min(1, Math.max(0, (clientX - left) / width))
  return ratio * duration
}

export function mediaProgressPercent(currentTime: number, duration: number) {
  if (!Number.isFinite(currentTime) || !Number.isFinite(duration) || duration <= 0) return 0
  return Math.min(100, Math.max(0, (currentTime / duration) * 100))
}

export function formatMediaClock(value: number) {
  const seconds = Number.isFinite(value) && value > 0 ? Math.floor(value) : 0
  const minutes = Math.floor(seconds / 60)
  return `${String(minutes).padStart(2, '0')}:${String(seconds % 60).padStart(2, '0')}`
}
