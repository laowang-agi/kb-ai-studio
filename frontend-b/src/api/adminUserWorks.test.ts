import { beforeEach, describe, expect, it, vi } from 'vitest'

const clientMocks = vi.hoisted(() => ({
  get: vi.fn(),
}))

vi.mock('./client', () => ({
  API_BASE_URL: 'https://kb.example.com',
  default: {
    get: clientMocks.get,
  },
}))

import {
  listAdminUserWorks,
  listAdminUserWorksUsers,
  resolveAdminUserWorkMediaUrl,
} from './adminUserWorks'

describe('admin user works requests', () => {
  beforeEach(() => {
    clientMocks.get.mockReset()
    clientMocks.get.mockResolvedValue({ items: [], total: 0, page: 1, page_size: 20, total_pages: 0 })
  })

  it('uses server-side user search and pagination without browser caching', async () => {
    await listAdminUserWorksUsers({ q: ' 张 三 ', page: 2, pageSize: 20 })

    expect(clientMocks.get).toHaveBeenCalledWith(
      '/api/admin/user-works/users?q=%E5%BC%A0+%E4%B8%89&page=2&page_size=20',
      { forceRefresh: true, cacheTtlMs: 0, silentError: true },
    )
  })

  it('queries one selected user with status, search and page filters', async () => {
    await listAdminUserWorks({
      userId: 'user/001',
      page: 3,
      pageSize: 12,
      status: 'published',
      search: ' 夏日 口播 ',
    })

    expect(clientMocks.get).toHaveBeenCalledWith(
      '/api/admin/user-works?user_id=user%2F001&page=3&page_size=12&status=published&search=%E5%A4%8F%E6%97%A5+%E5%8F%A3%E6%92%AD',
      { forceRefresh: true, cacheTtlMs: 0, silentError: true },
    )
  })

  it('only resolves administrator media paths from the dedicated endpoint', () => {
    expect(resolveAdminUserWorkMediaUrl('/api/admin/user-works/media/project-1/cover-thumbnail', 'v 2'))
      .toBe('https://kb.example.com/api/admin/user-works/media/project-1/cover-thumbnail?t=v%202')
    expect(resolveAdminUserWorkMediaUrl('/api/admin/user-works/media/project-1/final-video'))
      .toBe('https://kb.example.com/api/admin/user-works/media/project-1/final-video')
    expect(resolveAdminUserWorkMediaUrl('https://evil.example/video.mp4')).toBe('')
    expect(resolveAdminUserWorkMediaUrl('/project/demo/final-video')).toBe('')
    expect(resolveAdminUserWorkMediaUrl('/api/admin/user-works/media/../secret/final-video')).toBe('')
  })
})
