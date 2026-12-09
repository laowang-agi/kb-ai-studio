import { describe, expect, it } from 'vitest'

import { isStandaloneAdminPanelTab } from './adminTabPolicy'

describe('admin tab request policy', () => {
  it('keeps user works out of the global status bar and five-second polling loop', () => {
    expect(isStandaloneAdminPanelTab('user-works')).toBe(true)
  })

  it('preserves the existing independently managed panels', () => {
    expect(isStandaloneAdminPanelTab('balances')).toBe(true)
    expect(isStandaloneAdminPanelTab('safety')).toBe(true)
    expect(isStandaloneAdminPanelTab('releases')).toBe(true)
    expect(isStandaloneAdminPanelTab('overview')).toBe(false)
    expect(isStandaloneAdminPanelTab('users')).toBe(false)
  })
})
