import { afterEach, describe, expect, it, vi } from 'vitest'
import type { DesktopPublishAccountLoginSnapshot } from './desktopBridge'

const STARTING_SNAPSHOT: DesktopPublishAccountLoginSnapshot = {
  sessionId: 'session-1',
  platformKey: 'douyin',
  seq: 1,
  status: 'starting',
  message: 'starting',
  qr_image_data_url: '',
  browser_visibility: 'hidden',
  can_reveal: false,
  running: true,
}

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('desktop local publish-account login bridge', () => {
  it('passes only the session and platform identity into the renderer bridge', async () => {
    const startPublishAccountLogin = vi.fn().mockResolvedValue(STARTING_SNAPSHOT)
    const storage = {
      getItem: vi.fn(() => null),
      setItem: vi.fn(),
      removeItem: vi.fn(),
      clear: vi.fn(),
      key: vi.fn(() => null),
      length: 0,
    }
    vi.stubGlobal('window', {
      location: {
        port: '8666',
        origin: 'http://localhost:8666',
        protocol: 'http:',
        hostname: 'localhost',
      },
      kbDesktop: { startPublishAccountLogin },
    })
    vi.stubGlobal('localStorage', storage)
    const { startDesktopLocalPublishAccountLogin } = await import('./desktopBridge')

    await expect(startDesktopLocalPublishAccountLogin('session-1', 'douyin'))
      .resolves.toEqual(STARTING_SNAPSHOT)
    expect(startPublishAccountLogin).toHaveBeenCalledWith({
      sessionId: 'session-1',
      platformKey: 'douyin',
    })
  })
})

describe('desktop local publish-account works bridge', () => {
  it('passes the API origin and account identity to the desktop bridge', async () => {
    const viewPublishAccountWorks = vi.fn().mockResolvedValue({
      success: true,
      message: 'opened',
    })
    const storage = {
      getItem: vi.fn(() => null),
      setItem: vi.fn(),
      removeItem: vi.fn(),
      clear: vi.fn(),
      key: vi.fn(() => null),
      length: 0,
    }
    vi.stubGlobal('window', {
      location: {
        port: '8666',
        origin: 'http://localhost:8666',
        protocol: 'http:',
        hostname: 'localhost',
      },
      kbDesktop: { viewPublishAccountWorks },
    })
    vi.stubGlobal('localStorage', storage)
    const { runDesktopViewPublishAccountWorks } = await import('./desktopBridge')

    await expect(runDesktopViewPublishAccountWorks('account-1')).resolves.toEqual({
      success: true,
      message: 'opened',
    })
    expect(viewPublishAccountWorks).toHaveBeenCalledWith({
      apiBaseUrl: expect.any(String),
      accountId: 'account-1',
    })
  })

  it('never falls back to the server when the desktop method is unavailable', async () => {
    const storage = {
      getItem: vi.fn(() => null),
      setItem: vi.fn(),
      removeItem: vi.fn(),
      clear: vi.fn(),
      key: vi.fn(() => null),
      length: 0,
    }
    vi.stubGlobal('window', {
      location: {
        port: '8666',
        origin: 'http://localhost:8666',
        protocol: 'http:',
        hostname: 'localhost',
      },
      kbDesktop: {},
    })
    vi.stubGlobal('localStorage', storage)
    const { runDesktopViewPublishAccountWorks } = await import('./desktopBridge')

    await expect(runDesktopViewPublishAccountWorks('account-1'))
      .rejects.toThrow('当前桌面版不支持在本机查看作品')
  })
})
