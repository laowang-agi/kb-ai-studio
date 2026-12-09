import { API_BASE_URL } from '../../api/client'
import type { ProjectDesktopPublishPrepareResponse, ProjectPublishTaskRequest, PublishExecutionResult } from '../../api/publish'
import { isLocalFeatureUpdateRequired } from '../updates/releaseUpdateState'
export { resolveDesktopReleaseTarget } from './desktopReleaseTarget'

export type DesktopPublishPayload = {
  apiBaseUrl: string
  projectName: string
  request: ProjectPublishTaskRequest
  prepared: ProjectDesktopPublishPrepareResponse
}

export type DesktopPublishResult = {
  results: Record<string, PublishExecutionResult>
}

export type DesktopCapabilities = {
  available: boolean
  autoPublish: boolean
  publishAccountLogin: boolean
  publishAccountLoginProtocol?: number
  localEmbeddedQrLogin?: boolean
  localLoginReveal?: boolean
  localViewPublishAccountWorks?: boolean
  autoUpdate?: boolean
  version?: string
  installationId?: string
  platform?: string
  arch?: string
}

export type DesktopUpdateProgress = {
  percent: number
  bytesPerSecond: number
  transferred: number
  total: number
}

export type DesktopUpdateState = {
  enabled: boolean
  status:
    | 'starting'
    | 'idle'
    | 'checking'
    | 'available'
    | 'downloading'
    | 'downloaded'
    | 'installing'
    | 'up-to-date'
    | 'error'
    | 'disabled'
  currentVersion: string
  availableVersion: string
  downloadedVersion: string
  releaseNotes: string
  progress: DesktopUpdateProgress | null
  lastCheckedAt: string
  error: string
  installDeferredReason: string
  policy: {
    available: boolean
    desktopUpdateAvailable: boolean
    reason: string
    configuredPolicy: string
    effectivePolicy: string
    required: boolean
    forceDue: boolean
    forceAfter: string
    forceScope: string
    belowMinimum: boolean
    stagingPercentage: number
    stagingEligible: boolean
    targetDesktopVersion: string
  } | null
}

export type DesktopUpdateActionResult = {
  success: boolean
  code?: string
  message?: string
  state?: DesktopUpdateState
  operationState?: DesktopOperationState | null
}

export type DesktopOperationState = {
  busy: boolean
  activeCount: number
  activeKinds: string[]
  updateInstallReserved: boolean
  updatePolicyBlock?: { required: boolean; scope: string; targetVersion: string } | null
}

export type DesktopPublishAccountLoginPayload = {
  apiBaseUrl: string
  sessionId: string
  platformKey: string
  handoffToken: string
}

export type DesktopPublishAccountLoginResult = {
  success: boolean
  status: string
  code?: string
  message?: string
  account?: unknown
}

export type DesktopPublishAccountLoginStatus =
  | 'starting'
  | 'qr_ready'
  | 'pending_confirm'
  | 'desktop_required'
  | 'browser_visible'
  | 'finalizing'
  | 'success'
  | 'failed'
  | 'expired'
  | 'cancelled'

export type DesktopPublishAccountLoginSnapshot = {
  sessionId: string
  platformKey: string
  seq: number
  status: DesktopPublishAccountLoginStatus | string
  message: string
  qr_image_data_url: string
  browser_visibility: 'hidden' | 'visible' | string
  can_reveal: boolean
  running: boolean
  success?: boolean
  code?: string
}

export type DesktopPublishAccountLoginStartPayload = {
  sessionId: string
  platformKey: string
}

export type DesktopViewPublishAccountWorksPayload = {
  apiBaseUrl: string
  accountId: string
}

export type DesktopViewPublishAccountWorksResult = {
  success: boolean
  code?: string
  message?: string
}

export type DesktopBridge = {
  getCapabilities?: () => Promise<DesktopCapabilities>
  publishVideo?: (payload: DesktopPublishPayload) => Promise<DesktopPublishResult>
  loginPublishAccount?: (payload: DesktopPublishAccountLoginPayload) => Promise<DesktopPublishAccountLoginResult>
  startPublishAccountLogin?: (payload: DesktopPublishAccountLoginStartPayload) => Promise<DesktopPublishAccountLoginSnapshot>
  getPublishAccountLoginState?: (payload: { sessionId: string }) => Promise<DesktopPublishAccountLoginSnapshot | null>
  revealPublishAccountLogin?: (payload: { sessionId: string }) => Promise<DesktopPublishAccountLoginSnapshot>
  cancelPublishAccountLogin?: (payload: { sessionId: string }) => Promise<{ success: boolean; status: string }>
  viewPublishAccountWorks?: (
    payload: DesktopViewPublishAccountWorksPayload,
  ) => Promise<DesktopViewPublishAccountWorksResult>
  getUpdateState?: () => Promise<DesktopUpdateState>
  checkForUpdates?: () => Promise<DesktopUpdateActionResult>
  downloadUpdate?: () => Promise<DesktopUpdateActionResult>
  installUpdate?: () => Promise<DesktopUpdateActionResult>
  getDesktopOperationState?: () => Promise<DesktopOperationState>
  onUpdateState?: (callback: (state: DesktopUpdateState) => void) => (() => void)
  onPublishAccountLoginState?: (
    callback: (state: DesktopPublishAccountLoginSnapshot) => void,
  ) => (() => void)
}

declare global {
  interface Window {
    kbDesktop?: DesktopBridge
  }
}

export function getDesktopBridge(): DesktopBridge | null {
  return typeof window !== 'undefined' && window.kbDesktop ? window.kbDesktop : null
}

export async function getDesktopCapabilities(): Promise<DesktopCapabilities> {
  const bridge = getDesktopBridge()
  if (!bridge?.getCapabilities) {
    return { available: false, autoPublish: false, publishAccountLogin: false }
  }
  try {
    const capabilities = await bridge.getCapabilities()
    return {
      available: Boolean(capabilities?.available),
      autoPublish: Boolean(capabilities?.autoPublish),
      publishAccountLogin: Boolean(capabilities?.publishAccountLogin),
      publishAccountLoginProtocol: Number(capabilities?.publishAccountLoginProtocol || 0),
      localEmbeddedQrLogin: Boolean(capabilities?.localEmbeddedQrLogin),
      localLoginReveal: Boolean(capabilities?.localLoginReveal),
      localViewPublishAccountWorks: Boolean(capabilities?.localViewPublishAccountWorks),
      autoUpdate: Boolean(capabilities?.autoUpdate),
      version: capabilities?.version,
      installationId: capabilities?.installationId,
      platform: capabilities?.platform,
      arch: capabilities?.arch,
    }
  } catch {
    return { available: false, autoPublish: false, publishAccountLogin: false }
  }
}

export async function getDesktopUpdateState(): Promise<DesktopUpdateState | null> {
  const bridge = getDesktopBridge()
  if (!bridge?.getUpdateState) return null
  return bridge.getUpdateState()
}

export async function checkForDesktopUpdates(): Promise<DesktopUpdateActionResult> {
  const bridge = getDesktopBridge()
  if (!bridge?.checkForUpdates) return { success: false, code: 'UPDATER_UNAVAILABLE' }
  return bridge.checkForUpdates()
}

export async function downloadDesktopUpdate(): Promise<DesktopUpdateActionResult> {
  const bridge = getDesktopBridge()
  if (!bridge?.downloadUpdate) return { success: false, code: 'UPDATER_UNAVAILABLE' }
  return bridge.downloadUpdate()
}

export async function installDesktopUpdate(): Promise<DesktopUpdateActionResult> {
  const bridge = getDesktopBridge()
  if (!bridge?.installUpdate) return { success: false, code: 'UPDATER_UNAVAILABLE' }
  return bridge.installUpdate()
}

export function subscribeDesktopUpdateState(callback: (state: DesktopUpdateState) => void) {
  const bridge = getDesktopBridge()
  return bridge?.onUpdateState?.(callback) || (() => undefined)
}

export async function runDesktopPublishAccountLogin(
  sessionId: string,
  platformKey: string,
  handoffToken: string,
): Promise<DesktopPublishAccountLoginResult> {
  if (isLocalFeatureUpdateRequired()) {
    throw new Error('桌面端需要更新后才能继续扫码授权，请先完成更新')
  }
  const bridge = getDesktopBridge()
  if (!bridge?.loginPublishAccount) {
    throw new Error('当前环境不是支持本机扫码的桌面版。')
  }
  return bridge.loginPublishAccount({
    apiBaseUrl: API_BASE_URL,
    sessionId,
    platformKey,
    handoffToken,
  })
}

export async function startDesktopLocalPublishAccountLogin(
  sessionId: string,
  platformKey: string,
): Promise<DesktopPublishAccountLoginSnapshot> {
  if (isLocalFeatureUpdateRequired()) {
    throw new Error('桌面端需要更新后才能继续扫码授权，请先完成更新。')
  }
  const bridge = getDesktopBridge()
  if (!bridge?.startPublishAccountLogin) {
    throw new Error('当前桌面版不支持本机二维码授权，请更新桌面版后重试。')
  }
  return bridge.startPublishAccountLogin({
    sessionId,
    platformKey,
  })
}

export async function getDesktopLocalPublishAccountLoginState(
  sessionId: string,
): Promise<DesktopPublishAccountLoginSnapshot | null> {
  const bridge = getDesktopBridge()
  if (!bridge?.getPublishAccountLoginState) return null
  return bridge.getPublishAccountLoginState({ sessionId })
}

export async function revealDesktopLocalPublishAccountLogin(
  sessionId: string,
): Promise<DesktopPublishAccountLoginSnapshot> {
  if (isLocalFeatureUpdateRequired()) {
    throw new Error('桌面端需要更新后才能继续扫码授权，请先完成更新。')
  }
  const bridge = getDesktopBridge()
  if (!bridge?.revealPublishAccountLogin) {
    throw new Error('当前桌面版不能打开本机验证窗口，请更新桌面版后重试。')
  }
  return bridge.revealPublishAccountLogin({ sessionId })
}

export function subscribeDesktopLocalPublishAccountLoginState(
  callback: (state: DesktopPublishAccountLoginSnapshot) => void,
): () => void {
  const bridge = getDesktopBridge()
  return bridge?.onPublishAccountLoginState?.(callback) || (() => undefined)
}

export async function cancelDesktopPublishAccountLogin(sessionId: string): Promise<void> {
  const bridge = getDesktopBridge()
  if (!bridge?.cancelPublishAccountLogin) return
  await bridge.cancelPublishAccountLogin({ sessionId })
}

export async function runDesktopViewPublishAccountWorks(
  accountId: string,
): Promise<DesktopViewPublishAccountWorksResult> {
  if (isLocalFeatureUpdateRequired()) {
    throw new Error('桌面端需要更新后才能在本机查看作品，请先完成更新。')
  }
  const bridge = getDesktopBridge()
  if (!bridge?.viewPublishAccountWorks) {
    throw new Error('当前桌面版不支持在本机查看作品，请更新桌面版后重试。')
  }
  return bridge.viewPublishAccountWorks({
    apiBaseUrl: API_BASE_URL,
    accountId,
  })
}

export async function runDesktopPublish(
  projectName: string,
  request: ProjectPublishTaskRequest,
  prepared: ProjectDesktopPublishPrepareResponse,
): Promise<DesktopPublishResult> {
  if (isLocalFeatureUpdateRequired()) {
    throw new Error('桌面端需要更新后才能继续自动发布，请先完成更新')
  }
  const bridge = getDesktopBridge()
  if (!bridge?.publishVideo) {
    throw new Error('当前环境不是桌面版，无法使用本机自动发布')
  }
  return bridge.publishVideo({
    apiBaseUrl: API_BASE_URL,
    projectName,
    request,
    prepared,
  })
}
