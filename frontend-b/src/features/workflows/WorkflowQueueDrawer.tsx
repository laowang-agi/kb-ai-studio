import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import {
  AlertCircle,
  Archive,
  Ban,
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  Clock3,
  ExternalLink,
  ListChecks,
  Loader2,
  MoreHorizontal,
  Pause,
  Play,
  RefreshCw,
  RotateCcw,
  ScrollText,
  Search,
  Trash2,
  X,
} from 'lucide-react'
import {
  archiveWorkflowRun,
  cancelWorkflowItem,
  deleteWorkflowRunRecord,
  getWorkflowRun,
  listWorkflows,
  pauseWorkflowItem,
  resumeWorkflowItem,
  retryWorkflowItem,
  type WorkflowCounts,
  type WorkflowItem,
  type WorkflowListGroup,
  type WorkflowMutationResult,
  type WorkflowRun,
} from '../../api/workflows'
import ConfirmDialogB from '../feedback/ConfirmDialogB'
import ModalPortal from '../feedback/ModalPortal'
import { useToast } from '../feedback/ToastContext'
import { workflowQueueProjectActionLabel, workflowQueueProjectTarget } from './workflowProjectAccess'
import WorkflowExecutionLogDrawer from './WorkflowExecutionLogDrawer'
import { executionTaskMessage } from './workflowExecutionLogPresentation'
import {
  canRetryWorkflowActionOnFreshItem,
  clampWorkflowPage,
  flattenAndSortWorkflowItems,
  isStaleWorkflowConflictError,
  taskDisplayTitle,
  taskTimeDescription,
  workflowPresentationStatus,
  workflowStatusLabel,
  type FlatWorkflowQueueItem,
  type WorkflowItemActionIntent,
} from './workflowQueuePresentation'

const PAGE_SIZE = 20

const WORKFLOW_DRAWER_OPEN_EVENT = 'kb:workflow-queue-drawer-open'
const OPEN_POLL_INTERVAL_MS = 2500
const CLOSED_POLL_INTERVAL_MS = 15_000
const MAX_POLL_INTERVAL_MS = 60_000

export function workflowQueuePollDelay(
  drawerOpen: boolean,
  consecutiveFailures: number,
  random: () => number = Math.random,
) {
  const baseInterval = drawerOpen ? OPEN_POLL_INTERVAL_MS : CLOSED_POLL_INTERVAL_MS
  const backoffMultiplier = 2 ** Math.min(Math.max(0, consecutiveFailures), 5)
  const interval = Math.min(MAX_POLL_INTERVAL_MS, baseInterval * backoffMultiplier)
  const jitterWindow = drawerOpen ? 200 : 1000
  const jitter = Math.floor(Math.max(0, Math.min(1, random())) * jitterWindow)
  return Math.min(MAX_POLL_INTERVAL_MS, interval + jitter)
}

const STEP_LABELS: Record<number, string> = {
  1: '文案与标题',
  2: '声音生成',
  3: '数字人口播',
  4: '智能剪辑',
  5: '字幕生成',
  6: '背景音乐',
  7: '封面制作',
}

const EMPTY_COUNTS: WorkflowCounts = {
  active: 0,
  failed: 0,
  completed: 0,
  cancelled: 0,
  history: 0,
}

const GROUP_TABS: Array<{ key: Exclude<WorkflowListGroup, 'all'>; label: string }> = [
  { key: 'active', label: '进行中' },
  { key: 'failed', label: '失败' },
  { key: 'completed', label: '已完成' },
  { key: 'cancelled', label: '已取消' },
  { key: 'history', label: '历史' },
]

export function useWorkflowQueuePoll() {
  const { showError } = useToast()
  const [runs, setRuns] = useState<WorkflowRun[]>([])
  const [counts, setCounts] = useState<WorkflowCounts>(EMPTY_COUNTS)
  const [group, setGroupState] = useState<WorkflowListGroup>('active')
  const [query, setQueryState] = useState('')
  const [debouncedQuery, setDebouncedQuery] = useState('')
  const [page, setPageState] = useState(1)
  const [total, setTotal] = useState(0)
  const [hasMore, setHasMore] = useState(false)
  const [initialLoading, setInitialLoading] = useState(true)
  const [listLoading, setListLoading] = useState(true)
  const [pollWarning, setPollWarning] = useState(false)
  const [lastUpdatedAt, setLastUpdatedAt] = useState<Date | null>(null)
  const [refreshToken, setRefreshToken] = useState(0)
  const failureCountRef = useRef(0)
  const drawerOpenRef = useRef(false)

  useEffect(() => {
    const timer = window.setTimeout(() => setDebouncedQuery(query.trim()), 300)
    return () => window.clearTimeout(timer)
  }, [query])

  useEffect(() => {
    let stopped = false
    let timerId: number | null = null
    let controller: AbortController | null = null
    let pollInFlight = false
    let pollAgainImmediately = false
    setListLoading(true)

    const clearTimer = () => {
      if (timerId == null) return
      window.clearTimeout(timerId)
      timerId = null
    }

    const pageIsVisible = () => document.visibilityState !== 'hidden'

    const schedulePoll = (delay: number) => {
      clearTimer()
      if (stopped || !pageIsVisible()) return
      timerId = window.setTimeout(() => {
        timerId = null
        void poll()
      }, delay)
    }

    const requestImmediatePoll = () => {
      clearTimer()
      if (stopped || !pageIsVisible()) return
      if (pollInFlight) {
        pollAgainImmediately = true
        return
      }
      schedulePoll(0)
    }

    const poll = async () => {
      if (stopped || !pageIsVisible()) return
      if (pollInFlight) {
        pollAgainImmediately = true
        return
      }
      pollInFlight = true
      controller = new AbortController()
      try {
        const response = await listWorkflows({
          group,
          page,
          pageSize: PAGE_SIZE,
          query: debouncedQuery,
          signal: controller.signal,
        })
        if (stopped) return
        const lastPage = clampWorkflowPage(response.total, response.page_size, page)
        if (page > lastPage) {
          setCounts(response.counts)
          setTotal(response.total)
          setHasMore(false)
          setPageState(lastPage)
          return
        }
        setRuns(response.runs)
        setCounts(response.counts)
        setTotal(response.total)
        setHasMore(response.has_more)
        setLastUpdatedAt(new Date())
        failureCountRef.current = 0
        setPollWarning(false)
      } catch (error) {
        if (stopped || (error instanceof DOMException && error.name === 'AbortError')) return
        failureCountRef.current += 1
        if (failureCountRef.current === 3) {
          setPollWarning(true)
          showError('任务队列连续刷新失败，已保留上次数据并继续重试')
        }
      } finally {
        pollInFlight = false
        controller = null
        if (!stopped) {
          setInitialLoading(false)
          setListLoading(false)
          if (pollAgainImmediately) {
            pollAgainImmediately = false
            schedulePoll(0)
          } else {
            schedulePoll(workflowQueuePollDelay(drawerOpenRef.current, failureCountRef.current))
          }
        }
      }
    }

    const handleVisibilityChange = () => {
      if (!pageIsVisible()) {
        clearTimer()
        return
      }
      requestImmediatePoll()
    }

    const handleDrawerOpenChange = (event: Event) => {
      drawerOpenRef.current = Boolean((event as CustomEvent<{ open?: boolean }>).detail?.open)
      if (drawerOpenRef.current) {
        requestImmediatePoll()
      } else if (!pollInFlight) {
        schedulePoll(workflowQueuePollDelay(false, failureCountRef.current))
      }
    }

    // The drawer and polling hook are siblings in CreationShell. Read the committed DOM
    // once as a fallback in case both effects remount in the same React commit.
    drawerOpenRef.current = Boolean(document.getElementById('workflow-queue-title'))
    document.addEventListener('visibilitychange', handleVisibilityChange)
    window.addEventListener(WORKFLOW_DRAWER_OPEN_EVENT, handleDrawerOpenChange)
    requestImmediatePoll()
    return () => {
      stopped = true
      document.removeEventListener('visibilitychange', handleVisibilityChange)
      window.removeEventListener(WORKFLOW_DRAWER_OPEN_EVENT, handleDrawerOpenChange)
      controller?.abort()
      clearTimer()
    }
  }, [debouncedQuery, group, page, refreshToken]) // eslint-disable-line react-hooks/exhaustive-deps

  const setGroup = useCallback((nextGroup: WorkflowListGroup) => {
    setGroupState(nextGroup)
    setPageState(1)
  }, [])

  const setQuery = useCallback((nextQuery: string) => {
    setQueryState(nextQuery)
    setPageState(1)
  }, [])

  const setPage = useCallback((nextPage: number) => {
    setPageState(Math.max(1, Math.trunc(nextPage)))
  }, [])

  const refresh = useCallback(() => setRefreshToken((value) => value + 1), [])

  const applyMutation = useCallback((runId: string, result: WorkflowMutationResult) => {
    setRuns((current) => current.map((run) => {
      if (run.run_id !== runId) return run
      if (result.run) return result.run
      if (!result.item) return run
      return {
        ...run,
        items: run.items.map((item) => item.item_id === result.item?.item_id ? result.item : item),
        updated_at: result.item.updated_at || run.updated_at,
      }
    }))
    setRefreshToken((value) => value + 1)
  }, [])

  const addRun = useCallback((run: WorkflowRun) => {
    const isActiveRun = run.status === 'active'
    setGroupState('active')
    setQueryState('')
    setDebouncedQuery('')
    setPageState(1)
    setRuns((current) => group === 'active'
      ? [run, ...current.filter((item) => item.run_id !== run.run_id)]
      : [run])
    setCounts((current) => ({ ...current, active: current.active + (isActiveRun ? 1 : 0) }))
    setLastUpdatedAt(new Date())
    setRefreshToken((value) => value + 1)
  }, [group])

  return {
    runs,
    counts,
    group,
    query,
    page,
    pageSize: PAGE_SIZE,
    total,
    hasMore,
    initialLoading,
    listLoading,
    pollWarning,
    lastUpdatedAt,
    activeCount: counts.active,
    setGroup,
    setQuery,
    setPage,
    refresh,
    applyMutation,
    addRun,
  }
}

export default function WorkflowQueueDrawer({
  open,
  runs,
  counts,
  group,
  query,
  page,
  pageSize,
  total,
  hasMore,
  initialLoading,
  listLoading,
  pollWarning,
  lastUpdatedAt,
  onGroupChange,
  onQueryChange,
  onPageChange,
  onRefresh,
  onClose,
  onOpenProject,
  onMutation,
}: {
  open: boolean
  runs: WorkflowRun[]
  counts: WorkflowCounts
  group: WorkflowListGroup
  query: string
  page: number
  pageSize: number
  total: number
  hasMore: boolean
  initialLoading: boolean
  listLoading: boolean
  pollWarning: boolean
  lastUpdatedAt: Date | null
  onGroupChange: (group: WorkflowListGroup) => void
  onQueryChange: (query: string) => void
  onPageChange: (page: number) => void
  onRefresh: () => void
  onClose: () => void
  onOpenProject: (run: WorkflowRun, item: WorkflowItem) => void
  onMutation: (runId: string, result: WorkflowMutationResult) => void
}) {
  const { showError, showSuccess } = useToast()
  const [actionBusyKey, setActionBusyKey] = useState('')
  const [cancelTarget, setCancelTarget] = useState<FlatWorkflowQueueItem | null>(null)
  const [deleteTarget, setDeleteTarget] = useState<FlatWorkflowQueueItem | null>(null)
  const [logTarget, setLogTarget] = useState<FlatWorkflowQueueItem | null>(null)
  const [menuItemId, setMenuItemId] = useState('')

  useEffect(() => {
    window.dispatchEvent(new CustomEvent(WORKFLOW_DRAWER_OPEN_EVENT, { detail: { open } }))
  }, [open])

  useEffect(() => {
    if (!open) return undefined
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key !== 'Escape' || actionBusyKey) return
      if (logTarget) setLogTarget(null)
      else if (menuItemId) setMenuItemId('')
      else if (!cancelTarget && !deleteTarget) onClose()
    }
    window.addEventListener('keydown', handleKeyDown)
    return () => window.removeEventListener('keydown', handleKeyDown)
  }, [actionBusyKey, cancelTarget, deleteTarget, logTarget, menuItemId, onClose, open])

  useEffect(() => setMenuItemId(''), [group, page, query])

  const queueItems = useMemo(() => flattenAndSortWorkflowItems(runs, group), [group, runs])
  const pageCount = Math.max(1, Math.ceil(total / pageSize))

  if (!open) return null

  const runItemAction = async (
    target: FlatWorkflowQueueItem,
    intent: WorkflowItemActionIntent,
    action: (runId: string, itemId: string, version: number) => Promise<WorkflowMutationResult>,
    successMessage: string,
  ) => {
    const key = `item:${target.item.item_id}`
    setActionBusyKey(key)
    try {
      let result: WorkflowMutationResult
      try {
        result = await action(target.run.run_id, target.item.item_id, target.item.version)
      } catch (firstError) {
        if (!isStaleWorkflowConflictError(firstError)) throw firstError
        const freshRun = await getWorkflowRun(target.run.run_id)
        const freshItem = freshRun.items.find((candidate) => candidate.item_id === target.item.item_id)
        if (!freshItem || !canRetryWorkflowActionOnFreshItem(intent, freshItem)) {
          onRefresh()
          throw firstError
        }
        result = await action(freshRun.run_id, freshItem.item_id, freshItem.version)
      }
      onMutation(target.run.run_id, result)
      showSuccess(successMessage)
    } catch (error) {
      onRefresh()
      showError(error instanceof Error ? error.message : '操作失败，请稍后重试')
    } finally {
      setActionBusyKey('')
    }
  }

  const confirmCancel = async () => {
    if (!cancelTarget) return
    const latestTarget = findQueueItem(runs, cancelTarget.item.item_id) ?? cancelTarget
    await runItemAction(latestTarget, 'cancel', cancelWorkflowItem, `已取消「${taskDisplayTitle(latestTarget.item)}」`)
    setCancelTarget(null)
  }

  const archiveRun = async (target: FlatWorkflowQueueItem) => {
    setMenuItemId('')
    setActionBusyKey(`item:${target.item.item_id}`)
    try {
      try {
        await archiveWorkflowRun(target.run.run_id, target.run.version)
      } catch (firstError) {
        if (!isStaleWorkflowConflictError(firstError)) throw firstError
        const freshRun = await getWorkflowRun(target.run.run_id)
        if (!freshRun.can_archive) throw firstError
        await archiveWorkflowRun(freshRun.run_id, freshRun.version)
      }
      showSuccess('已移入历史记录')
      onRefresh()
    } catch (error) {
      onRefresh()
      showError(error instanceof Error ? error.message : '归档失败')
    } finally {
      setActionBusyKey('')
    }
  }

  const confirmDelete = async () => {
    if (!deleteTarget) return
    setActionBusyKey(`item:${deleteTarget.item.item_id}`)
    try {
      try {
        await deleteWorkflowRunRecord(deleteTarget.run.run_id, deleteTarget.run.version)
      } catch (firstError) {
        if (!isStaleWorkflowConflictError(firstError)) throw firstError
        const freshRun = await getWorkflowRun(deleteTarget.run.run_id)
        if (!freshRun.can_delete_record) throw firstError
        await deleteWorkflowRunRecord(freshRun.run_id, freshRun.version)
      }
      showSuccess('任务记录已删除，生成项目仍然保留')
      setDeleteTarget(null)
      onRefresh()
    } catch (error) {
      onRefresh()
      showError(error instanceof Error ? error.message : '删除记录失败')
    } finally {
      setActionBusyKey('')
    }
  }

  return (
    <ModalPortal>
      <div
        className="fixed inset-0 z-[150] flex justify-end bg-slate-950/30 backdrop-blur-[2px]"
        onMouseDown={(event) => {
          if (event.target === event.currentTarget && !actionBusyKey) onClose()
        }}
      >
        <aside
          role="dialog"
          aria-modal="true"
          aria-labelledby="workflow-queue-title"
          className="flex h-full w-full max-w-[720px] flex-col border-l border-white/70 bg-white shadow-[-24px_0_80px_rgba(15,23,42,0.20)] animate-fade-in"
        >
          <header className="shrink-0 border-b border-slate-200 px-5 pb-4 pt-5 sm:px-7 sm:pt-6">
            <div className="flex items-start gap-3 sm:gap-4">
              <span className="flex h-11 w-11 shrink-0 items-center justify-center rounded-2xl bg-violet-600 text-white shadow-lg shadow-violet-200">
                <ListChecks size={20} />
              </span>
              <div className="min-w-0 flex-1">
                <div className="flex flex-wrap items-center gap-2">
                  <h2 id="workflow-queue-title" className="text-xl font-black tracking-tight text-slate-950">任务队列</h2>
                  <span className="rounded-full bg-violet-100 px-2.5 py-1 text-[11px] font-black tabular-nums text-violet-700">{counts.active} 进行中</span>
                </div>
                <p className="mt-1 text-xs font-semibold leading-5 text-slate-500">后台会按队列自动推进；暂停会在当前步骤完成后生效。</p>
              </div>
              <button
                type="button"
                onClick={onClose}
                aria-label="关闭任务队列"
                className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl border border-slate-200 text-slate-400 transition hover:bg-slate-50 hover:text-slate-700"
              >
                <X size={17} />
              </button>
            </div>

            <nav aria-label="任务状态筛选" className="custom-scrollbar mt-5 flex gap-1 overflow-x-auto border-b border-slate-100">
              {GROUP_TABS.map((tab) => {
                const selected = group === tab.key
                const count = tab.key === 'active' ? counts.active + Number(counts.paused || 0) : counts[tab.key]
                return (
                  <button
                    type="button"
                    key={tab.key}
                    onClick={() => onGroupChange(tab.key)}
                    aria-current={selected ? 'page' : undefined}
                    className={`relative flex h-10 shrink-0 items-center gap-1.5 px-3 text-xs font-black transition ${selected ? 'text-violet-700' : 'text-slate-500 hover:text-slate-800'}`}
                  >
                    {tab.label}
                    <span className={`min-w-5 rounded-full px-1.5 py-0.5 text-[10px] tabular-nums ${selected ? 'bg-violet-100 text-violet-700' : 'bg-slate-100 text-slate-500'}`}>{count}</span>
                    {selected ? <span className="absolute inset-x-2 bottom-0 h-0.5 rounded-full bg-violet-600" /> : null}
                  </button>
                )
              })}
            </nav>

            <div className="mt-4 flex flex-col gap-2 sm:flex-row sm:items-center">
              <label className="relative block min-w-0 flex-1">
                <span className="sr-only">搜索文案、标题或项目名</span>
                <Search size={15} className="pointer-events-none absolute left-3.5 top-1/2 -translate-y-1/2 text-slate-400" />
                <input
                  type="search"
                  value={query}
                  onChange={(event) => onQueryChange(event.target.value)}
                  placeholder="搜索文案、标题或项目名"
                  className="h-10 w-full rounded-xl border border-slate-200 bg-slate-50 pl-10 pr-9 text-sm font-semibold text-slate-800 outline-none transition placeholder:text-slate-400 focus:border-violet-400 focus:bg-white focus:ring-2 focus:ring-violet-500/10"
                />
              </label>
              <div className={`flex shrink-0 items-center gap-2 text-[11px] font-bold ${pollWarning ? 'text-amber-600' : 'text-slate-400'}`}>
                <RefreshCw size={12} className={listLoading ? 'animate-spin' : ''} />
                {pollWarning
                  ? '刷新中断，自动重试中'
                  : lastUpdatedAt
                    ? `${lastUpdatedAt.toLocaleTimeString('zh-CN', { hour12: false })} 已刷新`
                    : '正在连接'}
              </div>
            </div>
          </header>

          <div className="custom-scrollbar min-h-0 flex-1 overflow-y-auto">
            {initialLoading && !queueItems.length ? (
              <LoadingState />
            ) : queueItems.length ? (
              <div className={`divide-y divide-slate-100 transition-opacity ${listLoading ? 'opacity-60' : 'opacity-100'}`}>
                {queueItems.map(({ run, item }) => (
                  <QueueItemRow
                    key={item.item_id}
                    run={run}
                    item={item}
                    group={group}
                    busy={actionBusyKey === `item:${item.item_id}`}
                    menuOpen={menuItemId === item.item_id}
                    onMenuToggle={() => setMenuItemId((current) => current === item.item_id ? '' : item.item_id)}
                    onRetry={() => void runItemAction({ run, item }, 'retry', retryWorkflowItem, `已从失败步骤重新执行「${taskDisplayTitle(item)}」`)}
                    onPause={() => void runItemAction(
                      { run, item },
                      item.status === 'paused' || item.pause_requested ? 'resume' : 'pause',
                      item.status === 'paused' || item.pause_requested ? resumeWorkflowItem : pauseWorkflowItem,
                      item.status === 'paused'
                        ? '任务已继续执行'
                        : item.pause_requested
                          ? '已取消暂停申请，当前步骤继续执行'
                          : item.status === 'running'
                            ? '已申请暂停，将在本步骤结束后生效'
                            : '任务已暂停',
                    )}
                    onCancel={() => setCancelTarget({ run, item })}
                    onOpen={() => onOpenProject(run, item)}
                    onViewLog={() => setLogTarget({ run, item })}
                    onArchive={() => void archiveRun({ run, item })}
                    onDelete={() => {
                      setMenuItemId('')
                      setDeleteTarget({ run, item })
                    }}
                    onMenuClose={() => setMenuItemId('')}
                  />
                ))}
              </div>
            ) : (
              <EmptyState group={group} hasQuery={Boolean(query.trim())} />
            )}
          </div>

          <footer className="flex min-h-16 shrink-0 items-center justify-between gap-3 border-t border-slate-200 bg-white px-5 py-3 sm:px-7">
            <p className="text-xs font-bold text-slate-400">共 <span className="tabular-nums text-slate-700">{total}</span> 条记录</p>
            <div className="flex items-center gap-2">
              <button
                type="button"
                aria-label="上一页"
                onClick={() => onPageChange(page - 1)}
                disabled={page <= 1 || listLoading}
                className="flex h-9 w-9 items-center justify-center rounded-xl border border-slate-200 text-slate-500 transition hover:border-violet-200 hover:text-violet-700 disabled:cursor-not-allowed disabled:opacity-35"
              >
                <ChevronLeft size={16} />
              </button>
              <span className="min-w-16 text-center text-xs font-black tabular-nums text-slate-600">{page} / {pageCount}</span>
              <button
                type="button"
                aria-label="下一页"
                onClick={() => onPageChange(page + 1)}
                disabled={(!hasMore && page >= pageCount) || listLoading}
                className="flex h-9 w-9 items-center justify-center rounded-xl border border-slate-200 text-slate-500 transition hover:border-violet-200 hover:text-violet-700 disabled:cursor-not-allowed disabled:opacity-35"
              >
                <ChevronRight size={16} />
              </button>
            </div>
          </footer>
        </aside>

        <ConfirmDialogB
          open={Boolean(cancelTarget)}
          title={cancelTarget?.item.status === 'failed' ? '放弃这条失败任务？' : '取消这条任务？'}
          description={cancelTarget ? `「${taskDisplayTitle(cancelTarget.item)}」将停止后续步骤。已在运行的底层任务会自然结束，但不会再继续推进。` : ''}
          confirmLabel="确认取消"
          busyLabel="正在取消..."
          busy={Boolean(cancelTarget && actionBusyKey)}
          tone="danger"
          zIndexClassName="z-[170]"
          onCancel={() => setCancelTarget(null)}
          onConfirm={confirmCancel}
        />

        <ConfirmDialogB
          open={Boolean(deleteTarget)}
          title="删除这条任务记录？"
          description={deleteTarget ? `只会删除任务队列中的「${taskDisplayTitle(deleteTarget.item)}」记录，不会删除已经生成的项目和文件。删除后不可恢复。` : ''}
          confirmLabel="删除记录"
          busyLabel="正在删除..."
          busy={Boolean(deleteTarget && actionBusyKey)}
          tone="danger"
          zIndexClassName="z-[170]"
          onCancel={() => setDeleteTarget(null)}
          onConfirm={confirmDelete}
        />

        {logTarget ? (
          <WorkflowExecutionLogDrawer
            run={logTarget.run}
            item={logTarget.item}
            onClose={() => setLogTarget(null)}
          />
        ) : null}
      </div>
    </ModalPortal>
  )
}

function QueueItemRow({
  run,
  item,
  group,
  busy,
  menuOpen,
  onMenuToggle,
  onRetry,
  onPause,
  onCancel,
  onOpen,
  onViewLog,
  onArchive,
  onDelete,
  onMenuClose,
}: {
  run: WorkflowRun
  item: WorkflowItem
  group: WorkflowListGroup
  busy: boolean
  menuOpen: boolean
  onMenuToggle: () => void
  onRetry: () => void
  onPause: () => void
  onCancel: () => void
  onOpen: () => void
  onViewLog: () => void
  onArchive: () => void
  onDelete: () => void
  onMenuClose: () => void
}) {
  const step = Math.min(7, Math.max(1, Number(item.current_step || item.failed_step || 1)))
  const active = ['pending', 'running'].includes(item.status)
  const queueText = getQueueText(item)
  const projectTarget = workflowQueueProjectTarget(run, item)
  const canArchive = group !== 'history' && run.can_archive === true
  const canDeleteRecord = run.can_delete_record === true
  const showTerminalMenu = canArchive || canDeleteRecord
  const title = taskDisplayTitle(item)
  const hasGeneratedTitle = Boolean(String(item.generated_title || '').trim())

  return (
    <article className="px-5 py-5 transition hover:bg-slate-50/70 sm:px-7">
      <div className="flex items-start gap-4">
        <div className="w-[72px] shrink-0 pt-0.5">
          <span className="block text-xs font-black tabular-nums text-violet-700">第 {step}/7 步</span>
          <div className="mt-2 flex gap-1" aria-label={`共 7 步，当前第 ${step} 步`}>
            {Array.from({ length: 7 }, (_, index) => (
              <span
                key={index}
                className={`h-1.5 flex-1 rounded-full ${progressTone(item, index + 1, step)}`}
              />
            ))}
          </div>
          <span className="mt-2 block text-[10px] font-bold leading-4 text-slate-400">{STEP_LABELS[step]}</span>
        </div>

        <div className="min-w-0 flex-1">
          <div className="flex min-w-0 items-start gap-2">
            <h3 className="min-w-0 flex-1 text-[15px] font-black leading-6 text-slate-900" title={title}>{title}</h3>
            <StatusBadge item={item} />
          </div>
          {hasGeneratedTitle ? (
            <p className="mt-1 line-clamp-2 text-xs font-semibold leading-5 text-slate-500" title={item.copy_text}>{item.copy_text}</p>
          ) : null}
          <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] font-bold text-slate-500">
            <span>{formatPhase(item.current_phase) || STEP_LABELS[step]}</span>
            {queueText ? <span className="inline-flex items-center gap-1 text-violet-600"><Clock3 size={12} />{queueText}</span> : null}
          </div>
          <p className="mt-1.5 text-[11px] font-semibold leading-5 text-slate-400">{taskTimeDescription(run, item)}</p>
          <p className="mt-1 truncate text-[10px] font-semibold text-slate-300" title={item.project_name}>项目记录：{item.project_name}</p>
          {item.error_summary ? (
            <p className="mt-3 rounded-xl bg-rose-50 px-3 py-2.5 text-xs font-bold leading-5 text-rose-600" title={executionTaskMessage(item.error_summary)}>
              <AlertCircle size={13} className="mr-1.5 inline" />{executionTaskMessage(item.error_summary)}
            </p>
          ) : null}
        </div>
      </div>

      <div className="mt-4 flex flex-wrap items-center justify-end gap-2">
        {busy ? <Loader2 size={15} className="mr-1 animate-spin text-violet-500" /> : null}
        {item.status === 'failed' ? (
          <ActionButton
            icon={item.can_retry === false ? <Clock3 size={14} /> : <RotateCcw size={14} />}
            label={item.can_retry === false ? '等待原任务结束' : '从失败步骤重试'}
            onClick={onRetry}
            disabled={busy || item.can_retry === false}
            primary
          />
        ) : null}
        {active || item.status === 'paused' ? (
          <ActionButton
            icon={item.status === 'paused' ? <Play size={14} /> : item.pause_requested ? <Play size={14} /> : <Pause size={14} />}
            label={item.status === 'paused' ? '继续任务' : item.pause_requested ? '取消暂停' : '暂停'}
            onClick={onPause}
            disabled={busy || (item.status === 'paused' || item.pause_requested ? item.can_resume === false : item.can_pause === false)}
          />
        ) : null}
        {active || item.status === 'paused' || item.status === 'failed' ? (
          <ActionButton icon={<Ban size={14} />} label={item.status === 'failed' ? '放弃任务' : '取消'} onClick={onCancel} disabled={busy} danger />
        ) : null}
        {projectTarget ? (
          <ActionButton
            icon={item.status === 'completed' ? <CheckCircle2 size={14} /> : <ExternalLink size={14} />}
            label={['pending', 'running', 'paused', 'failed'].includes(item.status) ? '打开源项目' : workflowQueueProjectActionLabel(item)}
            onClick={onOpen}
            disabled={busy}
          />
        ) : null}
        <ActionButton
          icon={<ScrollText size={14} />}
          label="查看执行日志"
          onClick={onViewLog}
          disabled={busy}
        />
        {showTerminalMenu ? (
          <div
            className="relative"
            onBlur={(event) => {
              if (!event.currentTarget.contains(event.relatedTarget)) onMenuClose()
            }}
          >
            <button
              type="button"
              aria-label="更多任务操作"
              aria-haspopup="menu"
              aria-expanded={menuOpen}
              onClick={onMenuToggle}
              disabled={busy}
              className="flex h-10 w-10 items-center justify-center rounded-xl border border-slate-200 bg-white text-slate-500 transition hover:border-violet-200 hover:text-violet-700 disabled:opacity-50"
            >
              <MoreHorizontal size={17} />
            </button>
            {menuOpen ? (
              <div role="menu" className="absolute bottom-12 right-0 z-20 w-40 overflow-hidden rounded-xl border border-slate-200 bg-white p-1.5 shadow-xl shadow-slate-200/70">
                {canArchive ? (
                  <MenuButton icon={<Archive size={14} />} label="移入历史记录" onClick={onArchive} />
                ) : null}
                {canDeleteRecord ? <MenuButton icon={<Trash2 size={14} />} label="删除任务记录" onClick={onDelete} danger /> : null}
              </div>
            ) : null}
          </div>
        ) : null}
      </div>
    </article>
  )
}

function ActionButton({
  icon,
  label,
  onClick,
  disabled,
  primary,
  danger,
}: {
  icon: ReactNode
  label: string
  onClick: () => void
  disabled?: boolean
  primary?: boolean
  danger?: boolean
}) {
  const tone = primary
    ? 'border-violet-200 bg-violet-600 text-white shadow-sm shadow-violet-200 hover:bg-violet-700'
    : danger
      ? 'border-rose-200 bg-white text-rose-600 hover:bg-rose-50'
      : 'border-slate-200 bg-white text-slate-600 hover:border-violet-200 hover:text-violet-700'
  return (
    <button type="button" onClick={onClick} disabled={disabled} className={`inline-flex h-10 items-center gap-2 rounded-xl border px-3 text-xs font-black transition disabled:cursor-not-allowed disabled:opacity-50 ${tone}`}>
      {icon}{label}
    </button>
  )
}

function MenuButton({ icon, label, onClick, danger = false }: { icon: ReactNode; label: string; onClick: () => void; danger?: boolean }) {
  return (
    <button type="button" role="menuitem" onClick={onClick} className={`flex h-9 w-full items-center gap-2 rounded-lg px-2.5 text-left text-xs font-bold transition ${danger ? 'text-rose-600 hover:bg-rose-50' : 'text-slate-600 hover:bg-slate-50 hover:text-violet-700'}`}>
      {icon}{label}
    </button>
  )
}

function StatusBadge({ item }: { item: WorkflowItem }) {
  const key = workflowPresentationStatus(item).toLowerCase()
  const tone = key === 'completed'
    ? 'bg-emerald-100 text-emerald-700'
    : key === 'failed'
      ? 'bg-rose-100 text-rose-700'
      : key === 'paused' || key === 'pause_requested'
        ? 'bg-amber-100 text-amber-700'
        : key === 'cancelled'
          ? 'bg-slate-200 text-slate-600'
          : key === 'running'
            ? 'bg-violet-100 text-violet-700'
            : 'bg-blue-100 text-blue-700'
  return <span className={`mt-0.5 shrink-0 rounded-full px-2.5 py-1 text-[10px] font-black ${tone}`}>{workflowStatusLabel(item)}</span>
}

function LoadingState() {
  return (
    <div className="flex h-48 items-center justify-center gap-3 text-sm font-bold text-slate-400">
      <Loader2 size={18} className="animate-spin text-violet-500" />
      正在加载任务...
    </div>
  )
}

function EmptyState({ group, hasQuery }: { group: WorkflowListGroup; hasQuery: boolean }) {
  const labels: Record<string, { title: string; description: string }> = {
    active: { title: '当前没有生产任务', description: '在口播制作里调好设置，点击「添加任务」即可开始后台生产。' },
    failed: { title: '没有失败任务', description: '生产异常会保留在这里，并支持从失败步骤继续。' },
    completed: { title: '还没有完成记录', description: '成功完成的口播任务会出现在这里。' },
    cancelled: { title: '没有取消记录', description: '主动放弃的任务会保留在这里，便于后续查看。' },
    history: { title: '历史记录为空', description: '归档后的完成或取消任务会集中保存在这里。' },
  }
  const copy = hasQuery
    ? { title: '没有找到匹配任务', description: '请尝试缩短关键词，或切换其他状态筛选。' }
    : labels[group] || labels.active
  return (
    <div className="flex h-64 flex-col items-center justify-center px-8 text-center">
      <Clock3 size={30} className="text-slate-300" />
      <h3 className="mt-4 text-base font-black text-slate-700">{copy.title}</h3>
      <p className="mt-1 max-w-sm text-sm font-semibold leading-6 text-slate-400">{copy.description}</p>
    </div>
  )
}

function progressTone(item: WorkflowItem, segment: number, step: number) {
  if (segment > step) return 'bg-slate-200'
  if (item.status === 'failed' && segment === step) return 'bg-rose-500'
  if ((item.status === 'paused' || item.pause_requested) && segment === step) return 'bg-amber-400'
  if (item.status === 'completed') return 'bg-emerald-500'
  return 'bg-violet-500'
}

function findQueueItem(runs: WorkflowRun[], itemId: string): FlatWorkflowQueueItem | null {
  for (const run of runs) {
    const item = run.items.find((candidate) => candidate.item_id === itemId)
    if (item) return { run, item }
  }
  return null
}

export function getQueueText(item: WorkflowItem) {
  if (item.pause_requested && ['pending', 'running'].includes(item.status)) return '当前步骤完成后暂停'
  if (item.task_status === 'running') return '正在处理'
  if (item.task_status !== 'pending') return item.status === 'pending' ? '等待调度' : ''
  const queueLabel = formatQueueName(item.queue_name)
  if (typeof item.queue_position === 'number' && item.queue_position > 0) return `${queueLabel}队列当前预计第 ${item.queue_position} 位（含处理中）`
  if (typeof item.queue_ahead === 'number' && item.queue_ahead >= 0) return `${queueLabel}队列当前预计前方约 ${item.queue_ahead} 个任务（含处理中）`
  return '等待调度'
}

function formatQueueName(queueName?: string | null) {
  const key = String(queueName || '').toLowerCase()
  if (key.startsWith('gpu')) return 'GPU '
  if (key === 'io') return 'IO '
  if (key === 'cpu') return 'CPU '
  if (key === 'subtitle') return '字幕'
  if (key === 'content_safety') return '内容安全'
  return ''
}

function formatPhase(phase?: string | null) {
  const labels: Record<string, string> = {
    copy_persist: '保存最终文案',
    forbidden_check: '自动违规检测',
    title_generate: '生成标题',
    step_task: '步骤任务',
    subtitle_generate: '语音识别',
    subtitle_keywords: '提取字幕关键词',
    subtitle_render: '字幕渲染',
    completed: '步骤已完成',
    takeover: '等待人工接管',
    cancelled: '已取消',
  }
  return labels[phase || ''] || phase || ''
}
