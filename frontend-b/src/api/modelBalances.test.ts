import { beforeEach, describe, expect, it, vi } from 'vitest'

const clientMocks = vi.hoisted(() => ({
  get: vi.fn(),
}))

vi.mock('./client', () => ({
  default: {
    get: clientMocks.get,
  },
}))

import { getAdminModelBalances } from './modelBalances'

describe('admin model balance requests', () => {
  beforeEach(() => {
    clientMocks.get.mockReset()
    clientMocks.get.mockResolvedValue({ checked_at: '', cached: false, providers: [] })
  })

  it('uses the cached platform result on initial entry without browser-side caching', async () => {
    await getAdminModelBalances()

    expect(clientMocks.get).toHaveBeenCalledWith(
      '/api/admin/model-balances?force_refresh=false',
      { forceRefresh: true, cacheTtlMs: 0, silentError: true },
    )
  })

  it('asks the backend to bypass its balance cache after a manual refresh', async () => {
    await getAdminModelBalances(true)

    expect(clientMocks.get).toHaveBeenCalledWith(
      '/api/admin/model-balances?force_refresh=true',
      { forceRefresh: true, cacheTtlMs: 0, silentError: true },
    )
  })
})
