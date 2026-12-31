import { describe, expect, it } from 'vitest'

import {
  detectPreferredDownloadPlatform,
  formatInstallerSize,
  formatReleaseDate,
  resolveInstallerUrl,
} from './downloadPresentation'

describe('public desktop download presentation', () => {
  it('detects only supported desktop platforms', () => {
    expect(detectPreferredDownloadPlatform('Win32')).toBe('windows')
    expect(detectPreferredDownloadPlatform('macOS')).toBe('macos')
    expect(detectPreferredDownloadPlatform('Linux x86_64')).toBeNull()
  })

  it('formats installer sizes without exposing invalid values', () => {
    expect(formatInstallerSize(402_230_980)).toBe('384 MB')
    expect(formatInstallerSize(0)).toBe('大小待获取')
  })

  it('resolves relative download paths against the configured API origin', () => {
    expect(resolveInstallerUrl('/downloads/app.dmg', 'https://example.com:10443')).toBe(
      'https://example.com:10443/downloads/app.dmg',
    )
    expect(resolveInstallerUrl('', 'https://example.com')).toBe('')
    expect(resolveInstallerUrl('javascript:alert(1)', 'https://example.com')).toBe('')
    expect(resolveInstallerUrl('https://other.example/app.exe', 'https://example.com')).toBe('')
  })

  it('formats valid release dates and safely falls back for missing values', () => {
    expect(formatReleaseDate('')).toBe('最新稳定版')
    expect(formatReleaseDate('not-a-date')).toBe('最新稳定版')
    expect(formatReleaseDate('2026-07-23T10:00:00Z')).toContain('2026')
  })
})
