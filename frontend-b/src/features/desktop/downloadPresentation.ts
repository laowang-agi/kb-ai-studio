/** Presentation helpers shared by the public desktop-client download page. */
export type DownloadPlatform = 'windows' | 'macos'

export function detectPreferredDownloadPlatform(platformHint: string): DownloadPlatform | null {
  const normalized = String(platformHint || '').trim().toLowerCase()
  if (/mac|iphone|ipad|ipod/.test(normalized)) return 'macos'
  if (/win/.test(normalized)) return 'windows'
  return null
}

export function formatInstallerSize(value: number) {
  const bytes = Number(value || 0)
  if (!Number.isFinite(bytes) || bytes <= 0) return '大小待获取'
  const megabytes = bytes / (1024 * 1024)
  if (megabytes >= 1024) return `${(megabytes / 1024).toFixed(1)} GB`
  return `${Math.round(megabytes)} MB`
}

export function resolveInstallerUrl(value: string, apiBaseUrl: string) {
  const installerUrl = String(value || '').trim()
  if (!installerUrl) return ''
  try {
    const baseUrl = new URL(String(apiBaseUrl || '').trim())
    const resolved = new URL(installerUrl, `${baseUrl.toString().replace(/\/+$/, '')}/`)
    if (!['http:', 'https:'].includes(resolved.protocol)) return ''
    if (resolved.origin !== baseUrl.origin) return ''
    return resolved.toString()
  } catch {
    return ''
  }
}

export function formatReleaseDate(value: string) {
  const raw = String(value || '').trim()
  if (!raw) return '最新稳定版'
  const parsed = new Date(raw)
  if (Number.isNaN(parsed.getTime())) return '最新稳定版'
  return new Intl.DateTimeFormat('zh-CN', {
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
  }).format(parsed)
}
