export type PublishLoginSessionStage = 'idle' | 'preparing' | 'qr' | 'processing' | 'desktop_required' | 'success' | 'failed'

export const DESKTOP_QR_PREPARE_TIMEOUT_MS = 60_000

export type PublishDesktopDownloadLink = {
  label: string
  url: string
}

type PublishCapabilityLike = {
  desktop_download_url?: string | null
  desktop_downloads?: {
    windows_x64?: { available?: boolean; url?: string | null } | null
    macos_arm64?: { available?: boolean; url?: string | null } | null
  } | null
}

type DesktopLoginCapabilities = {
  available?: unknown
  publishAccountLogin?: unknown
  publishAccountLoginProtocol?: unknown
  localEmbeddedQrLogin?: unknown
  localLoginReveal?: unknown
}

const EMBEDDED_SCAN_PLATFORMS = new Set(['抖音', '小红书', '快手', '视频号'])

export function isEmbeddedPublishScanPlatform(platform?: string | null): boolean {
  return EMBEDDED_SCAN_PLATFORMS.has(String(platform || '').trim())
}

export function isDesktopPublishLoginAvailable(capabilities?: DesktopLoginCapabilities | null): boolean {
  return Boolean(capabilities?.available && capabilities?.publishAccountLogin)
}

export function isDesktopLocalQrLoginAvailable(capabilities?: DesktopLoginCapabilities | null): boolean {
  return Boolean(
    isDesktopPublishLoginAvailable(capabilities)
    && Number(capabilities?.publishAccountLoginProtocol || 0) >= 2
    && capabilities?.localEmbeddedQrLogin
    && capabilities?.localLoginReveal,
  )
}

export function resolvePublishAccountLoginStart(
  capabilities?: DesktopLoginCapabilities | null,
  desktopRuntimeDetected = false,
) {
  const useDesktopLocalQr = isDesktopLocalQrLoginAvailable(capabilities)
  const requiresDesktopUpdate = desktopRuntimeDetected && !useDesktopLocalQr
  return {
    // Protocol-v2 desktop clients own the browser from the first navigation,
    // so the platform observes the user's local network. An older or unhealthy
    // desktop bridge must fail closed instead of silently using the server IP.
    // Only a real web session may use the server-hosted embedded QR flow.
    loginMode: requiresDesktopUpdate ? null : useDesktopLocalQr ? 'desktop' : 'embedded',
    startPolling: !requiresDesktopUpdate,
    useDesktopLocalQr,
    desktopFallbackAvailable: useDesktopLocalQr,
    requiresDesktopUpdate,
  } as const
}

export function canStartDesktopBrowserLogin(input: {
  sessionId?: string | null
  activeSessionId?: string | null
  loading?: boolean
  capabilityConfirmed?: boolean
}): boolean {
  return Boolean(
    String(input.sessionId || '').trim()
    && !String(input.activeSessionId || '').trim()
    && !input.loading
    && input.capabilityConfirmed,
  )
}

export async function issueDesktopHandoffBeforePolling<T>(input: {
  issueHandoff: () => Promise<T>
  startPolling: () => void
}): Promise<T> {
  const handoff = await input.issueHandoff()
  input.startPolling()
  return handoff
}

export function resolvePublishLoginSessionStage(status?: string | null): PublishLoginSessionStage {
  if (!status) return 'idle'
  if (status === 'success') return 'success'
  if (status === 'desktop_required') return 'desktop_required'
  if (status === 'failed' || status === 'expired' || status === 'cancelled') return 'failed'
  if (status === 'starting') return 'preparing'
  if (status === 'finalizing' || status === 'manual_browser' || status === 'desktop_browser') return 'processing'
  if (status === 'browser_visible') return 'processing'
  if (status === 'qr_ready' || status === 'pending_confirm') return 'qr'
  return 'failed'
}

export function resolvePublishLoginViewStage(input: {
  serverStatus?: string | null
  localStatus?: string | null
  useDesktopLocalQr?: boolean
}): PublishLoginSessionStage {
  const serverStatus = String(input.serverStatus || '')
  // The server remains authoritative for persisted terminal state. In
  // particular, a late local failure must not replace a completed account.
  if (serverStatus === 'success') return 'success'
  if (serverStatus === 'finalizing') return 'processing'
  if (serverStatus === 'failed' || serverStatus === 'expired' || serverStatus === 'cancelled') return 'failed'
  if (input.useDesktopLocalQr && input.localStatus) return resolvePublishLoginSessionStage(input.localStatus)
  return resolvePublishLoginSessionStage(serverStatus)
}

export function shouldAcceptDesktopLoginSnapshot(input: {
  expectedSessionId?: string | null
  currentSequence?: number | null
  nextSessionId?: string | null
  nextSequence?: number | null
}): boolean {
  const expectedSessionId = String(input.expectedSessionId || '').trim()
  const nextSessionId = String(input.nextSessionId || '').trim()
  const nextSequence = Number(input.nextSequence)
  return Boolean(
    expectedSessionId
    && nextSessionId === expectedSessionId
    && Number.isFinite(nextSequence)
    && nextSequence >= 0
    && nextSequence > Number(input.currentSequence ?? -1),
  )
}

export function hasDesktopQrPreparationTimedOut(input: {
  status?: string | null
  lastProgressAtMs?: number | null
  nowMs?: number | null
  timeoutMs?: number | null
}): boolean {
  const status = String(input.status || 'starting')
  if (status !== 'starting') return false

  const lastProgressAtMs = Number(input.lastProgressAtMs)
  const nowMs = Number(input.nowMs ?? Date.now())
  const timeoutMs = Number(input.timeoutMs ?? DESKTOP_QR_PREPARE_TIMEOUT_MS)
  return Boolean(
    Number.isFinite(lastProgressAtMs)
    && lastProgressAtMs > 0
    && Number.isFinite(nowMs)
    && Number.isFinite(timeoutMs)
    && timeoutMs > 0
    && nowMs - lastProgressAtMs >= timeoutMs,
  )
}

export function shouldValidateAccountsAfterLogin(usedLocalBrowser: boolean): boolean {
  return !usedLocalBrowser
}

export function requiresServerIpScanConfirmation(input: {
  desktopRuntimeDetected?: boolean
  desktopLocalQrAvailable?: boolean
  localHostBrowserAvailable?: boolean
  capabilitiesChecked?: boolean
}): boolean {
  if (!input.capabilitiesChecked) return false
  if (input.desktopRuntimeDetected || input.desktopLocalQrAvailable) return false
  if (input.localHostBrowserAvailable) return false
  return true
}

export function resolvePublishDesktopDownloadLinks(
  capability?: PublishCapabilityLike | null,
): PublishDesktopDownloadLink[] {
  const links: PublishDesktopDownloadLink[] = []
  const windowsUrl = String(
    capability?.desktop_downloads?.windows_x64?.url
      || capability?.desktop_download_url
      || '/downloads/desktop/windows/latest',
  ).trim()
  if (windowsUrl && capability?.desktop_downloads?.windows_x64?.available !== false) {
    links.push({ label: '下载 Windows 版', url: windowsUrl })
  }

  const macTarget = capability?.desktop_downloads?.macos_arm64
  const macUrl = String(macTarget?.url || '').trim()
  if (macTarget?.available && macUrl) {
    links.push({ label: '下载 Mac 版', url: macUrl })
  }
  return links
}
