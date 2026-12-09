import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it, vi } from 'vitest'

vi.mock('../../api/adminUserWorks', () => {
  const resolveAdminUserWorkMediaUrl = (path: string, cacheKey?: string | number | null) => {
    const base = `https://kb.example.com${path}`
    return cacheKey == null ? base : `${base}?t=${encodeURIComponent(String(cacheKey))}`
  }
  return {
    listAdminUserWorks: vi.fn(),
    listAdminUserWorksUsers: vi.fn(),
    resolveAdminUserWorkMediaUrl,
  }
})
vi.mock('../feedback/ToastContext', () => ({
  useToast: () => ({ showError: vi.fn(), showSuccess: vi.fn(), showInfo: vi.fn() }),
}))
vi.mock('../feedback/ModalPortal', () => ({
  default: ({ children }: { children: React.ReactNode }) => children,
}))

import type {
  AdminUserWork,
  AdminUserWorksPage,
  AdminUserWorksUserPage,
  AdminUserWorkStatus,
} from '../../api/adminUserWorks'
import {
  AdminUserWorksPanelView,
  chooseSelectedUserId,
  isPreviewItemVisible,
  progressPercent,
  stepLabel,
} from './AdminUserWorksPanel'

const usersPage: AdminUserWorksUserPage = {
  items: [
    {
      id: 'user-1',
      username: '测试用户',
      role: 'user',
      status: 'active',
      created_at: '2026-08-01T09:00:00Z',
      last_login_at: '2026-08-11T09:00:00Z',
      work_count: 3,
      is_legacy: false,
    },
    {
      id: 'default_user',
      username: '本地历史数据',
      role: 'user',
      status: 'active',
      created_at: '',
      last_login_at: '',
      work_count: 2,
      is_legacy: true,
    },
  ],
  total: 2,
  page: 1,
  page_size: 20,
  total_pages: 1,
}

const work: AdminUserWork = {
  project_id: 'project-1',
  project_name: 'project_alpha',
  created_at: '2026-08-10T09:00:00Z',
  updated_at: '2026-08-11T09:30:00Z',
  completed_steps: 7,
  total_steps: 8,
  status_label: '待发布',
  current_step: 8,
  project_status: 'active',
  batch_running: false,
  step_statuses: {},
  has_cover: true,
  has_final_video: true,
  final_video_duration_seconds: 65,
  publish_title: '一分钟口播测试',
  publish_tags: ['测试'],
  cover_thumbnail_url: '/api/admin/user-works/media/project-1/cover-thumbnail',
  final_video_url: '/api/admin/user-works/media/project-1/final-video',
}

const worksPage: AdminUserWorksPage = {
  user: { id: 'user-1', username: '测试用户', role: 'user', status: 'active', is_legacy: false },
  items: [work],
  total: 1,
  page: 1,
  page_size: 12,
  total_pages: 1,
  counts: { all: 3, published: 1, unpublished: 2 },
}

function render(options: {
  users?: AdminUserWorksUserPage | null
  works?: AdminUserWorksPage | null
  selectedUserId?: string
  status?: AdminUserWorkStatus
  usersLoading?: boolean
  worksLoading?: boolean
  usersError?: string
  worksError?: string
  previewItem?: AdminUserWork | null
} = {}) {
  return renderToStaticMarkup(
    <AdminUserWorksPanelView
      usersPage={options.users === undefined ? usersPage : options.users}
      usersLoading={options.usersLoading ?? false}
      usersError={options.usersError ?? ''}
      userQueryInput=""
      selectedUserId={options.selectedUserId ?? 'user-1'}
      worksPage={options.works === undefined ? worksPage : options.works}
      worksLoading={options.worksLoading ?? false}
      worksError={options.worksError ?? ''}
      workQueryInput=""
      workQuery=""
      workStatus={options.status ?? 'all'}
      previewItem={options.previewItem ?? null}
      onUserQueryInputChange={vi.fn()}
      onUserSearch={vi.fn()}
      onUserPageChange={vi.fn()}
      onSelectUser={vi.fn()}
      onWorkQueryInputChange={vi.fn()}
      onWorkSearch={vi.fn()}
      onWorkStatusChange={vi.fn()}
      onWorkPageChange={vi.fn()}
      onPreview={vi.fn()}
      onClosePreview={vi.fn()}
      onRefresh={vi.fn()}
      onRetryUsers={vi.fn()}
      onRetryWorks={vi.fn()}
    />,
  )
}

describe('AdminUserWorksPanelView', () => {
  it('shows a selected user and minimum read-only work metadata', () => {
    const html = render()

    expect(html).toContain('用户作品')
    expect(html).toContain('只读查看')
    expect(html).toContain('测试用户 的作品')
    expect(html).toContain('一分钟口播测试')
    expect(html).toContain('project_alpha')
    expect(html).toContain('待发布')
    expect(html).toContain('第 8/8 步')
    expect(html).toContain('88%')
    expect(html).toContain('01:05')
    expect(html).toContain('/api/admin/user-works/media/project-1/cover-thumbnail')
    expect(html).toContain('查看作品')
    expect(html).not.toMatch(/>\s*(?:编辑|删除|导出)作品\s*</)
  })

  it('marks legacy local data and renders server pagination controls', () => {
    const html = render()

    expect(html).toContain('本地历史')
    expect(html).toContain('共 2 个账号')
    expect(html).toContain('aria-label="上一页"')
    expect(html).toContain('aria-label="下一页"')
  })

  it('shows explicit loading, error and empty states', () => {
    expect(render({ works: null, worksLoading: true })).toContain('正在读取用户作品')
    expect(render({ works: null, worksError: '服务暂不可用' })).toContain('作品列表加载失败')
    expect(render({ works: { ...worksPage, items: [], total: 0 } })).toContain('这个用户还没有作品')
    expect(render({ users: { ...usersPage, items: [], total: 0 }, selectedUserId: '', works: null })).toContain('没有匹配用户')
  })

  it('does not render a stale preview after the selected user changes', () => {
    const otherWork: AdminUserWork = {
      ...work,
      project_id: 'project-2',
      project_name: 'project_beta',
      publish_title: 'B 用户作品',
    }
    const otherPage: AdminUserWorksPage = {
      ...worksPage,
      user: { ...worksPage.user, id: 'user-2', username: '用户 B' },
      items: [otherWork],
    }

    const html = render({
      selectedUserId: 'user-2',
      works: otherPage,
      previewItem: work,
    })

    expect(html).toContain('B 用户作品')
    expect(html).not.toContain('管理员只读预览')
  })
})

describe('admin user works presentation helpers', () => {
  it('moves selection to the first visible user after a search or page change', () => {
    expect(chooseSelectedUserId('old-user', [{ id: 'new-user' }, { id: 'user-2' }])).toBe('new-user')
    expect(chooseSelectedUserId('user-2', [{ id: 'new-user' }, { id: 'user-2' }])).toBe('user-2')
    expect(chooseSelectedUserId('old-user', [])).toBe('')
  })

  it('keeps progress and step labels bounded', () => {
    expect(progressPercent(7, 8)).toBe(88)
    expect(progressPercent(12, 8)).toBe(100)
    expect(stepLabel(8, 8, 8)).toBe('已完成 8/8 步')
    expect(stepLabel(99, 2, 8)).toBe('第 8/8 步')
  })

  it('only allows previews that belong to the visible user page', () => {
    expect(isPreviewItemVisible(work, worksPage)).toBe(true)
    expect(isPreviewItemVisible({ ...work, project_id: 'project-other' }, worksPage)).toBe(false)
    expect(isPreviewItemVisible(work, null)).toBe(false)
    expect(isPreviewItemVisible(null, worksPage)).toBe(false)
  })
})
