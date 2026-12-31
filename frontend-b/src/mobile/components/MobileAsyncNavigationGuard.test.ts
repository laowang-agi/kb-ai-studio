import { describe, expect, it } from 'vitest'

import { shouldBlockMobileAsyncNavigation } from './MobileAsyncNavigationGuard'

const currentLocation = {
  pathname: '/creation',
  search: '?project=demo&step=2&edit=2',
  hash: '',
}

describe('mobile async navigation guard policy', () => {
  it('holds every changed SPA location while a snapshot needs flushing', () => {
    expect(shouldBlockMobileAsyncNavigation(true, currentLocation, {
      ...currentLocation,
      search: '?project=demo&step=2',
    })).toBe(true)
    expect(shouldBlockMobileAsyncNavigation(true, currentLocation, {
      pathname: '/tasks',
      search: '',
      hash: '',
    })).toBe(true)
  })

  it('allows a clean snapshot and same-location updates', () => {
    expect(shouldBlockMobileAsyncNavigation(false, currentLocation, {
      pathname: '/home',
      search: '',
      hash: '',
    })).toBe(false)
    expect(shouldBlockMobileAsyncNavigation(true, currentLocation, {
      ...currentLocation,
    })).toBe(false)
  })
})
