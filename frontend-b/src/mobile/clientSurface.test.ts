import { describe, expect, it } from 'vitest'

import { detectClientSurface, mobilePublishPolicy } from './clientSurface'

describe('detectClientSurface', () => {
  it('prefers an explicit desktop bridge', () => {
    expect(detectClientSurface({
      desktopBridgeAvailable: true,
      userAgentDataMobile: true,
      coarsePointer: true,
      finePointer: false,
      mobileUserAgent: true,
    })).toBe('desktop_app')
  })

  it('treats mobile or coarse input as mobile web', () => {
    expect(detectClientSurface({
      desktopBridgeAvailable: false,
      userAgentDataMobile: true,
      coarsePointer: false,
      finePointer: true,
      mobileUserAgent: false,
    })).toBe('mobile_web')
    expect(detectClientSurface({
      desktopBridgeAvailable: false,
      userAgentDataMobile: false,
      coarsePointer: true,
      finePointer: true,
      mobileUserAgent: false,
    })).toBe('mobile_web')
  })

  it('requires explicit non-mobile and fine pointer for desktop web', () => {
    expect(detectClientSurface({
      desktopBridgeAvailable: false,
      userAgentDataMobile: false,
      coarsePointer: false,
      finePointer: true,
      mobileUserAgent: false,
    })).toBe('desktop_web')
  })

  it('fails closed to mobile web when signals are ambiguous', () => {
    expect(detectClientSurface({
      desktopBridgeAvailable: false,
      userAgentDataMobile: undefined,
      coarsePointer: false,
      finePointer: false,
      mobileUserAgent: false,
    })).toBe('mobile_web')
  })

  it('keeps every mutating mobile publish capability disabled', () => {
    expect(mobilePublishPolicy).toEqual({
      readAccountStatus: true,
      authorizeAccount: false,
      verifyAccount: false,
      readPlatformWorks: false,
      autoPublish: false,
      editAccountCredentials: false,
    })
  })
})
