import { describe, expect, it } from 'vitest'

import {
  canStartDesktopBrowserLogin,
  DESKTOP_QR_PREPARE_TIMEOUT_MS,
  hasDesktopQrPreparationTimedOut,
  issueDesktopHandoffBeforePolling,
  isEmbeddedPublishScanPlatform,
  isDesktopLocalQrLoginAvailable,
  isDesktopPublishLoginAvailable,
  resolvePublishAccountLoginStart,
  resolvePublishDesktopDownloadLinks,
  resolvePublishLoginSessionStage,
  resolvePublishLoginViewStage,
  shouldAcceptDesktopLoginSnapshot,
  shouldValidateAccountsAfterLogin,
  requiresServerIpScanConfirmation,
} from './publishAccountLoginPresentation'

describe('publish account login session presentation', () => {
  it('exposes local browser login only when the desktop bridge explicitly supports it', () => {
    expect(isDesktopPublishLoginAvailable()).toBe(false)
    expect(isDesktopPublishLoginAvailable({ available: true, publishAccountLogin: false })).toBe(false)
    expect(isDesktopPublishLoginAvailable({ available: false, publishAccountLogin: true })).toBe(false)
    expect(isDesktopPublishLoginAvailable({ available: true, publishAccountLogin: true })).toBe(true)
  })

  it('keeps the online web app on the server embedded QR flow', () => {
    expect(resolvePublishAccountLoginStart({ available: false, publishAccountLogin: false }, false)).toEqual({
      loginMode: 'embedded',
      startPolling: true,
      useDesktopLocalQr: false,
      desktopFallbackAvailable: false,
      requiresDesktopUpdate: false,
    })
  })

  it.each([
    ['windows-v1', { available: true, publishAccountLogin: true }],
    ['macos-incomplete-v2', {
      available: true,
      publishAccountLogin: true,
      publishAccountLoginProtocol: 2,
      localEmbeddedQrLogin: true,
      localLoginReveal: false,
    }],
    ['capability-read-failure', null],
  ])('fails closed for %s instead of falling back to the server IP', (_runtime, capabilities) => {
    expect(resolvePublishAccountLoginStart(capabilities, true)).toEqual({
      loginMode: null,
      startPolling: false,
      useDesktopLocalQr: false,
      desktopFallbackAvailable: false,
      requiresDesktopUpdate: true,
    })
  })

  it.each(['windows', 'macos'])('starts %s protocol-v2 authorization in the local hidden browser', () => {
    const capabilities = {
      available: true,
      publishAccountLogin: true,
      publishAccountLoginProtocol: 2,
      localEmbeddedQrLogin: true,
      localLoginReveal: true,
    }
    expect(isDesktopLocalQrLoginAvailable(capabilities)).toBe(true)
    expect(resolvePublishAccountLoginStart(capabilities, true)).toEqual({
      loginMode: 'desktop',
      startPolling: true,
      useDesktopLocalQr: true,
      desktopFallbackAvailable: true,
      requiresDesktopUpdate: false,
    })
  })

  it.each(['抖音', '小红书', '快手', '视频号'])('keeps %s on the embedded QR path', platform => {
    expect(isEmbeddedPublishScanPlatform(platform)).toBe(true)
  })

  it('does not mark unsupported platforms as embedded QR flows', () => {
    expect(isEmbeddedPublishScanPlatform('其他平台')).toBe(false)
  })

  it('allows only one local-browser handoff at a time', () => {
    expect(canStartDesktopBrowserLogin({
      sessionId: 'session-1',
      activeSessionId: '',
      loading: false,
      capabilityConfirmed: true,
    })).toBe(true)
    expect(canStartDesktopBrowserLogin({
      sessionId: 'session-1',
      activeSessionId: 'session-1',
      loading: false,
      capabilityConfirmed: true,
    })).toBe(false)
    expect(canStartDesktopBrowserLogin({
      sessionId: 'session-1',
      activeSessionId: '',
      loading: true,
      capabilityConfirmed: true,
    })).toBe(false)
  })

  it('starts polling only after a delayed desktop handoff has changed the server state', async () => {
    const events: string[] = []
    let finishHandoff!: (value: { token: string }) => void
    const handoffReady = new Promise<{ token: string }>(resolve => {
      finishHandoff = resolve
    })

    const resultPromise = issueDesktopHandoffBeforePolling({
      issueHandoff: async () => {
        events.push('handoff:start')
        const result = await handoffReady
        events.push('handoff:ready')
        return result
      },
      startPolling: () => events.push('poll:start'),
    })

    await Promise.resolve()
    expect(events).toEqual(['handoff:start'])

    finishHandoff({ token: 'token-1' })
    await expect(resultPromise).resolves.toEqual({ token: 'token-1' })
    expect(events).toEqual(['handoff:start', 'handoff:ready', 'poll:start'])
  })

  it('does not expose a QR action while the server is still preparing it', () => {
    expect(resolvePublishLoginSessionStage('starting')).toBe('preparing')
  })

  it.each([
    ['qr_ready', 'qr'],
    ['pending_confirm', 'qr'],
    ['desktop_required', 'desktop_required'],
    ['finalizing', 'processing'],
    ['desktop_browser', 'processing'],
    ['browser_visible', 'processing'],
    ['success', 'success'],
    ['failed', 'failed'],
    ['expired', 'failed'],
    ['cancelled', 'failed'],
  ])('maps %s to %s', (status, expected) => {
    expect(resolvePublishLoginSessionStage(status)).toBe(expected)
  })

  it('fails closed instead of rendering an unknown server state as a QR code', () => {
    expect(resolvePublishLoginSessionStage('unexpected_platform_state')).toBe('failed')
  })

  it('uses local desktop QR progress while preserving server terminal authority', () => {
    expect(resolvePublishLoginViewStage({
      serverStatus: 'starting',
      localStatus: null,
      useDesktopLocalQr: true,
    })).toBe('preparing')
    expect(resolvePublishLoginViewStage({
      serverStatus: 'desktop_browser',
      localStatus: 'qr_ready',
      useDesktopLocalQr: true,
    })).toBe('qr')
    expect(resolvePublishLoginViewStage({
      serverStatus: 'desktop_browser',
      localStatus: 'desktop_required',
      useDesktopLocalQr: true,
    })).toBe('desktop_required')
    expect(resolvePublishLoginViewStage({
      serverStatus: 'finalizing',
      localStatus: 'failed',
      useDesktopLocalQr: true,
    })).toBe('processing')
    expect(resolvePublishLoginViewStage({
      serverStatus: 'success',
      localStatus: 'cancelled',
      useDesktopLocalQr: true,
    })).toBe('success')
  })

  it('rejects stale, out-of-order, and cross-session desktop events', () => {
    expect(shouldAcceptDesktopLoginSnapshot({
      expectedSessionId: 'session-1',
      currentSequence: 3,
      nextSessionId: 'session-1',
      nextSequence: 4,
    })).toBe(true)
    expect(shouldAcceptDesktopLoginSnapshot({
      expectedSessionId: 'session-1',
      currentSequence: 4,
      nextSessionId: 'session-1',
      nextSequence: 4,
    })).toBe(false)
    expect(shouldAcceptDesktopLoginSnapshot({
      expectedSessionId: 'session-1',
      currentSequence: 4,
      nextSessionId: 'session-old',
      nextSequence: 99,
    })).toBe(false)
  })

  it.each(['抖音', '小红书', '快手', '视频号'])('times out stalled %s QR preparation without timing out scan/confirmation stages', platform => {
    expect(isEmbeddedPublishScanPlatform(platform)).toBe(true)
    expect(hasDesktopQrPreparationTimedOut({
      status: 'starting',
      lastProgressAtMs: 1_000,
      nowMs: 1_000 + DESKTOP_QR_PREPARE_TIMEOUT_MS,
    })).toBe(true)
    expect(hasDesktopQrPreparationTimedOut({
      status: 'starting',
      lastProgressAtMs: 2_000,
      nowMs: 1_000 + DESKTOP_QR_PREPARE_TIMEOUT_MS,
    })).toBe(false)
    expect(hasDesktopQrPreparationTimedOut({
      status: 'qr_ready',
      lastProgressAtMs: 1_000,
      nowMs: 1_000 + DESKTOP_QR_PREPARE_TIMEOUT_MS * 2,
    })).toBe(false)
    expect(hasDesktopQrPreparationTimedOut({
      status: 'pending_confirm',
      lastProgressAtMs: 1_000,
      nowMs: 1_000 + DESKTOP_QR_PREPARE_TIMEOUT_MS * 2,
    })).toBe(false)
  })

  it('does not revalidate a locally logged-in account from the server IP', () => {
    expect(shouldValidateAccountsAfterLogin(true)).toBe(false)
    expect(shouldValidateAccountsAfterLogin(false)).toBe(true)
  })

  it('resolves only downloadable desktop installers for the verification fallback', () => {
    expect(resolvePublishDesktopDownloadLinks()).toEqual([
      { label: '下载 Windows 版', url: '/downloads/desktop/windows/latest' },
    ])
    expect(resolvePublishDesktopDownloadLinks({
      desktop_download_url: '/legacy/windows.exe',
      desktop_downloads: {
        windows_x64: { available: true, url: '/desktop/windows.exe' },
        macos_arm64: { available: true, url: '/desktop/macos.dmg' },
      },
    })).toEqual([
      { label: '下载 Windows 版', url: '/desktop/windows.exe' },
      { label: '下载 Mac 版', url: '/desktop/macos.dmg' },
    ])
    expect(resolvePublishDesktopDownloadLinks({
      desktop_downloads: {
        windows_x64: { available: false, url: '/desktop/windows.exe' },
        macos_arm64: { available: false, url: '/desktop/macos.dmg' },
      },
    })).toEqual([])
  })

  it('requires server fixed-IP risk confirmation only on remote server web sessions', () => {
    expect(requiresServerIpScanConfirmation({
      capabilitiesChecked: false,
      desktopRuntimeDetected: false,
      desktopLocalQrAvailable: false,
      localHostBrowserAvailable: false,
    })).toBe(false)
    expect(requiresServerIpScanConfirmation({
      capabilitiesChecked: true,
      desktopRuntimeDetected: true,
      desktopLocalQrAvailable: true,
      localHostBrowserAvailable: false,
    })).toBe(false)
    expect(requiresServerIpScanConfirmation({
      capabilitiesChecked: true,
      desktopRuntimeDetected: false,
      desktopLocalQrAvailable: false,
      localHostBrowserAvailable: true,
    })).toBe(false)
    expect(requiresServerIpScanConfirmation({
      capabilitiesChecked: true,
      desktopRuntimeDetected: false,
      desktopLocalQrAvailable: false,
      localHostBrowserAvailable: false,
    })).toBe(true)
  })
})
