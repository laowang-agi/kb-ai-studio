import { useEffect, useMemo, useState } from 'react'
import {
  AlertTriangle,
  ArrowRight,
  CheckCircle2,
  Clock3,
  LoaderCircle,
  RotateCcw,
} from 'lucide-react'
import { Link } from 'react-router-dom'

import { ApiResponseError } from '../api/client'
import { getProject, type ProjectState } from '../api/project'
import { getTaskResult, type TaskResult } from '../api/tasks'
import {
  clearFeature,
  listUser,
} from '../features/tasks/mobileRecoveryContext'
import {
  featureLabel,
  mobileRecoveryContextLabel,
  resolveMobileRecoveryActions,
  resolveMobileRecoveryProjectStep,
  resolveMobileRecoveryView,
  visibleMobileRecoveryProgress,
  type MobileRecoveryAction,
  type MobileRecoveryView,
  type MobileRecoveryViewKind,
} from './mobileRecoveryPresentation'

type MobileRecoveryNoticeProps = {
  userId: string
  className?: string
  compact?: boolean
  onHidden?: () => void
}

export default function MobileRecoveryNotice({
  userId,
  className = '',
  compact = false,
  onHidden,
}: MobileRecoveryNoticeProps) {
  const [storageRevision, setStorageRevision] = useState(0)
  const [retryRevision, setRetryRevision] = useState(0)
  const [dismissedContextKey, setDismissedContextKey] = useState('')
  const contexts = useMemo(
    () => listUser(userId).sort((left, right) => (
      Date.parse(right.updated_at) - Date.parse(left.updated_at)
    )),
    [storageRevision, userId],
  )
  const context = contexts[0] ?? null
  const contextKey = context
    ? [
        context.feature,
        context.phase,
        context.task_id || '',
        context.draft_id || '',
        context.project_name || '',
        context.step_key || '',
        context.updated_at,
      ].join('\u0000')
    : ''

  const [task, setTask] = useState<TaskResult<unknown> | null>(null)
  const [project, setProject] = useState<ProjectState | null>(null)
  const [checking, setChecking] = useState(false)
  const [taskNotFound, setTaskNotFound] = useState(false)
  const [networkError, setNetworkError] = useState(false)
  const [projectError, setProjectError] = useState(false)

  useEffect(() => {
    setTask(null)
    setTaskNotFound(false)
    setNetworkError(false)
    if (!context?.task_id) {
      setChecking(false)
      return
    }

    let stopped = false
    let timer: number | null = null
    let controller: AbortController | null = null

    const poll = async (initial: boolean) => {
      controller?.abort()
      controller = new AbortController()
      if (initial) setChecking(true)

      try {
        const result = await getTaskResult<unknown>(context.task_id as string, {
          signal: controller.signal,
          timeoutMs: 30000,
        })
        if (stopped || controller.signal.aborted) return
        setTask(result)
        setTaskNotFound(false)
        setNetworkError(false)

        const taskView = resolveMobileRecoveryView(context, result)
        if (taskView.kind === 'processing') {
          timer = window.setTimeout(() => void poll(false), 2500)
        }
      } catch (error) {
        if (stopped || controller.signal.aborted) return
        if (error instanceof ApiResponseError && error.status === 404) {
          setTaskNotFound(true)
          setNetworkError(false)
          return
        }
        setNetworkError(true)
        timer = window.setTimeout(() => void poll(false), 5000)
      } finally {
        if (!stopped && !controller.signal.aborted && initial) setChecking(false)
      }
    }

    void poll(true)
    return () => {
      stopped = true
      controller?.abort()
      if (timer !== null) window.clearTimeout(timer)
    }
  }, [contextKey, retryRevision])

  const projectName = context?.feature === 'creation'
    ? task?.project_name || context.project_name || ''
    : ''

  useEffect(() => {
    setProject(null)
    setProjectError(false)
    if (!projectName) return

    let cancelled = false
    void getProject(projectName)
      .then((result) => {
        if (!cancelled) setProject(result)
      })
      .catch(() => {
        if (!cancelled) setProjectError(true)
      })
    return () => {
      cancelled = true
    }
  }, [projectName, retryRevision])

  if (!context || dismissedContextKey === contextKey) return null

  const projectStep = resolveMobileRecoveryProjectStep(context, task, project)
  const resolvedView = resolveMobileRecoveryView(
    context,
    task,
    taskNotFound,
    projectStep,
  )
  const view: MobileRecoveryView = (
    networkError
    && resolvedView.kind === 'unknown'
  )
    ? {
        kind: 'unknown',
        title: '暂时无法核验恢复状态',
        description: '网络恢复后可重新核验；这不会取消已经提交的后台任务。',
        statusLabel: '连接异常',
      }
    : resolvedView
  const appearance = recoveryAppearance(view.kind)
  const Icon = checking ? LoaderCircle : appearance.icon
  const actions = resolveMobileRecoveryActions(context, view, task)
  const progress = visibleMobileRecoveryProgress(task)
  const showProgress = view.kind === 'processing'
  const taskMessage = typeof task?.message === 'string' ? task.message.trim() : ''
  const contextLabel = mobileRecoveryContextLabel(context, task)
  const connectionWarning = (
    (networkError && view.kind !== 'unknown') || projectError
  )
    ? '最新状态暂时无法完整同步，页面会继续保留已核验结果。'
    : ''

  if (compact && (checking || view.kind === 'processing')) {
    return (
      <section
        aria-label="恢复上次操作"
        aria-live="polite"
        className={`flex min-h-[66px] items-center gap-3 rounded-lg border border-violet-100 bg-violet-50 px-3.5 text-violet-600 ${className}`}
      >
        <RotateCcw
          size={28}
          className="shrink-0 animate-spin motion-reduce:animate-none"
          aria-hidden="true"
        />
        <div className="min-w-0">
          <h2 className="text-[14px] font-semibold leading-5">已恢复后台任务</h2>
          <p className="mt-0.5 truncate text-[12px] font-normal leading-4 text-slate-500">
            正在同步最新处理状态...
          </p>
        </div>
      </section>
    )
  }

  const handleAction = (action: MobileRecoveryAction) => {
    if (action.id === 'retry') {
      setRetryRevision((current) => current + 1)
      return
    }
    if (action.id === 'dismiss') {
      // “稍后处理” only hides this render. It deliberately keeps the
      // persisted pointer so refresh and the task centre can restore it again.
      setDismissedContextKey(contextKey)
      onHidden?.()
      return
    }
    if (action.id === 'clear') {
      clearFeature(userId, context.feature)
      setStorageRevision((current) => current + 1)
      onHidden?.()
    }
  }

  return (
    <section
      aria-label="恢复上次操作"
      aria-live="polite"
      className={`overflow-hidden rounded-xl border bg-white ${appearance.container} ${className}`}
    >
      <div className="px-4 pb-4 pt-3.5">
        <div className="flex items-start gap-3">
          <span className={`flex h-11 w-11 shrink-0 items-center justify-center rounded-xl ${appearance.iconClass}`}>
            <Icon
              size={22}
              className={
                checking || view.kind === 'processing'
                  ? 'animate-spin motion-reduce:animate-none'
                  : ''
              }
              aria-hidden="true"
            />
          </span>
          <div className="min-w-0 flex-1">
            <div className="flex items-start justify-between gap-2">
              <h2 className="min-w-0 text-[15px] font-semibold leading-6 text-slate-950">
                {checking && !task
                  ? `正在核验${featureLabel(context.feature)}状态`
                  : view.title}
              </h2>
              <span className={`inline-flex min-h-7 shrink-0 items-center rounded-md px-2 text-[11px] font-medium ${appearance.badgeClass}`}>
                {checking && !task ? '核验中' : view.statusLabel}
              </span>
            </div>
            <p className="mt-0.5 text-[12px] font-medium leading-5 text-slate-600">
              {checking && !task
                ? '正在从服务器恢复原任务的最新状态。'
                : view.description}
            </p>
          </div>
        </div>

        <div className="mt-3 border-t border-slate-100 pt-3">
          <p className="truncate text-[12px] font-medium text-slate-700">{contextLabel}</p>
          {taskMessage ? (
            <p className="mt-1 line-clamp-2 text-[12px] font-normal leading-5 text-slate-500">
              {taskMessage}
            </p>
          ) : null}

          {showProgress ? (
            <div className="mt-3">
              <div className="flex items-center justify-between gap-3 text-[11px] font-medium text-violet-700">
                <span>正在同步后台处理状态</span>
                {progress !== null ? <span>{Math.round(progress)}%</span> : null}
              </div>
              <div
                className="mt-2 h-2 overflow-hidden rounded-full bg-violet-100"
                role="progressbar"
                aria-label="恢复任务处理进度"
                aria-valuemin={progress === null ? undefined : 0}
                aria-valuemax={progress === null ? undefined : 100}
                aria-valuenow={progress ?? undefined}
                aria-valuetext={
                  progress === null
                    ? '后台处理中，服务器暂未提供可靠百分比'
                    : undefined
                }
              >
                <div
                  className={`${progress === null ? 'mobile-session-progress w-2/5' : 'transition-[width] duration-500'} h-full rounded-full bg-violet-600`}
                  style={progress === null ? undefined : { width: `${progress}%` }}
                />
              </div>
              <p className="mt-2 text-[11px] font-normal leading-4 text-slate-400">
                任务仍在后台运行，离开本页不会中断。
              </p>
            </div>
          ) : null}

          {connectionWarning ? (
            <p role="status" className="mt-3 rounded-lg bg-amber-50 px-3 py-2 text-[11px] font-medium leading-4 text-amber-700">
              {connectionWarning}
            </p>
          ) : null}
        </div>
      </div>

      <div className={`grid gap-2 border-t border-slate-100 bg-white p-2.5 ${actions.length > 1 ? 'grid-cols-2' : 'grid-cols-1'}`}>
        {actions.map((action) => (
          action.href ? (
            <Link
              key={action.id}
              to={action.href}
              className={actionClassName(action.tone)}
            >
              {action.label}
              <ArrowRight size={15} aria-hidden="true" />
            </Link>
          ) : (
            <button
              key={action.id}
              type="button"
              onClick={() => handleAction(action)}
              disabled={action.id === 'retry' && checking}
              className={actionClassName(action.tone)}
            >
              {action.id === 'retry' ? (
                <RotateCcw
                  size={15}
                  className={checking ? 'animate-spin motion-reduce:animate-none' : ''}
                  aria-hidden="true"
                />
              ) : null}
              {action.label}
            </button>
          )
        ))}
      </div>
    </section>
  )
}

function actionClassName(tone: MobileRecoveryAction['tone']) {
  const base = 'inline-flex min-h-11 items-center justify-center gap-1 rounded-lg px-3 text-center text-[13px] font-semibold transition active:scale-[0.98] disabled:cursor-not-allowed disabled:opacity-60'
  if (tone === 'primary') return `${base} bg-violet-600 text-white shadow-sm`
  if (tone === 'quiet') return `${base} text-slate-500 active:bg-slate-50`
  return `${base} border border-violet-200 bg-white text-violet-700`
}

function recoveryAppearance(kind: MobileRecoveryViewKind) {
  if (kind === 'ready') {
    return {
      icon: CheckCircle2,
      container: 'border-emerald-200',
      iconClass: 'bg-emerald-100 text-emerald-700',
      badgeClass: 'bg-emerald-50 text-emerald-700',
    }
  }
  if (kind === 'failed' || kind === 'interrupted') {
    return {
      icon: AlertTriangle,
      container: 'border-rose-200',
      iconClass: 'bg-rose-100 text-rose-600',
      badgeClass: 'bg-rose-50 text-rose-600',
    }
  }
  if (kind === 'expired') {
    return {
      icon: AlertTriangle,
      container: 'border-amber-200',
      iconClass: 'bg-amber-100 text-amber-700',
      badgeClass: 'bg-amber-50 text-amber-700',
    }
  }
  if (kind === 'unknown') {
    return {
      icon: Clock3,
      container: 'border-slate-200',
      iconClass: 'bg-slate-100 text-slate-600',
      badgeClass: 'bg-slate-100 text-slate-600',
    }
  }
  return {
    icon: LoaderCircle,
    container: 'border-violet-200',
    iconClass: 'bg-violet-100 text-violet-700',
    badgeClass: 'bg-violet-50 text-violet-700',
  }
}
