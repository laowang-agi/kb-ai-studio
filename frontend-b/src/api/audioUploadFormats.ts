export const SUPPORTED_REFERENCE_AUDIO_EXTENSIONS = [
  'mp3',
  'wav',
  'm4a',
  'aac',
  'flac',
  'ogg',
  'oga',
  'opus',
  'webm',
  'amr',
  '3gp',
  '3gpp',
] as const

export const SUPPORTED_BGM_AUDIO_EXTENSIONS = [
  'mp3',
  'wav',
  'm4a',
  'aac',
  'flac',
  'ogg',
] as const

export const REFERENCE_AUDIO_UPLOAD_ACCEPT = [
  'audio/*',
  ...SUPPORTED_REFERENCE_AUDIO_EXTENSIONS.map((extension) => `.${extension}`),
  'video/3gpp',
].join(',')

export const BGM_AUDIO_UPLOAD_ACCEPT = [
  ...SUPPORTED_BGM_AUDIO_EXTENSIONS.map((extension) => `.${extension}`),
].join(',')

export const COPYWRITING_UPLOAD_ACCEPT = [
  'video/*',
  REFERENCE_AUDIO_UPLOAD_ACCEPT,
].join(',')

export const SUPPORTED_REFERENCE_AUDIO_FORMATS_TEXT =
  'WAV / MP3 / M4A / AAC / AMR / 3GP / OGG / OPUS / FLAC / WEBM'

export const SUPPORTED_BGM_AUDIO_FORMATS_TEXT =
  'WAV / MP3 / M4A / AAC / OGG / FLAC'

export const SERVER_CONVERSION_PREVIEW_MESSAGE =
  '该录音格式无法在当前浏览器直接试听，将在上传后由服务器检查并转换。'

const SUPPORTED_REFERENCE_EXTENSION_SET = new Set<string>(SUPPORTED_REFERENCE_AUDIO_EXTENSIONS)
const SUPPORTED_BGM_EXTENSION_SET = new Set<string>(SUPPORTED_BGM_AUDIO_EXTENSIONS)

const SUPPORTED_AUDIO_MIME_TYPES = new Set([
  'audio/aac',
  'audio/amr',
  'audio/amr-wb',
  'audio/flac',
  'audio/mp3',
  'audio/mp4',
  'audio/mpeg',
  'audio/ogg',
  'audio/opus',
  'audio/vnd.wave',
  'audio/wav',
  'audio/wave',
  'audio/x-aac',
  'audio/x-flac',
  'audio/x-m4a',
  'audio/x-wav',
  'audio/webm',
  'audio/3gpp',
  'audio/3gpp2',
  'video/3gpp',
  'video/3gpp2',
  'video/webm',
])

const SUPPORTED_BGM_AUDIO_MIME_TYPES = new Set([
  'audio/aac',
  'audio/flac',
  'audio/mp3',
  'audio/mp4',
  'audio/mpeg',
  'audio/ogg',
  'audio/vnd.wave',
  'audio/wav',
  'audio/wave',
  'audio/x-aac',
  'audio/x-flac',
  'audio/x-m4a',
  'audio/x-wav',
])

const SERVER_CONVERSION_EXTENSIONS = new Set(['amr', '3gp', '3gpp'])
const SERVER_CONVERSION_MIME_TYPES = new Set([
  'audio/amr',
  'audio/amr-wb',
  'audio/3gpp',
  'audio/3gpp2',
  'video/3gpp',
  'video/3gpp2',
])

export type AudioUploadFileDescriptor = {
  name: string
  size: number
  type: string
}

export type LocalAudioPreviewMode = 'browser' | 'server-conversion'
export type AudioUploadKind = 'reference' | 'bgm'
export type CopywritingUploadKind = 'audio' | 'video'

const COPYWRITING_VIDEO_EXTENSIONS = new Set([
  'mp4',
  'mov',
  'm4v',
  'avi',
  'mkv',
  'webm',
])

export function audioFileExtension(fileName: string) {
  const normalized = String(fileName || '').trim()
  const dotIndex = normalized.lastIndexOf('.')
  if (dotIndex < 0 || dotIndex === normalized.length - 1) return ''
  return normalized.slice(dotIndex + 1).toLowerCase()
}

export function audioUploadFormatLabel(fileName: string) {
  const extension = audioFileExtension(fileName)
  if (!SUPPORTED_REFERENCE_EXTENSION_SET.has(extension)) return '音频'
  return extension === '3gpp' ? '3GP' : extension.toUpperCase()
}

export function isSupportedAudioUploadFile(
  file: AudioUploadFileDescriptor,
  kind: AudioUploadKind = 'reference',
) {
  const extension = audioFileExtension(file.name)
  const supportedExtensions = kind === 'bgm'
    ? SUPPORTED_BGM_EXTENSION_SET
    : SUPPORTED_REFERENCE_EXTENSION_SET
  if (extension) return supportedExtensions.has(extension)
  const supportedMimeTypes = kind === 'bgm'
    ? SUPPORTED_BGM_AUDIO_MIME_TYPES
    : SUPPORTED_AUDIO_MIME_TYPES
  return supportedMimeTypes.has(normalizeMimeType(file.type))
}

export function validateAudioUploadFile(
  file: AudioUploadFileDescriptor,
  maxBytes: number,
  kind: AudioUploadKind = 'reference',
) {
  if (!isSupportedAudioUploadFile(file, kind)) {
    const formats = kind === 'bgm'
      ? SUPPORTED_BGM_AUDIO_FORMATS_TEXT
      : SUPPORTED_REFERENCE_AUDIO_FORMATS_TEXT
    return `“${String(file.name || '所选文件')}”不是支持的音频格式，请选择 ${formats}`
  }
  if (file.size > maxBytes) {
    return `“${String(file.name || '所选音频')}”超过 ${formatMegabytes(maxBytes)}，请压缩后重新选择`
  }
  return null
}

export function assertAudioUploadFile(
  file: AudioUploadFileDescriptor,
  maxBytes: number,
  kind: AudioUploadKind = 'reference',
) {
  const validation = validateAudioUploadFile(file, maxBytes, kind)
  if (validation) throw new Error(validation)
}

export function localAudioPreviewMode(file: AudioUploadFileDescriptor): LocalAudioPreviewMode {
  const extension = audioFileExtension(file.name)
  const mimeType = normalizeMimeType(file.type)
  return SERVER_CONVERSION_EXTENSIONS.has(extension) || SERVER_CONVERSION_MIME_TYPES.has(mimeType)
    ? 'server-conversion'
    : 'browser'
}

export function classifyCopywritingUploadFile(
  file: AudioUploadFileDescriptor,
): CopywritingUploadKind | null {
  const extension = audioFileExtension(file.name)
  const mimeType = normalizeMimeType(file.type)
  if (SERVER_CONVERSION_EXTENSIONS.has(extension) || SERVER_CONVERSION_MIME_TYPES.has(mimeType)) {
    return 'audio'
  }
  if (mimeType.startsWith('video/')) return 'video'
  if (isSupportedAudioUploadFile(file)) return 'audio'
  if (COPYWRITING_VIDEO_EXTENSIONS.has(extension)) return 'video'
  return null
}

function normalizeMimeType(value: string) {
  return String(value || '').split(';', 1)[0].trim().toLowerCase()
}

function formatMegabytes(bytes: number) {
  const megabytes = bytes / (1024 * 1024)
  return `${Number.isInteger(megabytes) ? megabytes : megabytes.toFixed(1)}MB`
}
