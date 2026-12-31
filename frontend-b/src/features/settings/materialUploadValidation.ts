export const MATERIAL_LIBRARY_MAX_ITEMS = 20
export const MATERIAL_VIDEO_MAX_SECONDS = 10

export type MaterialUploadSelectionValidation =
  | { ok: true }
  | { ok: false; message: string }

type DurationReader = (file: File) => Promise<number | null>

function finiteNonNegativeInteger(value: unknown, fallback = 0) {
  const numeric = Number(value)
  return Number.isFinite(numeric) ? Math.max(0, Math.floor(numeric)) : fallback
}

function finitePositiveNumber(value: unknown, fallback: number) {
  const numeric = Number(value)
  return Number.isFinite(numeric) && numeric > 0 ? numeric : fallback
}

export function materialLibraryCountLabel(
  currentCount: number,
  maxCount = MATERIAL_LIBRARY_MAX_ITEMS,
) {
  return `${finiteNonNegativeInteger(currentCount)}/${finitePositiveNumber(maxCount, MATERIAL_LIBRARY_MAX_ITEMS)}`
}

export function isMaterialLibraryFull(
  currentCount: number,
  maxCount = MATERIAL_LIBRARY_MAX_ITEMS,
) {
  return finiteNonNegativeInteger(currentCount) >= finitePositiveNumber(maxCount, MATERIAL_LIBRARY_MAX_ITEMS)
}

export function validateMaterialLibrarySelectionCount(
  currentCount: number,
  selectedCount: number,
  maxCount = MATERIAL_LIBRARY_MAX_ITEMS,
): string | null {
  const current = finiteNonNegativeInteger(currentCount)
  const selected = finiteNonNegativeInteger(selectedCount)
  const limit = finitePositiveNumber(maxCount, MATERIAL_LIBRARY_MAX_ITEMS)
  const remaining = Math.max(0, limit - current)

  if (selected <= remaining) return null
  if (remaining === 0) {
    return `当前素材库已有 ${current} 个视频，已达到 ${limit} 个上限。请先删除不需要的素材后再上传。`
  }
  return `当前素材库已有 ${current} 个视频，本次最多还能上传 ${remaining} 个；你选择了 ${selected} 个。单个素材库上限为 ${limit} 个。`
}

export function formatMaterialVideoSeconds(durationSeconds: number) {
  // Keep enough precision to avoid the confusing “10 秒，超过 10 秒” message
  // for a strict-boundary file whose real duration is 10.001 seconds.
  return String(Math.round(durationSeconds * 1_000_000) / 1_000_000)
}

export function validateMaterialVideoDuration(
  fileName: string,
  durationSeconds: number | null | undefined,
  maxDurationSeconds = MATERIAL_VIDEO_MAX_SECONDS,
): string | null {
  const duration = Number(durationSeconds)
  const limit = finitePositiveNumber(maxDurationSeconds, MATERIAL_VIDEO_MAX_SECONDS)
  const displayName = String(fileName || '所选视频').trim() || '所选视频'

  if (!Number.isFinite(duration) || duration <= 0) {
    return `无法读取“${displayName}”的视频时长。请确认文件完整，并选择可正常播放的 MP4 或 MOV 视频。`
  }
  if (duration > limit) {
    return `“${displayName}”时长 ${formatMaterialVideoSeconds(duration)} 秒，超过 ${limit} 秒上限。`
  }
  return null
}

export function readMaterialVideoDuration(file: File, timeoutMs = 15_000): Promise<number | null> {
  return new Promise((resolve) => {
    let objectUrl = ''
    try {
      objectUrl = URL.createObjectURL(file)
    } catch {
      resolve(null)
      return
    }

    const video = document.createElement('video')
    let settled = false

    const finish = (duration: number | null) => {
      if (settled) return
      settled = true
      globalThis.clearTimeout(timeoutId)
      video.onloadedmetadata = null
      video.onerror = null
      video.removeAttribute('src')
      video.load()
      URL.revokeObjectURL(objectUrl)
      resolve(duration)
    }

    const timeoutId = globalThis.setTimeout(() => finish(null), timeoutMs)
    video.preload = 'metadata'
    video.onloadedmetadata = () => {
      const duration = Number(video.duration)
      finish(Number.isFinite(duration) && duration > 0 ? duration : null)
    }
    video.onerror = () => finish(null)
    video.src = objectUrl
  })
}

export async function validateMaterialUploadSelection(
  files: File[],
  currentCount: number,
  options: {
    maxCount?: number
    maxDurationSeconds?: number
    readDuration?: DurationReader
  } = {},
): Promise<MaterialUploadSelectionValidation> {
  const countMessage = validateMaterialLibrarySelectionCount(
    currentCount,
    files.length,
    options.maxCount,
  )
  if (countMessage) return { ok: false, message: countMessage }

  const readDuration = options.readDuration ?? readMaterialVideoDuration
  const durations = await Promise.all(files.map((file) => readDuration(file)))
  const errors = files.flatMap((file, index) => {
    const message = validateMaterialVideoDuration(
      file.name,
      durations[index],
      options.maxDurationSeconds,
    )
    return message ? [message] : []
  })
  if (errors.length === 0) return { ok: true }

  const visibleErrors = errors.slice(0, 3)
  const hiddenCount = errors.length - visibleErrors.length
  return {
    ok: false,
    message: `${visibleErrors.join('；')}${hiddenCount > 0 ? `；另有 ${hiddenCount} 个视频不符合要求。` : ''}`,
  }
}

function objectRecord(value: unknown): Record<string, unknown> | null {
  return value && typeof value === 'object' ? value as Record<string, unknown> : null
}

export function materialUploadErrorMessage(error: unknown, fallback: string) {
  const errorRecord = objectRecord(error)
  const rawDetail = errorRecord?.detail
  const detail = objectRecord(rawDetail) ?? objectRecord(objectRecord(rawDetail)?.detail)
  const code = String(detail?.code ?? errorRecord?.code ?? '').trim()
  const message = typeof detail?.message === 'string' ? detail.message.trim() : ''
  if (message) return message

  const maxCount = finitePositiveNumber(detail?.maxCount, MATERIAL_LIBRARY_MAX_ITEMS)
  const currentCount = finiteNonNegativeInteger(detail?.currentCount)
  const maxDuration = finitePositiveNumber(detail?.maxDurationSeconds, MATERIAL_VIDEO_MAX_SECONDS)
  const duration = Number(detail?.durationSeconds)

  if (code === 'material_library_limit_exceeded') {
    return `当前素材库已有 ${currentCount} 个视频，已达到 ${maxCount} 个上限。请先删除不需要的素材后再上传。`
  }
  if (code === 'material_duration_exceeded') {
    return Number.isFinite(duration) && duration > 0
      ? `视频时长 ${formatMaterialVideoSeconds(duration)} 秒，超过 ${maxDuration} 秒上限。`
      : `单个素材视频不能超过 ${maxDuration} 秒。`
  }
  if (code === 'material_duration_invalid') {
    return '服务器无法读取视频时长。请确认文件完整，并选择可正常播放的 MP4 或 MOV 视频。'
  }

  return error instanceof Error && error.message.trim()
    ? error.message
    : fallback
}
