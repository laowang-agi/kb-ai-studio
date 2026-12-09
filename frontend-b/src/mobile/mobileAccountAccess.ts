import type { AuthUser } from '../api/auth'

export function hasAuthenticatedMobileAccount(
  user: AuthUser | null | undefined,
) {
  return Boolean(
    user
    && user.role !== 'local'
    && user.status !== 'local',
  )
}
