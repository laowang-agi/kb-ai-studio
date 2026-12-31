import type { WorkflowItem, WorkflowListGroup, WorkflowRun } from '../../api/workflows'

export type FlatWorkflowQueueItem = {
  run: WorkflowRun
  item: WorkflowItem
}

const ACTIVE_STATUS_RANK: Record<string, number> = {
  running: 0,
  pending: 1,
  paused: 2,
}

export function workflowPresentationStatus(item: WorkflowItem) {
  if (item.status === 'paused') return 'paused'
  if (item.pause_requested) return 'pause_requested'
  if (item.task_status === 'running') return 'running'
  if (item.task_status === 'pending') return 'pending'
  return item.status
}

function activeSortState(item: WorkflowItem) {
  if (item.status === 'paused') return 'paused'
  if (item.task_status === 'running') return 'running'
  if (item.task_status === 'pending' || item.status === 'pending') return 'pending'
  return item.status
}

export function workflowStatusLabel(item: WorkflowItem) {
  const labels: Record<string, string> = {
    running: '执行中',
    pending: '排队中',
    paused: '已暂停',
    pause_requested: '暂停中',
    failed: '失败',
    completed: '已完成',
    cancelled: '已取消',
  }
  return labels[workflowPresentationStatus(item)] || item.status || '未知'
}

export function clampWorkflowPage(total: number, pageSize: number, requestedPage: number) {
  const safePageSize = Math.max(1, Math.trunc(pageSize))
  const lastPage = Math.max(1, Math.ceil(Math.max(0, total) / safePageSize))
  return Math.min(lastPage, Math.max(1, Math.trunc(requestedPage)))
}

function timestamp(value?: string | null) {
  if (!value) return 0
  const parsed = Date.parse(value)
  return Number.isFinite(parsed) ? parsed : 0
}

function stableItemOrder(entry: FlatWorkflowQueueItem) {
  const ordinal = Number(entry.item.ordinal ?? entry.item.item_index)
  return Number.isFinite(ordinal) ? ordinal : Number.MAX_SAFE_INTEGER
}

export function terminalTimestamp(entry: FlatWorkflowQueueItem) {
  const { item, run } = entry
  if (item.status === 'completed') return timestamp(item.completed_at || run.completed_at || item.updated_at || run.updated_at)
  if (item.status === 'cancelled') return timestamp(item.cancelled_at || run.cancelled_at || item.updated_at || run.updated_at)
  if (item.status === 'failed') return timestamp(item.failed_at || item.updated_at || run.updated_at)
  return timestamp(run.archived_at || item.updated_at || run.updated_at)
}

function compareStable(a: FlatWorkflowQueueItem, b: FlatWorkflowQueueItem) {
  const createdDelta = timestamp(a.item.created_at || a.run.created_at) - timestamp(b.item.created_at || b.run.created_at)
  if (createdDelta) return createdDelta
  const ordinalDelta = stableItemOrder(a) - stableItemOrder(b)
  if (ordinalDelta) return ordinalDelta
  return a.item.item_id.localeCompare(b.item.item_id)
}

/**
 * The API owns filtering and pagination. This final client-side pass only makes
 * queue semantics explicit and deterministic while a polling response changes.
 */
export function flattenAndSortWorkflowItems(
  runs: WorkflowRun[],
  group: WorkflowListGroup,
): FlatWorkflowQueueItem[] {
  const entries = runs.flatMap((run) => run.items.map((item) => ({ run, item })))

  return entries.sort((a, b) => {
    if (group !== 'active') {
      const terminalDelta = terminalTimestamp(b) - terminalTimestamp(a)
      return terminalDelta || compareStable(a, b)
    }

    const aState = activeSortState(a.item)
    const bState = activeSortState(b.item)
    const rankDelta = (ACTIVE_STATUS_RANK[aState] ?? 9) - (ACTIVE_STATUS_RANK[bState] ?? 9)
    if (rankDelta) return rankDelta

    return compareStable(a, b)
  })
}

export function taskDisplayTitle(item: WorkflowItem) {
  const generatedTitle = String(item.generated_title || '').trim()
  if (generatedTitle) return generatedTitle
  const copy = String(item.copy_text || '').replace(/\s+/g, ' ').trim()
  if (!copy) return '未命名口播任务'
  const firstSentence = copy.split(/(?<=[。！？!?；;])\s*/u)[0]?.trim() || copy
  return firstSentence.length > 42 ? `${firstSentence.slice(0, 42)}…` : firstSentence
}

export function formatDateTime(value?: string | null) {
  const milliseconds = timestamp(value)
  if (!milliseconds) return '时间未知'
  return new Intl.DateTimeFormat('zh-CN', {
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  }).format(milliseconds).replace('/', '-')
}

export function formatDuration(milliseconds: number) {
  const totalSeconds = Math.max(0, Math.floor(milliseconds / 1000))
  if (totalSeconds < 60) return `${Math.max(1, totalSeconds)} 秒`
  const totalMinutes = Math.floor(totalSeconds / 60)
  if (totalMinutes < 60) return `${totalMinutes} 分钟`
  const hours = Math.floor(totalMinutes / 60)
  const minutes = totalMinutes % 60
  return minutes ? `${hours} 小时 ${minutes} 分钟` : `${hours} 小时`
}

export function taskTimeDescription(run: WorkflowRun, item: WorkflowItem, now = Date.now()) {
  const createdAt = timestamp(item.created_at || run.created_at)
  const joined = `加入 ${formatDateTime(item.created_at || run.created_at)}`

  if (item.status === 'pending' || item.task_status === 'pending') return `${joined} · 已等待 ${formatDuration(now - createdAt)}`
  if (item.status === 'running') {
    const startedAt = timestamp(item.task_started_at || item.task_bound_at || item.updated_at || item.created_at || run.created_at)
    const duration = formatDuration(now - startedAt)
    return item.pause_requested ? `${joined} · 本步骤结束后暂停 · 已运行 ${duration}` : `${joined} · 已运行 ${duration}`
  }
  if (item.status === 'paused') return `${joined} · 已暂停，继续后从下一阶段推进`
  if (item.status === 'completed') return `完成于 ${formatDateTime(item.completed_at || run.completed_at || item.updated_at)}`
  if (item.status === 'cancelled') return `取消于 ${formatDateTime(item.cancelled_at || run.cancelled_at || item.updated_at)}`
  if (item.status === 'failed') return `失败于 ${formatDateTime(item.failed_at || item.updated_at)}`
  return `更新于 ${formatDateTime(item.updated_at || run.updated_at)}`
}

export type WorkflowItemActionIntent = 'pause' | 'resume' | 'cancel' | 'retry'

export function isStaleWorkflowConflictError(error: unknown): boolean {
  const message = error instanceof Error ? error.message : String(error || '')
  return message.includes('状态已变化') || message.includes('已被更新') || message.includes('409')
}

export function canRetryWorkflowActionOnFreshItem(
  intent: WorkflowItemActionIntent,
  item: Pick<WorkflowItem, 'status' | 'pause_requested' | 'can_pause' | 'can_resume' | 'can_retry'>,
): boolean {
  const status = String(item.status || '').toLowerCase()
  if (intent === 'pause') {
    return (status === 'pending' || status === 'running') && !item.pause_requested && item.can_pause !== false
  }
  if (intent === 'resume') {
    return (status === 'paused' || Boolean(item.pause_requested)) && item.can_resume !== false
  }
  if (intent === 'cancel') {
    return status === 'pending' || status === 'running' || status === 'paused' || status === 'failed'
  }
  if (intent === 'retry') {
    return status === 'failed' && item.can_retry !== false
  }
  return false
}
