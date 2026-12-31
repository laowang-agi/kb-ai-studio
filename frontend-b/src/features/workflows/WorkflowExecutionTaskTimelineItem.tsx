import { Check, CircleDot, Clock3, Loader2, Server, Timer, X } from 'lucide-react'
import type { WorkflowExecutionTask } from '../../api/workflows'
import {
  executionEventMessage,
  executionEventStage,
  executionPhaseLabel,
  executionProgress,
  executionQueueLabel,
  executionStatusLabel,
  executionStepLabel,
  executionTaskDuration,
  executionTaskLabel,
  executionTaskMessage,
  formatExecutionTime,
} from './workflowExecutionLogPresentation'

export default function WorkflowExecutionTaskTimelineItem({ task, now, last }: { task: WorkflowExecutionTask; now: number; last: boolean }) {
  const events = [...(task.events || [])].sort((left, right) => Date.parse(left.created_at) - Date.parse(right.created_at))
  const message = executionTaskMessage(task.message)
  const phase = executionPhaseLabel(task.phase)

  return (
    <li className={`relative grid grid-cols-[32px_minmax(0,1fr)] gap-3 ${last ? '' : 'pb-7'}`}>
      {!last ? <span aria-hidden="true" className="absolute bottom-0 left-[15px] top-8 w-px bg-slate-200" /> : null}
      <span className={`relative z-10 flex h-8 w-8 items-center justify-center rounded-full border-2 bg-white ${taskNodeTone(task.status)}`}>
        <TaskStatusIcon status={task.status} />
      </span>

      <div className="min-w-0 pb-1">
        <div className="flex flex-col gap-2 sm:flex-row sm:items-start sm:justify-between">
          <div className="min-w-0">
            <p className="text-[11px] font-black uppercase tracking-wide text-violet-600">{executionStepLabel(task.step_index)}</p>
            <h3 className="mt-1 text-[15px] font-black leading-6 text-slate-900">{executionTaskLabel(task)}</h3>
            {phase ? <p className="mt-0.5 text-xs font-semibold text-slate-400">阶段：{phase}</p> : null}
          </div>
          <TaskStatusBadge status={task.status} />
        </div>

        <div className="mt-3 flex flex-wrap gap-x-4 gap-y-2 text-[11px] font-bold text-slate-500">
          <span className="inline-flex items-center gap-1.5"><Clock3 size={12} className="text-slate-400" />{formatExecutionTime(task.started_at || task.created_at)}</span>
          <span className="inline-flex items-center gap-1.5"><Timer size={12} className="text-slate-400" />{executionTaskDuration(task, now)}</span>
          <span className="inline-flex items-center gap-1.5"><Server size={12} className="text-slate-400" />{executionQueueLabel(task.queue_name)}</span>
          <span>执行节点：{task.worker_id || '尚未分配'}</span>
        </div>

        {message ? <p className="mt-3 rounded-xl bg-slate-50 px-3.5 py-2.5 text-xs font-semibold leading-5 text-slate-600">{message}</p> : null}

        {events.length ? (
          <ul className="mt-4 space-y-3 border-l-2 border-slate-100 pl-4">
            {events.map((event) => {
              const stage = executionEventStage(event)
              const progress = executionProgress(event.progress)
              return (
                <li key={event.id} className="relative">
                  <span aria-hidden="true" className="absolute -left-[21px] top-1.5 h-2 w-2 rounded-full bg-slate-300 ring-4 ring-white" />
                  <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-[10px] font-bold text-slate-400">
                    <time>{formatExecutionTime(event.created_at)}</time>
                    {stage ? <span>{stage}</span> : null}
                    {progress ? <span className="text-violet-600">{progress}</span> : null}
                  </div>
                  <p className="mt-1 text-xs font-semibold leading-5 text-slate-600">{executionEventMessage(event)}</p>
                </li>
              )
            })}
          </ul>
        ) : (
          <p className="mt-3 text-[11px] font-semibold text-slate-400">尚无阶段事件，后台状态更新后会自动显示。</p>
        )}
      </div>
    </li>
  )
}

function TaskStatusBadge({ status }: { status?: string | null }) {
  return <span className={`w-fit shrink-0 rounded-full px-2.5 py-1 text-[10px] font-black ${statusTone(status)}`}>{executionStatusLabel(status)}</span>
}

function TaskStatusIcon({ status }: { status?: string | null }) {
  const value = String(status || '').toLowerCase()
  if (value === 'completed' || value === 'success') return <Check size={14} />
  if (value === 'failed' || value === 'error' || value === 'cancelled') return <X size={13} />
  if (value === 'running') return <Loader2 size={13} className="animate-spin" />
  return <CircleDot size={12} />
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

function taskNodeTone(status?: string | null) {
  const value = String(status || '').toLowerCase()
  if (value === 'completed' || value === 'success') return 'border-emerald-400 text-emerald-600'
  if (value === 'failed' || value === 'error') return 'border-rose-400 text-rose-600'
  if (value === 'cancelled') return 'border-slate-300 text-slate-500'
  if (value === 'paused') return 'border-amber-400 text-amber-600'
  if (value === 'pending' || value === 'queued') return 'border-blue-300 text-blue-600'
  return 'border-violet-400 text-violet-600'
}
