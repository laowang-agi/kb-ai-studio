const IOS_TRIM_MOV_RE = /^trim\.[a-z0-9-]{8,}\.mov$/i

export const IOS_COMPATIBILITY_COPY_WARNING =
  '检测到 iPhone/Safari 可能提供了兼容副本（不是原始 4K）。如需保留原尺寸，请先在照片中选择“保留原片”并存到“文件”，再从“文件”App选择，或使用 Windows/macOS 客户端上传。当前仍可继续上传。'

export function parseVideoResolution(value: string | null | undefined): [number, number] | null {
  const match = String(value || '').trim().match(/^(\d+)\s*x\s*(\d+)$/i)
  if (!match) return null
  const width = Number(match[1])
  const height = Number(match[2])
  return width > 0 && height > 0 ? [width, height] : null
}

export function isLikelyIosCompatibilityCopy(
  fileName: string | null | undefined,
  width?: number | null,
  height?: number | null,
) {
  if (!IOS_TRIM_MOV_RE.test(String(fileName || '').trim())) return false
  const safeWidth = Number(width)
  const safeHeight = Number(height)
  if (!Number.isFinite(safeWidth) || !Number.isFinite(safeHeight) || safeWidth <= 0 || safeHeight <= 0) {
    return true
  }
  return Math.max(safeWidth, safeHeight) <= 1280
}
