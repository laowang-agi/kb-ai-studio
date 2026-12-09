const MB = 1024 * 1024

export const UPLOAD_LIMIT_BYTES = {
  audio: 50 * MB,
  metahumanDriverAudio: 200 * MB,
  coverImage: 10 * MB,
  bgm: 50 * MB,
  pipMaterial: 200 * MB,
  digitalHumanVideo: 500 * MB,
  videoGroupVideo: 500 * MB,
  extractVideo: 500 * MB,
  publishVideo: 500 * MB,
} as const

export const UPLOAD_LIMIT_COUNTS = {
  digitalHumanVideos: 5,
} as const

export function formatUploadSize(size: number) {
  if (size >= MB) {
    const mb = size / MB
    return Number.isInteger(mb) ? `${mb}MB` : `${mb.toFixed(1)}MB`
  }
  return `${Math.ceil(size / 1024)}KB`
}

export function assertFileWithinLimit(file: File | null | undefined, maxBytes: number, label: string) {
  if (!file) return
  if (file.size > maxBytes) {
    throw new Error(`${label}不能超过 ${formatUploadSize(maxBytes)}，当前文件 ${formatUploadSize(file.size)}`)
  }
}

export function assertFilesWithinLimit(files: File[], maxBytes: number, label: string) {
  files.forEach((file) => assertFileWithinLimit(file, maxBytes, label))
}

export function assertFileCountWithinLimit(files: File[], maxCount: number, label: string) {
  if (files.length > maxCount) {
    throw new Error(`${label}一次最多上传 ${maxCount} 个文件，当前选择 ${files.length} 个`)
  }
}
