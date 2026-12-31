export const AVATAR_VIDEO_MAX_BYTES = 500 * 1024 * 1024

export type AvatarUploadMode = 'single' | 'multi'

export type AvatarFileDescriptor = {
  name: string
  size: number
  type: string
}

export type AvatarTaskStage = 'processing' | 'ready' | 'failed'

export type AvatarVideoMetadataStatus = 'loading' | 'ready' | 'failed'

export type AvatarVideoMetadataDescriptor = {
  width: number | null
  height: number | null
  status: AvatarVideoMetadataStatus
}

export type AvatarVideoOrientation = 'portrait' | 'landscape' | 'square' | 'unknown'

export type AvatarDirectionCheck = {
  status: 'pending' | 'valid' | 'invalid'
  issueCount: number
  message: string
}

export function normalizeAvatarUploadMode(
  value: string | null | undefined,
): AvatarUploadMode {
  return value === 'multi' ? 'multi' : 'single'
}

export function validateAvatarFiles(
  mode: AvatarUploadMode,
  files: readonly AvatarFileDescriptor[],
): string | null {
  const minimum = mode === 'multi' ? 2 : 1
  if (files.length < minimum) {
    return mode === 'multi'
      ? '多机位数字分身需要选择 2–5 个视频'
      : '请选择 1–5 个视频'
  }
  if (files.length > 5) {
    return mode === 'multi'
      ? '多机位数字分身一次最多选择 5 个视频'
      : '单镜头数字分身一次最多选择 5 个视频'
  }

  const nonVideo = files.find((file) => !file.type.toLowerCase().startsWith('video/'))
  if (nonVideo) {
    return `“${nonVideo.name || '所选文件'}”不是可识别的视频文件`
  }

  const oversized = files.find((file) => file.size > AVATAR_VIDEO_MAX_BYTES)
  if (oversized) {
    return `“${oversized.name || '所选视频'}”超过 500MB，请压缩后重新选择`
  }
  return null
}

export function cameraPresentation(position: number) {
  const safePosition = Math.max(0, Math.trunc(position))
  if (safePosition === 0) {
    return {
      label: '主机位',
      role: '主机位',
    } as const
  }
  return {
    label: `机位 ${String.fromCharCode(64 + Math.min(safePosition, 26))}`,
    role: '辅助机位',
  } as const
}

export function classifyAvatarVideoOrientation(
  width: number | null | undefined,
  height: number | null | undefined,
): AvatarVideoOrientation {
  const safeWidth = Number(width)
  const safeHeight = Number(height)
  if (
    !Number.isFinite(safeWidth)
    || !Number.isFinite(safeHeight)
    || safeWidth <= 0
    || safeHeight <= 0
  ) {
    return 'unknown'
  }
  if (safeWidth === safeHeight) return 'square'
  return safeWidth > safeHeight ? 'landscape' : 'portrait'
}

export function evaluateAvatarVideoDirections(
  mode: AvatarUploadMode,
  items: readonly AvatarVideoMetadataDescriptor[],
): AvatarDirectionCheck {
  if (mode !== 'multi' || items.length === 0) {
    return { status: 'valid', issueCount: 0, message: '' }
  }

  if (items.some((item) => item.status === 'loading')) {
    return {
      status: 'pending',
      issueCount: 0,
      message: '正在检查视频方向…',
    }
  }

  const unreadableCount = items.filter((item) => (
    item.status === 'failed'
    || classifyAvatarVideoOrientation(item.width, item.height) === 'unknown'
  )).length
  if (unreadableCount > 0) {
    return {
      status: 'invalid',
      issueCount: unreadableCount,
      message: `发现 ${unreadableCount} 个问题：无法读取视频方向，请移除后重新选择。`,
    }
  }

  const orientations = items.map((item) => (
    classifyAvatarVideoOrientation(item.width, item.height)
  ))
  const primaryOrientation = orientations[0]
  const mismatchCount = orientations.slice(1).filter((orientation) => (
    orientation !== primaryOrientation
  )).length
  if (mismatchCount > 0) {
    return {
      status: 'invalid',
      issueCount: mismatchCount,
      message: `发现 ${mismatchCount} 个问题：所有机位必须保持相同方向。`,
    }
  }

  return { status: 'valid', issueCount: 0, message: '' }
}

export function classifyAvatarTaskStatus(status: string | null | undefined): AvatarTaskStage {
  const normalized = String(status || '').trim().toLowerCase()
  if (['completed', 'success', 'succeeded'].includes(normalized)) return 'ready'
  if (['failed', 'error', 'cancelled', 'canceled'].includes(normalized)) return 'failed'
  return 'processing'
}

export function defaultVideoGroupName(date: Date = new Date()) {
  const year = date.getFullYear()
  const month = String(date.getMonth() + 1).padStart(2, '0')
  const day = String(date.getDate()).padStart(2, '0')
  return `多机位数字分身_${year}-${month}-${day}`
}
