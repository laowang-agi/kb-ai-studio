import { describe, expect, it } from 'vitest'

import type { AuthUser } from '../api/auth'
import { hasAuthenticatedMobileAccount } from './mobileAccountAccess'

describe('hasAuthenticatedMobileAccount', () => {
  it('does not treat an absent user or the local workspace fallback as an online account', () => {
    expect(hasAuthenticatedMobileAccount(null)).toBe(false)
    expect(hasAuthenticatedMobileAccount({
      role: 'local',
      status: 'local',
    } as AuthUser)).toBe(false)
  })

  it('allows authenticated online accounts to load account-scoped settings', () => {
    expect(hasAuthenticatedMobileAccount({
      role: 'user',
      status: 'active',
    } as AuthUser)).toBe(true)
  })
})
