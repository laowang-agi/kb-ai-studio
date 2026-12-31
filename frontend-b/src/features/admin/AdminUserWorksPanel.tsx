import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent } from 'react'
import {
  ChevronLeft,
  ChevronRight,
  Clock3,
  ExternalLink,
  Film,
  FolderOpen,
  ImageOff,
  Loader2,
  Play,
  RefreshCw,
  Search,
  ShieldCheck,
  Users,
  X,
} from 'lucide-react'

import {
  listAdminUserWorks,
  listAdminUserWorksUsers,
  resolveAdminUserWorkMediaUrl,
  type AdminUserWork,
  type AdminUserWorksPage,
  type AdminUserWorksUserPage,
  type AdminUserWorkStatus,
} from '../../api/adminUserWorks'
import ModalPortal from '../feedback/ModalPortal'
import { useToast } from '../feedback/ToastContext'

const USER_PAGE_SIZE = 20
const WORK_PAGE_SIZE = 12

type AdminUserWorksPanelProps = {
  initialUserId?: string
  initialUsername?: string
}

export default function AdminUserWorksPanel({ initialUserId = '', initialUsername = '' }: AdminUserWorksPanelProps) {
  const toast = useToast()
  const [usersPage, setUsersPage] = useState<AdminUserWorksUserPage | null>(null)
  const [usersLoading, setUsersLoading] = useState(true)
  const [usersError, setUsersError] = useState('')
  const [userPageNumber, setUserPageNumber] = useState(1)
  const [userQueryInput, setUserQueryInput] = useState(initialUsername)
  const [userQuery, setUserQuery] = useState(initialUsername)
  const [selectedUserId, setSelectedUserId] = useState(initialUserId)

  const [worksPage, setWorksPage] = useState<AdminUserWorksPage | null>(null)
  const [worksLoading, setWorksLoading] = useState(Boolean(initialUserId))
  const [worksError, setWorksError] = useState('')
  const [workPageNumber, setWorkPageNumber] = useState(1)
  const [workStatus, setWorkStatus] = useState<AdminUserWorkStatus>('all')
  const [workQueryInput, setWorkQueryInput] = useState('')
  const [workQuery, setWorkQuery] = useState('')
  const [refreshVersion, setRefreshVersion] = useState(0)
  const [previewItem, setPreviewItem] = useState<AdminUserWork | null>(null)
  const usersRequestIdRef = useRef(0)
  const worksRequestIdRef = useRef(0)
  const previewUserIdRef = useRef(selectedUserId)
  const selectedUserIdRef = useRef(initialUserId)

  const switchSelectedUser = useCallback((userId: string) => {
    if (selectedUserIdRef.current === userId) return
    selectedUserIdRef.current = userId
    setSelectedUserId(userId)
    setWorkPageNumber(1)
    setWorkStatus('all')
    setWorkQueryInput('')
    setWorkQuery('')
    setWorksPage(null)
    setPreviewItem(null)
  }, [])

  const loadUsers = useCallback(async () => {
    const requestId = ++usersRequestIdRef.current
    setUsersLoading(true)
    setUsersError('')
    try {
      const nextPage = await listAdminUserWorksUsers({
        q: userQuery,
        page: userPageNumber,
        pageSize: USER_PAGE_SIZE,
      })
      if (requestId !== usersRequestIdRef.current) return
      setUsersPage(nextPage)
      switchSelectedUser(chooseSelectedUserId(selectedUserIdRef.current, nextPage.items))
    } catch (error) {
      if (requestId !== usersRequestIdRef.current) return
      const message = error instanceof Error ? error.message : '用户列表加载失败'
      setUsersError(message)
      toast.showError(message)
    } finally {
      if (requestId === usersRequestIdRef.current) setUsersLoading(false)
    }
  }, [switchSelectedUser, toast, userPageNumber, userQuery])

  const loadWorks = useCallback(async () => {
    if (!selectedUserId) {
      setWorksPage(null)
      setWorksError('')
      setWorksLoading(false)
      return
    }
    const requestId = ++worksRequestIdRef.current
    setWorksLoading(true)
    setWorksError('')
    try {
      const nextPage = await listAdminUserWorks({
        userId: selectedUserId,
        page: workPageNumber,
        pageSize: WORK_PAGE_SIZE,
        status: workStatus,
        search: workQuery,
      })
      if (requestId !== worksRequestIdRef.current) return
      setWorksPage(nextPage)
    } catch (error) {
      if (requestId !== worksRequestIdRef.current) return
      const message = error instanceof Error ? error.message : '作品列表加载失败'
      setWorksError(message)
      toast.showError(message)
    } finally {
      if (requestId === worksRequestIdRef.current) setWorksLoading(false)
    }
  }, [selectedUserId, toast, workPageNumber, workQuery, workStatus])

  useEffect(() => {
    loadUsers().catch(() => undefined)
    return () => {
      usersRequestIdRef.current += 1
    }
  }, [loadUsers, refreshVersion])

  useEffect(() => {
    loadWorks().catch(() => undefined)
    return () => {
      worksRequestIdRef.current += 1
    }
  }, [loadWorks, refreshVersion])

  useEffect(() => {
    if (previewUserIdRef.current !== selectedUserId) {
      setPreviewItem(null)
      previewUserIdRef.current = selectedUserId
    }
  }, [selectedUserId])

  const selectUser = (userId: string) => {
    switchSelectedUser(userId)
  }

  const submitUserSearch = (event: FormEvent) => {
    event.preventDefault()
    switchSelectedUser('')
    setUserPageNumber(1)
    setUserQuery(userQueryInput.trim())
  }

  const submitWorkSearch = (event: FormEvent) => {
    event.preventDefault()
    setWorkPageNumber(1)
    setWorkQuery(workQueryInput.trim())
    setWorksPage(null)
  }

  return (
    <AdminUserWorksPanelView
      usersPage={usersPage}
      usersLoading={usersLoading}
      usersError={usersError}
      userQueryInput={userQueryInput}
      selectedUserId={selectedUserId}
      worksPage={worksPage}
      worksLoading={worksLoading}
      worksError={worksError}
      workQueryInput={workQueryInput}
      workQuery={workQuery}
      workStatus={workStatus}
      previewItem={previewItem}
      onUserQueryInputChange={setUserQueryInput}
      onUserSearch={submitUserSearch}
      onUserPageChange={(page) => {
        switchSelectedUser('')
        setUserPageNumber(page)
      }}
      onSelectUser={selectUser}
      onWorkQueryInputChange={setWorkQueryInput}
      onWorkSearch={submitWorkSearch}
      onWorkStatusChange={(status) => {
        setWorkPageNumber(1)
        setWorkStatus(status)
        setWorksPage(null)
      }}
      onWorkPageChange={setWorkPageNumber}
      onPreview={setPreviewItem}
      onClosePreview={() => setPreviewItem(null)}
      onRefresh={() => setRefreshVersion((value) => value + 1)}
      onRetryUsers={() => loadUsers().catch(() => undefined)}
      onRetryWorks={() => loadWorks().catch(() => undefined)}
    />
  )
}

type AdminUserWorksPanelViewProps = {
  usersPage: AdminUserWorksUserPage | null
  usersLoading: boolean
  usersError: string
  userQueryInput: string
  selectedUserId: string
  worksPage: AdminUserWorksPage | null
  worksLoading: boolean
  worksError: string
  workQueryInput: string
  workQuery: string
  workStatus: AdminUserWorkStatus
  previewItem: AdminUserWork | null
  onUserQueryInputChange: (value: string) => void
  onUserSearch: (event: FormEvent) => void
  onUserPageChange: (page: number) => void
  onSelectUser: (userId: string) => void
  onWorkQueryInputChange: (value: string) => void
  onWorkSearch: (event: FormEvent) => void
  onWorkStatusChange: (status: AdminUserWorkStatus) => void
  onWorkPageChange: (page: number) => void
  onPreview: (item: AdminUserWork) => void
  onClosePreview: () => void
  onRefresh: () => void
  onRetryUsers: () => void
  onRetryWorks: () => void
}

export function AdminUserWorksPanelView({
  usersPage,
  usersLoading,
  usersError,
  userQueryInput,
  selectedUserId,
  worksPage,
  worksLoading,
  worksError,
  workQueryInput,
  workQuery,
  workStatus,
  previewItem,
  onUserQueryInputChange,
  onUserSearch,
  onUserPageChange,
  onSelectUser,
  onWorkQueryInputChange,
  onWorkSearch,
  onWorkStatusChange,
  onWorkPageChange,
  onPreview,
  onClosePreview,
  onRefresh,
  onRetryUsers,
  onRetryWorks,
}: AdminUserWorksPanelViewProps) {
  const visibleWorksPage = worksPage?.user.id === selectedUserId ? worksPage : null
  const selectedUser = useMemo(() => {
    if (visibleWorksPage?.user.id === selectedUserId) return visibleWorksPage.user
    return usersPage?.items.find((user) => user.id === selectedUserId) || null
  }, [selectedUserId, usersPage, visibleWorksPage])

  return (
    <section className="flex min-h-0 flex-1 flex-col overflow-hidden rounded-2xl border border-slate-200 bg-white">
      <header className="flex flex-wrap items-start justify-between gap-4 border-b border-slate-100 px-5 py-4 sm:px-6 sm:py-5">
        <div className="flex min-w-0 items-start gap-3">
          <span className="mt-0.5 inline-flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-violet-50 text-violet-600">
            <FolderOpen size={20} />
          </span>
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <h2 className="text-lg font-bold text-slate-950">用户作品</h2>
              <span className="inline-flex items-center gap-1 rounded-full bg-emerald-50 px-2 py-1 text-[11px] font-semibold text-emerald-700">
                <ShieldCheck size={12} /> 只读查看
              </span>
            </div>
            <p className="mt-1 text-xs leading-5 text-slate-500">选择账号查看其服务端作品，不会修改或删除用户数据。</p>
          </div>
        </div>
        <button
          type="button"
          onClick={onRefresh}
          disabled={usersLoading || worksLoading}
          className="inline-flex h-9 items-center gap-2 rounded-xl border border-slate-200 bg-white px-3 text-xs font-semibold text-slate-700 transition hover:border-violet-200 hover:bg-violet-50 hover:text-violet-700 disabled:cursor-not-allowed disabled:opacity-50"
        >
          <RefreshCw size={14} className={usersLoading || worksLoading ? 'animate-spin' : ''} />
          刷新数据
        </button>
      </header>

      <div className="grid min-h-0 flex-1 lg:grid-cols-[280px_minmax(0,1fr)]">
        <UserSelectorRail
          response={usersPage}
          loading={usersLoading}
          error={usersError}
          query={userQueryInput}
          selectedUserId={selectedUserId}
          onQueryChange={onUserQueryInputChange}
          onSubmit={onUserSearch}
          onSelect={onSelectUser}
          onPageChange={onUserPageChange}
          onRetry={onRetryUsers}
        />

        <div className="flex min-h-0 flex-col border-t border-slate-200 lg:border-l lg:border-t-0">
          {selectedUserId ? (
            <>
              <WorksToolbar
                username={selectedUser?.username || '所选用户'}
                response={visibleWorksPage}
                status={workStatus}
                query={workQueryInput}
                onStatusChange={onWorkStatusChange}
                onQueryChange={onWorkQueryInputChange}
                onSubmit={onWorkSearch}
              />
              <div className="custom-scrollbar min-h-0 flex-1 overflow-auto px-4 py-4 sm:px-5">
                {worksLoading && !visibleWorksPage ? (
                  <LoadingState label="正在读取用户作品" />
                ) : worksError && !visibleWorksPage ? (
                  <ErrorState title="作品列表加载失败" detail={worksError} onRetry={onRetryWorks} />
                ) : visibleWorksPage?.items.length ? (
                  <div className={`space-y-3 transition-opacity ${worksLoading ? 'pointer-events-none opacity-55' : 'opacity-100'}`}>
                    {visibleWorksPage.items.map((item) => (
                      <AdminWorkRow
                        key={item.project_id}
                        item={item}
                        onPreview={() => onPreview(item)}
                      />
                    ))}
                  </div>
                ) : (
                  <EmptyWorksState status={workStatus} hasSearch={Boolean(workQuery.trim())} />
                )}
              </div>
              {visibleWorksPage ? (
                <PaginationBar
                  page={visibleWorksPage.page}
                  totalPages={visibleWorksPage.total_pages}
                  total={visibleWorksPage.total}
                  label="个作品"
                  disabled={worksLoading}
                  onPageChange={onWorkPageChange}
                />
              ) : null}
            </>
          ) : (
            <div className="flex min-h-[360px] flex-1 items-center justify-center px-5 text-center">
              <div>
                <Users className="mx-auto text-slate-300" size={34} />
                <h3 className="mt-3 text-sm font-semibold text-slate-900">请先选择一个用户</h3>
                <p className="mt-1 text-xs leading-5 text-slate-500">用户选中后，这里会显示该账号的作品列表。</p>
              </div>
            </div>
          )}
        </div>
      </div>

      {selectedUserId && isPreviewItemVisible(previewItem, visibleWorksPage) ? (
        <AdminWorkPreviewDialog
          username={selectedUser?.username || '所选用户'}
          item={previewItem!}
          onClose={onClosePreview}
        />
      ) : null}
    </section>
  )
}

function UserSelectorRail({
  response,
  loading,
  error,
  query,
  selectedUserId,
  onQueryChange,
  onSubmit,
  onSelect,
  onPageChange,
  onRetry,
}: {
  response: AdminUserWorksUserPage | null
  loading: boolean
  error: string
  query: string
  selectedUserId: string
  onQueryChange: (value: string) => void
  onSubmit: (event: FormEvent) => void
  onSelect: (userId: string) => void
  onPageChange: (page: number) => void
  onRetry: () => void
}) {
  return (
    <aside className="flex min-h-0 flex-col bg-slate-50/55">
      <div className="border-b border-slate-200 px-4 py-4">
        <div className="mb-3 flex items-center justify-between gap-2">
          <h3 className="text-sm font-bold text-slate-900">选择用户</h3>
          <span className="text-[11px] font-medium text-slate-400">{response ? `${response.total} 个账号` : ''}</span>
        </div>
        <form onSubmit={onSubmit} className="relative">
          <Search className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-slate-400" size={15} />
          <input
            value={query}
            onChange={(event) => onQueryChange(event.target.value)}
            placeholder="搜索账号或用户 ID"
            aria-label="搜索用户"
            className="h-10 w-full rounded-xl border border-slate-200 bg-white pl-9 pr-12 text-sm text-slate-900 outline-none transition placeholder:text-slate-400 focus:border-violet-400 focus:ring-2 focus:ring-violet-500/15"
          />
          <button
            type="submit"
            className="absolute right-1.5 top-1/2 h-7 -translate-y-1/2 rounded-lg px-2 text-[11px] font-semibold text-violet-700 transition hover:bg-violet-50"
          >
            查询
          </button>
        </form>
      </div>

      <div className="custom-scrollbar min-h-[160px] flex-1 overflow-auto p-2 lg:min-h-0">
        {loading && !response ? (
          <LoadingState label="正在加载用户" compact />
        ) : error && !response ? (
          <ErrorState title="用户加载失败" detail={error} onRetry={onRetry} compact />
        ) : response?.items.length ? (
          <div className={`space-y-1 transition-opacity ${loading ? 'pointer-events-none opacity-55' : 'opacity-100'}`}>
            {response.items.map((user) => {
              const selected = user.id === selectedUserId
              return (
                <button
                  key={user.id}
                  type="button"
                  aria-pressed={selected}
                  onClick={() => onSelect(user.id)}
                  className={`flex w-full items-center gap-3 rounded-xl px-3 py-2.5 text-left transition ${selected ? 'bg-violet-600 text-white shadow-sm' : 'text-slate-700 hover:bg-white hover:text-slate-950'}`}
                >
                  <span className={`flex h-9 w-9 shrink-0 items-center justify-center rounded-full text-sm font-bold ${selected ? 'bg-white/15 text-white' : 'bg-violet-100 text-violet-700'}`}>
                    {user.username.trim().charAt(0).toUpperCase() || '用'}
                  </span>
                  <span className="min-w-0 flex-1">
                    <span className="flex min-w-0 items-center gap-1.5">
                      <span className="min-w-0 truncate text-sm font-semibold">{user.username}</span>
                      {user.is_legacy ? <span className={`shrink-0 rounded px-1 py-0.5 text-[9px] font-semibold ${selected ? 'bg-white/15 text-white/80' : 'bg-amber-50 text-amber-700'}`}>本地历史</span> : null}
                    </span>
                    <span className={`mt-0.5 block truncate font-mono text-[10px] ${selected ? 'text-white/60' : 'text-slate-400'}`}>{user.id}</span>
                  </span>
                  <span className={`shrink-0 text-[11px] font-semibold ${selected ? 'text-white/75' : 'text-slate-500'}`}>{user.work_count}</span>
                </button>
              )
            })}
          </div>
        ) : (
          <div className="flex min-h-[150px] items-center justify-center px-4 text-center">
            <div>
              <Users className="mx-auto text-slate-300" size={27} />
              <div className="mt-2 text-xs font-semibold text-slate-700">没有匹配用户</div>
              <div className="mt-1 text-[11px] text-slate-400">换个账号或用户 ID 试试</div>
            </div>
          </div>
        )}
      </div>

      {response ? (
        <PaginationBar
          page={response.page}
          totalPages={response.total_pages}
          total={response.total}
          compact
          disabled={loading}
          onPageChange={onPageChange}
        />
      ) : null}
    </aside>
  )
}

function WorksToolbar({
  username,
  response,
  status,
  query,
  onStatusChange,
  onQueryChange,
  onSubmit,
}: {
  username: string
  response: AdminUserWorksPage | null
  status: AdminUserWorkStatus
  query: string
  onStatusChange: (status: AdminUserWorkStatus) => void
  onQueryChange: (value: string) => void
  onSubmit: (event: FormEvent) => void
}) {
  const counts = response?.counts || { all: 0, published: 0, unpublished: 0 }
  const filters: Array<{ key: AdminUserWorkStatus; label: string; count: number }> = [
    { key: 'all', label: '全部', count: counts.all },
    { key: 'unpublished', label: '未发布', count: counts.unpublished },
    { key: 'published', label: '已发布', count: counts.published },
  ]

  return (
    <div className="border-b border-slate-200 px-4 py-4 sm:px-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <div className="truncate text-base font-bold text-slate-950">{username} 的作品</div>
          <p className="mt-1 text-xs text-slate-500">共 {counts.all} 个作品，仅展示服务端已归属该账号的数据。</p>
        </div>
        <form onSubmit={onSubmit} className="relative w-full sm:w-64">
          <Search className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-slate-400" size={15} />
          <input
            value={query}
            onChange={(event) => onQueryChange(event.target.value)}
            placeholder="搜索标题或项目名"
            aria-label="搜索作品"
            className="h-9 w-full rounded-xl border border-slate-200 bg-white pl-9 pr-12 text-xs text-slate-900 outline-none transition placeholder:text-slate-400 focus:border-violet-400 focus:ring-2 focus:ring-violet-500/15"
          />
          <button type="submit" className="absolute right-1 top-1/2 h-7 -translate-y-1/2 rounded-lg px-2 text-[11px] font-semibold text-violet-700 hover:bg-violet-50">
            查询
          </button>
        </form>
      </div>
      <div className="mt-4 flex gap-1 overflow-x-auto rounded-xl bg-slate-100 p-1" aria-label="作品状态筛选">
        {filters.map((filter) => (
          <button
            key={filter.key}
            type="button"
            aria-pressed={status === filter.key}
            onClick={() => onStatusChange(filter.key)}
            className={`min-w-[84px] flex-1 rounded-lg px-3 py-2 text-xs font-semibold transition ${status === filter.key ? 'bg-white text-violet-700 shadow-sm' : 'text-slate-500 hover:text-slate-800'}`}
          >
            {filter.label} <span className="ml-1 text-[10px] opacity-70">{filter.count}</span>
          </button>
        ))}
      </div>
    </div>
  )
}

function AdminWorkRow({ item, onPreview }: { item: AdminUserWork; onPreview: () => void }) {
  const [coverFailed, setCoverFailed] = useState(false)
  const progress = progressPercent(item.completed_steps, item.total_steps)
  const coverUrl = resolveAdminUserWorkMediaUrl(item.cover_thumbnail_url, item.updated_at || item.created_at)

  useEffect(() => setCoverFailed(false), [coverUrl])

  return (
    <article className="group grid gap-4 rounded-2xl border border-slate-200 bg-white p-3 transition hover:border-violet-200 hover:shadow-sm sm:grid-cols-[84px_minmax(0,1fr)] xl:grid-cols-[84px_minmax(0,1fr)_190px]">
      <button
        type="button"
        onClick={onPreview}
        aria-label={`预览作品：${item.publish_title || item.project_name}`}
        className="relative aspect-[3/4] w-[84px] overflow-hidden rounded-xl bg-slate-100 text-slate-400 focus:outline-none focus-visible:ring-2 focus-visible:ring-violet-500"
      >
        {item.has_cover && coverUrl && !coverFailed ? (
          <img src={coverUrl} alt="" className="h-full w-full object-cover" onError={() => setCoverFailed(true)} />
        ) : (
          <span className="flex h-full w-full items-center justify-center bg-gradient-to-br from-slate-100 to-violet-100"><ImageOff size={22} /></span>
        )}
        {item.has_final_video ? (
          <span className="absolute inset-0 flex items-center justify-center bg-slate-950/0 transition group-hover:bg-slate-950/20">
            <span className="flex h-8 w-8 items-center justify-center rounded-full bg-white/90 text-violet-700 shadow"><Play size={13} fill="currentColor" /></span>
          </span>
        ) : null}
      </button>

      <div className="min-w-0 self-center">
        <div className="flex flex-wrap items-center gap-2">
          <h3 className="min-w-0 truncate text-sm font-bold text-slate-950">{item.publish_title || item.project_name}</h3>
          <WorkStatusPill label={item.status_label} running={Boolean(item.batch_running)} />
        </div>
        {item.publish_title ? <p className="mt-1 truncate font-mono text-[11px] text-slate-400">{item.project_name}</p> : null}
        <div className="mt-3 flex flex-wrap items-center gap-x-4 gap-y-1.5 text-[11px] text-slate-500">
          <span>{stepLabel(item.current_step, item.completed_steps, item.total_steps)}</span>
          {item.has_final_video ? <span>{formatDuration(item.final_video_duration_seconds) || '已有成片'}</span> : <span>暂无成片</span>}
          <span className="inline-flex items-center gap-1"><Clock3 size={12} />{formatDateTime(item.updated_at || item.created_at)}</span>
        </div>
        <div className="mt-3 flex items-center gap-2">
          <div className="h-1.5 min-w-0 flex-1 overflow-hidden rounded-full bg-slate-100">
            <div className="h-full rounded-full bg-violet-500" style={{ width: `${progress}%` }} />
          </div>
          <span className="shrink-0 font-mono text-[10px] font-semibold text-slate-500">{progress}%</span>
        </div>
      </div>

      <div className="flex items-center justify-between gap-3 border-t border-slate-100 pt-3 sm:col-span-2 xl:col-span-1 xl:flex-col xl:items-end xl:justify-center xl:border-l xl:border-t-0 xl:pl-4 xl:pt-0">
        <div className="text-[11px] text-slate-400">创建 {formatDateTime(item.created_at)}</div>
        <button
          type="button"
          onClick={onPreview}
          className="inline-flex h-9 shrink-0 items-center gap-2 rounded-xl bg-violet-600 px-4 text-xs font-semibold text-white transition hover:bg-violet-700"
        >
          <Play size={13} /> 查看作品
        </button>
      </div>
    </article>
  )
}

function AdminWorkPreviewDialog({
  username,
  item,
  onClose,
}: {
  username: string
  item: AdminUserWork
  onClose: () => void
}) {
  const [mediaFailed, setMediaFailed] = useState(false)
  const videoUrl = resolveAdminUserWorkMediaUrl(item.final_video_url)
  const coverUrl = resolveAdminUserWorkMediaUrl(item.cover_thumbnail_url, item.updated_at || item.created_at)
  const progress = progressPercent(item.completed_steps, item.total_steps)

  return (
    <ModalPortal>
      <div className="fixed inset-0 z-[130] flex items-center justify-center bg-slate-950/55 p-3 backdrop-blur-sm sm:p-6" onClick={onClose}>
        <div
          role="dialog"
          aria-modal="true"
          aria-label={`查看作品：${item.publish_title || item.project_name}`}
          className="flex max-h-[92vh] w-full max-w-5xl flex-col overflow-hidden rounded-2xl border border-white/15 bg-white shadow-[0_30px_90px_rgba(15,23,42,0.36)] lg:flex-row"
          onClick={(event) => event.stopPropagation()}
        >
          <section className="flex min-h-[300px] min-w-0 flex-1 items-center justify-center bg-slate-950 p-4 sm:min-h-[420px] sm:p-6">
            {item.has_final_video && videoUrl && !mediaFailed ? (
              <video
                src={videoUrl}
                poster={item.has_cover && coverUrl ? coverUrl : undefined}
                controls
                preload="metadata"
                onError={() => setMediaFailed(true)}
                className="max-h-[74vh] max-w-full rounded-xl object-contain"
              />
            ) : item.has_cover && coverUrl && !mediaFailed ? (
              <img src={coverUrl} alt="作品封面" onError={() => setMediaFailed(true)} className="max-h-[70vh] max-w-full rounded-xl object-contain" />
            ) : (
              <div className="px-6 text-center text-white/55">
                <Film className="mx-auto" size={36} />
                <div className="mt-3 text-sm font-semibold">当前作品没有可预览的成片</div>
                <div className="mt-1 text-xs text-white/35">仍可在右侧查看制作状态和时间。</div>
              </div>
            )}
          </section>

          <aside className="custom-scrollbar flex w-full shrink-0 flex-col overflow-y-auto border-t border-slate-200 bg-white lg:w-[360px] lg:border-l lg:border-t-0">
            <div className="flex items-start justify-between gap-4 border-b border-slate-100 px-5 py-4">
              <div>
                <span className="inline-flex items-center gap-1 rounded-full bg-emerald-50 px-2 py-1 text-[11px] font-semibold text-emerald-700"><ShieldCheck size={11} />管理员只读预览</span>
                <p className="mt-2 text-xs text-slate-500">账号：{username}</p>
              </div>
              <button type="button" onClick={onClose} aria-label="关闭作品预览" className="flex h-8 w-8 items-center justify-center rounded-lg text-slate-400 transition hover:bg-slate-100 hover:text-slate-800"><X size={17} /></button>
            </div>
            <div className="space-y-5 px-5 py-5">
              <div>
                <WorkStatusPill label={item.status_label} running={Boolean(item.batch_running)} />
                <h3 className="mt-3 break-words text-xl font-bold leading-snug text-slate-950">{item.publish_title || item.project_name}</h3>
                {item.publish_title ? <p className="mt-1 break-all font-mono text-[11px] text-slate-400">{item.project_name}</p> : null}
              </div>
              <dl className="grid grid-cols-2 gap-x-4 gap-y-4 border-y border-slate-100 py-4 text-xs">
                <InfoItem label="制作步骤" value={`${item.completed_steps}/${item.total_steps}`} />
                <InfoItem label="完成进度" value={`${progress}%`} />
                <InfoItem label="创建时间" value={formatDateTime(item.created_at)} />
                <InfoItem label="最后更新" value={formatDateTime(item.updated_at || item.created_at)} />
              </dl>
              <div>
                <div className="mb-2 flex items-center justify-between text-xs">
                  <span className="font-semibold text-slate-700">制作进度</span>
                  <span className="font-mono font-semibold text-violet-700">{progress}%</span>
                </div>
                <div className="h-2 overflow-hidden rounded-full bg-slate-100"><div className="h-full rounded-full bg-violet-500" style={{ width: `${progress}%` }} /></div>
                <p className="mt-2 text-[11px] text-slate-500">{stepLabel(item.current_step, item.completed_steps, item.total_steps)}</p>
              </div>
              {item.publish_tags?.length ? (
                <div className="flex flex-wrap gap-1.5">{item.publish_tags.slice(0, 12).map((tag) => <span key={tag} className="rounded-full bg-slate-100 px-2 py-1 text-[11px] text-slate-600">#{tag}</span>)}</div>
              ) : null}
              {item.has_final_video && videoUrl ? (
                <a
                  href={videoUrl}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="inline-flex h-10 w-full items-center justify-center gap-2 rounded-xl border border-violet-200 bg-violet-50 text-xs font-semibold text-violet-700 transition hover:bg-violet-100"
                >
                  在新标签页打开成片 <ExternalLink size={14} />
                </a>
              ) : null}
              <p className="text-center text-[10px] leading-4 text-slate-400">该页面不提供编辑、导出或删除操作。</p>
            </div>
          </aside>
        </div>
      </div>
    </ModalPortal>
  )
}

function WorkStatusPill({ label, running }: { label: string; running: boolean }) {
  const normalized = String(label || '').trim() || '制作中'
  const className = normalized === '已发布'
    ? 'bg-emerald-50 text-emerald-700'
    : normalized.includes('失败')
      ? 'bg-rose-50 text-rose-700'
      : normalized === '待发布'
        ? 'bg-amber-50 text-amber-700'
        : 'bg-blue-50 text-blue-700'
  return <span className={`inline-flex shrink-0 items-center gap-1 rounded-full px-2 py-1 text-[10px] font-semibold ${className}`}>{running ? <Loader2 size={10} className="animate-spin" /> : null}{normalized}</span>
}

function PaginationBar({
  page,
  totalPages,
  total,
  label = '个账号',
  compact = false,
  disabled,
  onPageChange,
}: {
  page: number
  totalPages: number
  total: number
  label?: string
  compact?: boolean
  disabled: boolean
  onPageChange: (page: number) => void
}) {
  const safeTotalPages = Math.max(totalPages || 1, 1)
  return (
    <div className={`flex items-center justify-between gap-3 border-t border-slate-200 bg-white ${compact ? 'px-3 py-2.5' : 'px-4 py-3 sm:px-5'}`}>
      <span className="text-[11px] text-slate-500">共 {total} {label}</span>
      <div className="flex items-center gap-1.5">
        <button type="button" aria-label="上一页" disabled={disabled || page <= 1} onClick={() => onPageChange(page - 1)} className="flex h-8 w-8 items-center justify-center rounded-lg border border-slate-200 text-slate-600 transition hover:border-violet-200 hover:text-violet-700 disabled:cursor-not-allowed disabled:opacity-35"><ChevronLeft size={14} /></button>
        <span className="min-w-[48px] text-center text-[11px] font-medium text-slate-600">{page}/{safeTotalPages}</span>
        <button type="button" aria-label="下一页" disabled={disabled || page >= safeTotalPages} onClick={() => onPageChange(page + 1)} className="flex h-8 w-8 items-center justify-center rounded-lg border border-slate-200 text-slate-600 transition hover:border-violet-200 hover:text-violet-700 disabled:cursor-not-allowed disabled:opacity-35"><ChevronRight size={14} /></button>
      </div>
    </div>
  )
}

function LoadingState({ label, compact = false }: { label: string; compact?: boolean }) {
  return <div className={`flex items-center justify-center gap-2 text-sm font-medium text-slate-500 ${compact ? 'min-h-[150px]' : 'min-h-[320px]'}`}><Loader2 size={17} className="animate-spin text-violet-600" />{label}</div>
}

function ErrorState({ title, detail, onRetry, compact = false }: { title: string; detail: string; onRetry: () => void; compact?: boolean }) {
  return (
    <div role="alert" className={`flex items-center justify-center px-5 text-center ${compact ? 'min-h-[150px]' : 'min-h-[320px]'}`}>
      <div>
        <Film className="mx-auto text-rose-300" size={28} />
        <h3 className="mt-3 text-sm font-semibold text-slate-900">{title}</h3>
        <p className="mt-1 max-w-md text-xs leading-5 text-slate-500">{detail}</p>
        <button type="button" onClick={onRetry} className="mt-4 inline-flex h-8 items-center gap-1.5 rounded-lg bg-violet-600 px-3 text-xs font-semibold text-white hover:bg-violet-700"><RefreshCw size={12} />重新加载</button>
      </div>
    </div>
  )
}

function EmptyWorksState({ status, hasSearch }: { status: AdminUserWorkStatus; hasSearch: boolean }) {
  const title = hasSearch ? '没有匹配的作品' : status === 'published' ? '还没有已发布作品' : status === 'unpublished' ? '没有未发布作品' : '这个用户还没有作品'
  return (
    <div className="flex min-h-[320px] items-center justify-center px-5 text-center">
      <div>
        <Film className="mx-auto text-slate-300" size={34} />
        <h3 className="mt-3 text-sm font-semibold text-slate-900">{title}</h3>
        <p className="mt-1 text-xs leading-5 text-slate-500">{hasSearch ? '换个标题或项目名再试。' : '用户创建的口播项目会显示在这里。'}</p>
      </div>
    </div>
  )
}

function InfoItem({ label, value }: { label: string; value: string }) {
  return <div><dt className="text-slate-400">{label}</dt><dd className="mt-1 font-semibold text-slate-800">{value || '-'}</dd></div>
}

export function progressPercent(completed: number, total: number) {
  if (!Number.isFinite(total) || total <= 0) return 0
  return Math.min(100, Math.max(0, Math.round((Number(completed) / total) * 100)))
}

export function chooseSelectedUserId(
  currentUserId: string,
  users: Array<{ id: string }>,
) {
  return currentUserId && users.some((user) => user.id === currentUserId)
    ? currentUserId
    : users[0]?.id || ''
}

export function isPreviewItemVisible(
  previewItem: AdminUserWork | null,
  worksPage: AdminUserWorksPage | null,
) {
  return Boolean(
    previewItem
    && worksPage
    && worksPage.items.some((item) => item.project_id === previewItem.project_id),
  )
}

export function stepLabel(currentStep: number, completed: number, total: number) {
  const safeTotal = Math.max(Number(total) || 0, 0)
  const safeCompleted = Math.min(Math.max(Number(completed) || 0, 0), safeTotal || Number(completed) || 0)
  if (safeTotal > 0 && safeCompleted >= safeTotal) return `已完成 ${safeCompleted}/${safeTotal} 步`
  const step = Math.min(Math.max(Number(currentStep) || safeCompleted + 1, 1), safeTotal || 8)
  return `第 ${step}/${safeTotal || 8} 步`
}

function formatDateTime(value: string) {
  if (!value) return '-'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return value
  return date.toLocaleString('zh-CN', { hour12: false })
}

function formatDuration(seconds: number | null | undefined) {
  if (seconds == null || !Number.isFinite(seconds) || seconds <= 0) return ''
  const total = Math.round(seconds)
  const minutes = Math.floor(total / 60)
  const remain = total % 60
  return `${String(minutes).padStart(2, '0')}:${String(remain).padStart(2, '0')}`
}
