import { describe, expect, it } from 'vitest'
import type { WorkflowItem, WorkflowRun } from '../../api/workflows'
import {
  canRetryWorkflowActionOnFreshItem,
  flattenAndSortWorkflowItems,
  clampWorkflowPage,
  formatDuration,
  isStaleWorkflowConflictError,
  taskDisplayTitle,
  taskTimeDescription,
  workflowPresentationStatus,
  workflowStatusLabel,
} from './workflowQueuePresentation'

function item(input: Partial<WorkflowItem> & Pick<WorkflowItem, 'item_id' | 'status'>): WorkflowItem {
  return {
    run_id: 'run-1',
    project_name: `技术项目-${input.item_id}`,
    copy_text: '第一句话。第二句话',
    current_step: 1,
    version: 1,
    created_at: '2026-07-15T08:00:00Z',
    ...input,
  }
}

function run(items: WorkflowItem[]): WorkflowRun {
  return {
    run_id: 'run-1',
    status: 'active',
    item_total: items.length,
    item_done: 0,
    item_failed: 0,
    version: 1,
    created_at: '2026-07-15T08:00:00Z',
    items,
  }
}

describe('workflow queue presentation', () => {
  it('keeps pending cards in stable creation order while their estimated positions change', () => {
    const runs = [run([
      item({ item_id: 'paused', status: 'paused' }),
      item({ item_id: 'pending-3', status: 'running', task_status: 'pending', queue_name: 'gpu', queue_position: 3, created_at: '2026-07-15T08:00:01Z' }),
      item({ item_id: 'running', status: 'running', task_status: 'running' }),
      item({ item_id: 'pending-1', status: 'running', task_status: 'pending', queue_name: 'gpu', queue_position: 1, created_at: '2026-07-15T08:00:02Z' }),
      item({ item_id: 'unbound', status: 'pending', queue_position: 0, created_at: '2026-07-15T08:00:03Z' }),
    ])]

    expect(flattenAndSortWorkflowItems(runs, 'active').map((entry) => entry.item.item_id)).toEqual([
      'running',
      'pending-3',
      'pending-1',
      'unbound',
      'paused',
    ])
  })

  it('orders terminal history by its terminal timestamp, newest first', () => {
    const runs = [run([
      item({ item_id: 'older', status: 'completed', completed_at: '2026-07-15T08:01:00Z' }),
      item({ item_id: 'newer', status: 'completed', completed_at: '2026-07-15T08:03:00Z' }),
    ])]

    expect(flattenAndSortWorkflowItems(runs, 'completed').map((entry) => entry.item.item_id)).toEqual(['newer', 'older'])
  })

  it('does not reorder stable cards merely because they use different queues', () => {
    const runs = [run([
      item({ item_id: 'io-1', status: 'running', task_status: 'pending', queue_name: 'io', queue_position: 1, created_at: '2026-07-15T08:00:01Z' }),
      item({ item_id: 'gpu-2', status: 'running', task_status: 'pending', queue_name: 'gpu', queue_position: 2, created_at: '2026-07-15T08:00:02Z' }),
    ])]

    expect(flattenAndSortWorkflowItems(runs, 'active').map((entry) => entry.item.item_id)).toEqual(['io-1', 'gpu-2'])
  })

  it('uses a generated title first and otherwise the first copy sentence', () => {
    expect(taskDisplayTitle(item({ item_id: 'title', status: 'pending', generated_title: '  已生成标题  ' }))).toBe('已生成标题')
    expect(taskDisplayTitle(item({ item_id: 'copy', status: 'pending' }))).toBe('第一句话。')
  })

  it('formats durations and pause-request timing in product language', () => {
    expect(formatDuration(3_660_000)).toBe('1 小时 1 分钟')
    expect(taskTimeDescription(
      run([]),
      item({
        item_id: 'pause-requested',
        status: 'running',
        pause_requested: true,
        task_bound_at: '2026-07-15T08:00:00Z',
      }),
      Date.parse('2026-07-15T08:02:00Z'),
    )).toContain('本步骤结束后暂停 · 已运行 2 分钟')

    const queuedThenStarted = taskTimeDescription(
      run([]),
      item({
        item_id: 'started-after-queue',
        status: 'running',
        task_bound_at: '2026-07-15T08:00:00Z',
        task_started_at: '2026-07-15T08:01:00Z',
      }),
      Date.parse('2026-07-15T08:02:00Z'),
    )
    expect(queuedThenStarted).toContain(formatDuration(60_000))
    expect(queuedThenStarted).not.toContain(formatDuration(120_000))
  })

  it('clamps an emptied last page so the caller can refetch a valid page', () => {
    expect(clampWorkflowPage(20, 20, 2)).toBe(1)
    expect(clampWorkflowPage(21, 20, 2)).toBe(2)
  })

  it('shows pause requested ahead of a bound pending task state', () => {
    const pendingPause = item({
      item_id: 'pending-pause',
      status: 'running',
      task_status: 'pending',
      pause_requested: true,
    })
    expect(workflowPresentationStatus(pendingPause)).toBe('pause_requested')
    expect(workflowStatusLabel(pendingPause)).toBe('暂停中')
  })

  it('detects stale workflow version conflicts and validates fresh-item retry eligibility', () => {
    expect(isStaleWorkflowConflictError(new Error('条目状态已变化，请刷新后重试'))).toBe(true)
    expect(isStaleWorkflowConflictError(new Error('工作流已被更新，请刷新后重试'))).toBe(true)
    expect(isStaleWorkflowConflictError(new Error('网络连接失败'))).toBe(false)

    expect(canRetryWorkflowActionOnFreshItem('pause', { status: 'running', pause_requested: false, can_pause: true })).toBe(true)
    expect(canRetryWorkflowActionOnFreshItem('pause', { status: 'running', pause_requested: true, can_pause: false })).toBe(false)
    expect(canRetryWorkflowActionOnFreshItem('resume', { status: 'running', pause_requested: true, can_resume: true })).toBe(true)
    expect(canRetryWorkflowActionOnFreshItem('resume', { status: 'paused', pause_requested: false, can_resume: true })).toBe(true)
    expect(canRetryWorkflowActionOnFreshItem('cancel', { status: 'running' })).toBe(true)
    expect(canRetryWorkflowActionOnFreshItem('cancel', { status: 'completed' })).toBe(false)
    expect(canRetryWorkflowActionOnFreshItem('retry', { status: 'failed', can_retry: true })).toBe(true)
  })
})
