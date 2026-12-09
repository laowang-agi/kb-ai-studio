import type {
  WorkflowExecutionEvent,
  WorkflowExecutionLog,
  WorkflowExecutionTask,
} from '../../api/workflows'

const STEP_LABELS: Record<number, string> = {
  1: '文案与标题',
  2: '声音生成',
  3: '数字人口播',
  4: '智能剪辑',
  5: '字幕生成',
  6: '背景音乐',
  7: '封面制作',
}

function timestamp(value?: string | null) {
  const parsed = Date.parse(String(value || ''))
  return Number.isFinite(parsed) ? parsed : 0
}

export function visibleExecutionTasks(log: WorkflowExecutionLog | null) {
  if (!log) return []
  return log.tasks
    .filter((task) => !String(task.task_type || '').toLowerCase().includes('workflow_advance'))
    .sort((left, right) => {
      const stepDelta = Number(left.step_index || 0) - Number(right.step_index || 0)
      if (stepDelta) return stepDelta
      const timeDelta = timestamp(left.created_at) - timestamp(right.created_at)
      if (timeDelta) return timeDelta
      return left.task_id.localeCompare(right.task_id)
    })
}

export type ExecutionLogViewMode = 'loading' | 'error' | 'empty' | 'ready'

export function executionLogViewMode(input: {
  loading: boolean
  error: string
  taskCount: number
}): ExecutionLogViewMode {
  if (input.loading) return 'loading'
  if (input.error) return 'error'
  if (input.taskCount === 0) return 'empty'
  return 'ready'
}

export function shouldPollExecutionLog(
  status?: string | null,
  tasks: WorkflowExecutionTask[] = [],
  recoveryPending = false,
) {
  if (recoveryPending) return true
  if (['active', 'pending', 'running'].includes(String(status || '').toLowerCase())) return true
  return tasks.some((task) => ['pending', 'queued', 'running'].includes(String(task.status || '').toLowerCase()))
}

export function executionStepLabel(stepIndex?: number | null) {
  const step = Math.min(7, Math.max(1, Number(stepIndex || 1)))
  return `第 ${step}/7 步 · ${STEP_LABELS[step]}`
}

export function executionTaskLabel(task: WorkflowExecutionTask) {
  const value = String(task.task_type || '').toLowerCase()
  if (value.includes('forbidden')) return '自动违规检测'
  if (value === 'title_generate' || value.startsWith('title_')) return '标题生成'
  if (value.startsWith('tts') || value.includes('voice')) return '配音生成'
  if (value.includes('metahuman') || value.includes('digital_human') || value.includes('lip_sync')) return '数字人口播合成'
  if (value.includes('smart_edit') || value.includes('video_edit')) return '智能剪辑'
  if (value === 'subtitle_generate' || value.includes('subtitle_asr')) return '字幕语音识别'
  if (value.includes('subtitle_extract_keywords')) return '字幕关键词提取'
  if (value.includes('subtitle_render')) return '字幕渲染'
  if (value.includes('subtitle')) return '字幕处理'
  if (value.includes('bgm')) return '背景音乐合成'
  if (value.includes('cover')) return '封面制作'
  return executionPhaseLabel(task.phase) || `${STEP_LABELS[Math.min(7, Math.max(1, Number(task.step_index || 1)))]}处理`
}

export function executionPhaseLabel(phase?: string | null) {
  const labels: Record<string, string> = {
    copy_persist: '保存最终文案',
    forbidden_check: '自动违规检测',
    title_generate: '生成标题',
    step_task: '执行步骤任务',
    subtitle_generate: '语音识别',
    subtitle_keywords: '提取字幕关键词',
    subtitle_render: '字幕渲染',
    completed: '步骤完成',
    cancelled: '任务取消',
  }
  return labels[String(phase || '').toLowerCase()] || ''
}

export function executionStatusLabel(status?: string | null) {
  const value = String(status || '').toLowerCase()
  if (value === 'completed' || value === 'success') return '已完成'
  if (value === 'failed' || value === 'error') return '失败'
  if (value === 'cancelled') return '已取消'
  if (value === 'paused') return '已暂停'
  if (value === 'pending' || value === 'queued') return '排队中'
  return '执行中'
}

export function executionQueueLabel(queueName?: string | null) {
  const value = String(queueName || '').toLowerCase()
  if (value.startsWith('gpu')) return 'GPU 队列'
  if (value === 'io') return 'IO 队列'
  if (value === 'cpu') return 'CPU 队列'
  if (value === 'subtitle') return '字幕队列'
  if (value === 'content_safety') return '内容安全队列'
  return '等待分配队列'
}

export function executionTaskDuration(task: WorkflowExecutionTask, now = Date.now()) {
  const createdAt = timestamp(task.created_at)
  const startedAt = timestamp(task.started_at)
  const finishedAt = timestamp(task.finished_at)
  if (!startedAt) {
    return `等待 ${formatCompactDuration(Math.max(0, (finishedAt || now) - createdAt))}`
  }
  return `${finishedAt ? '耗时' : '已运行'} ${formatCompactDuration(Math.max(0, (finishedAt || now) - startedAt))}`
}

export function executionEventMessage(event: WorkflowExecutionEvent) {
  const message = safeMessage(event.message)
  if (message) return message
  const value = String(event.event || '').toLowerCase()
  if (value.includes('complete') || value.includes('success')) return '阶段处理完成'
  if (value.includes('fail') || value.includes('error')) return '阶段处理失败'
  if (value.includes('start') || value.includes('running')) return '开始处理当前阶段'
  return '任务状态已更新'
}

export function executionEventStage(event: WorkflowExecutionEvent) {
  const known = executionPhaseLabel(event.stage)
  if (known) return known
  const stage = String(event.stage || '').replace(/\s+/g, ' ').trim()
  if (!stage) return ''
  if (stage.length <= 40 && /^[\p{L}\p{N}\s·（）()—-]+$/u.test(stage)) return stage
  return '处理中'
}

export function executionProgress(progress?: number | null) {
  const value = Number(progress)
  if (!Number.isFinite(value) || value <= 0) return ''
  const percentage = value <= 1 ? value * 100 : value
  return `${Math.min(100, Math.max(0, Math.round(percentage)))}%`
}

export function executionTaskMessage(value?: string | null) {
  return safeMessage(value)
}

export function formatExecutionTime(value?: string | null) {
  const milliseconds = timestamp(value)
  if (!milliseconds) return '时间未知'
  return new Intl.DateTimeFormat('zh-CN', {
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
    hour12: false,
  }).format(milliseconds).replace('/', '-')
}

function safeMessage(value?: string | null) {
  const normalized = String(value || '')
    .replace(/HyperFrames/gi, '渲染服务')
    .replace(/\bHF\b/gi, '渲染服务')
    .replace(/\s+/g, ' ')
    .trim()
  if (!normalized) return ''
  return normalized.length > 240 ? `${normalized.slice(0, 240)}…` : normalized
}

function formatCompactDuration(milliseconds: number) {
  const seconds = Math.max(0, Math.floor(milliseconds / 1000))
  if (seconds < 60) return `${Math.max(1, seconds)} 秒`
  const minutes = Math.floor(seconds / 60)
  if (minutes < 60) return `${minutes} 分钟`
  const hours = Math.floor(minutes / 60)
  const remainingMinutes = minutes % 60
  return remainingMinutes ? `${hours} 小时 ${remainingMinutes} 分钟` : `${hours} 小时`
}
