import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  AlertCircle,
  CheckCircle2,
  CircleOff,
  ClipboardList,
  Clock3,
  FileClock,
  FolderOpen,
  LoaderCircle,
  MoreHorizontal,
  RefreshCw,
  RotateCw,
  Search,
  X,
} from 'lucide-react'
import { useNavigate } from 'react-router-dom'

import { listMyTasks, type TaskResult } from '../../api/tasks'
import { listUser } from '../../features/tasks/mobileRecoveryContext'
import ModalPortal from '../../features/feedback/ModalPortal'
import MobileRecoveryNotice from '../MobileRecoveryNotice'
import MobilePrimaryTopBar, {
  mobilePrimaryTopBarActionClassName,
} from '../components/MobilePrimaryTopBar'
import {
  groupMatchesQuery,
  groupMobileTasks,
  mobileTaskBucket,
  taskFailureDescription,
  taskPrimaryMessage,
  taskFailureSummary,
  taskProgressPercent,
  taskQueueText,
  taskStatusLabel,
  taskStepLabel,
  taskTimestamp,
  taskTimingLabel,
  taskTypeLabel,
  type MobileTaskBucket,
  type MobileTaskGroup,
} from '../mobileTaskPresentation'

const TASK_TABS: Array<{ key: MobileTaskBucket; label: string }> = [
  { key: 'active', label: '进行中' },
  { key: 'failed', label: '失败' },
  { key: 'completed', label: '已完成' },
  { key: 'cancelled', label: '已取消' },
]

const WORKFLOW_STEPS = [
  '创意文案',
  '声音生成',
  '数字人口播',
  '智能剪辑',
  '字幕',
  '背景音乐',
  '封面',
] as const
const TASK_PAGE_SIZE = 20

function errorMessage(error: unknown) {
  return error instanceof Error && error.message ? error.message : '任务加载失败，请稍后重试。'
}

function refreshLabel(value: Date | null) {
  if (!value) return '等待更新'
  if (Date.now() - value.getTime() < 60_000) return '刚刚更新'
  return `更新于 ${new Intl.DateTimeFormat('zh-CN', {
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  }).format(value)}`
}

export default function MobileTasks({ userId = '' }: { userId?: string }) {
  const navigate = useNavigate()
  const requestVersion = useRef(0)
  const [tasks, setTasks] = useState<TaskResult<unknown>[]>([])
  const [activeTab, setActiveTab] = useState<MobileTaskBucket>('active')
  const [query, setQuery] = useState('')
  const [loading, setLoading] = useState(true)
  const [refreshing, setRefreshing] = useState(false)
  const [error, setError] = useState('')
  const [refreshError, setRefreshError] = useState('')
  const [lastUpdated, setLastUpdated] = useState<Date | null>(null)
  const [actionGroup, setActionGroup] = useState<MobileTaskGroup | null>(null)
  const [recoveryLayoutHidden, setRecoveryLayoutHidden] = useState(false)
  const [visibleTaskLimit, setVisibleTaskLimit] = useState(TASK_PAGE_SIZE)

  const loadTasks = useCallback(async (mode: 'initial' | 'manual' | 'poll' = 'initial') => {
    const version = ++requestVersion.current
    if (mode === 'initial') setLoading(true)
    if (mode === 'manual') setRefreshing(true)
    if (mode !== 'poll') setError('')
    setRefreshError('')

    try {
      const response = await listMyTasks({ limit: 100 })
      if (version !== requestVersion.current) return
      setTasks(response.tasks ?? [])
      setLastUpdated(new Date())
      setError('')
    } catch (loadError) {
      if (version !== requestVersion.current) return
      const message = errorMessage(loadError)
      if (tasks.length > 0 || mode === 'poll') {
        setRefreshError(`刷新失败，正在保留上次结果。${message}`)
      } else {
        setError(message)
      }
    } finally {
      if (version === requestVersion.current) {
        setLoading(false)
        setRefreshing(false)
      }
    }
  }, [tasks.length])

  useEffect(() => {
    void loadTasks('initial')
    return () => {
      requestVersion.current += 1
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const groups = useMemo(() => groupMobileTasks(tasks), [tasks])
  const recoveryContext = useMemo(
    () => listUser(userId).sort((left, right) => (
      Date.parse(right.updated_at) - Date.parse(left.updated_at)
    ))[0] ?? null,
    [userId],
  )
  const visibleRecoveryContext = recoveryLayoutHidden ? null : recoveryContext
  const hasActiveTasks = groups.some((group) => group.bucket === 'active')

  useEffect(() => {
    setRecoveryLayoutHidden(false)
  }, [userId])

  useEffect(() => {
    if (!hasActiveTasks) return
    const refreshWhenVisible = () => {
      if (document.visibilityState === 'visible') void loadTasks('poll')
    }
    const interval = window.setInterval(refreshWhenVisible, 6000)
    document.addEventListener('visibilitychange', refreshWhenVisible)
    return () => {
      window.clearInterval(interval)
      document.removeEventListener('visibilitychange', refreshWhenVisible)
    }
  }, [hasActiveTasks, loadTasks])

  const counts = useMemo(() => (
    TASK_TABS.reduce<Record<MobileTaskBucket, number>>(
      (result, tab) => {
        result[tab.key] = groups.filter((group) => group.bucket === tab.key).length
        return result
      },
      { active: 0, failed: 0, completed: 0, cancelled: 0 },
    )
  ), [groups])

  const visibleGroups = useMemo(
    () => groups.filter((group) => group.bucket === activeTab && groupMatchesQuery(group, query)),
    [activeTab, groups, query],
  )
  const renderedGroups = visibleGroups.slice(0, visibleTaskLimit)
  const visibleTabs = visibleRecoveryContext
    ? TASK_TABS.filter((tab) => tab.key !== 'cancelled')
    : TASK_TABS

  useEffect(() => {
    setVisibleTaskLimit(TASK_PAGE_SIZE)
  }, [activeTab, query])

  return (
    <>
    <div className="mx-auto min-h-full w-full max-w-3xl bg-[#f8fafc]">
      <MobilePrimaryTopBar
        page="tasks"
        title="任务中心"
        sticky
        actions={(
          <button
            type="button"
            aria-label="刷新任务"
            onClick={() => void loadTasks('manual')}
            disabled={refreshing}
            className={`${mobilePrimaryTopBarActionClassName} disabled:opacity-50`}
          >
            <RefreshCw
              size={20}
              strokeWidth={1.9}
              className={refreshing ? 'animate-spin motion-reduce:animate-none' : ''}
              aria-hidden="true"
            />
          </button>
        )}
      />

      <section className="border-b border-slate-200 bg-white">
        {visibleRecoveryContext ? (
          <MobileRecoveryNotice
            userId={userId}
            compact
            className="mx-[18px] mb-2 mt-0.5"
            onHidden={() => setRecoveryLayoutHidden(true)}
          />
        ) : (
          <div className="flex h-[56px] items-center justify-between px-5 text-[12px] font-medium text-slate-500 min-[640px]:px-6">
            <p className="flex items-center gap-2.5" aria-live="polite">
              <span className={`h-2.5 w-2.5 rounded-full ${tabSummary(activeTab, counts).dot}`} />
              {tabSummary(activeTab, counts).label}
            </p>
            <p>{refreshLabel(lastUpdated)}</p>
          </div>
        )}

        <div
          className={`grid h-[44px] ${visibleRecoveryContext ? 'grid-cols-3' : 'grid-cols-4'}`}
          role="tablist"
          aria-label="任务状态"
        >
          {visibleTabs.map((tab) => {
            const selected = tab.key === activeTab
            return (
              <button
                key={tab.key}
                type="button"
                role="tab"
                aria-selected={selected}
                onClick={() => setActiveTab(tab.key)}
                className={`relative min-h-11 text-[15px] font-medium transition ${
                  selected ? selectedTaskTabTone(tab.key).text : 'text-slate-600 active:bg-slate-50'
                }`}
              >
                {tab.label} {counts[tab.key]}
                <span
                  className={`absolute inset-x-[21%] bottom-0 h-[3px] rounded-full transition ${selectedTaskTabTone(tab.key).bar} ${
                    selected ? 'opacity-100' : 'opacity-0'
                  }`}
                />
              </button>
            )
          })}
        </div>
      </section>

      <div className={`${visibleRecoveryContext ? 'px-[18px]' : 'px-5'} min-[640px]:px-6`}>
        {!visibleRecoveryContext && (
        <label className="relative mb-[22px] mt-[18px] block">
          <span className="sr-only">搜索文案、标题或项目名</span>
          <Search
            size={20}
            strokeWidth={1.8}
            className="pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2 text-slate-400"
            aria-hidden="true"
          />
          <input
            type="search"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder="搜索文案、标题或项目名"
            className="block h-11 w-full appearance-none rounded-lg border border-slate-200 bg-slate-50/70 pb-0.5 pl-9 pr-11 text-[13.5px] font-normal text-slate-900 outline-none placeholder:font-[450] placeholder:text-slate-400 focus:border-violet-400 focus:bg-white focus:ring-2 focus:ring-violet-100"
            style={{ fontSize: '13.5px' }}
          />
          {query && (
            <button
              type="button"
              aria-label="清除搜索"
              onClick={() => setQuery('')}
              className="absolute right-0 top-1/2 flex h-11 w-11 -translate-y-1/2 items-center justify-center rounded-xl text-slate-400 active:bg-slate-100"
            >
              <X size={17} aria-hidden="true" />
            </button>
          )}
        </label>
        )}

        {refreshError && (
          <div className="mb-3 flex items-start gap-2 rounded-xl bg-amber-50 px-3 py-3 text-xs font-medium leading-5 text-amber-800" role="status">
            <AlertCircle size={16} className="mt-0.5 shrink-0" aria-hidden="true" />
            <span>{refreshError}</span>
          </div>
        )}

        {loading ? (
          <TaskListSkeleton />
        ) : error ? (
          <FullState
            icon={<AlertCircle size={28} aria-hidden="true" />}
            title="任务加载失败"
            description={error}
            actionLabel="重新加载"
            onAction={() => void loadTasks('manual')}
            tone="error"
          />
        ) : visibleGroups.length ? (
          <div className={visibleRecoveryContext ? 'mt-[18px]' : ''}>
            {renderedGroups.map((group) => (
              <TaskGroupRow
                key={group.key}
                group={group}
                recovered={group.representative.task_id === visibleRecoveryContext?.task_id}
                onOpen={() => navigate(`/tasks/${encodeURIComponent(group.representative.task_id)}`)}
                onOpenActions={() => setActionGroup(group)}
                onRetry={taskRetryPath(group)
                  ? () => navigate(taskRetryPath(group) as string)
                  : undefined}
              />
            ))}
            {renderedGroups.length < visibleGroups.length ? (
              <button
                type="button"
                onClick={() => setVisibleTaskLimit((current) => current + TASK_PAGE_SIZE)}
                className="my-4 min-h-11 w-full rounded-xl border border-slate-200 bg-white text-sm font-semibold text-violet-600 active:bg-violet-50"
              >
                加载更多（还有 {visibleGroups.length - renderedGroups.length} 条）
              </button>
            ) : null}
          </div>
        ) : query ? (
          <FullState
            icon={<Search size={28} aria-hidden="true" />}
            title="没有匹配的任务"
            description="换一个项目名、任务类型或关键词试试。"
            actionLabel="清除搜索"
            onAction={() => setQuery('')}
          />
        ) : (
          <FullState
            icon={activeTab === 'completed'
              ? <CheckCircle2 size={28} aria-hidden="true" />
              : activeTab === 'cancelled'
                ? <CircleOff size={28} aria-hidden="true" />
                : <ClipboardList size={28} aria-hidden="true" />}
            title={emptyTitle(activeTab)}
            description={emptyDescription(activeTab)}
          />
        )}
      </div>
    </div>
      <TaskActionSheet
        group={actionGroup}
        onClose={() => setActionGroup(null)}
        onView={(group) => {
          setActionGroup(null)
          navigate(`/tasks/${encodeURIComponent(group.representative.task_id)}`)
        }}
        onLog={(group) => {
          setActionGroup(null)
          navigate(`/tasks/${encodeURIComponent(group.representative.task_id)}#task-events`)
        }}
        onOpenProject={(group) => {
          setActionGroup(null)
          const task = group.representative
          const params = new URLSearchParams({
            step: String(workflowStepIndex(task.step_key)),
            edit: String(workflowStepIndex(task.step_key)),
          })
          if (group.projectName) params.set('project', group.projectName)
          navigate(`/creation?${params.toString()}`)
        }}
      />
    </>
  )
}

function TaskGroupRow({
  group,
  recovered,
  onOpen,
  onOpenActions,
  onRetry,
}: {
  group: MobileTaskGroup
  recovered?: boolean
  onOpen: () => void
  onOpenActions: () => void
  onRetry?: () => void
}) {
  const task = group.representative
  if (group.bucket === 'failed') {
    return <FailureTaskGroupRow group={group} onOpen={onOpen} onRetry={onRetry} />
  }
  if (recovered && group.bucket === 'active') {
    return <RecoveredProcessingTask group={group} onOpen={onOpen} />
  }
  const taskProgress = taskProgressPercent(task)
  const workflowTask = isWorkflowTask(group)
  const stepIndex = workflowStepIndex(task.step_key)
  const overallProgress = group.bucket === 'completed'
    ? 100
    : workflowTask
      ? Math.round(((stepIndex - 1 + (taskProgress ?? 0) / 100) / WORKFLOW_STEPS.length) * 100)
      : taskProgress
  const status = String(task.status).trim().toLowerCase()
  const queueText = taskQueueText(task)
  const nextStep = stepIndex < WORKFLOW_STEPS.length ? WORKFLOW_STEPS[stepIndex] : '完成制作'
  const title = taskDisplayTitle(task, group.projectName)
  const step = WORKFLOW_STEPS[stepIndex - 1]
  const queued = status === 'pending' || status === 'queued'
  const paused = status === 'paused'
  const rowSpacing = queued
    ? 'pb-5 pt-[30px]'
    : paused
      ? 'pb-[22px] pt-[26px]'
      : 'pb-[22px] pt-[13px]'
  const projectSpacing = queued ? 'mt-3' : paused ? 'mt-[11px]' : 'mt-2'

  return (
    <article className={`relative border-b border-slate-200 px-0.5 ${rowSpacing}`}>
      <button
        type="button"
        onClick={onOpen}
        className="absolute inset-0 rounded-xl focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-violet-300"
        aria-label={`查看任务：${title}`}
      />

      <div className="pointer-events-none relative">
        <div className="flex items-start justify-between gap-3">
          <div className="min-w-0 flex-1">
            <h2 className="line-clamp-2 text-[18px] font-semibold leading-[1.45] text-slate-950">
              {title}
            </h2>
            <p className={`${projectSpacing} truncate text-[13px] font-normal text-slate-500`}>
              {group.projectName ? `项目：${group.projectName}` : `任务：${taskTypeLabel(task.task_type)}`}
              {taskTimingLabel(task) ? ` · ${taskTimingLabel(task)}` : ''}
            </p>
          </div>
          <span className={`-mt-0.5 inline-flex h-7 shrink-0 items-center gap-1 rounded-lg px-2.5 text-[12px] font-medium ${statusStyle(group.bucket, status)}`}>
            {group.bucket === 'active' && !['paused', 'pending', 'queued'].includes(status) && (
              <LoaderCircle size={14} className="animate-spin motion-reduce:animate-none" aria-hidden="true" />
            )}
            {mobileStatusLabel(task)}
          </span>
        </div>

        <div className="mt-[23px] flex items-center justify-between gap-3 text-[14px]">
          <p className="text-slate-600">
            {workflowTask
              ? `第 ${stepIndex}/${WORKFLOW_STEPS.length} 步 · ${step}`
              : `独立任务 · ${taskTypeLabel(task.task_type)}`}
          </p>
          {!['pending', 'queued'].includes(status) && overallProgress !== null && (
            <p className="font-semibold text-slate-950">{overallProgress}%</p>
          )}
        </div>

        {workflowTask ? (
          <div
            className="mt-3 grid grid-cols-7 gap-1"
            role="progressbar"
            aria-label={`${title}制作进度`}
            aria-valuemin={0}
            aria-valuemax={100}
            aria-valuenow={overallProgress ?? undefined}
          >
            {WORKFLOW_STEPS.map((label, index) => {
              const fill = group.bucket === 'completed'
                ? 100
                : index < stepIndex - 1
                  ? 100
                  : index === stepIndex - 1 ? taskProgress ?? 0 : 0
              return (
                <span key={label} className="h-[7px] overflow-hidden rounded-full bg-slate-200">
                  <span
                    className="block h-full rounded-full bg-violet-600"
                    style={{ width: `${fill}%` }}
                  />
                </span>
              )
            })}
          </div>
        ) : (
          <div
            className="mt-3 h-[7px] overflow-hidden rounded-full bg-slate-200"
            role="progressbar"
            aria-label={`${title}处理进度`}
            aria-valuemin={overallProgress === null ? undefined : 0}
            aria-valuemax={overallProgress === null ? undefined : 100}
            aria-valuenow={overallProgress ?? undefined}
            aria-valuetext={overallProgress === null ? '后台处理中，暂无可靠百分比' : undefined}
          >
            <span
              className={`${overallProgress === null ? 'mobile-session-progress w-1/2' : ''} block h-full rounded-full bg-violet-600`}
              style={overallProgress === null ? undefined : { width: `${overallProgress}%` }}
            />
          </div>
        )}

        <div className={`mt-6 flex items-start justify-between gap-3 ${queued ? 'min-h-4' : 'min-h-11'}`}>
          <div className="min-w-0 flex-1">
            <p className={`flex items-start gap-2 text-[14px] font-normal leading-5 ${
              queueText ? 'text-blue-600' : group.bucket === 'active' ? 'text-violet-600' : 'text-slate-600'
            }`}>
              {queueText
                ? <Clock3 size={17} className="mt-0.5 shrink-0" aria-hidden="true" />
                : <RotateCw size={17} className="mt-0.5 shrink-0" aria-hidden="true" />}
              <span className="line-clamp-2">
                {taskPrimaryMessage(task)}
                {taskProgress !== null && group.bucket === 'active' && !queueText ? ` · ${taskProgress}%` : ''}
              </span>
            </p>
            {workflowTask && group.bucket === 'active' && !queueText && (
              <p className="mt-[13px] text-[14px] text-slate-500">下一步：{nextStep}</p>
            )}
          </div>
          <button
            type="button"
            aria-label={`${title}更多任务操作`}
            onClick={onOpenActions}
            className={`pointer-events-auto relative -mr-2 flex w-11 shrink-0 items-center justify-center text-slate-500 ${
            queued
              ? 'h-5 before:absolute before:-inset-y-3 before:inset-x-0 before:content-[""]'
              : 'h-11'
          }`}
          >
            <MoreHorizontal size={22} aria-hidden="true" />
          </button>
        </div>
      </div>
    </article>
  )
}

function TaskActionSheet({
  group,
  onClose,
  onView,
  onLog,
  onOpenProject,
}: {
  group: MobileTaskGroup | null
  onClose: () => void
  onView: (group: MobileTaskGroup) => void
  onLog: (group: MobileTaskGroup) => void
  onOpenProject: (group: MobileTaskGroup) => void
}) {
  if (!group) return null
  const task = group.representative
  const title = taskDisplayTitle(task, group.projectName)

  return (
    <ModalPortal>
      <div
        className="fixed inset-0 z-[105] flex items-end bg-slate-950/45 px-3 pb-[max(12px,env(safe-area-inset-bottom))]"
        onClick={onClose}
      >
        <section
          role="dialog"
          aria-modal="true"
          aria-label={`${title}任务操作`}
          className="w-full overflow-hidden rounded-2xl bg-white p-2 shadow-2xl"
          onClick={(event) => event.stopPropagation()}
        >
          <p className="truncate px-3 pb-2 pt-1 text-center text-xs font-semibold text-slate-400">
            {title}
          </p>
          <button
            type="button"
            onClick={() => onView(group)}
            className="flex min-h-12 w-full items-center gap-3 rounded-xl px-3 text-sm font-semibold text-slate-800 active:bg-slate-50"
          >
            <ClipboardList size={18} aria-hidden="true" />
            查看任务详情
          </button>
          <button
            type="button"
            onClick={() => onLog(group)}
            className="flex min-h-12 w-full items-center gap-3 rounded-xl px-3 text-sm font-semibold text-slate-800 active:bg-slate-50"
          >
            <FileClock size={18} aria-hidden="true" />
            查看处理日志
          </button>
          {group.projectName ? (
            <button
              type="button"
              onClick={() => onOpenProject(group)}
              className="flex min-h-12 w-full items-center gap-3 rounded-xl px-3 text-sm font-semibold text-slate-800 active:bg-slate-50"
            >
              <FolderOpen size={18} aria-hidden="true" />
              打开对应项目
            </button>
          ) : null}
          <p className="px-3 py-2 text-xs font-medium leading-5 text-slate-400">
            任务会继续在服务器后台运行。当前用户接口不支持安全暂停或强制取消运行中的任务。
          </p>
          <button
            type="button"
            onClick={onClose}
            className="mt-1 flex min-h-12 w-full items-center justify-center rounded-xl bg-slate-100 text-sm font-semibold text-slate-700 active:bg-slate-200"
          >
            取消
          </button>
        </section>
      </div>
    </ModalPortal>
  )
}

function taskDisplayTitle(task: TaskResult<unknown>, projectName: string | null) {
  if (task.result && typeof task.result === 'object' && !Array.isArray(task.result)) {
    const result = task.result as Record<string, unknown>
    for (const key of ['title', 'publish_title', 'project_title']) {
      const value = String(result[key] || '').trim()
      if (value) return value
    }
  }
  return projectName || taskTypeLabel(task.task_type)
}

function RecoveredProcessingTask({
  group,
  onOpen,
}: {
  group: MobileTaskGroup
  onOpen: () => void
}) {
  const task = group.representative
  const progress = taskProgressPercent(task)
  const title = taskDisplayTitle(task, group.projectName)

  return (
    <article className="overflow-hidden rounded-xl border border-slate-200 bg-white">
      <div className="px-3.5 pb-5 pt-4">
        <div className="flex items-start justify-between gap-3">
          <h2 className="min-w-0 flex-1 truncate text-[17px] font-semibold leading-6 text-slate-950">{title}</h2>
          <span className="inline-flex h-7 shrink-0 items-center gap-1 rounded-md bg-violet-50 px-2.5 text-[12px] font-medium text-violet-600">
            <LoaderCircle size={13} className="animate-spin motion-reduce:animate-none" aria-hidden="true" />
            处理中
          </span>
        </div>
        <p className="mt-1.5 truncate text-[12px] font-normal text-slate-500">
          项目：{recoveryProjectLabel(task)}
        </p>
        <p className="mt-5 flex items-center gap-2 text-[13px] font-normal text-violet-600">
          <LoaderCircle size={16} className="shrink-0 animate-spin motion-reduce:animate-none" aria-hidden="true" />
          <span className="truncate">{taskPrimaryMessage(task)}</span>
        </p>
        <div
          className="mt-3 h-2 overflow-hidden rounded-full bg-violet-100"
          role="progressbar"
          aria-label="恢复任务处理进度"
          aria-valuemin={progress === null ? undefined : 0}
          aria-valuemax={progress === null ? undefined : 100}
          aria-valuenow={progress ?? undefined}
          aria-valuetext={progress === null ? '后台处理中，暂时没有可靠百分比' : undefined}
        >
          <div
            className={`${progress === null ? 'mobile-session-progress w-1/2' : ''} h-full rounded-full bg-violet-600`}
            style={progress === null ? undefined : { width: `${progress}%` }}
          />
        </div>
        <p className="mt-4 text-[11px] font-normal leading-4 text-slate-400">
          任务仍在后台运行，离开本页不会中断。
        </p>
      </div>
      <button
        type="button"
        onClick={onOpen}
        className="flex h-[45px] w-full items-center justify-center border-t border-slate-200 text-[13px] font-medium text-violet-600 active:bg-violet-50"
      >
        查看任务详情
      </button>
    </article>
  )
}

function recoveryProjectLabel(task: TaskResult<unknown>) {
  if (task.task_type === 'digital_human_prepare') return '数字分身解析'
  if (task.task_type === 'voice_library_process_audio') return '声音素材解析'
  if (task.task_type === 'emotion_reference_process_audio') return '情感参考解析'
  if (task.task_type === 'bgm_library_process_audio') return '背景音乐解析'
  return taskStepLabel(task.step_key) || taskTypeLabel(task.task_type)
}

function FailureTaskGroupRow({
  group,
  onOpen,
  onRetry,
}: {
  group: MobileTaskGroup
  onOpen: () => void
  onRetry?: () => void
}) {
  const task = group.representative
  const title = taskDisplayTitle(task, group.projectName)
  const summary = taskFailureSummary(task)

  return (
    <article className="rounded-[10px] border border-slate-200 bg-white px-3.5 pb-3.5 pt-[15px]">
      <div className="flex items-start justify-between gap-3">
        <h2 className="min-w-0 flex-1 truncate text-[16px] font-semibold leading-6 text-slate-950">{title}</h2>
        <span className="inline-flex h-7 shrink-0 items-center rounded-md bg-red-50 px-3 text-[12px] font-medium text-red-600">
          失败
        </span>
      </div>

      <h3 className="mt-[11px] text-[20px] font-semibold leading-7 text-red-500">处理失败</h3>
      <p className="mt-1.5 text-[13px] font-normal leading-5 text-slate-500">
        {taskFailureDescription(task)}
      </p>

      <div className="mt-3 rounded-lg bg-red-50 px-3 py-2.5 text-[12px] font-normal leading-5 text-red-600">
        错误摘要：{summary}
      </div>

      <div className={`mt-4 grid gap-2.5 ${onRetry ? 'grid-cols-2' : 'grid-cols-1'}`}>
        <button
          type="button"
          onClick={onOpen}
          className="h-[42px] rounded-lg border border-violet-500 bg-white text-[14px] font-medium text-violet-600 active:bg-violet-50"
        >
          查看详情
        </button>
        {onRetry && (
          <button
            type="button"
            onClick={onRetry}
            className="h-[42px] rounded-lg bg-gradient-to-r from-violet-600 to-violet-700 text-[14px] font-medium text-white active:from-violet-700 active:to-violet-800"
          >
            打开相关页面
          </button>
        )}
      </div>
      <p className="mt-[9px] text-center text-[11px] leading-4 text-slate-400">
        {onRetry
          ? '打开相关页面后，可检查素材或设置并重新提交任务'
          : '当前任务没有可直接调用的移动端重试入口，请查看详情了解原因'}
      </p>
    </article>
  )
}

function workflowStepIndex(stepKey: string | undefined) {
  const match = String(stepKey || '').match(/step(\d)/)
  if (!match) return 1
  return Math.max(1, Math.min(WORKFLOW_STEPS.length, Number(match[1]) || 1))
}

function isWorkflowTask(group: MobileTaskGroup) {
  return Boolean(group.projectName || String(group.representative.step_key || '').trim())
}

function taskRetryPath(group: MobileTaskGroup): string | null {
  const task = group.representative
  if (isWorkflowTask(group)) {
    const params = new URLSearchParams({
      step: String(workflowStepIndex(task.step_key)),
      edit: String(workflowStepIndex(task.step_key)),
    })
    if (group.projectName) params.set('project', group.projectName)
    return `/creation?${params.toString()}`
  }

  switch (String(task.task_type || '').trim()) {
    case 'material_analyze':
      return '/settings/materials'
    case 'digital_human_prepare':
    case 'video_group_prepare':
      return '/avatars'
    case 'voice_library_process_audio':
      return '/voices?tab=voice'
    case 'emotion_reference_process_audio':
      return '/voices?tab=emotion'
    case 'bgm_library_process_audio':
      return '/voices?tab=bgm'
    case 'benchmark_account_videos':
      return '/settings/templates/benchmark'
    case 'style_template_analyze':
      return '/settings/templates/style'
    default:
      return null
  }
}

function mobileStatusLabel(task: TaskResult<unknown>) {
  const status = String(task.status || '').trim().toLowerCase()
  if (status === 'running' || status === 'processing') return '执行中'
  return taskStatusLabel(task)
}

function TaskListSkeleton() {
  return (
    <div aria-label="正在加载任务">
      {[0, 1, 2].map((item) => (
        <div key={item} className="animate-pulse border-b border-slate-200 py-6">
          <div className="flex justify-between gap-4">
            <div className="h-5 w-2/3 rounded bg-slate-200" />
            <div className="h-7 w-16 rounded-lg bg-slate-200" />
          </div>
          <div className="mt-6 h-4 w-4/5 rounded bg-slate-200" />
          <div className="mt-4 h-[7px] rounded bg-slate-200" />
        </div>
      ))}
    </div>
  )
}

function FullState({
  icon,
  title,
  description,
  actionLabel,
  onAction,
  tone = 'neutral',
}: {
  icon: React.ReactNode
  title: string
  description: string
  actionLabel?: string
  onAction?: () => void
  tone?: 'neutral' | 'error'
}) {
  return (
    <section className="flex min-h-[300px] flex-col items-center justify-center px-5 py-12 text-center">
      <span className={`flex h-14 w-14 items-center justify-center rounded-2xl ${
        tone === 'error' ? 'bg-red-50 text-red-500' : 'bg-slate-100 text-slate-400'
      }`}>
        {icon}
      </span>
      <h2 className="mt-5 text-lg font-semibold text-slate-900">{title}</h2>
      <p className="mt-2 max-w-sm text-sm font-normal leading-6 text-slate-500">{description}</p>
      {actionLabel && onAction && (
        <button
          type="button"
          onClick={onAction}
          className="mt-6 min-h-11 rounded-xl bg-violet-600 px-5 text-sm font-semibold text-white active:bg-violet-700"
        >
          {actionLabel}
        </button>
      )}
    </section>
  )
}

function statusStyle(bucket: MobileTaskBucket, status: string) {
  if (bucket === 'failed') return 'bg-red-50 text-red-600'
  if (bucket === 'completed') return 'bg-emerald-50 text-emerald-700'
  if (bucket === 'cancelled') return 'bg-slate-100 text-slate-500'
  if (status === 'paused') return 'bg-amber-50 text-amber-600'
  if (status === 'pending' || status === 'queued') return 'bg-blue-50 text-blue-600'
  return 'bg-violet-50 text-violet-600'
}

function selectedTaskTabTone(bucket: MobileTaskBucket) {
  if (bucket === 'failed') return { text: 'text-red-500', bar: 'bg-red-500' }
  if (bucket === 'completed') return { text: 'text-emerald-600', bar: 'bg-emerald-500' }
  if (bucket === 'cancelled') return { text: 'text-slate-700', bar: 'bg-slate-600' }
  return { text: 'text-violet-600', bar: 'bg-violet-600' }
}

function emptyTitle(bucket: MobileTaskBucket) {
  if (bucket === 'failed') return '没有失败的任务'
  if (bucket === 'completed') return '还没有已完成的任务'
  if (bucket === 'cancelled') return '没有已取消的任务'
  return '没有进行中的任务'
}

function emptyDescription(bucket: MobileTaskBucket) {
  if (bucket === 'failed') return '处理异常的任务会保留在这里，便于查看原因。'
  if (bucket === 'completed') return '后台任务完成后会出现在这里。'
  if (bucket === 'cancelled') return '取消的后台任务会保留状态记录。'
  return '开始生成后，后台任务会自动出现在这里。'
}

function tabSummary(
  bucket: MobileTaskBucket,
  counts: Record<MobileTaskBucket, number>,
) {
  if (bucket === 'failed') {
    return {
      dot: counts.failed ? 'bg-red-500' : 'bg-slate-300',
      label: counts.failed ? `${counts.failed} 个任务处理失败` : '当前没有失败的任务',
    }
  }
  if (bucket === 'completed') {
    return {
      dot: counts.completed ? 'bg-emerald-500' : 'bg-slate-300',
      label: counts.completed ? `${counts.completed} 个任务已完成` : '当前没有已完成的任务',
    }
  }
  if (bucket === 'cancelled') {
    return {
      dot: counts.cancelled ? 'bg-slate-500' : 'bg-slate-300',
      label: counts.cancelled ? `${counts.cancelled} 个任务已取消` : '当前没有已取消的任务',
    }
  }
  return {
    dot: counts.active ? 'bg-violet-600' : 'bg-slate-300',
    label: counts.active ? `${counts.active} 个任务正在处理` : '当前没有运行中的任务',
  }
}
