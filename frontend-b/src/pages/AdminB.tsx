import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import {
  Activity,
  AlertCircle,
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  Circle,
  Clock3,
  Copy,
  Download,
  Eye,
  FolderOpen,
  Gauge,
  KeyRound,
  Loader2,
  PauseCircle,
  PlayCircle,
  RefreshCw,
  RotateCcw,
  Rocket,
  Search,
  ShieldAlert,
  ShieldCheck,
  Square,
  Ticket,
  Trash2,
  UserRound,
  Users,
  WalletCards,
  Wrench,
  X,
} from 'lucide-react'
import { useNavigate } from 'react-router-dom'

import {
  cancelAdminTask,
  cleanupAdminTasks,
  createActivationCodes,
  deleteActivationCode,
  getAdminOverview,
  getAdminTaskConsoleLog,
  getTaskMaintenance,
  listAdminTaskEvents,
  listAdminTasks,
  listActivationCodes,
  listUsers,
  retryAdminTask,
  updateActivationCode,
  updateTaskMaintenance,
  updateUser,
  type AdminTaskEvent,
  type AdminTaskCleanupRequest,
  type AdminTaskCleanupResult,
  type AdminTaskRecord,
  type AdminOverviewStats,
  type ActivationCodeRecord,
  type AuthUser,
  type CreatedActivationCode,
  type TaskQueueSchedulerSnapshot,
  type TaskMaintenanceState,
  type TaskSchedulerSnapshot,
} from '../api/auth'
import ControlCenterLayout from '../features/layout/ControlCenterLayout'
import ConfirmDialogB from '../features/feedback/ConfirmDialogB'
import ModalPortal from '../features/feedback/ModalPortal'
import { useToast } from '../features/feedback/ToastContext'
import ContentSafetyAdminPanel from '../features/admin/ContentSafetyAdminPanel'
import HistoryCleanupScopeDialog, { type HistoryCleanupScope } from '../features/admin/HistoryCleanupScopeDialog'
import ModelBalanceAdminPanel from '../features/admin/ModelBalanceAdminPanel'
import ReleaseAdminPanel from '../features/admin/ReleaseAdminPanel'
import AdminUserWorksPanel from '../features/admin/AdminUserWorksPanel'
import { isStandaloneAdminPanelTab } from '../features/admin/adminTabPolicy'

type AdminTab = 'overview' | 'balances' | 'tasks' | 'safety' | 'releases' | 'users' | 'user-works' | 'codes' | 'ops'
type ConfirmState =
  | { type: 'user-status'; user: AuthUser }
  | { type: 'code-delete'; code: ActivationCodeRecord }
  | { type: 'codes-delete' }
  | { type: 'code-disable'; code: ActivationCodeRecord }
  | { type: 'codes-disable' }
  | { type: 'maintenance-toggle'; enabled: boolean }
  | { type: 'task-retry'; task: AdminTaskRecord }
  | { type: 'task-cancel'; task: AdminTaskRecord }
  | { type: 'task-cleanup'; payload: AdminTaskCleanupRequest; preview: AdminTaskCleanupResult }
  | null

const PAGE_SIZE = 50
const REFRESH_MS = 5000
const MAINTENANCE_MESSAGE = '系统维护中，暂时暂停提交新任务，请稍后再试。'
const EMPTY_STATUS_COUNTS = { pending: 0, running: 0, completed: 0, failed: 0, cancelled: 0 }
const EMPTY_QUEUE_COUNTS = { gpu: 0, cpu: 0, io: 0, default: 0, active: 0 }

function neutralizeRendererDisplayText(value: unknown) {
  return String(value ?? '')
    .replace(/HyperFrames/gi, '渲染服务')
    .replace(/\bHF\b/gi, '渲染服务')
}

const navItems = [
  { key: 'overview', label: '总览', iconNode: <Gauge size={16} /> },
  { key: 'balances', label: '模型余额', iconNode: <WalletCards size={16} /> },
  { key: 'tasks', label: '任务队列', iconNode: <Activity size={16} /> },
  { key: 'safety', label: '内容安全', iconNode: <ShieldAlert size={16} /> },
  { key: 'releases', label: '版本发布', iconNode: <Rocket size={16} /> },
  { key: 'users', label: '用户管理', iconNode: <Users size={16} /> },
  { key: 'user-works', label: '用户作品', iconNode: <FolderOpen size={16} /> },
  { key: 'codes', label: '卡密管理', iconNode: <Ticket size={16} /> },
  { key: 'ops', label: '系统运维', iconNode: <Wrench size={16} /> },
]

export default function AdminB({ currentUser }: { currentUser: AuthUser }) {
  const navigate = useNavigate()
  const toast = useToast()
  const isAdmin = currentUser.role === 'admin'

  const [activeTab, setActiveTab] = useState<AdminTab>('overview')
  const [users, setUsers] = useState<AuthUser[]>([])
  const [codes, setCodes] = useState<ActivationCodeRecord[]>([])
  const [tasks, setTasks] = useState<AdminTaskRecord[]>([])
  const [taskTotal, setTaskTotal] = useState(0)
  const [taskMaintenance, setTaskMaintenance] = useState<TaskMaintenanceState | null>(null)
  const [overviewStats, setOverviewStats] = useState(EMPTY_STATUS_COUNTS)
  const [todayStats, setTodayStats] = useState({ completed: 0, failed: 0, cancelled: 0 })
  const [queueDepth, setQueueDepth] = useState(EMPTY_QUEUE_COUNTS)
  const [schedulerStats, setSchedulerStats] = useState<TaskSchedulerSnapshot | null>(null)

  const [autoRefresh, setAutoRefresh] = useState(true)
  const [lastUpdatedAt, setLastUpdatedAt] = useState('')
  const [pollErrorCount, setPollErrorCount] = useState(0)
  const [loading, setLoading] = useState(false)
  const [busy, setBusy] = useState(false)

  const [taskStatus, setTaskStatus] = useState('')
  const [taskQueue, setTaskQueue] = useState('')
  const [taskUserId, setTaskUserId] = useState('')
  const [taskQuery, setTaskQuery] = useState('')
  const [taskDateFrom, setTaskDateFrom] = useState('')
  const [taskDateTo, setTaskDateTo] = useState('')
  const [taskPage, setTaskPage] = useState(0)

  const [userQuery, setUserQuery] = useState('')
  const [userStatus, setUserStatus] = useState('')
  const [initialWorksUserId, setInitialWorksUserId] = useState('')
  const [initialWorksUsername, setInitialWorksUsername] = useState('')
  const [codeQuery, setCodeQuery] = useState('')
  const [codeStatus, setCodeStatus] = useState('')
  const [selectedCodeIds, setSelectedCodeIds] = useState<Set<string>>(new Set())

  const [label, setLabel] = useState('')
  const [count, setCount] = useState(1)
  const [validDays, setValidDays] = useState(888)
  const [createdCodes, setCreatedCodes] = useState<CreatedActivationCode[]>([])
  const [editingCode, setEditingCode] = useState<ActivationCodeRecord | null>(null)

  const [selectedTask, setSelectedTask] = useState<AdminTaskRecord | null>(null)
  const [taskEvents, setTaskEvents] = useState<AdminTaskEvent[]>([])
  const [taskConsoleLog, setTaskConsoleLog] = useState('')
  const [taskDetailTab, setTaskDetailTab] = useState<'events' | 'log'>('events')
  const [loadingTaskDetail, setLoadingTaskDetail] = useState(false)

  const [confirmState, setConfirmState] = useState<ConfirmState>(null)
  const [confirmBusy, setConfirmBusy] = useState(false)
  const [taskCleanupPickerOpen, setTaskCleanupPickerOpen] = useState(false)
  const [taskCleanupPreviewScope, setTaskCleanupPreviewScope] = useState<HistoryCleanupScope | null>(null)
  const taskRequestIdRef = useRef(0)

  const taskOffset = taskPage * PAGE_SIZE
  const taskDateRangeInvalid = Boolean(taskDateFrom && taskDateTo && taskDateFrom > taskDateTo)
  const hasTaskCleanupFilters = Boolean(
    taskStatus || taskQueue || taskUserId || taskQuery.trim() || taskDateFrom || taskDateTo,
  )
  const visibleUsers = useMemo(() => filterUsers(users, userQuery, userStatus), [users, userQuery, userStatus])
  const visibleCodes = useMemo(() => filterCodes(codes, codeQuery, codeStatus), [codes, codeQuery, codeStatus])
  const selectedCodes = useMemo(
    () => codes.filter((code) => selectedCodeIds.has(code.id)),
    [codes, selectedCodeIds],
  )
  const canPageBack = taskPage > 0
  const canPageNext = taskOffset + tasks.length < taskTotal

  const loadUsersData = useCallback(async () => {
    const nextUsers = await listUsers()
    setUsers(nextUsers)
    return nextUsers
  }, [])

  const loadCodesData = useCallback(async () => {
    const nextCodes = await listActivationCodes()
    setCodes(nextCodes)
    return nextCodes
  }, [])

  const loadMaintenanceData = useCallback(async () => {
    const nextMaintenance = await getTaskMaintenance()
    setTaskMaintenance(nextMaintenance)
    return nextMaintenance
  }, [])

  const loadTaskData = useCallback(async (offset = taskOffset) => {
    const requestId = ++taskRequestIdRef.current
    const response = await listAdminTasks({
      limit: PAGE_SIZE,
      offset,
      status: taskStatus,
      user_id: taskUserId,
      queue: taskQueue,
      q: taskQuery,
      date_from: taskDateFrom,
      date_to: taskDateTo,
    })
    if (requestId === taskRequestIdRef.current) {
      setTasks(response.tasks)
      setTaskTotal(response.total ?? response.tasks.length)
    }
    return response
  }, [taskOffset, taskStatus, taskUserId, taskQueue, taskQuery, taskDateFrom, taskDateTo])

  const loadOverviewStats = useCallback(async () => {
    const overview = await getAdminOverview()
    const nextStatus = toStatusCounts(overview.status_counts)
    const nextToday = toTodayCounts(overview.today_counts)
    const nextQueueDepth = toQueueCounts(overview.queue_active_counts)
    setOverviewStats(nextStatus)
    setTodayStats(nextToday)
    setQueueDepth(nextQueueDepth)
    setSchedulerStats(overview.scheduler || null)
    return overview
  }, [])

  const loadForTab = useCallback(async (tab: AdminTab = activeTab, showSpinner = true) => {
    if (!isAdmin) return
    // 独立面板自行管理请求，避免余额查询和用户作品读取进入后台 5 秒轮询。
    if (isStandaloneAdminPanelTab(tab)) return
    if (showSpinner) setLoading(true)
    try {
      if (tab === 'overview') {
        await Promise.all([loadUsersData(), loadCodesData(), loadTaskData(), loadMaintenanceData(), loadOverviewStats()])
      } else if (tab === 'tasks') {
        await Promise.all([loadTaskData(), loadMaintenanceData()])
      } else if (tab === 'users') {
        await loadUsersData()
      } else if (tab === 'codes') {
        await loadCodesData()
      } else if (tab === 'ops') {
        await Promise.all([loadMaintenanceData(), loadOverviewStats()])
      }
      setLastUpdatedAt(new Date().toISOString())
      setPollErrorCount(0)
    } catch (error) {
      setPollErrorCount((count) => count + 1)
      if (showSpinner || pollErrorCount >= 4) {
        toast.showError(error instanceof Error ? error.message : '管理后台数据加载失败')
      }
    } finally {
      if (showSpinner) setLoading(false)
    }
  }, [
    activeTab,
    isAdmin,
    loadCodesData,
    loadMaintenanceData,
    loadOverviewStats,
    loadTaskData,
    loadUsersData,
    pollErrorCount,
    toast,
  ])

  useEffect(() => {
    if (!isAdmin) return
    loadForTab(activeTab).catch(() => undefined)
  }, [activeTab, isAdmin, loadForTab])

  useEffect(() => {
    if (!isAdmin || !autoRefresh || isStandaloneAdminPanelTab(activeTab)) return
    const timer = window.setInterval(() => {
      if (document.hidden) return
      loadForTab(activeTab, false).catch(() => undefined)
    }, REFRESH_MS)
    return () => window.clearInterval(timer)
  }, [activeTab, autoRefresh, isAdmin, loadForTab])

  useEffect(() => {
    const lastPage = Math.max(Math.ceil(taskTotal / PAGE_SIZE) - 1, 0)
    if (taskPage > lastPage) setTaskPage(lastPage)
  }, [taskPage, taskTotal])

  const refreshAll = async () => {
    await loadForTab(activeTab)
  }

  const copyCode = async (code: string) => {
    const copied = await copyTextToClipboard(code)
    if (copied) toast.showSuccess('卡密已复制')
    else toast.showInfo('浏览器未开放剪贴板权限，请手动选中卡密复制')
  }

  const createCodes = async () => {
    setBusy(true)
    try {
      const response = await createActivationCodes({ count, label: label.trim(), valid_days: validDays })
      setCreatedCodes(response.codes)
      toast.showSuccess(`已生成 ${response.codes.length} 个卡密`)
      await loadCodesData()
    } finally {
      setBusy(false)
    }
  }

  const saveActivationCode = async (code: ActivationCodeRecord, payload: {
    label: string
    status?: string
    expires_at: string
    notes: string
  }) => {
    setBusy(true)
    try {
      const next = await updateActivationCode(code.id, payload)
      setCodes((current) => current.map((item) => (item.id === next.id ? next : item)))
      setEditingCode(null)
      toast.showSuccess('卡密已更新')
    } finally {
      setBusy(false)
    }
  }

  const exportCodes = (items: ActivationCodeRecord[] | CreatedActivationCode[], filename = 'activation-codes.csv') => {
    const rows = [
      ['code', 'label', 'status', 'bound_username', 'expires_at', 'created_at', 'notes'],
      ...items.map((code) => [
        code.code || code.id,
        code.label || '',
        code.status || '',
        'bound_username' in code ? code.bound_username || '' : '',
        code.expires_at || '',
        code.created_at || '',
        code.notes || '',
      ]),
    ]
    downloadText(filename, rows.map((row) => row.map(csvCell).join(',')).join('\n'))
    toast.showSuccess('卡密已导出')
  }

  const copyCreatedCodes = async () => {
    const text = createdCodes.map((item) => item.code).filter(Boolean).join('\n')
    if (!text) return
    const copied = await copyTextToClipboard(text)
    if (copied) toast.showSuccess('本次生成的卡密已全部复制')
    else toast.showInfo('复制失败，请手动复制')
  }

  const openTaskDetail = async (task: AdminTaskRecord, tab: 'events' | 'log' = 'events') => {
    setSelectedTask(task)
    setTaskDetailTab(tab)
    setLoadingTaskDetail(true)
    try {
      const [events, log] = await Promise.all([
        listAdminTaskEvents(task.task_id),
        getAdminTaskConsoleLog(task.task_id),
      ])
      setTaskEvents(events)
      setTaskConsoleLog(sanitizeServerLog(log.log || '', task.task_id))
    } catch (error) {
      toast.showError(error instanceof Error ? error.message : '任务详情加载失败')
    } finally {
      setLoadingTaskDetail(false)
    }
  }

  const previewTaskCleanup = async (scope: HistoryCleanupScope) => {
    if (scope === 'filtered' && (!hasTaskCleanupFilters || taskDateRangeInvalid)) {
      toast.showInfo(taskDateRangeInvalid ? '开始日期不能晚于结束日期' : '请先设置筛选条件，或选择清理全部已结束任务')
      return
    }
    setTaskCleanupPreviewScope(scope)
    const payload: AdminTaskCleanupRequest = scope === 'all'
      ? { scope: 'all_terminal', dry_run: true }
      : {
          scope: 'filtered_terminal',
          dry_run: true,
          status: taskStatus,
          queue_name: taskQueue,
          user_id: taskUserId,
          q: taskQuery.trim(),
          date_from: taskDateFrom,
          date_to: taskDateTo,
        }
    try {
      const preview = await cleanupAdminTasks(payload)
      setTaskCleanupPickerOpen(false)
      if (preview.matched_count <= 0) {
        const protectedCount = preview.active_skipped_count + preview.workflow_protected_count
        toast.showInfo(protectedCount > 0
          ? `当前范围没有可清理的已结束任务，${protectedCount} 条活动或流水线依赖记录已保留`
          : '当前范围没有可清理的已结束任务')
        return
      }
      setConfirmState({ type: 'task-cleanup', payload: { ...payload, dry_run: false }, preview })
    } catch (error) {
      toast.showError(error instanceof Error ? error.message : '任务清理预览失败')
    } finally {
      setTaskCleanupPreviewScope(null)
    }
  }

  const executeConfirm = async () => {
    if (!confirmState) return
    setConfirmBusy(true)
    try {
      if (confirmState.type === 'user-status') {
        const user = confirmState.user
        const nextStatus = user.status === 'active' ? 'disabled' : 'active'
        const next = await updateUser(user.id, { status: nextStatus })
        setUsers((current) => current.map((item) => (item.id === next.id ? next : item)))
        toast.showSuccess(nextStatus === 'active' ? '用户已启用' : '用户已停用')
      } else if (confirmState.type === 'code-delete') {
        await deleteActivationCode(confirmState.code.id)
        setCodes((current) => current.filter((item) => item.id !== confirmState.code.id))
        setSelectedCodeIds((current) => {
          const next = new Set(current)
          next.delete(confirmState.code.id)
          return next
        })
        toast.showSuccess('卡密已删除')
      } else if (confirmState.type === 'codes-delete') {
        for (const code of selectedCodes) await deleteActivationCode(code.id)
        setCodes((current) => current.filter((item) => !selectedCodeIds.has(item.id)))
        setSelectedCodeIds(new Set())
        toast.showSuccess('所选卡密已删除')
      } else if (confirmState.type === 'code-disable') {
        const next = await updateActivationCode(confirmState.code.id, { status: confirmState.code.status === 'active' ? 'disabled' : 'active' })
        setCodes((current) => current.map((item) => (item.id === next.id ? next : item)))
        toast.showSuccess(next.status === 'active' ? '卡密已启用' : '卡密已停用')
      } else if (confirmState.type === 'codes-disable') {
        for (const code of selectedCodes) {
          if (code.status === 'active') await updateActivationCode(code.id, { status: 'disabled' })
        }
        await loadCodesData()
        setSelectedCodeIds(new Set())
        toast.showSuccess('所选可用卡密已停用')
      } else if (confirmState.type === 'maintenance-toggle') {
        const next = await updateTaskMaintenance({ enabled: confirmState.enabled, message: MAINTENANCE_MESSAGE })
        setTaskMaintenance(next)
        toast.showSuccess(next.enabled ? '已进入维护模式，暂停接收新任务' : '已恢复接收新任务')
      } else if (confirmState.type === 'task-retry') {
        const next = await retryAdminTask(confirmState.task.task_id)
        setTasks((current) => current.map((item) => (item.task_id === next.task_id ? next : item)))
        toast.showSuccess('任务已重新进入队列')
        await loadTaskData()
      } else if (confirmState.type === 'task-cancel') {
        const next = await cancelAdminTask(confirmState.task.task_id)
        setTasks((current) => current.map((item) => (item.task_id === next.task_id ? next : item)))
        toast.showSuccess('排队任务已取消')
        await loadTaskData()
      } else if (confirmState.type === 'task-cleanup') {
        const result = await cleanupAdminTasks(confirmState.payload)
        setSelectedTask(null)
        setTaskEvents([])
        setTaskConsoleLog('')
        setTaskPage(0)
        const logWarning = result.log_files_failed > 0
          ? `；${result.log_files_failed} 个旧任务详情日志文件未能删除，已记录到系统运维日志`
          : ''
        toast.showSuccess(`已清理 ${result.deleted_task_count} 条已结束任务，活动任务全部保留${logWarning}`)
        await Promise.all([loadTaskData(0), loadOverviewStats()])
      }
      setConfirmState(null)
    } catch (error) {
      toast.showError(error instanceof Error ? error.message : '操作失败')
    } finally {
      setConfirmBusy(false)
    }
  }

  const activeTasks = Number(taskMaintenance?.active_counts?.active || 0)
  const activeUsers = users.filter((user) => user.status === 'active').length
  const availableCodes = codes.filter((code) => code.status === 'active').length
  const maintenanceEnabled = !!taskMaintenance?.enabled

  if (!isAdmin) {
    return (
      <div className="flex min-h-[520px] w-full items-center justify-center rounded-2xl border border-slate-200 bg-white text-center shadow-sm">
        <div>
          <ShieldCheck className="mx-auto mb-4 text-slate-300" size={42} />
          <h2 className="text-xl font-bold text-slate-900">需要管理员权限</h2>
          <button
            type="button"
            onClick={() => navigate('/home')}
            className="mt-6 rounded-xl bg-violet-600 px-5 py-3 text-sm font-bold text-white shadow-sm"
          >
            返回首页
          </button>
        </div>
      </div>
    )
  }

  return (
    <>
      <ControlCenterLayout
        title="管理后台"
        subtitle="单管理员运维控制台"
        menuTitle="管理后台"
        navItems={navItems}
        activeKey={activeTab}
        onBack={() => navigate('/home')}
        onSelect={(key) => setActiveTab(key as AdminTab)}
        showHeader={false}
        maxWidth="wide"
      >
        <div className="flex min-h-0 flex-1 flex-col gap-5">
          {!isStandaloneAdminPanelTab(activeTab) ? (
            <AdminStatusBar
              loading={loading}
              autoRefresh={autoRefresh}
              lastUpdatedAt={lastUpdatedAt}
              maintenance={taskMaintenance}
              onRefresh={refreshAll}
              onToggleAutoRefresh={() => setAutoRefresh((value) => !value)}
            />
          ) : null}

          {activeTab === 'overview' ? (
            <OverviewPanel
              stats={overviewStats}
              todayStats={todayStats}
              queueDepth={queueDepth}
              tasks={tasks}
              activeUsers={activeUsers}
              availableCodes={availableCodes}
              maintenance={taskMaintenance}
              onOpenTask={openTaskDetail}
              onGoTasks={(status) => {
                setTaskPage(0)
                setTaskStatus(status)
                setActiveTab('tasks')
              }}
              onGoOps={() => setActiveTab('ops')}
            />
          ) : null}

          {activeTab === 'balances' ? <ModelBalanceAdminPanel /> : null}

          {activeTab === 'tasks' ? (
            <TasksPanel
              tasks={tasks}
              total={taskTotal}
              loading={loading}
              users={users}
              page={taskPage}
              pageSize={PAGE_SIZE}
              canPageBack={canPageBack}
              canPageNext={canPageNext}
              status={taskStatus}
              queue={taskQueue}
              userId={taskUserId}
              query={taskQuery}
              dateFrom={taskDateFrom}
              dateTo={taskDateTo}
              onStatusChange={(value) => {
                setTaskPage(0)
                setTaskStatus(value)
              }}
              onQueueChange={(value) => {
                setTaskPage(0)
                setTaskQueue(value)
              }}
              onUserChange={(value) => {
                setTaskPage(0)
                setTaskUserId(value)
              }}
              onQueryChange={(value) => {
                setTaskPage(0)
                setTaskQuery(value)
              }}
              onDateFromChange={(value) => {
                setTaskPage(0)
                setTaskDateFrom(value)
              }}
              onDateToChange={(value) => {
                setTaskPage(0)
                setTaskDateTo(value)
              }}
              onPageChange={setTaskPage}
              onOpenTask={openTaskDetail}
              onRetry={(task) => setConfirmState({ type: 'task-retry', task })}
              onCancel={(task) => setConfirmState({ type: 'task-cancel', task })}
              onCleanup={() => setTaskCleanupPickerOpen(true)}
            />
          ) : null}

          {activeTab === 'safety' ? <ContentSafetyAdminPanel /> : null}

          {activeTab === 'releases' ? <ReleaseAdminPanel /> : null}

          {activeTab === 'users' ? (
            <UsersPanel
              currentUser={currentUser}
              users={visibleUsers}
              rawCount={users.length}
              query={userQuery}
              status={userStatus}
              onQueryChange={setUserQuery}
              onStatusChange={setUserStatus}
              onToggleStatus={(user) => setConfirmState({ type: 'user-status', user })}
              onViewWorks={(user) => {
                setInitialWorksUserId(user.id)
                setInitialWorksUsername(user.username)
                setActiveTab('user-works')
              }}
            />
          ) : null}

          {activeTab === 'user-works' ? (
            <AdminUserWorksPanel initialUserId={initialWorksUserId} initialUsername={initialWorksUsername} />
          ) : null}

          {activeTab === 'codes' ? (
            <CodesPanel
              codes={visibleCodes}
              rawCount={codes.length}
              selectedIds={selectedCodeIds}
              query={codeQuery}
              status={codeStatus}
              label={label}
              count={count}
              validDays={validDays}
              createdCodes={createdCodes}
              busy={busy}
              onQueryChange={setCodeQuery}
              onStatusChange={setCodeStatus}
              onLabelChange={setLabel}
              onCountChange={setCount}
              onValidDaysChange={setValidDays}
              onCreate={createCodes}
              onCopy={copyCode}
              onCopyCreated={copyCreatedCodes}
              onExportCreated={() => exportCodes(createdCodes, 'created-activation-codes.csv')}
              onExportSelected={() => exportCodes(selectedCodes, 'selected-activation-codes.csv')}
              onSelect={(id, selected) => {
                setSelectedCodeIds((current) => {
                  const next = new Set(current)
                  if (selected) next.add(id)
                  else next.delete(id)
                  return next
                })
              }}
              onSelectAll={(selected) => {
                setSelectedCodeIds(selected ? new Set(visibleCodes.map((code) => code.id)) : new Set())
              }}
              onEdit={setEditingCode}
              onToggleStatus={(code) => setConfirmState({ type: 'code-disable', code })}
              onDelete={(code) => setConfirmState({ type: 'code-delete', code })}
              onBatchDisable={() => setConfirmState({ type: 'codes-disable' })}
              onBatchDelete={() => setConfirmState({ type: 'codes-delete' })}
            />
          ) : null}

          {activeTab === 'ops' ? (
            <OpsPanel
              maintenance={taskMaintenance}
              stats={overviewStats}
              queueDepth={queueDepth}
              scheduler={schedulerStats}
              activeTasks={activeTasks}
              onToggleMaintenance={(enabled) => setConfirmState({ type: 'maintenance-toggle', enabled })}
              onRefresh={refreshAll}
            />
          ) : null}
        </div>
      </ControlCenterLayout>

      {selectedTask ? (
        <TaskDetailDrawer
          task={selectedTask}
          events={taskEvents}
          consoleLog={taskConsoleLog}
          loading={loadingTaskDetail}
          activeTab={taskDetailTab}
          onTabChange={setTaskDetailTab}
          onClose={() => {
            setSelectedTask(null)
            setTaskEvents([])
            setTaskConsoleLog('')
          }}
          onRefresh={() => openTaskDetail(selectedTask, taskDetailTab)}
        />
      ) : null}

      {editingCode ? (
        <ActivationCodeEditDialog
          code={editingCode}
          saving={busy}
          onClose={() => setEditingCode(null)}
          onSave={saveActivationCode}
        />
      ) : null}

      <HistoryCleanupScopeDialog
        open={taskCleanupPickerOpen}
        title="清理任务历史"
        description="只清理已完成、失败和已取消的任务记录；排队中和运行中的任务始终保留。"
        filteredLabel="清理当前筛选下的已结束任务"
        filteredDescription={taskDateRangeInvalid ? '开始日期不能晚于结束日期，请先修正日期范围。' : hasTaskCleanupFilters ? '沿用当前用户、状态、队列、搜索词和日期筛选，先计算可清理数量。' : '当前没有筛选条件，请先设置筛选条件或选择清理全部已结束任务。'}
        filteredDisabled={!hasTaskCleanupFilters || taskDateRangeInvalid}
        allLabel="清理全部已结束任务"
        allDescription="忽略当前筛选，清理所有终态任务记录；项目、成片和业务文件不会删除。"
        busyScope={taskCleanupPreviewScope}
        onSelect={previewTaskCleanup}
        onClose={() => {
          if (!taskCleanupPreviewScope) setTaskCleanupPickerOpen(false)
        }}
      />

      <ConfirmDialogB
        open={!!confirmState}
        title={confirmTitle(confirmState)}
        description={confirmDescription(confirmState, selectedCodes.length)}
        confirmLabel={confirmLabel(confirmState)}
        busy={confirmBusy}
        tone={confirmTone(confirmState)}
        onCancel={() => {
          if (!confirmBusy) setConfirmState(null)
        }}
        onConfirm={executeConfirm}
      />
    </>
  )
}

function AdminStatusBar({
  loading,
  autoRefresh,
  lastUpdatedAt,
  maintenance,
  onRefresh,
  onToggleAutoRefresh,
}: {
  loading: boolean
  autoRefresh: boolean
  lastUpdatedAt: string
  maintenance: TaskMaintenanceState | null
  onRefresh: () => void
  onToggleAutoRefresh: () => void
}) {
  const active = Number(maintenance?.active_counts?.active || 0)
  return (
    <div className={`flex flex-wrap items-center justify-between gap-3 rounded-2xl border px-4 py-3 ${maintenance?.enabled ? 'border-amber-200 bg-amber-50' : 'border-emerald-100 bg-emerald-50/70'}`}>
      <div className="flex min-w-0 flex-wrap items-center gap-2 text-sm">
        <span className={`inline-flex items-center gap-2 rounded-full px-3 py-1.5 text-xs font-semibold ${maintenance?.enabled ? 'bg-amber-100 text-amber-800' : 'bg-emerald-100 text-emerald-800'}`}>
          {maintenance?.enabled ? <PauseCircle size={14} /> : <CheckCircle2 size={14} />}
          {maintenance?.enabled ? `维护中，在途 ${active}` : '服务正常'}
        </span>
        <span className="text-xs font-medium text-slate-500">
          自动刷新 {autoRefresh ? '5s' : '已暂停'} · 最后更新 {lastUpdatedAt ? relativeTime(lastUpdatedAt) : '尚未更新'}
        </span>
      </div>
      <div className="flex items-center gap-2">
        <button
          type="button"
          onClick={onToggleAutoRefresh}
          className="inline-flex h-9 items-center gap-2 rounded-xl border border-slate-200 bg-white px-3 text-xs font-semibold text-slate-700 transition hover:border-violet-200 hover:text-violet-700"
        >
          {autoRefresh ? <PauseCircle size={14} /> : <PlayCircle size={14} />}
          {autoRefresh ? '暂停刷新' : '开启刷新'}
        </button>
        <button
          type="button"
          onClick={onRefresh}
          className="inline-flex h-9 items-center gap-2 rounded-xl border border-slate-200 bg-white px-3 text-xs font-semibold text-slate-700 transition hover:border-violet-200 hover:text-violet-700"
        >
          <RefreshCw size={14} className={loading ? 'animate-spin' : ''} />
          刷新
        </button>
      </div>
    </div>
  )
}

function OverviewPanel({
  stats,
  todayStats,
  queueDepth,
  tasks,
  activeUsers,
  availableCodes,
  maintenance,
  onOpenTask,
  onGoTasks,
  onGoOps,
}: {
  stats: { pending: number; running: number; completed: number; failed: number; cancelled: number }
  todayStats: { completed: number; failed: number; cancelled: number }
  queueDepth: { gpu: number; cpu: number; io: number; default: number; active: number }
  tasks: AdminTaskRecord[]
  activeUsers: number
  availableCodes: number
  maintenance: TaskMaintenanceState | null
  onOpenTask: (task: AdminTaskRecord) => void
  onGoTasks: (status: string) => void
  onGoOps: () => void
}) {
  const recentFailed = tasks.filter((task) => task.status === 'failed').slice(0, 5)
  return (
    <div className="grid min-h-0 gap-5 xl:grid-cols-[1fr_360px]">
      <section className="space-y-5">
        <div className="grid gap-3 md:grid-cols-3 xl:grid-cols-6">
          <MetricButton label="排队" value={stats.pending} tone="amber" onClick={() => onGoTasks('pending')} />
          <MetricButton label="运行" value={stats.running} tone="blue" onClick={() => onGoTasks('running')} />
          <MetricButton label="今日完成" value={todayStats.completed} tone="emerald" onClick={() => onGoTasks('completed')} />
          <MetricButton label="今日失败" value={todayStats.failed} tone="red" onClick={() => onGoTasks('failed')} />
          <MetricButton label="活跃用户" value={activeUsers} tone="slate" />
          <MetricButton label="可用卡密" value={availableCodes} tone="emerald" />
        </div>

        <div className="rounded-2xl border border-slate-200 bg-white">
          <div className="flex items-center justify-between border-b border-slate-100 px-5 py-4">
            <div>
              <h3 className="text-sm font-semibold text-slate-900">最近失败任务</h3>
              <p className="mt-1 text-xs text-slate-500">用于快速定位当前最影响用户的错误。</p>
            </div>
            <button type="button" onClick={() => onGoTasks('failed')} className="text-xs font-semibold text-violet-600 hover:text-violet-700">
              查看全部
            </button>
          </div>
          {recentFailed.length === 0 ? (
            <EmptyState icon={<CheckCircle2 size={28} />} title="暂无失败任务" detail="最近任务页中没有失败记录。" />
          ) : (
            <div className="divide-y divide-slate-100">
              {recentFailed.map((task) => (
                <button
                  key={task.task_id}
                  type="button"
                  onClick={() => onOpenTask(task)}
                  className="grid w-full gap-3 px-5 py-4 text-left transition hover:bg-slate-50 md:grid-cols-[1.2fr_1fr_auto]"
                >
                  <div className="min-w-0">
                    <div className="text-sm font-semibold text-slate-900">{taskTypeLabel(task.task_type)}</div>
                    <div className="mt-1 line-clamp-2 text-xs text-red-600">{neutralizeRendererDisplayText(task.error || task.message || '任务失败')}</div>
                  </div>
                  <div className="min-w-0 text-xs text-slate-500">
                    <div>{taskUserLabel(task)}</div>
                    <div className="mt-1">{task.project_name || '单独操作'}</div>
                  </div>
                  <div className="text-xs text-slate-400">{relativeTime(task.updated_at || task.created_at)}</div>
                </button>
              ))}
            </div>
          )}
        </div>
      </section>

      <aside className="space-y-5">
        <div className={`rounded-2xl border px-5 py-4 ${maintenance?.enabled ? 'border-amber-200 bg-amber-50' : 'border-slate-200 bg-white'}`}>
          <div className="flex items-start justify-between gap-3">
            <div>
              <h3 className="text-sm font-semibold text-slate-900">维护状态</h3>
              <p className="mt-2 text-sm text-slate-600">
                {maintenance?.enabled ? '已暂停接收新任务，等待在途任务排空。' : '正常接收用户提交的新任务。'}
              </p>
            </div>
            <StatusPill status={maintenance?.enabled ? 'pending' : 'completed'} label={maintenance?.enabled ? '维护中' : '正常'} />
          </div>
          <div className="mt-4 grid grid-cols-3 gap-2 text-center">
            <MiniStat label="排队" value={Number(maintenance?.active_counts?.pending || 0)} />
            <MiniStat label="运行" value={Number(maintenance?.active_counts?.running || 0)} />
            <MiniStat label="在途" value={Number(maintenance?.active_counts?.active || 0)} />
          </div>
          <button type="button" onClick={onGoOps} className="mt-4 h-9 w-full rounded-xl border border-slate-200 bg-white text-xs font-semibold text-slate-700 transition hover:border-violet-200 hover:text-violet-700">
            进入系统运维
          </button>
        </div>

        <div className="rounded-2xl border border-slate-200 bg-white px-5 py-4">
          <h3 className="text-sm font-semibold text-slate-900">队列深度</h3>
          <div className="mt-4 space-y-3">
            <QueueDepth label="GPU" value={queueDepth.gpu} />
            <QueueDepth label="CPU" value={queueDepth.cpu} />
            <QueueDepth label="IO" value={queueDepth.io} />
          </div>
        </div>
      </aside>
    </div>
  )
}

function TasksPanel({
  tasks,
  total,
  loading,
  users,
  page,
  pageSize,
  canPageBack,
  canPageNext,
  status,
  queue,
  userId,
  query,
  dateFrom,
  dateTo,
  onStatusChange,
  onQueueChange,
  onUserChange,
  onQueryChange,
  onDateFromChange,
  onDateToChange,
  onPageChange,
  onOpenTask,
  onRetry,
  onCancel,
  onCleanup,
}: {
  tasks: AdminTaskRecord[]
  total: number
  loading: boolean
  users: AuthUser[]
  page: number
  pageSize: number
  canPageBack: boolean
  canPageNext: boolean
  status: string
  queue: string
  userId: string
  query: string
  dateFrom: string
  dateTo: string
  onStatusChange: (value: string) => void
  onQueueChange: (value: string) => void
  onUserChange: (value: string) => void
  onQueryChange: (value: string) => void
  onDateFromChange: (value: string) => void
  onDateToChange: (value: string) => void
  onPageChange: (value: number) => void
  onOpenTask: (task: AdminTaskRecord, tab?: 'events' | 'log') => void
  onRetry: (task: AdminTaskRecord) => void
  onCancel: (task: AdminTaskRecord) => void
  onCleanup: () => void
}) {
  return (
    <section className="flex min-h-0 flex-1 flex-col rounded-2xl border border-slate-200 bg-white">
      <div className="border-b border-slate-100 px-5 py-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 className="text-lg font-bold text-slate-950">任务队列</h2>
            <p className="mt-1 text-xs text-slate-500">筛选、追踪、重试失败任务，并查看事件时间线与后端日志。</p>
          </div>
          <div className="flex items-center gap-3">
            <span className="text-xs font-medium text-slate-500">共 {total} 条</span>
            <button type="button" onClick={onCleanup} disabled={loading} className="inline-flex h-9 items-center gap-2 rounded-xl border border-rose-200 bg-white px-3 text-xs font-semibold text-rose-600 transition hover:bg-rose-50 disabled:cursor-not-allowed disabled:opacity-40">
              <Trash2 size={14} />清理已结束任务
            </button>
          </div>
        </div>
        <div className="mt-4 grid gap-3 xl:grid-cols-[1.2fr_120px_120px_180px_140px_140px]">
          <SearchField value={query} onChange={onQueryChange} placeholder="搜索用户 / 项目 / 任务ID / 类型" />
          <SelectField value={status} onChange={onStatusChange} options={taskStatusOptions} />
          <SelectField value={queue} onChange={onQueueChange} options={queueOptions} />
          <SelectField value={userId} onChange={onUserChange} options={[{ value: '', label: '全部用户' }, ...users.map((user) => ({ value: user.id, label: user.username }))]} />
          <input type="date" value={dateFrom} onChange={(event) => onDateFromChange(event.target.value)} className={inputClassName} />
          <input type="date" value={dateTo} onChange={(event) => onDateToChange(event.target.value)} className={inputClassName} />
        </div>
      </div>

      <div className="custom-scrollbar min-h-0 flex-1 overflow-auto">
        <table className="w-full min-w-[1040px] border-separate border-spacing-0">
          <thead className="sticky top-0 z-10 bg-slate-50 text-left text-xs font-medium text-slate-500">
            <tr>
              <th className="border-b border-slate-200 px-4 py-3">状态</th>
              <th className="border-b border-slate-200 px-4 py-3">任务</th>
              <th className="border-b border-slate-200 px-4 py-3">用户</th>
              <th className="border-b border-slate-200 px-4 py-3">项目/步骤</th>
              <th className="border-b border-slate-200 px-4 py-3">队列·Worker</th>
              <th className="border-b border-slate-200 px-4 py-3">进度</th>
              <th className="border-b border-slate-200 px-4 py-3">时间</th>
              <th className="border-b border-slate-200 px-4 py-3 text-right">操作</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100 text-sm">
            {tasks.map((task) => (
              <TaskRow
                key={task.task_id}
                task={task}
                onOpenTask={onOpenTask}
                onRetry={onRetry}
                onCancel={onCancel}
              />
            ))}
          </tbody>
        </table>
        {tasks.length === 0 ? (
          <EmptyState
            icon={loading ? <Loader2 className="animate-spin" size={28} /> : <Activity size={28} />}
            title={loading ? '正在加载任务' : '没有匹配任务'}
            detail="调整筛选条件后再试。"
          />
        ) : null}
      </div>

      <div className="flex items-center justify-between border-t border-slate-100 px-5 py-3 text-xs text-slate-500">
        <span>
          第 {tasks.length > 0 ? page * pageSize + 1 : 0}-{tasks.length > 0 ? page * pageSize + tasks.length : 0} 条 / 共 {total} 条
        </span>
        <div className="flex gap-2">
          <button type="button" disabled={!canPageBack} onClick={() => onPageChange(Math.max(page - 1, 0))} className={pagerButtonClassName}>
            <ChevronLeft size={14} /> 上一页
          </button>
          <button type="button" disabled={!canPageNext} onClick={() => onPageChange(page + 1)} className={pagerButtonClassName}>
            下一页 <ChevronRight size={14} />
          </button>
        </div>
      </div>
    </section>
  )
}

function TaskRow({
  task,
  onOpenTask,
  onRetry,
  onCancel,
}: {
  task: AdminTaskRecord
  onOpenTask: (task: AdminTaskRecord, tab?: 'events' | 'log') => void
  onRetry: (task: AdminTaskRecord) => void
  onCancel: (task: AdminTaskRecord) => void
}) {
  const progress = displayTaskProgressPercent(task)
  const message = neutralizeRendererDisplayText(task.error || task.message || task.next_message || '')
  const worker = task.worker_id || task.last_worker_id || (task.status === 'pending' ? `预计第 ${task.queue_position || '-'} 位` : '-')
  return (
    <tr className="align-top transition hover:bg-slate-50">
      <td className="px-4 py-3"><StatusPill status={task.status} /></td>
      <td className="px-4 py-3">
        <button type="button" onClick={() => onOpenTask(task)} className="text-left">
          <div className="font-semibold text-slate-900">{taskTypeLabel(task.task_type)}</div>
          <div className="mt-1 font-mono text-xs text-slate-400">{task.task_id}</div>
          {message ? <div className="mt-1 line-clamp-2 max-w-[260px] text-xs text-slate-500">{message}</div> : null}
        </button>
      </td>
      <td className="px-4 py-3">
        <div className="font-medium text-slate-800">{taskUserLabel(task)}</div>
        <div className="mt-1 max-w-[180px] break-all font-mono text-xs text-slate-400">{task.user_id || '-'}</div>
      </td>
      <td className="px-4 py-3">
        <div className="font-medium text-slate-800">{task.project_name || '单独操作'}</div>
        <div className="mt-1 text-xs text-slate-500">{task.step_key ? stepLabel(task.step_key) : '-'}</div>
      </td>
      <td className="px-4 py-3">
        <div className="font-medium text-slate-800">{queueLabel(task.queue_name)}</div>
        <div className="mt-1 font-mono text-xs text-slate-500">{worker}</div>
        {task.lease_expires_at && task.status === 'running' ? (
          <div className="mt-1 text-xs text-amber-600">租约 {relativeTime(task.lease_expires_at)}</div>
        ) : null}
      </td>
      <td className="px-4 py-3">
        {shouldShowTaskProgress(task) ? (
          <div className="min-w-[110px]">
            <div className="h-1.5 overflow-hidden rounded-full bg-slate-200">
              <div className={`h-full rounded-full ${task.status === 'failed' ? 'bg-red-500' : 'bg-violet-500'}`} style={{ width: `${progress}%` }} />
            </div>
            <div className="mt-1 text-right font-mono text-xs text-slate-500">{Math.round(progress)}%</div>
          </div>
        ) : <span className="text-xs text-slate-400">-</span>}
      </td>
      <td className="px-4 py-3 text-xs text-slate-500">
        <div>{relativeTime(task.updated_at || task.created_at)}</div>
        <div className="mt-1">{formatDateTime(task.created_at)}</div>
      </td>
      <td className="px-4 py-3">
        <div className="flex justify-end gap-2">
          <IconButton title="查看事件" onClick={() => onOpenTask(task, 'events')}><Eye size={14} /></IconButton>
          <IconButton title="查看日志" onClick={() => onOpenTask(task, 'log')}><Activity size={14} /></IconButton>
          {task.status === 'failed' || task.status === 'cancelled' ? (
            <IconButton title="重试" onClick={() => onRetry(task)}><RotateCcw size={14} /></IconButton>
          ) : null}
          {task.status === 'pending' ? (
            <IconButton title="取消排队任务" tone="danger" onClick={() => onCancel(task)}><X size={14} /></IconButton>
          ) : null}
        </div>
      </td>
    </tr>
  )
}

function UsersPanel({
  currentUser,
  users,
  rawCount,
  query,
  status,
  onQueryChange,
  onStatusChange,
  onToggleStatus,
  onViewWorks,
}: {
  currentUser: AuthUser
  users: AuthUser[]
  rawCount: number
  query: string
  status: string
  onQueryChange: (value: string) => void
  onStatusChange: (value: string) => void
  onToggleStatus: (user: AuthUser) => void
  onViewWorks: (user: AuthUser) => void
}) {
  return (
    <section className="flex min-h-0 flex-1 flex-col rounded-2xl border border-slate-200 bg-white">
      <div className="border-b border-slate-100 px-5 py-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 className="text-lg font-bold text-slate-950">用户管理</h2>
            <p className="mt-1 text-xs text-slate-500">共 {rawCount} 个账号，支持快速停用和恢复。</p>
          </div>
        </div>
        <div className="mt-4 grid gap-3 md:grid-cols-[1fr_160px]">
          <SearchField value={query} onChange={onQueryChange} placeholder="搜索账号 / 用户ID" />
          <SelectField value={status} onChange={onStatusChange} options={[
            { value: '', label: '全部状态' },
            { value: 'active', label: '正常' },
            { value: 'disabled', label: '停用' },
          ]} />
        </div>
      </div>
      <div className="custom-scrollbar min-h-0 flex-1 overflow-auto">
        <table className="w-full min-w-[860px] border-separate border-spacing-0">
          <thead className="sticky top-0 bg-slate-50 text-left text-xs font-medium text-slate-500">
            <tr>
              <th className="border-b border-slate-200 px-4 py-3">账号</th>
              <th className="border-b border-slate-200 px-4 py-3">角色</th>
              <th className="border-b border-slate-200 px-4 py-3">状态</th>
              <th className="border-b border-slate-200 px-4 py-3">到期</th>
              <th className="border-b border-slate-200 px-4 py-3">最近登录</th>
              <th className="border-b border-slate-200 px-4 py-3 text-right">操作</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100 text-sm">
            {users.map((user) => (
              <tr key={user.id} className="hover:bg-slate-50">
                <td className="px-4 py-3">
                  <div className="font-semibold text-slate-900">{user.username}</div>
                  <div className="mt-1 font-mono text-xs text-slate-400">{user.id}</div>
                </td>
                <td className="px-4 py-3 text-slate-700">{user.role}</td>
                <td className="px-4 py-3"><UserStatusPill status={user.status} /></td>
                <td className="px-4 py-3 text-slate-600">{user.expires_at || '长期'}</td>
                <td className="px-4 py-3 text-slate-500">{user.last_login_at ? relativeTime(user.last_login_at) : '-'}</td>
                <td className="px-4 py-3 text-right">
                  <div className="flex justify-end gap-2">
                    <button
                      type="button"
                      onClick={() => onViewWorks(user)}
                      className="h-8 rounded-xl border border-violet-200 bg-violet-50 px-3 text-xs font-semibold text-violet-700 transition hover:border-violet-300 hover:bg-violet-100"
                    >
                      查看作品
                    </button>
                    <button
                      type="button"
                      disabled={user.id === currentUser.id}
                      onClick={() => onToggleStatus(user)}
                      className="h-8 rounded-xl border border-slate-200 bg-white px-3 text-xs font-semibold text-slate-700 transition hover:border-violet-200 hover:text-violet-700 disabled:cursor-not-allowed disabled:opacity-40"
                    >
                      {user.status === 'active' ? '停用' : '启用'}
                    </button>
                  </div>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        {users.length === 0 ? <EmptyState icon={<Users size={28} />} title="没有匹配用户" detail="调整搜索或筛选条件后再试。" /> : null}
      </div>
    </section>
  )
}

function CodesPanel({
  codes,
  rawCount,
  selectedIds,
  query,
  status,
  label,
  count,
  validDays,
  createdCodes,
  busy,
  onQueryChange,
  onStatusChange,
  onLabelChange,
  onCountChange,
  onValidDaysChange,
  onCreate,
  onCopy,
  onCopyCreated,
  onExportCreated,
  onExportSelected,
  onSelect,
  onSelectAll,
  onEdit,
  onToggleStatus,
  onDelete,
  onBatchDisable,
  onBatchDelete,
}: {
  codes: ActivationCodeRecord[]
  rawCount: number
  selectedIds: Set<string>
  query: string
  status: string
  label: string
  count: number
  validDays: number
  createdCodes: CreatedActivationCode[]
  busy: boolean
  onQueryChange: (value: string) => void
  onStatusChange: (value: string) => void
  onLabelChange: (value: string) => void
  onCountChange: (value: number) => void
  onValidDaysChange: (value: number) => void
  onCreate: () => void
  onCopy: (value: string) => void
  onCopyCreated: () => void
  onExportCreated: () => void
  onExportSelected: () => void
  onSelect: (id: string, selected: boolean) => void
  onSelectAll: (selected: boolean) => void
  onEdit: (code: ActivationCodeRecord) => void
  onToggleStatus: (code: ActivationCodeRecord) => void
  onDelete: (code: ActivationCodeRecord) => void
  onBatchDisable: () => void
  onBatchDelete: () => void
}) {
  const allSelected = codes.length > 0 && codes.every((code) => selectedIds.has(code.id))
  return (
    <section className="flex min-h-0 flex-1 flex-col gap-4">
      <div className="rounded-2xl border border-slate-200 bg-white px-5 py-4">
        <div className="mb-4 flex items-center gap-2 text-sm font-semibold text-slate-900">
          <KeyRound size={16} className="text-violet-600" />
          生成卡密
        </div>
        <div className="grid gap-3 xl:grid-cols-[1fr_120px_140px_auto]">
          <TextField label="备注" value={label} onChange={onLabelChange} placeholder="例如：7月测试用户" />
          <NumberField label="数量" value={count} min={1} max={100} onChange={onCountChange} />
          <NumberField label="有效天数" value={validDays} min={1} max={3650} onChange={onValidDaysChange} />
          <div className="flex items-end">
            <button type="button" onClick={onCreate} disabled={busy} className="h-10 rounded-xl bg-violet-600 px-5 text-sm font-semibold text-white shadow-sm transition hover:bg-violet-700 disabled:bg-slate-300">
              {busy ? '生成中...' : '生成'}
            </button>
          </div>
        </div>
        {createdCodes.length > 0 ? (
          <div className="mt-4 rounded-2xl border border-emerald-200 bg-emerald-50 px-4 py-3">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div className="text-sm font-semibold text-emerald-900">本次生成 {createdCodes.length} 个卡密</div>
              <div className="flex gap-2">
                <button type="button" onClick={onCopyCreated} className={smallButtonClassName}><Copy size={14} />全部复制</button>
                <button type="button" onClick={onExportCreated} className={smallButtonClassName}><Download size={14} />导出 CSV</button>
              </div>
            </div>
            <div className="mt-3 grid gap-2 md:grid-cols-2">
              {createdCodes.slice(0, 6).map((item) => (
                <button key={item.id} type="button" onClick={() => onCopy(item.code)} className="min-w-0 rounded-xl border border-emerald-200 bg-white px-3 py-2 text-left font-mono text-xs font-semibold text-emerald-900">
                  {item.code}
                </button>
              ))}
            </div>
          </div>
        ) : null}
      </div>

      <div className="flex min-h-0 flex-1 flex-col rounded-2xl border border-slate-200 bg-white">
        <div className="border-b border-slate-100 px-5 py-4">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <h2 className="text-lg font-bold text-slate-950">卡密管理</h2>
              <p className="mt-1 text-xs text-slate-500">共 {rawCount} 张卡密，当前显示 {codes.length} 张。</p>
            </div>
            {selectedIds.size > 0 ? (
              <div className="flex gap-2">
                <button type="button" onClick={onBatchDisable} className={smallButtonClassName}>停用所选</button>
                <button type="button" onClick={onExportSelected} className={smallButtonClassName}><Download size={14} />导出所选</button>
                <button type="button" onClick={onBatchDelete} className={dangerSmallButtonClassName}><Trash2 size={14} />删除所选</button>
              </div>
            ) : null}
          </div>
          <div className="mt-4 grid gap-3 md:grid-cols-[1fr_160px]">
            <SearchField value={query} onChange={onQueryChange} placeholder="搜索卡号 / 备注 / 绑定账号" />
            <SelectField value={status} onChange={onStatusChange} options={[
              { value: '', label: '全部状态' },
              { value: 'active', label: '可用' },
              { value: 'used', label: '已使用' },
              { value: 'disabled', label: '已停用' },
            ]} />
          </div>
        </div>
        <div className="custom-scrollbar min-h-0 flex-1 overflow-auto">
          <table className="w-full min-w-[980px] border-separate border-spacing-0">
            <thead className="sticky top-0 bg-slate-50 text-left text-xs font-medium text-slate-500">
              <tr>
                <th className="w-10 border-b border-slate-200 px-4 py-3">
                  <input type="checkbox" checked={allSelected} onChange={(event) => onSelectAll(event.target.checked)} />
                </th>
                <th className="border-b border-slate-200 px-4 py-3">卡号</th>
                <th className="border-b border-slate-200 px-4 py-3">备注</th>
                <th className="border-b border-slate-200 px-4 py-3">状态</th>
                <th className="border-b border-slate-200 px-4 py-3">绑定账号</th>
                <th className="border-b border-slate-200 px-4 py-3">过期时间</th>
                <th className="border-b border-slate-200 px-4 py-3 text-right">操作</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100 text-sm">
              {codes.map((code) => (
                <tr key={code.id} className="hover:bg-slate-50">
                  <td className="px-4 py-3"><input type="checkbox" checked={selectedIds.has(code.id)} onChange={(event) => onSelect(code.id, event.target.checked)} /></td>
                  <td className="px-4 py-3">
                    <button type="button" onClick={() => onCopy(code.code || code.id)} className="inline-flex items-center gap-2 font-mono text-xs font-semibold text-emerald-800">
                      {code.code || code.id}<Copy size={13} />
                    </button>
                  </td>
                  <td className="px-4 py-3 text-slate-700">{code.label || '-'}</td>
                  <td className="px-4 py-3"><UserStatusPill status={code.status} /></td>
                  <td className="px-4 py-3 text-slate-700">{code.bound_username || (code.user_id ? code.user_id : '-')}</td>
                  <td className="px-4 py-3 text-slate-500">{code.expires_at || '长期'}</td>
                  <td className="px-4 py-3">
                    <div className="flex justify-end gap-2">
                      <button type="button" onClick={() => onEdit(code)} className={smallButtonClassName}>编辑</button>
                      {code.status !== 'used' ? <button type="button" onClick={() => onToggleStatus(code)} className={smallButtonClassName}>{code.status === 'active' ? '停用' : '启用'}</button> : null}
                      <button type="button" onClick={() => onDelete(code)} className={dangerSmallButtonClassName}><Trash2 size={14} />删除</button>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {codes.length === 0 ? <EmptyState icon={<Ticket size={28} />} title="没有匹配卡密" detail="调整搜索或筛选条件后再试。" /> : null}
        </div>
      </div>
    </section>
  )
}

function OpsPanel({
  maintenance,
  stats,
  queueDepth,
  scheduler,
  activeTasks,
  onToggleMaintenance,
  onRefresh,
}: {
  maintenance: TaskMaintenanceState | null
  stats: { pending: number; running: number; completed: number; failed: number; cancelled: number }
  queueDepth: { gpu: number; cpu: number; io: number; default: number; active: number }
  scheduler: TaskSchedulerSnapshot | null
  activeTasks: number
  onToggleMaintenance: (enabled: boolean) => void
  onRefresh: () => void
}) {
  const schedulerQueues = scheduler?.queues || []
  const activeSchedulerQueues = schedulerQueues.filter((queue) => queue.pending > 0 || queue.running > 0).length

  return (
    <section className="space-y-5">
      <div className={`rounded-2xl border px-5 py-5 ${maintenance?.enabled ? 'border-amber-200 bg-amber-50' : 'border-slate-200 bg-white'}`}>
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div>
            <h2 className="text-lg font-bold text-slate-950">维护模式</h2>
            <p className="mt-2 max-w-2xl text-sm leading-6 text-slate-600">
              {maintenance?.enabled
                ? `已暂停接收新任务。当前在途任务 ${activeTasks} 个，排空后可以安全重启 worker 或调整显卡。`
                : '开启维护模式后，新任务会被拒绝，已进入队列或运行中的任务继续处理。'}
            </p>
            {maintenance?.message ? <div className="mt-2 text-sm font-medium text-amber-700">{maintenance.message}</div> : null}
          </div>
          <button
            type="button"
            onClick={() => onToggleMaintenance(!maintenance?.enabled)}
            className={`inline-flex h-10 items-center gap-2 rounded-xl px-4 text-sm font-semibold shadow-sm transition ${maintenance?.enabled ? 'bg-emerald-600 text-white hover:bg-emerald-700' : 'bg-amber-500 text-white hover:bg-amber-600'}`}
          >
            {maintenance?.enabled ? <PlayCircle size={16} /> : <PauseCircle size={16} />}
            {maintenance?.enabled ? '恢复接单' : '暂停接单'}
          </button>
        </div>
        <div className="mt-5 grid gap-3 md:grid-cols-3">
          <MiniStat label="排队任务" value={stats.pending} />
          <MiniStat label="运行任务" value={stats.running} />
          <MiniStat label="失败任务" value={stats.failed} />
        </div>
      </div>

      <div className="overflow-hidden rounded-2xl border border-slate-200 bg-white">
        <div className="border-b border-slate-200 px-5 py-5">
          <div className="flex flex-wrap items-start justify-between gap-4">
            <div>
              <div className="flex flex-wrap items-center gap-2">
                <h2 className="text-lg font-bold text-slate-950">自动任务多用户公平调度</h2>
                <span className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 text-xs font-semibold ring-1 ${scheduler?.enabled ? 'bg-emerald-50 text-emerald-700 ring-emerald-100' : 'bg-slate-100 text-slate-600 ring-slate-200'}`}>
                  <Circle size={8} fill="currentColor" />
                  {scheduler?.enabled ? '运行中' : '未启用'}
                </span>
              </div>
              <p className="mt-2 max-w-3xl text-sm leading-6 text-slate-600">
                自动流水线在各资源队列内按用户公平轮转；没有竞争时可使用全部空闲容量。手动操作仍保留交互优先级，不会被自动任务积压长期挡住。
              </p>
            </div>
            <div className="flex flex-wrap gap-2 text-xs font-semibold text-slate-600">
              <span className="rounded-lg bg-violet-50 px-2.5 py-1.5 text-violet-700">自动任务在途上限 {scheduler?.workflow_active_item_limit ?? '-'}</span>
              <span className="rounded-lg bg-violet-50 px-2.5 py-1.5 text-violet-700">自动 GPU 待领取上限 {scheduler?.workflow_gpu_pending_limit ?? '-'}</span>
              <span className="rounded-lg bg-slate-100 px-2.5 py-1.5">通用任务在途上限 {scheduler?.user_active_limit ?? '-'}</span>
              <span className="rounded-lg bg-slate-100 px-2.5 py-1.5">通用每分钟提交上限 {scheduler?.submissions_per_minute ?? '-'}</span>
            </div>
          </div>

          <div className="mt-5 grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
            <SchedulerFlag label="公平领取" enabled={!!scheduler?.enabled} detail="按用户份额轮转" />
            <SchedulerFlag label="提交保护" enabled={!!scheduler?.admission_control_enabled} detail="限制积压与重复提交" />
            <SchedulerFlag label="等待老化" enabled={!!scheduler?.priority_aging_enabled} detail="避免低优先级长期等待" />
            <SchedulerFlag label="耗时加权" enabled={!!scheduler?.duration_weighted_enabled} detail="按历史耗时平衡资源" />
          </div>

          <div className="mt-5 flex flex-wrap items-center gap-x-6 gap-y-2 border-t border-slate-100 pt-4 text-sm text-slate-600">
            <span><strong className="font-semibold text-slate-950">{schedulerQueues.length}</strong> 个资源队列</span>
            <span><strong className="font-semibold text-slate-950">{activeSchedulerQueues}</strong> 个队列有在途任务</span>
            <span><strong className="font-semibold text-slate-950">{schedulerQueues.reduce((total, queue) => total + queue.active_users, 0)}</strong> 个活跃用户队列份额</span>
          </div>
        </div>

        {schedulerQueues.length > 0 ? (
          <div className="space-y-4 bg-slate-50/60 p-4 sm:p-5">
            {schedulerQueues.map((queue) => <SchedulerQueueCard key={queue.queue_name} queue={queue} />)}
          </div>
        ) : (
          <div className="px-5 py-10 text-center">
            <Activity className="mx-auto text-slate-300" size={28} />
            <div className="mt-3 text-sm font-semibold text-slate-700">暂未收到调度快照</div>
            <p className="mt-1 text-xs text-slate-500">后端调度指标接入后，这里会展示每个队列的容量、公平度和用户份额。</p>
          </div>
        )}
      </div>

      <div className="rounded-2xl border border-slate-200 bg-white px-5 py-5">
        <div className="flex items-center justify-between gap-4">
          <div>
            <h2 className="text-lg font-bold text-slate-950">Worker / GPU 监控</h2>
            <p className="mt-2 text-sm text-slate-600">当前版本先展示队列与槽位相关任务数据；GPU 显存、温度和 Worker 心跳接口将在下一阶段接入。</p>
          </div>
          <button type="button" onClick={onRefresh} className={smallButtonClassName}><RefreshCw size={14} />刷新</button>
        </div>
        <div className="mt-5 grid gap-3 md:grid-cols-3">
          <QueueDepth label="GPU 活跃" value={queueDepth.gpu} />
          <QueueDepth label="等待队列" value={stats.pending} />
          <QueueDepth label="24h 需排查" value={stats.failed} tone="red" />
        </div>
      </div>
    </section>
  )
}

function SchedulerFlag({ label, enabled, detail }: { label: string; enabled: boolean; detail: string }) {
  return (
    <div className="flex items-center gap-3 rounded-xl bg-slate-50 px-3.5 py-3 ring-1 ring-inset ring-slate-100">
      <span className={`flex h-8 w-8 shrink-0 items-center justify-center rounded-lg ${enabled ? 'bg-emerald-100 text-emerald-700' : 'bg-slate-200 text-slate-500'}`}>
        {enabled ? <CheckCircle2 size={16} /> : <Circle size={15} />}
      </span>
      <div className="min-w-0">
        <div className="text-sm font-semibold text-slate-900">{label}</div>
        <div className="mt-0.5 truncate text-xs text-slate-500">{enabled ? detail : '当前未启用'}</div>
      </div>
    </div>
  )
}

function SchedulerQueueCard({ queue }: { queue: TaskQueueSchedulerSnapshot }) {
  const capacity = Math.max(Number(queue.capacity || 0), 0)
  const running = Math.max(Number(queue.running || 0), 0)
  const capacityPercent = capacity > 0 ? Math.min((running / capacity) * 100, 100) : 0
  const fairnessTone = queue.active_users <= 1 || queue.jain_fairness_index >= 0.95
    ? 'text-emerald-700 bg-emerald-50 ring-emerald-100'
    : queue.jain_fairness_index >= 0.85
      ? 'text-amber-700 bg-amber-50 ring-amber-100'
      : 'text-red-700 bg-red-50 ring-red-100'

  return (
    <section className="overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-sm shadow-slate-200/40">
      <div className="flex flex-wrap items-start justify-between gap-4 border-b border-slate-100 px-4 py-4 sm:px-5">
        <div className="min-w-[180px] flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <h3 className="text-base font-bold text-slate-950">{queueLabel(queue.queue_name)}</h3>
            <span className={`rounded-full px-2.5 py-1 text-xs font-semibold ring-1 ${fairnessTone}`}>
              Jain {formatSchedulerNumber(queue.jain_fairness_index, 3)}
            </span>
          </div>
          <div className="mt-3 h-1.5 max-w-sm overflow-hidden rounded-full bg-slate-100" aria-label={`${queueLabel(queue.queue_name)}运行槽位使用率`}>
            <div className="h-full rounded-full bg-violet-500 transition-[width] duration-300" style={{ width: `${capacityPercent}%` }} />
          </div>
          <p className="mt-2 text-xs text-slate-500">正在使用 {running}/{capacity || 0} 个执行槽</p>
        </div>
        <div className="grid w-full grid-cols-2 gap-x-6 gap-y-3 sm:w-auto sm:grid-cols-3 lg:grid-cols-6">
          <SchedulerMetric label="容量" value={capacity} />
          <SchedulerMetric label="活跃用户" value={queue.active_users} />
          <SchedulerMetric label="排队" value={queue.pending} />
          <SchedulerMetric label="运行" value={queue.running} />
          <SchedulerMetric label="基础份额" value={queue.fair_share} />
          <SchedulerMetric label="等待 P95" value={formatSchedulerDuration(queue.wait_p95_seconds)} />
        </div>
      </div>

      {queue.users.length > 0 ? (
        <div className="overflow-x-auto">
          <table className="min-w-[1080px] w-full text-left text-xs">
            <thead className="bg-slate-50 text-[11px] font-semibold uppercase tracking-wide text-slate-500">
              <tr>
                <th className="px-4 py-2.5 sm:px-5">用户</th>
                <th className="px-3 py-2.5">排队 / 运行</th>
                <th className="px-3 py-2.5">公平份额</th>
                <th className="px-3 py-2.5">虚拟运行量</th>
                <th className="px-3 py-2.5">累计执行</th>
                <th className="px-3 py-2.5">等待 P50 / P95</th>
                <th className="px-3 py-2.5">最长连续领取</th>
                <th className="px-3 py-2.5">限流次数</th>
                <th className="px-4 py-2.5 sm:px-5">最近领取</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {queue.users.map((user) => (
                <tr key={user.user_id} className="text-slate-600 hover:bg-violet-50/30">
                  <td className="px-4 py-3 sm:px-5">
                    <span className="font-mono font-semibold text-slate-900" title={user.user_id}>{shortId(user.user_id)}</span>
                  </td>
                  <td className="px-3 py-3"><strong className="text-amber-700">{user.pending}</strong> / <strong className="text-blue-700">{user.running}</strong></td>
                  <td className="px-3 py-3 font-semibold text-slate-900">{user.fair_share}</td>
                  <td className="px-3 py-3 tabular-nums">{formatSchedulerNumber(user.virtual_runtime, 1)}</td>
                  <td className="px-3 py-3"><span className="font-semibold text-slate-900">{user.completed}</span> / {formatSchedulerDuration(user.runtime_seconds)}</td>
                  <td className="px-3 py-3 tabular-nums">{formatSchedulerDuration(user.wait_p50_seconds)} / {formatSchedulerDuration(user.wait_p95_seconds)}</td>
                  <td className="px-3 py-3 tabular-nums">{user.max_consecutive_claims}</td>
                  <td className="px-3 py-3">
                    <span className={user.throttled_submissions > 0 ? 'font-semibold text-red-600' : 'text-slate-500'}>{user.throttled_submissions}</span>
                  </td>
                  <td className="px-4 py-3 text-slate-500 sm:px-5" title={formatDateTime(user.last_claimed_at)}>{user.last_claimed_at ? relativeTime(user.last_claimed_at) : '-'}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <div className="px-5 py-5 text-sm text-slate-500">当前没有活跃用户，队列处于空闲状态。</div>
      )}

      {queue.runtime_stats.length > 0 ? (
        <details className="group border-t border-slate-100">
          <summary className="flex cursor-pointer list-none items-center justify-between gap-3 px-4 py-3 text-xs font-semibold text-slate-600 hover:bg-slate-50 sm:px-5">
            <span>任务耗时基线（{queue.runtime_stats.length} 类）</span>
            <ChevronRight size={14} className="transition-transform group-open:rotate-90" />
          </summary>
          <div className="overflow-x-auto border-t border-slate-100">
            <table className="min-w-[620px] w-full text-left text-xs">
              <thead className="bg-slate-50 text-[11px] font-semibold text-slate-500">
                <tr><th className="px-4 py-2.5 sm:px-5">任务类型</th><th className="px-3 py-2.5">样本数</th><th className="px-3 py-2.5">EWMA</th><th className="px-3 py-2.5">最短</th><th className="px-4 py-2.5 sm:px-5">最长</th></tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {queue.runtime_stats.map((item) => (
                  <tr key={item.task_type} className="text-slate-600">
                    <td className="px-4 py-2.5 font-medium text-slate-900 sm:px-5">{taskTypeLabel(item.task_type)}</td>
                    <td className="px-3 py-2.5 tabular-nums">{item.samples}</td>
                    <td className="px-3 py-2.5 tabular-nums">{formatSchedulerDuration(item.ewma_seconds)}</td>
                    <td className="px-3 py-2.5 tabular-nums">{formatSchedulerDuration(item.min_seconds)}</td>
                    <td className="px-4 py-2.5 tabular-nums sm:px-5">{formatSchedulerDuration(item.max_seconds)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </details>
      ) : null}
    </section>
  )
}

function SchedulerMetric({ label, value }: { label: string; value: string | number }) {
  return (
    <div>
      <div className="text-[11px] font-semibold text-slate-400">{label}</div>
      <div className="mt-1 whitespace-nowrap text-sm font-bold tabular-nums text-slate-900">{value}</div>
    </div>
  )
}

function TaskDetailDrawer({
  task,
  events,
  consoleLog,
  loading,
  activeTab,
  onTabChange,
  onClose,
  onRefresh,
}: {
  task: AdminTaskRecord
  events: AdminTaskEvent[]
  consoleLog: string
  loading: boolean
  activeTab: 'events' | 'log'
  onTabChange: (tab: 'events' | 'log') => void
  onClose: () => void
  onRefresh: () => void
}) {
  const toast = useToast()
  const logBody = neutralizeRendererDisplayText(consoleLog || '暂无后端运行日志')
  const copyLog = async () => {
    const copied = await copyTextToClipboard(logBody)
    if (copied) toast.showSuccess('日志已复制')
    else toast.showInfo('复制失败，请手动复制')
  }
  const downloadLog = () => {
    downloadText(`task-log-${safeFilename(task.task_id)}.txt`, logBody)
    toast.showSuccess('日志已下载')
  }

  return (
    <ModalPortal>
      <div className="fixed inset-0 z-[120] bg-slate-950/35 backdrop-blur-sm" onClick={onClose}>
        <aside
          className="custom-scrollbar ml-auto flex h-full w-full max-w-[920px] flex-col overflow-hidden bg-white shadow-[-24px_0_80px_rgba(15,23,42,0.22)]"
          role="dialog"
          aria-modal="true"
          aria-label="任务详情"
          onClick={(event) => event.stopPropagation()}
        >
          <header className="border-b border-slate-200 px-6 py-5">
            <div className="flex items-start justify-between gap-4">
              <div className="min-w-0">
                <div className="flex flex-wrap items-center gap-2">
                  <StatusPill status={task.status} />
                  <span className="rounded-full bg-slate-100 px-2.5 py-1 text-xs font-medium text-slate-600">{queueLabel(task.queue_name)}</span>
                </div>
                <h3 className="mt-3 text-xl font-bold text-slate-950">{taskTypeLabel(task.task_type)} · {task.project_name || '单独操作'}</h3>
                <p className="mt-1 font-mono text-xs text-slate-500">{task.task_id}</p>
              </div>
              <div className="flex gap-2">
                <IconButton title="刷新详情" onClick={onRefresh}><RefreshCw size={16} className={loading ? 'animate-spin' : ''} /></IconButton>
                <IconButton title="关闭" onClick={onClose}><X size={16} /></IconButton>
              </div>
            </div>
            <div className="mt-5 grid gap-3 md:grid-cols-4">
              <InfoTile label="用户" value={taskUserLabel(task)} detail={task.user_id} />
              <InfoTile label="Worker" value={task.worker_id || task.last_worker_id || '-'} detail={task.queue_name || 'default'} />
              <InfoTile label="尝试" value={`${task.attempts || 0}/${task.max_attempts || 1}`} detail={`优先级 ${task.priority || 0}`} />
              <InfoTile label="更新时间" value={relativeTime(task.updated_at || task.created_at)} detail={formatDateTime(task.updated_at || task.created_at)} />
            </div>
          </header>

          <div className="flex border-b border-slate-200 px-6 pt-4">
            <TabButton active={activeTab === 'events'} onClick={() => onTabChange('events')}>事件时间线</TabButton>
            <TabButton active={activeTab === 'log'} onClick={() => onTabChange('log')}>运行日志</TabButton>
          </div>

          <div className="min-h-0 flex-1 overflow-hidden">
            {activeTab === 'events' ? (
              <div className="custom-scrollbar h-full overflow-y-auto px-6 py-5">
                {loading ? <LoadingBlock text="正在加载事件时间线" /> : events.length === 0 ? (
                  <EmptyState icon={<Clock3 size={28} />} title="暂无事件" detail="旧任务或刚创建的任务可能还没有事件记录。" />
                ) : (
                  <div className="space-y-3">
                    {events.map((event) => (
                      <div key={event.id} className="rounded-2xl border border-slate-200 bg-white px-4 py-3">
                        <div className="flex items-start justify-between gap-4">
                          <div className="min-w-0">
                            <div className="flex flex-wrap items-center gap-2">
                              <span className="rounded-full bg-violet-50 px-2.5 py-1 text-xs font-semibold text-violet-700">{event.event}</span>
                              <span className="text-sm font-semibold text-slate-900">{neutralizeRendererDisplayText(event.message || taskTypeLabel(event.task_type))}</span>
                            </div>
                            {event.detail ? <pre className="mt-2 whitespace-pre-wrap break-words text-xs leading-5 text-slate-500">{neutralizeRendererDisplayText(event.detail)}</pre> : null}
                          </div>
                          <time className="shrink-0 text-xs text-slate-400" title={formatDateTime(event.created_at)}>{relativeTime(event.created_at)}</time>
                        </div>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            ) : (
              <div className="flex h-full flex-col bg-slate-950">
                <div className="flex h-11 shrink-0 items-center justify-between border-b border-white/10 bg-slate-900 px-4 text-xs text-slate-300">
                  <span className="font-mono">后端运行日志 · task {task.task_id}</span>
                  <div className="flex gap-2">
                    <button type="button" onClick={copyLog} className="inline-flex h-7 items-center gap-1.5 rounded-lg border border-white/10 bg-white/5 px-2.5 text-xs font-semibold text-slate-200 hover:bg-white/10"><Copy size={13} />复制</button>
                    <button type="button" onClick={downloadLog} className="inline-flex h-7 items-center gap-1.5 rounded-lg border border-white/10 bg-white/5 px-2.5 text-xs font-semibold text-slate-200 hover:bg-white/10"><Download size={13} />下载</button>
                  </div>
                </div>
                {loading ? <LoadingBlock dark text="正在加载运行日志" /> : (
                  <pre className="custom-scrollbar min-h-0 flex-1 overflow-auto whitespace-pre-wrap break-words px-5 py-4 font-mono text-[13px] leading-6 text-emerald-200">{logBody}</pre>
                )}
              </div>
            )}
          </div>
        </aside>
      </div>
    </ModalPortal>
  )
}

function ActivationCodeEditDialog({
  code,
  saving,
  onClose,
  onSave,
}: {
  code: ActivationCodeRecord
  saving: boolean
  onClose: () => void
  onSave: (code: ActivationCodeRecord, payload: { label: string; status?: string; expires_at: string; notes: string }) => void
}) {
  const isUsed = code.status === 'used'
  const [label, setLabel] = useState(code.label || '')
  const [status, setStatus] = useState(code.status === 'disabled' ? 'disabled' : 'active')
  const [expiresAt, setExpiresAt] = useState(code.expires_at || '')
  const [notes, setNotes] = useState(code.notes || '')
  return (
    <ModalPortal>
      <div className="fixed inset-0 z-[120] flex items-center justify-center bg-slate-950/35 px-4 py-8 backdrop-blur-sm" onClick={onClose}>
        <div className="w-full max-w-2xl overflow-hidden rounded-3xl border border-white/70 bg-white shadow-2xl" onClick={(event) => event.stopPropagation()}>
          <div className="flex items-start justify-between gap-4 border-b border-slate-200 px-6 py-5">
            <div className="min-w-0">
              <div className="text-xs font-semibold text-violet-600">卡密管理</div>
              <h3 className="mt-1 text-xl font-bold text-slate-950">编辑卡密</h3>
              <p className="mt-1 truncate font-mono text-sm text-slate-500">{code.code || code.id}</p>
            </div>
            <IconButton title="关闭" onClick={onClose}><X size={16} /></IconButton>
          </div>
          <div className="space-y-4 px-6 py-5">
            <TextField label="备注" value={label} onChange={setLabel} placeholder="例如：7月测试用户" />
            <label className="block">
              <span className="mb-2 block text-xs font-semibold text-slate-500">状态</span>
              <SelectField
                value={isUsed ? 'used' : status}
                disabled={isUsed}
                onChange={setStatus}
                options={isUsed ? [{ value: 'used', label: '已使用' }] : [{ value: 'active', label: '可用' }, { value: 'disabled', label: '停用' }]}
              />
            </label>
            <TextField label="过期时间" value={expiresAt} onChange={setExpiresAt} placeholder="留空为长期，或填写 2026-07-01T00:00:00Z" />
            <label className="block">
              <span className="mb-2 block text-xs font-semibold text-slate-500">内部备注</span>
              <textarea value={notes} onChange={(event) => setNotes(event.target.value)} rows={4} placeholder="只在管理后台查看" className="w-full resize-none rounded-xl border border-slate-200 bg-white px-3 py-3 text-sm outline-none transition placeholder:text-slate-400 focus:border-violet-400 focus:ring-4 focus:ring-violet-100" />
            </label>
          </div>
          <div className="flex justify-end gap-3 border-t border-slate-200 bg-slate-50 px-6 py-4">
            <button type="button" onClick={onClose} className={smallButtonClassName}>取消</button>
            <button type="button" disabled={saving} onClick={() => onSave(code, { label, ...(isUsed ? {} : { status }), expires_at: expiresAt, notes })} className="h-10 rounded-xl bg-violet-600 px-5 text-sm font-semibold text-white shadow-sm transition hover:bg-violet-700 disabled:bg-slate-300">
              {saving ? '保存中...' : '保存修改'}
            </button>
          </div>
        </div>
      </div>
    </ModalPortal>
  )
}

function MetricButton({ label, value, tone, onClick }: { label: string; value: number; tone: 'amber' | 'blue' | 'red' | 'emerald' | 'slate'; onClick?: () => void }) {
  const toneClass = {
    amber: 'border-amber-100 bg-amber-50 text-amber-700',
    blue: 'border-blue-100 bg-blue-50 text-blue-700',
    red: 'border-red-100 bg-red-50 text-red-700',
    emerald: 'border-emerald-100 bg-emerald-50 text-emerald-700',
    slate: 'border-slate-200 bg-slate-50 text-slate-700',
  }[tone]
  const Component = onClick ? 'button' : 'div'
  return (
    <Component type={onClick ? 'button' : undefined} onClick={onClick} className={`rounded-2xl border px-5 py-4 text-left ${toneClass} ${onClick ? 'transition hover:-translate-y-0.5 hover:shadow-sm' : ''}`}>
      <div className="text-xs font-medium">{label}</div>
      <div className="mt-2 text-3xl font-bold tabular-nums">{value}</div>
    </Component>
  )
}

function MiniStat({ label, value }: { label: string; value: number }) {
  return (
    <div className="rounded-xl border border-slate-200 bg-white px-3 py-3">
      <div className="text-xs text-slate-500">{label}</div>
      <div className="mt-1 text-xl font-bold text-slate-900 tabular-nums">{value}</div>
    </div>
  )
}

function QueueDepth({ label, value, tone = 'violet' }: { label: string; value: number; tone?: 'violet' | 'red' }) {
  const width = Math.min(100, value * 20)
  return (
    <div>
      <div className="mb-1 flex items-center justify-between text-xs">
        <span className="font-medium text-slate-600">{label}</span>
        <span className="font-semibold text-slate-900">{value}</span>
      </div>
      <div className="h-2 overflow-hidden rounded-full bg-slate-100">
        <div className={`h-full rounded-full ${tone === 'red' ? 'bg-red-500' : 'bg-violet-500'}`} style={{ width: `${width}%` }} />
      </div>
    </div>
  )
}

function InfoTile({ label, value, detail }: { label: string; value: string; detail?: string }) {
  return (
    <div className="min-w-0 rounded-2xl border border-slate-200 bg-slate-50/70 px-4 py-3">
      <div className="text-xs font-medium text-slate-500">{label}</div>
      <div className="mt-1 truncate text-sm font-semibold text-slate-900" title={value}>{value || '-'}</div>
      {detail ? <div className="mt-1 truncate text-xs text-slate-400" title={detail}>{detail}</div> : null}
    </div>
  )
}

function EmptyState({ icon, title, detail }: { icon: ReactNode; title: string; detail: string }) {
  return (
    <div className="flex min-h-[240px] flex-col items-center justify-center px-6 py-10 text-center text-slate-400">
      <div className="text-slate-300">{icon}</div>
      <div className="mt-3 text-sm font-semibold text-slate-600">{title}</div>
      <p className="mt-1 text-xs text-slate-400">{detail}</p>
    </div>
  )
}

function LoadingBlock({ text, dark = false }: { text: string; dark?: boolean }) {
  return (
    <div className={`flex h-full min-h-[220px] flex-col items-center justify-center text-sm ${dark ? 'bg-slate-950 text-emerald-200' : 'text-slate-500'}`}>
      <Loader2 size={28} className="animate-spin" />
      <div className="mt-3">{text}</div>
    </div>
  )
}

function TextField({ label, value, onChange, placeholder }: { label: string; value: string; onChange: (value: string) => void; placeholder?: string }) {
  return (
    <label className="block">
      <span className="mb-2 block text-xs font-semibold text-slate-500">{label}</span>
      <input value={value} onChange={(event) => onChange(event.target.value)} placeholder={placeholder} className={inputClassName} />
    </label>
  )
}

function NumberField({ label, value, min, max, onChange }: { label: string; value: number; min: number; max: number; onChange: (value: number) => void }) {
  return (
    <label className="block">
      <span className="mb-2 block text-xs font-semibold text-slate-500">{label}</span>
      <input type="number" min={min} max={max} value={value} onChange={(event) => onChange(Math.max(min, Math.min(max, Number(event.target.value) || min)))} className={inputClassName} />
    </label>
  )
}

function SearchField({ value, onChange, placeholder }: { value: string; onChange: (value: string) => void; placeholder: string }) {
  return (
    <label className="relative block">
      <Search size={15} className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-slate-400" />
      <input value={value} onChange={(event) => onChange(event.target.value)} placeholder={placeholder} className={`${inputClassName} pl-9`} />
    </label>
  )
}

function SelectField({ value, onChange, options, disabled = false }: { value: string; onChange: (value: string) => void; options: Array<{ value: string; label: string }>; disabled?: boolean }) {
  return (
    <select
      value={value}
      disabled={disabled}
      onChange={(event) => onChange(event.target.value)}
      className={`${inputClassName} cursor-pointer appearance-none pr-9 disabled:cursor-not-allowed disabled:bg-slate-50 disabled:text-slate-400`}
      style={{
        backgroundImage:
          "url(\"data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='16' height='16' viewBox='0 0 24 24' fill='none' stroke='%2364758b' stroke-width='2' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='m6 9 6 6 6-6'/%3E%3C/svg%3E\")",
        backgroundRepeat: 'no-repeat',
        backgroundPosition: 'right 10px center',
      }}
    >
      {options.map((option) => <option key={option.value} value={option.value}>{option.label}</option>)}
    </select>
  )
}

function TabButton({ active, onClick, children }: { active: boolean; onClick: () => void; children: ReactNode }) {
  return (
    <button type="button" onClick={onClick} className={`border-b-2 px-4 py-3 text-sm font-semibold transition ${active ? 'border-violet-500 text-violet-700' : 'border-transparent text-slate-500 hover:text-slate-900'}`}>
      {children}
    </button>
  )
}

function IconButton({ title, onClick, tone = 'default', children }: { title: string; onClick: () => void; tone?: 'default' | 'danger'; children: ReactNode }) {
  return (
    <button
      type="button"
      title={title}
      onClick={onClick}
      className={`inline-flex h-8 w-8 items-center justify-center rounded-xl border transition ${tone === 'danger' ? 'border-red-100 bg-red-50 text-red-600 hover:bg-red-100' : 'border-slate-200 bg-white text-slate-600 hover:border-violet-200 hover:text-violet-700'}`}
    >
      {children}
    </button>
  )
}

function StatusPill({ status, label }: { status: string; label?: string }) {
  const token = statusToken(status)
  return (
    <span className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 text-xs font-semibold ${token.className}`}>
      {token.icon}
      {label || token.label}
    </span>
  )
}

function UserStatusPill({ status }: { status: string }) {
  if (status === 'active') return <StatusPill status="completed" label="正常" />
  if (status === 'used') return <StatusPill status="running" label="已使用" />
  if (status === 'disabled') return <StatusPill status="failed" label="停用" />
  return <StatusPill status="pending" label={status || '-'} />
}

function statusToken(status: string) {
  if (status === 'completed') return { label: '完成', className: 'bg-emerald-50 text-emerald-700 ring-1 ring-emerald-100', icon: <CheckCircle2 size={13} /> }
  if (status === 'failed') return { label: '失败', className: 'bg-red-50 text-red-700 ring-1 ring-red-100', icon: <AlertCircle size={13} /> }
  if (status === 'running') return { label: '运行', className: 'bg-blue-50 text-blue-700 ring-1 ring-blue-100', icon: <Loader2 size={13} className="animate-spin" /> }
  if (status === 'cancelled') return { label: '已取消', className: 'bg-slate-100 text-slate-600 ring-1 ring-slate-200', icon: <Square size={12} /> }
  return { label: '排队', className: 'bg-amber-50 text-amber-700 ring-1 ring-amber-100', icon: <Clock3 size={13} /> }
}

function filterUsers(users: AuthUser[], query: string, status: string) {
  const normalized = query.trim().toLowerCase()
  return users.filter((user) => {
    if (status && user.status !== status) return false
    if (!normalized) return true
    return [user.username, user.id, user.user_id, user.role].some((value) => String(value || '').toLowerCase().includes(normalized))
  })
}

function filterCodes(codes: ActivationCodeRecord[], query: string, status: string) {
  const normalized = query.trim().toLowerCase()
  return codes.filter((code) => {
    if (status && code.status !== status) return false
    if (!normalized) return true
    return [code.code, code.id, code.label, code.bound_username, code.user_id, code.notes].some((value) => String(value || '').toLowerCase().includes(normalized))
  })
}

function taskUserLabel(task: AdminTaskRecord) {
  return task.username || shortId(task.user_id) || '未知用户'
}

function queueLabel(queueName: string) {
  if (queueName === 'gpu') return 'GPU 队列'
  if (queueName === 'cpu') return 'CPU 队列'
  if (queueName === 'io') return 'IO 队列'
  if (queueName === 'subtitle') return '字幕队列'
  if (queueName === 'content_safety') return '内容安全队列'
  if (!queueName || queueName === 'default') return '默认队列'
  return queueName
}

function taskTypeLabel(taskType: string) {
  const labels: Record<string, string> = {
    metahuman_generate: '数字人生成',
    metahuman_upload_generate: '数字人生成',
    tts_v2_library_clone: 'TTS 方案一',
    tts_v3_library_clone: 'TTS 方案二',
    subtitle_generate: '字幕生成',
    subtitle_extract_keywords: '字幕关键词提取',
    subtitle_render: '字幕渲染',
    smart_editing: '智能剪辑',
    smart_edit_manual_timeline: '自定义画中画',
    bgm_generate: '背景音乐',
    cover_apply: '封面生成',
    publish_video: '视频发布',
    digital_human_prepare: '数字人素材处理',
    video_group_prepare: '视频组素材处理',
    voice_library_process_audio: '音色入库',
    emotion_reference_process_audio: '情感参考入库',
    extract_audio: '音频文案提取',
    extract_video: '视频文案提取',
    extract_link: '链接文案提取',
    rewrite: '文案生成',
    title: '标题生成',
    translate: '翻译',
    forbidden_word_check: '违禁词检查',
    benchmark_account_videos: '目标主页获取',
    material_analyze: '素材识别',
    style_template_analyze: 'AI 模板分析',
    stress_gpu: 'GPU 压测',
    stress_cpu: 'CPU 压测',
    stress_io: 'IO 压测',
  }
  return labels[taskType] || taskType || '任务'
}

function stepLabel(step: string) {
  const labels: Record<string, string> = {
    step1: '创意文案',
    step2: 'TTS 配音',
    step3: '生成口播',
    step4: '智能剪辑',
    step5: '添加字幕',
    step6: '背景音乐',
    step7: '封面设置',
    step8: '视频发布',
    step1_copywriting: '创意文案',
    step1_extraction: '创意文案',
    step2_rewrite: '创意文案',
    step2_tts: 'TTS 配音',
    step3_tts: 'TTS 配音',
    step3_metahuman: '生成口播',
    step4_metahuman: '生成口播',
    step4_editing: '智能剪辑',
    step5_subtitle: '添加字幕',
    step6_bgm: '背景音乐',
    step7_cover: '封面设置',
    step7_title: '封面设置',
    step8_title: '封面设置',
    step8_publish: '视频发布',
    step9_publish: '视频发布',
  }
  return labels[step] || labels[step.split('_')[0]] || step
}

function toStatusCounts(counts: AdminOverviewStats['status_counts']) {
  return {
    pending: Number(counts?.pending || 0),
    running: Number(counts?.running || 0),
    completed: Number(counts?.completed || 0),
    failed: Number(counts?.failed || 0),
    cancelled: Number(counts?.cancelled || 0),
  }
}

function toTodayCounts(counts: AdminOverviewStats['today_counts']) {
  return {
    completed: Number(counts?.completed || 0),
    failed: Number(counts?.failed || 0),
    cancelled: Number(counts?.cancelled || 0),
  }
}

function toQueueCounts(counts: AdminOverviewStats['queue_active_counts']) {
  const gpu = Number(counts?.gpu || 0)
  const cpu = Number(counts?.cpu || 0)
  const io = Number(counts?.io || 0)
  const defaultQueue = Number(counts?.default || 0)
  return {
    gpu,
    cpu,
    io,
    default: defaultQueue,
    active: Number(counts?.active || gpu + cpu + io + defaultQueue),
  }
}

function shouldShowTaskProgress(task: AdminTaskRecord) {
  return task.progress_visible || task.status === 'running' || task.status === 'completed' || task.status === 'failed'
}

function displayTaskProgressPercent(task: AdminTaskRecord) {
  if (task.status === 'completed') return 100
  if (task.status === 'failed' || task.status === 'cancelled') return Math.max(0, Math.min(100, Number(task.progress || 0) * 100))
  return Math.max(1, Math.min(99, Number(task.progress || 0) * 100))
}

function relativeTime(value: string) {
  if (!value) return '-'
  const date = new Date(value)
  const diff = date.getTime() - Date.now()
  const abs = Math.abs(diff)
  const suffix = diff > 0 ? '后' : '前'
  if (Number.isNaN(date.getTime())) return value
  if (abs < 60_000) return `${Math.max(1, Math.round(abs / 1000))} 秒${suffix}`
  if (abs < 3_600_000) return `${Math.round(abs / 60_000)} 分钟${suffix}`
  if (abs < 86_400_000) return `${Math.round(abs / 3_600_000)} 小时${suffix}`
  return `${Math.round(abs / 86_400_000)} 天${suffix}`
}

function formatDateTime(value: string) {
  if (!value) return '-'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return value
  return date.toLocaleString()
}

function formatSchedulerDuration(value: number) {
  const seconds = Number(value || 0)
  if (!Number.isFinite(seconds) || seconds <= 0) return '0 秒'
  if (seconds < 10) return `${formatSchedulerNumber(seconds, 1)} 秒`
  if (seconds < 60) return `${Math.round(seconds)} 秒`
  if (seconds < 3600) return `${formatSchedulerNumber(seconds / 60, 1)} 分`
  return `${formatSchedulerNumber(seconds / 3600, 1)} 小时`
}

function formatSchedulerNumber(value: number, digits = 0) {
  const resolved = Number(value || 0)
  if (!Number.isFinite(resolved)) return '-'
  return resolved.toLocaleString('zh-CN', {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  })
}

function shortId(value: string) {
  const text = String(value || '')
  if (text.length <= 12) return text
  return `${text.slice(0, 6)}...${text.slice(-4)}`
}

function sanitizeServerLog(log: string, taskId: string) {
  const lines = String(log || '')
    .split(/\r?\n/)
    .filter((line) => {
      const trimmed = line.trim()
      if (!trimmed) return true
      if (trimmed.startsWith('Microsoft Windows')) return false
      if (trimmed.startsWith('(c) KB-AI Backend Task Console')) return false
      if (/^C:\\kb-ai\\backend>/.test(trimmed)) return false
      return true
    })
  const body = lines.join('\n').trim()
  return `# 后端运行日志\n# task ${taskId}\n\n${body || '暂无后端运行日志'}`
}

function confirmTitle(state: ConfirmState) {
  if (!state) return ''
  if (state.type === 'user-status') return state.user.status === 'active' ? '停用这个用户？' : '启用这个用户？'
  if (state.type === 'code-delete') return '删除这张卡密？'
  if (state.type === 'codes-delete') return '删除所选卡密？'
  if (state.type === 'code-disable') return state.code.status === 'active' ? '停用这张卡密？' : '启用这张卡密？'
  if (state.type === 'codes-disable') return '停用所选卡密？'
  if (state.type === 'maintenance-toggle') return state.enabled ? '进入维护模式？' : '恢复接收新任务？'
  if (state.type === 'task-retry') return '重试这个失败任务？'
  if (state.type === 'task-cancel') return '取消这个排队任务？'
  if (state.type === 'task-cleanup') return state.payload.scope === 'all_terminal' ? '清理全部已结束任务？' : '清理当前筛选下的已结束任务？'
  return ''
}

function confirmDescription(state: ConfirmState, selectedCount: number) {
  if (!state) return null
  if (state.type === 'user-status') return '停用用户会阻止其继续登录和提交任务；启用后可恢复使用。'
  if (state.type === 'code-delete') return `将删除 ${state.code.code || state.code.id}，删除后不能再用于注册。`
  if (state.type === 'codes-delete') return `将删除 ${selectedCount} 张卡密，此操作不可撤销。`
  if (state.type === 'code-disable') return '停用后该卡密不能再用于注册；已绑定用户不受影响。'
  if (state.type === 'codes-disable') return `将停用 ${selectedCount} 张所选卡密中的可用卡密。`
  if (state.type === 'maintenance-toggle') return state.enabled ? '新任务会暂停提交，已运行和已排队任务继续处理。' : '用户将可以重新提交任务。'
  if (state.type === 'task-retry') return '仅对失败或已取消任务生效，会重新进入原队列等待 worker 处理。'
  if (state.type === 'task-cancel') return '只会取消尚未开始的排队任务，不会强制中断正在运行的 GPU 推理。'
  if (state.type === 'task-cleanup') {
    return `将永久删除 ${state.preview.matched_count} 条已结束任务及其对应事件、任务详情日志；${state.preview.active_skipped_count} 条排队或运行任务、${state.preview.workflow_protected_count} 条仍被自动流水线依赖的记录会保留。项目、成片、业务文件和系统运维汇总日志不受影响。`
  }
  return null
}

function confirmLabel(state: ConfirmState) {
  if (!state) return '确认'
  if (state.type.includes('delete')) return '删除'
  if (state.type === 'task-cancel') return '取消任务'
  if (state.type === 'task-retry') return '重试'
  if (state.type === 'task-cleanup') return '确认清理'
  if (state.type === 'maintenance-toggle') return state.enabled ? '进入维护' : '恢复接单'
  return '确认'
}

function confirmTone(state: ConfirmState) {
  if (!state) return 'primary'
  return state.type.includes('delete') || state.type === 'task-cancel' || state.type === 'task-cleanup' || (state.type === 'user-status' && state.user.status === 'active') ? 'danger' : 'primary'
}

async function copyTextToClipboard(text: string) {
  try {
    await navigator.clipboard.writeText(text)
    return true
  } catch {
    return false
  }
}

function downloadText(filename: string, content: string) {
  const blob = new Blob([content], { type: 'text/plain;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = filename
  document.body.appendChild(anchor)
  anchor.click()
  document.body.removeChild(anchor)
  URL.revokeObjectURL(url)
}

function csvCell(value: string) {
  const text = String(value || '')
  return `"${text.replace(/"/g, '""')}"`
}

function safeFilename(value: string) {
  return String(value || 'unknown').replace(/[^a-zA-Z0-9_.-]+/g, '_')
}

const inputClassName = 'h-10 w-full rounded-lg border border-slate-200 bg-white px-3 text-sm text-slate-800 outline-none transition placeholder:text-slate-400 focus:border-violet-500 focus:ring-2 focus:ring-violet-500/20'
const smallButtonClassName = 'inline-flex h-8 items-center gap-1.5 rounded-xl border border-slate-200 bg-white px-3 text-xs font-semibold text-slate-700 transition hover:border-violet-200 hover:text-violet-700'
const dangerSmallButtonClassName = 'inline-flex h-8 items-center gap-1.5 rounded-xl border border-red-100 bg-red-50 px-3 text-xs font-semibold text-red-600 transition hover:border-red-200 hover:bg-red-100'
const pagerButtonClassName = 'inline-flex h-8 items-center gap-1.5 rounded-xl border border-slate-200 bg-white px-3 text-xs font-semibold text-slate-700 transition hover:border-violet-200 hover:text-violet-700 disabled:cursor-not-allowed disabled:opacity-40'

const taskStatusOptions = [
  { value: '', label: '全部状态' },
  { value: 'pending', label: '排队' },
  { value: 'running', label: '运行' },
  { value: 'completed', label: '完成' },
  { value: 'failed', label: '失败' },
  { value: 'cancelled', label: '已取消' },
]

const queueOptions = [
  { value: '', label: '全部队列' },
  { value: 'gpu', label: 'GPU' },
  { value: 'cpu', label: 'CPU' },
  { value: 'io', label: 'IO' },
]
