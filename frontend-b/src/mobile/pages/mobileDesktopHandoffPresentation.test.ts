import { describe, expect, it } from 'vitest'

import {
  formatMobileSessionActivity,
  mobilePublishPlatformLabel,
  mobileSessionDeviceLabel,
  presentMobileModelStatus,
  presentMobilePublishAccountStatus,
} from './mobileDesktopHandoffPresentation'

describe('mobileDesktopHandoffPresentation', () => {
  it('maps publish account states without exposing unknown internal values', () => {
    expect(presentMobilePublishAccountStatus('active').label).toBe('已绑定')
    expect(presentMobilePublishAccountStatus('authorization_expired').label).toBe('授权已过期')
    expect(presentMobilePublishAccountStatus('pending').label).toBe('未完成授权')
    expect(presentMobilePublishAccountStatus('internal_state_7').label).toBe('状态未知')
    expect(mobilePublishPlatformLabel('wechat_channels')).toBe('视频号')
  })

  it('presents the approved ready-state label and incomplete configuration state', () => {
    expect(presentMobileModelStatus({
      provider: 'deepseek',
      provider_name: 'DeepSeek',
      model: 'deepseek-v4-pro',
      configured: true,
      available: true,
      status: 'ready',
    }).label).toBe('已连接')
    expect(presentMobileModelStatus({
      provider: 'deepseek',
      provider_name: 'DeepSeek',
      model: '',
      configured: true,
      available: false,
      status: 'incomplete',
    }).label).toBe('配置不完整')
  })

  it('uses only server-provided device fields and activity timestamps', () => {
    const baseSession = {
      session_id: 'session-1',
      is_current: false,
      device_label: '',
      platform: 'Windows',
      browser: '桌面客户端',
      masked_ip: '127.0.0.*',
      created_at: '2026-07-25T09:00:00Z',
      last_seen_at: '2026-07-25T09:55:00Z',
      expires_at: '2026-08-25T09:00:00Z',
    }
    expect(mobileSessionDeviceLabel(baseSession)).toBe('Windows · 桌面客户端')
    expect(mobileSessionDeviceLabel({
      ...baseSession,
      device_label: 'iPhone',
      platform: 'iOS',
      browser: 'Safari',
    })).toBe('iPhone · Safari')
    expect(mobileSessionDeviceLabel({
      ...baseSession,
      device_label: 'Chrome',
      platform: 'Web',
      browser: 'Chrome',
    })).toBe('Chrome')
    expect(formatMobileSessionActivity(
      baseSession.last_seen_at,
      Date.parse('2026-07-25T10:00:00Z'),
    )).toBe('5 分钟前')
  })
})
