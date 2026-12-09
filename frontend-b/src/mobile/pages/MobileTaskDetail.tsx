import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  AlertCircle,
  ArrowUpRight,
  CheckCircle2,
  CircleOff,
  Clock3,
  FileClock,
  LoaderCircle,
  RefreshCw,
} from 'lucide-react'
import { useNavigate, useParams } from 'react-router-dom'

import {
  getTaskEvents,
  getTaskResult,
  type TaskEvent,
  type TaskResult,
} from '../../api/tasks'
import ModalPortal from '../../features/feedback/ModalPortal'
import {
  isMobileTaskActive,
  mobileTaskBucket,
  taskFailureDetail,
  taskPrimaryMessage,
  taskProgressPercent,
  taskEventContextLabel,
  taskStatusLabel,
  taskStepLabel,
  taskTypeLabel,
  type MobileTaskBucket,
} from '../mobileTaskPresentation'

function errorMessage(error: unknown, fallback: string) {
  return error instanceof Error && error.message ? error.message : fallback
}

function projectStep(task: TaskResult<unknown>) {
  const matched = String(task.step_key || '').match(/^step(\d)/i)
  const step = matched ? Number(matched[1]) : 1
  return Math.max(1, Math.min(8, Number.isFinite(step) ? step : 1))
}

function formatDateTime(value: string | null | undefined) {
  const parsed = Date.parse(String(value || ''))
  if (!Number.isFinite(parsed)) return '时间未知'
  return new Intl.DateTimeFormat('zh-CN', {
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
    hour12: false,
  }).format(parsed)
}

export default function MobileTaskDetail() {
  const navigate = useNavigate()
  const { taskId = '' } = useParams()
  const requestVersion = useRef(0)
  const [task, setTask] = useState<TaskResult<unknown> | null>(null)
  const [events, setEvents] = useState<TaskEvent[]>([])
  const [loading, setLoading] = useState(true)
  const [refreshing, setRefreshing] = useState(false)
  const [error, setError] = useState('')
  const [eventsError, setEventsError] = useState('')
  const [refreshError, setRefreshError] = useState('')

  const loadDetail = useCallback(async (mode: 'initial' | 'manual' | 'poll' = 'initial') => {
    if (!taskId) {
      setError('任务编号缺失，无法加载详情。')
      setLoading(false)
      return
    }

    const version = ++requestVersion.current
    if (mode === 'initial') setLoading(true)
    if (mode === 'manual') setRefreshing(true)
    if (mode !== 'poll') setError('')
    setEventsError('')
    setRefreshError('')

    const [taskResult, eventsResult] = await Promise.allSettled([
      getTaskResult<unknown>(taskId),
      getTaskEvents(taskId),
    ])
    if (version !== requestVersion.current) return

    if (taskResult.status === 'fulfilled') {
      setTask(taskResult.value)
      setError('')
    } else {
      const message = errorMessage(taskResult.reason, '任务详情加载失败，请稍后重试。')
      if (mode !== 'initial' && (task || mode === 'poll')) {
        setRefreshError(`同步失败，正在显示上次结果。${message}`)
      } else {
        setError(message)
      }
    }

    if (eventsResult.status === 'fulfilled') {
      setEvents(eventsResult.value ?? [])
    } else {
      setEventsError(errorMessage(eventsResult.reason, '处理记录加载失败。'))
    }

    setLoading(false)
    setRefreshing(false)
  }, [task, taskId])

  useEffect(() => {
    setTask(null)
    setEvents([])
    setError('')
    void loadDetail('initial')
    return () => {
      requestVersion.current += 1
    }
    // Route identity, rather than a polled task snapshot, owns the initial request.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [taskId])

  const active = task ? isMobileTaskActive(task) : false

  useEffect(() => {
    if (!active) return
    const refreshWhenVisible = () => {
      if (document.visibilityState === 'visible') void loadDetail('poll')
    }
    const interval = window.setInterval(refreshWhenVisible, 5000)
    document.addEventListener('visibilitychange', refreshWhenVisible)
    return () => {
      window.clearInterval(interval)
      document.removeEventListener('visibilitychange', refreshWhenVisible)
    }
  }, [active, loadDetail])

  const orderedEvents = useMemo(
    () => [...events].sort((left, right) => (
      Date.parse(right.created_at || '') - Date.parse(left.created_at || '') || right.id - left.id
    )),
    [events],
  )

  if (loading) return <DetailSkeleton />

  if (error || !task) {
    return (
      <DetailState
        icon={<AlertCircle size={29} aria-hidden="true" />}
        title="无法加载任务详情"
        description={error || '任务不存在或已经无法访问。'}
        actionLabel="重新加载"
        onAction={() => void loadDetail('manual')}
      />
    )
  }

  const bucket = mobileTaskBucket(task)
  const progress = taskProgressPercent(task)
  const step = taskStepLabel(task.step_key)

  return (
    <div className={`mx-auto w-full max-w-3xl px-4 pt-5 min-[640px]:px-6 min-[640px]:pt-7 ${
      task.project_name
        ? 'pb-[calc(152px+env(safe-area-inset-bottom))] min-[360px]:pb-[calc(104px+env(safe-area-inset-bottom))]'
        : 'pb-[calc(104px+env(safe-area-inset-bottom))]'
    }`}>
      <section className="rounded-2xl border border-slate-200 bg-white px-4 py-5 shadow-[0_12px_32px_rgba(15,23,42,0.06)] min-[640px]:px-6">
        <div className="flex items-start gap-3">
          <StatusIcon
            bucket={bucket}
            pending={['pending', 'queued', 'paused'].includes(String(task.status).toLowerCase())}
          />
          <div className="min-w-0 flex-1">
            <div className="flex items-start justify-between gap-3">
              <div className="min-w-0">
                <p className="text-xs font-semibold uppercase tracking-[0.12em] text-slate-400">
                  {taskTypeLabel(task.task_type)}
                </p>
                <h2 className="mt-1.5 break-words text-xl font-black tracking-tight text-slate-950">
                  {task.project_name || '独立后台任务'}
                </h2>
              </div>
              <span className={`shrink-0 rounded-lg px-2.5 py-1 text-xs font-semibold ${statusStyle(bucket)}`}>
                {taskStatusLabel(task)}
              </span>
            </div>

            <p className={`mt-4 text-[15px] font-semibold leading-6 ${
              bucket === 'failed' ? 'text-rose-600' : bucket === 'active' ? 'text-violet-700' : 'text-slate-700'
            }`}>
              {taskPrimaryMessage(task)}
            </p>

            {task.next_message && active && (
              <p className="mt-1.5 text-xs font-semibold leading-5 text-slate-500">
                下一步：{task.next_message}
              </p>
            )}

            {progress !== null && (
              <div className="mt-5">
                <div className="mb-2 flex items-center justify-between text-xs font-semibold text-slate-500">
                  <span>处理进度</span>
                  <span>{progress}%</span>
                </div>
                <div
                  className="h-2 overflow-hidden rounded-full bg-violet-100"
                  role="progressbar"
                  aria-label="任务处理进度"
                  aria-valuemin={0}
                  aria-valuemax={100}
                  aria-valuenow={progress}
                >
                  <div
                    className="h-full rounded-full bg-violet-600 transition-[width] duration-500 motion-reduce:transition-none"
                    style={{ width: `${progress}%` }}
                  />
                </div>
              </div>
            )}
          </div>
        </div>

        <div className="mt-5 flex items-center justify-between gap-3 border-t border-slate-100 pt-4">
          <p className="text-xs font-semibold text-slate-400">
            {task.updated_at ? `更新于 ${formatDateTime(task.updated_at)}` : `创建于 ${formatDateTime(task.created_at)}`}
          </p>
          <button
            type="button"
            aria-label="刷新任务详情"
            onClick={() => void loadDetail('manual')}
            disabled={refreshing}
            className="flex min-h-11 shrink-0 items-center gap-2 rounded-xl px-3 text-sm font-semibold text-violet-700 transition active:scale-[0.97] active:bg-violet-50 disabled:opacity-50 focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-violet-100"
          >
            <RefreshCw
              size={17}
              className={refreshing ? 'animate-spin motion-reduce:animate-none' : ''}
              aria-hidden="true"
            />
            刷新
          </button>
        </div>
      </section>

      {refreshError && (
        <InlineNotice tone="warning" className="mt-3">
          {refreshError}
        </InlineNotice>
      )}

      {bucket === 'failed' && (
        <section className="mt-5 rounded-2xl border border-rose-200 bg-rose-50/80 px-4 py-5" aria-labelledby="task-error-title">
          <div className="flex items-start gap-3">
            <AlertCircle size={22} className="mt-0.5 shrink-0 text-rose-500" aria-hidden="true" />
            <div className="min-w-0">
              <h2 id="task-error-title" className="text-base font-semibold text-rose-900">处理失败</h2>
              <p className="mt-2 break-words text-sm font-semibold leading-6 text-rose-800">
                {taskFailureDetail(task)}
              </p>
              <p className="mt-3 text-xs font-medium leading-5 text-rose-700">
                当前没有可直接调用的移动端重试接口。请打开对应项目检查输入，再重新提交任务。
              </p>
            </div>
          </div>
        </section>
      )}

      <section className="mt-6" aria-labelledby="task-information">
        <h2 id="task-information" className="text-lg font-semibold text-slate-950">任务信息</h2>
        <dl className="mt-3 overflow-hidden rounded-2xl border border-slate-200 bg-white">
          <InfoRow label="当前环节" value={step || '未关联创作步骤'} />
          <InfoRow label="任务类型" value={taskTypeLabel(task.task_type)} />
          <InfoRow label="创建时间" value={formatDateTime(task.created_at)} />
          <InfoRow label="最近更新" value={formatDateTime(task.updated_at || task.created_at)} />
          <InfoRow label="任务编号" value={task.task_id} mono last />
        </dl>
      </section>

      <section className="mt-7" aria-labelledby="task-events">
        <div className="flex items-end justify-between gap-3">
          <div>
            <h2 id="task-events" className="text-lg font-semibold text-slate-950">处理记录</h2>
            <p className="mt-1 text-xs font-semibold text-slate-400">服务端事件，最新记录优先</p>
          </div>
          <span className="text-xs font-semibold text-slate-400">{orderedEvents.length} 条</span>
        </div>

        {eventsError ? (
          <InlineNotice tone="warning" className="mt-3">
            {eventsError}
          </InlineNotice>
        ) : orderedEvents.length ? (
          <ol className="mt-4 rounded-2xl border border-slate-200 bg-white px-4 min-[640px]:px-6">
            {orderedEvents.map((event, index) => (
              <TaskEventRow
                key={`${event.id}-${event.created_at}`}
                event={event}
                last={index === orderedEvents.length - 1}
              />
            ))}
          </ol>
        ) : (
          <div className="mt-4 flex min-h-36 flex-col items-center justify-center rounded-2xl border border-dashed border-slate-300 bg-white/60 px-5 text-center">
            <FileClock size={25} className="text-slate-300" aria-hidden="true" />
            <p className="mt-3 text-sm font-black text-slate-700">暂无处理记录</p>
            <p className="mt-1 text-xs font-medium text-slate-500">任务状态仍以服务端返回结果为准。</p>
          </div>
        )}
      </section>

      <ModalPortal>
        <div
          role="group"
          aria-label="任务操作"
          className="fixed inset-x-0 bottom-0 z-20 mx-auto w-full max-w-[1023px] border-t border-slate-200/90 bg-white/95 pb-[max(12px,env(safe-area-inset-bottom))] pt-3 backdrop-blur-xl"
        >
          <div className={`mx-auto grid w-full max-w-3xl gap-3 px-4 min-[640px]:px-6 ${
            task.project_name ? 'grid-cols-1 min-[360px]:grid-cols-2' : 'grid-cols-1'
          }`}>
            <button
              type="button"
              onClick={() => navigate('/tasks')}
              className="min-h-12 rounded-xl border border-slate-300 bg-white px-4 text-sm font-semibold text-slate-700 transition active:scale-[0.985] active:bg-slate-50 focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-slate-200"
            >
              返回任务中心
            </button>
            {task.project_name && (
              <button
                type="button"
                onClick={() => navigate(`/creation?project=${encodeURIComponent(task.project_name || '')}&step=${projectStep(task)}`)}
                className="flex min-h-12 items-center justify-center gap-2 rounded-xl bg-violet-600 px-4 text-sm font-semibold text-white transition active:scale-[0.985] active:bg-violet-700 focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-violet-200"
              >
                打开项目
                <ArrowUpRight size={17} aria-hidden="true" />
              </button>
            )}
          </div>
        </div>
      </ModalPortal>
    </div>
  )
}

function StatusIcon({
  bucket,
  pending,
}: {
  bucket: MobileTaskBucket
  pending: boolean
}) {
  const className = `flex h-12 w-12 shrink-0 items-center justify-center rounded-2xl ${statusIconStyle(bucket)}`
  if (bucket === 'failed') {
    return <span className={className}><AlertCircle size={23} aria-hidden="true" /></span>
  }
  if (bucket === 'completed') {
    return <span className={className}><CheckCircle2 size={23} aria-hidden="true" /></span>
  }
  if (bucket === 'cancelled') {
    return <span className={className}><CircleOff size={23} aria-hidden="true" /></span>
  }
  return (
    <span className={className}>
      {pending
        ? <Clock3 size={23} aria-hidden="true" />
        : <LoaderCircle size={23} className="animate-spin motion-reduce:animate-none" aria-hidden="true" />}
    </span>
  )
}

function InfoRow({
  label,
  value,
  mono = false,
  last = false,
}: {
  label: string
  value: string
  mono?: boolean
  last?: boolean
}) {
  return (
    <div className={`grid min-h-14 grid-cols-[92px_minmax(0,1fr)] items-start gap-3 px-4 py-3.5 ${
      last ? '' : 'border-b border-slate-100'
    }`}>
      <dt className="text-sm font-bold text-slate-500">{label}</dt>
      <dd className={`min-w-0 break-all text-right text-sm font-semibold text-slate-800 ${mono ? 'font-mono text-xs' : ''}`}>
        {value}
      </dd>
    </div>
  )
}

function TaskEventRow({
  event,
  last,
}: {
  event: TaskEvent
  last: boolean
}) {
  const tone = eventTone(event)
  const contextLabel = taskEventContextLabel(event)
  return (
    <li className={`relative grid grid-cols-[18px_minmax(0,1fr)] gap-3 py-4 ${last ? '' : 'border-b border-slate-100'}`}>
      <span className={`mt-1.5 h-2.5 w-2.5 rounded-full ring-4 ${tone.dot}`} aria-hidden="true" />
      <div className="min-w-0">
        <div className="flex flex-wrap items-start justify-between gap-x-3 gap-y-1">
          <p className="min-w-0 flex-1 break-words text-sm font-semibold leading-5 text-slate-800">
            {event.message || event.event || '任务状态更新'}
          </p>
          <time className="shrink-0 text-[11px] font-semibold text-slate-400">{formatDateTime(event.created_at)}</time>
        </div>
        {contextLabel && (
          <p className={`mt-1.5 text-xs font-bold ${tone.text}`}>
            {contextLabel}
          </p>
        )}
        {event.detail && event.detail !== event.message && (
          <p className="mt-2 break-words text-xs font-medium leading-5 text-slate-500">{event.detail}</p>
        )}
      </div>
    </li>
  )
}

function InlineNotice({
  children,
  className = '',
  tone,
}: {
  children: React.ReactNode
  className?: string
  tone: 'warning'
}) {
  return (
    <div className={`flex items-start gap-2 rounded-xl bg-amber-50 px-3 py-3 text-xs font-bold leading-5 text-amber-800 ${className}`} role="status">
      <AlertCircle size={16} className="mt-0.5 shrink-0" aria-hidden="true" />
      <span>{children}</span>
    </div>
  )
}

function DetailSkeleton() {
  return (
    <div className="mx-auto w-full max-w-3xl animate-pulse px-4 pb-8 pt-5 min-[640px]:px-6">
      <div className="rounded-2xl border border-slate-200 bg-white px-4 py-5">
        <div className="flex gap-3">
          <div className="h-12 w-12 rounded-2xl bg-slate-200" />
          <div className="flex-1">
            <div className="h-3 w-24 rounded bg-slate-200" />
            <div className="mt-3 h-6 w-2/3 rounded bg-slate-200" />
            <div className="mt-5 h-4 w-4/5 rounded bg-slate-200" />
            <div className="mt-5 h-2 w-full rounded bg-slate-200" />
          </div>
        </div>
      </div>
      <div className="mt-7 h-5 w-28 rounded bg-slate-200" />
      <div className="mt-3 h-72 rounded-2xl bg-slate-200" />
    </div>
  )
}

function DetailState({
  icon,
  title,
  description,
  actionLabel,
  onAction,
}: {
  icon: React.ReactNode
  title: string
  description: string
  actionLabel: string
  onAction: () => void
}) {
  return (
    <section className="mx-auto flex min-h-[60dvh] w-full max-w-md flex-col items-center justify-center px-6 py-12 text-center">
      <span className="flex h-16 w-16 items-center justify-center rounded-2xl bg-rose-50 text-rose-500">{icon}</span>
      <h2 className="mt-5 text-xl font-semibold text-slate-950">{title}</h2>
      <p className="mt-3 text-sm font-medium leading-6 text-slate-500">{description}</p>
      <button
        type="button"
        onClick={onAction}
        className="mt-7 min-h-12 w-full rounded-2xl bg-violet-600 px-5 text-sm font-semibold text-white transition active:scale-[0.985] active:bg-violet-700 focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-violet-200"
      >
        {actionLabel}
      </button>
    </section>
  )
}

function statusStyle(bucket: MobileTaskBucket) {
  if (bucket === 'failed') return 'bg-rose-50 text-rose-600'
  if (bucket === 'completed') return 'bg-emerald-50 text-emerald-700'
  if (bucket === 'cancelled') return 'bg-slate-100 text-slate-500'
  return 'bg-violet-50 text-violet-700'
}

function statusIconStyle(bucket: MobileTaskBucket) {
  if (bucket === 'failed') return 'bg-rose-50 text-rose-500'
  if (bucket === 'completed') return 'bg-emerald-50 text-emerald-600'
  if (bucket === 'cancelled') return 'bg-slate-100 text-slate-500'
  return 'bg-violet-100 text-violet-700'
}

function eventTone(event: TaskEvent) {
  const level = String(event.level || '').toLowerCase()
  const name = `${event.event} ${event.stage}`.toLowerCase()
  if (level === 'error' || name.includes('fail') || name.includes('error')) {
    return { dot: 'bg-rose-500 ring-rose-100', text: 'text-rose-600' }
  }
  if (level === 'warning' || level === 'warn') {
    return { dot: 'bg-amber-500 ring-amber-100', text: 'text-amber-700' }
  }
  if (name.includes('complete') || name.includes('success')) {
    return { dot: 'bg-emerald-500 ring-emerald-100', text: 'text-emerald-700' }
  }
  return { dot: 'bg-violet-500 ring-violet-100', text: 'text-violet-700' }
}
