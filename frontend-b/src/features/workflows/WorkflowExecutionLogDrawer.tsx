import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  Activity,
  AlertCircle,
  Loader2,
  RefreshCw,
  X,
} from 'lucide-react'
import {
  getWorkflowExecutionLog,
  type WorkflowExecutionLog,
  type WorkflowItem,
  type WorkflowRun,
} from '../../api/workflows'
import ModalPortal from '../feedback/ModalPortal'
import {
  executionLogViewMode,
  executionPhaseLabel,
  executionStatusLabel,
  executionTaskMessage,
  shouldPollExecutionLog,
  visibleExecutionTasks,
} from './workflowExecutionLogPresentation'
import WorkflowExecutionTaskTimelineItem from './WorkflowExecutionTaskTimelineItem'
import { taskDisplayTitle } from './workflowQueuePresentation'

const POLL_INTERVAL_MS = 2500

export default function WorkflowExecutionLogDrawer({
  run,
  item,
  onClose,
}: {
  run: WorkflowRun
  item: WorkflowItem
  onClose: () => void
}) {
  const [log, setLog] = useState<WorkflowExecutionLog | null>(null)
  const [loading, setLoading] = useState(true)
  const [refreshing, setRefreshing] = useState(false)
  const [error, setError] = useState('')
  const [now, setNow] = useState(() => Date.now())
  const activeRequestRef = useRef<AbortController | null>(null)
  const requestSequenceRef = useRef(0)

  const close = useCallback(() => {
    requestSequenceRef.current += 1
    activeRequestRef.current?.abort()
    activeRequestRef.current = null
    onClose()
  }, [onClose])

  const load = useCallback(async (initial = false, force = false) => {
    if (activeRequestRef.current && !force) return
    if (force) activeRequestRef.current?.abort()

    const requestId = requestSequenceRef.current + 1
    const controller = new AbortController()
    requestSequenceRef.current = requestId
    activeRequestRef.current = controller
    if (initial) setLoading(true)
    else setRefreshing(true)

    try {
      const response = await getWorkflowExecutionLog(run.run_id, item.item_id, controller.signal)
      if (requestSequenceRef.current !== requestId) return
      setLog(response)
      setError('')
    } catch (loadError) {
      if (controller.signal.aborted || requestSequenceRef.current !== requestId) return
      setError(loadError instanceof Error ? loadError.message : '执行记录加载失败')
    } finally {
      if (requestSequenceRef.current === requestId) {
        activeRequestRef.current = null
        setLoading(false)
        setRefreshing(false)
      }
    }
  }, [item.item_id, run.run_id])

  useEffect(() => {
    requestSequenceRef.current += 1
    activeRequestRef.current?.abort()
    activeRequestRef.current = null
    setLog(null)
    setError('')
    setLoading(true)
    void load(true, true)
    return () => {
      requestSequenceRef.current += 1
      activeRequestRef.current?.abort()
      activeRequestRef.current = null
    }
  }, [load])

  const pollActive = shouldPollExecutionLog(
    log?.status || item.status,
    log?.tasks || [],
    Boolean(log?.recovery_pending),
  )

  useEffect(() => {
    if (!pollActive) return undefined
    const timer = window.setInterval(() => {
      if (!document.hidden) void load(false)
    }, POLL_INTERVAL_MS)
    return () => window.clearInterval(timer)
  }, [load, pollActive])

  useEffect(() => {
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') close()
    }
    window.addEventListener('keydown', handleKeyDown)
    return () => window.removeEventListener('keydown', handleKeyDown)
  }, [close])

  useEffect(() => {
    const running = log?.tasks.some((task) => ['pending', 'queued', 'running'].includes(String(task.status).toLowerCase()))
    if (!running) return undefined
    const timer = window.setInterval(() => setNow(Date.now()), 1000)
    return () => window.clearInterval(timer)
  }, [log?.tasks])

  const tasks = useMemo(() => visibleExecutionTasks(log), [log])
  const mode = executionLogViewMode({ loading: loading && !log, error: log ? '' : error, taskCount: tasks.length })
  const projectTitle = log?.project_name || item.project_name
  const currentStep = Math.min(7, Math.max(1, Number(log?.current_step || item.current_step || 1)))
  const currentPhase = executionPhaseLabel(log?.current_phase || item.current_phase)

  return (
    <ModalPortal>
      <div
        className="fixed inset-0 z-[190] flex justify-end bg-slate-950/35 backdrop-blur-[2px]"
        onMouseDown={(event) => {
          if (event.target === event.currentTarget) close()
        }}
      >
        <aside
          role="dialog"
          aria-modal="true"
          aria-labelledby="workflow-execution-log-title"
          className="flex h-full w-full max-w-[680px] flex-col border-l border-white/70 bg-white shadow-[-28px_0_90px_rgba(15,23,42,0.24)] animate-fade-in"
        >
          <header className="shrink-0 border-b border-slate-200 px-5 pb-5 pt-5 sm:px-7 sm:pt-6">
            <div className="flex items-start gap-3 sm:gap-4">
              <span className="flex h-11 w-11 shrink-0 items-center justify-center rounded-2xl bg-slate-900 text-white shadow-lg shadow-slate-300">
                <Activity size={20} />
              </span>
              <div className="min-w-0 flex-1">
                <div className="flex flex-wrap items-center gap-2">
                  <h2 id="workflow-execution-log-title" className="text-xl font-black tracking-tight text-slate-950">执行日志</h2>
                  <LogStatusBadge status={log?.status || item.status} />
                </div>
                <p className="mt-1 line-clamp-1 text-sm font-bold text-slate-700" title={taskDisplayTitle(item)}>{taskDisplayTitle(item)}</p>
                <p className="mt-1 truncate text-[11px] font-semibold text-slate-400" title={projectTitle}>项目记录：{projectTitle}</p>
              </div>
              <div className="flex shrink-0 items-center gap-2">
                <button
                  type="button"
                  onClick={() => void load(false, true)}
                  disabled={refreshing}
                  aria-label="刷新执行日志"
                  className="flex h-10 w-10 items-center justify-center rounded-xl border border-slate-200 text-slate-500 transition hover:border-violet-200 hover:text-violet-700 disabled:opacity-50"
                >
                  <RefreshCw size={16} className={refreshing ? 'animate-spin' : ''} />
                </button>
                <button
                  type="button"
                  onClick={close}
                  aria-label="关闭执行日志"
                  className="flex h-10 w-10 items-center justify-center rounded-xl border border-slate-200 text-slate-400 transition hover:bg-slate-50 hover:text-slate-700"
                >
                  <X size={17} />
                </button>
              </div>
            </div>

            <div className="mt-4 flex flex-wrap items-center gap-x-4 gap-y-2 border-t border-slate-100 pt-4 text-xs font-bold text-slate-500">
              <span className="text-violet-700">第 {currentStep}/7 步</span>
              <span>{currentPhase || '正在处理当前步骤'}</span>
              <span className="text-slate-400">{tasks.length} 个业务子任务</span>
              {log?.recovery_pending ? <span className="text-amber-600">正在恢复流程状态</span> : null}
              {refreshing ? <span className="inline-flex items-center gap-1 text-violet-600"><Loader2 size={12} className="animate-spin" />同步中</span> : null}
            </div>

            {(log?.error_summary || (error && log)) ? (
              <p className="mt-4 rounded-xl bg-rose-50 px-3.5 py-2.5 text-xs font-bold leading-5 text-rose-600">
                <AlertCircle size={13} className="mr-1.5 inline" />{executionTaskMessage(log?.error_summary) || '时间线同步暂时中断，正在保留当前记录。'}
              </p>
            ) : null}
          </header>

          <div className="custom-scrollbar min-h-0 flex-1 overflow-y-auto px-5 py-5 sm:px-7 sm:py-6" aria-live="polite">
            {mode === 'loading' ? <LogLoadingState /> : null}
            {mode === 'error' ? <LogErrorState message={executionTaskMessage(error)} onRetry={() => void load(true, true)} /> : null}
            {mode === 'empty' ? <LogEmptyState status={log?.status || item.status} /> : null}
            {mode === 'ready' ? (
              <ol className="relative">
                {tasks.map((task, index) => (
                  <WorkflowExecutionTaskTimelineItem
                    key={task.task_id}
                    task={task}
                    now={now}
                    last={index === tasks.length - 1}
                  />
                ))}
              </ol>
            ) : null}
          </div>
        </aside>
      </div>
    </ModalPortal>
  )
}

function LogStatusBadge({ status }: { status?: string | null }) {
  return <span className={`rounded-full px-2.5 py-1 text-[10px] font-black ${statusTone(status)}`}>{executionStatusLabel(status)}</span>
}

function statusTone(status?: string | null) {
  const value = String(status || '').toLowerCase()
  if (value === 'completed' || value === 'success') return 'bg-emerald-100 text-emerald-700'
  if (value === 'failed' || value === 'error') return 'bg-rose-100 text-rose-700'
  if (value === 'cancelled') return 'bg-slate-200 text-slate-600'
  if (value === 'paused') return 'bg-amber-100 text-amber-700'
  if (value === 'pending' || value === 'queued') return 'bg-blue-100 text-blue-700'
  return 'bg-violet-100 text-violet-700'
}

function LogLoadingState() {
  return (
    <div className="flex h-64 flex-col items-center justify-center text-center">
      <Loader2 size={24} className="animate-spin text-violet-500" />
      <p className="mt-4 text-sm font-black text-slate-700">正在聚合执行记录</p>
      <p className="mt-1 text-xs font-semibold text-slate-400">正在读取各步骤和子任务状态...</p>
    </div>
  )
}

function LogErrorState({ message, onRetry }: { message: string; onRetry: () => void }) {
  return (
    <div className="flex h-64 flex-col items-center justify-center px-6 text-center">
      <AlertCircle size={28} className="text-rose-400" />
      <h3 className="mt-4 text-base font-black text-slate-800">执行记录加载失败</h3>
      <p className="mt-1 max-w-sm text-sm font-semibold leading-6 text-slate-500">{message || '网络暂时不可用，请稍后重试。'}</p>
      <button type="button" onClick={onRetry} className="mt-5 inline-flex h-10 items-center gap-2 rounded-xl bg-violet-600 px-4 text-xs font-black text-white transition hover:bg-violet-700">
        <RefreshCw size={14} />重新加载
      </button>
    </div>
  )
}

function LogEmptyState({ status }: { status?: string | null }) {
  const waiting = ['active', 'pending', 'running'].includes(String(status || '').toLowerCase())
  return (
    <div className="flex h-64 flex-col items-center justify-center px-6 text-center">
      <Activity size={28} className="text-slate-300" />
      <h3 className="mt-4 text-base font-black text-slate-700">{waiting ? '等待第一条执行记录' : '暂无执行记录'}</h3>
      <p className="mt-1 max-w-sm text-sm font-semibold leading-6 text-slate-400">
        {waiting ? '任务进入第一个业务阶段后，时间线会自动显示。' : '这个任务没有可展示的业务子任务记录。'}
      </p>
    </div>
  )
}
