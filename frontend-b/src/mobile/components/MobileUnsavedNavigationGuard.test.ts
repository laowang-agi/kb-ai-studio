import { describe, expect, it } from 'vitest'

import {
  MOBILE_UNSAVED_LEAVE_COPY,
  shouldBlockUnsavedNavigation,
} from './MobileUnsavedNavigationGuard'

const currentLocation = {
  pathname: '/settings/templates/rewrite/template-a',
  search: '',
  hash: '',
}

describe('mobile unsaved navigation guard policy', () => {
  it('blocks dirty SPA navigation when path, query, or hash changes', () => {
    expect(shouldBlockUnsavedNavigation(true, currentLocation, {
      ...currentLocation,
      pathname: '/settings/templates',
    })).toBe(true)
    expect(shouldBlockUnsavedNavigation(true, currentLocation, {
      ...currentLocation,
      search: '?mode=compact',
    })).toBe(true)
    expect(shouldBlockUnsavedNavigation(true, currentLocation, {
      ...currentLocation,
      hash: '#preview',
    })).toBe(true)
  })

  it('allows clean navigation and same-location replacements', () => {
    expect(shouldBlockUnsavedNavigation(false, currentLocation, {
      ...currentLocation,
      pathname: '/home',
    })).toBe(false)
    expect(shouldBlockUnsavedNavigation(true, currentLocation, {
      ...currentLocation,
    })).toBe(false)
  })

  it('locks the approved leave-dialog actions', () => {
    expect(MOBILE_UNSAVED_LEAVE_COPY.title).toBe('放弃未保存的修改？')
    expect(MOBILE_UNSAVED_LEAVE_COPY.description).toBe('当前页面还有未保存的内容，离开后这些修改将丢失。')
    expect(MOBILE_UNSAVED_LEAVE_COPY.cancelLabel).toBe('继续编辑')
    expect(MOBILE_UNSAVED_LEAVE_COPY.confirmLabel).toBe('放弃修改并离开')
  })
})
