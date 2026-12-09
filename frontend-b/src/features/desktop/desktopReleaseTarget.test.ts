import { describe, expect, it } from 'vitest'

import { resolveDesktopReleaseTarget } from './desktopReleaseTarget'

describe('resolveDesktopReleaseTarget', () => {
  it('maps an Apple Silicon Electron client to macOS arm64', () => {
    expect(resolveDesktopReleaseTarget({ platform: 'darwin', arch: 'arm64' })).toEqual({
      platform: 'macos',
      architecture: 'arm64',
    })
  })

  it('keeps Windows and target-less website clients on the legacy Windows x64 target', () => {
    expect(resolveDesktopReleaseTarget({ platform: 'win32', arch: 'x64' })).toEqual({
      platform: 'windows',
      architecture: 'x64',
    })
    expect(resolveDesktopReleaseTarget(null)).toEqual({
      platform: 'windows',
      architecture: 'x64',
    })
  })

  it('never offers a Windows installer to a macOS client', () => {
    expect(resolveDesktopReleaseTarget({ platform: 'darwin', arch: 'x64' })).toEqual({
      platform: 'macos',
      architecture: 'arm64',
    })
  })
})
