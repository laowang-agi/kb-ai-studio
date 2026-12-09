export type ClientSurface = 'mobile_web' | 'desktop_web' | 'desktop_app'

export const mobilePublishPolicy = Object.freeze({
  readAccountStatus: true,
  authorizeAccount: false,
  verifyAccount: false,
  readPlatformWorks: false,
  autoPublish: false,
  editAccountCredentials: false,
})

export type ClientSurfaceSignals = {
  desktopBridgeAvailable: boolean
  userAgentDataMobile?: boolean
  coarsePointer: boolean
  finePointer: boolean
  mobileUserAgent: boolean
}

export function detectClientSurface(signals: ClientSurfaceSignals): ClientSurface {
  if (signals.desktopBridgeAvailable) return 'desktop_app'
  if (
    signals.userAgentDataMobile === true
    || signals.coarsePointer
    || signals.mobileUserAgent
  ) {
    return 'mobile_web'
  }
  if (signals.userAgentDataMobile === false && signals.finePointer) {
    return 'desktop_web'
  }
  // Capability checks fail closed: an unknown ordinary browser never receives
  // desktop-only account authorization or publishing controls.
  return 'mobile_web'
}

let cachedClientSurface: ClientSurface | null = null

export function getClientSurface(): ClientSurface {
  if (cachedClientSurface) return cachedClientSurface
  const navigatorWithUserAgentData = navigator as Navigator & {
    userAgentData?: { mobile?: boolean }
  }
  cachedClientSurface = detectClientSurface({
    desktopBridgeAvailable: typeof (window as Window & { kbDesktop?: unknown }).kbDesktop !== 'undefined',
    userAgentDataMobile: navigatorWithUserAgentData.userAgentData?.mobile,
    coarsePointer: window.matchMedia?.('(pointer: coarse)').matches ?? false,
    finePointer: window.matchMedia?.('(pointer: fine)').matches ?? false,
    mobileUserAgent: /Android|iPhone|iPad|iPod|Mobile/i.test(navigator.userAgent),
  })
  return cachedClientSurface
}

export function resetClientSurfaceForTests() {
  cachedClientSurface = null
}
