import { beforeAll, describe, expect, it, vi } from 'vitest'
import type { WorkflowItem } from '../../api/workflows'

let workflowQueuePollDelay: typeof import('./WorkflowQueueDrawer').workflowQueuePollDelay
let getQueueText: typeof import('./WorkflowQueueDrawer').getQueueText

beforeAll(async () => {
  vi.stubGlobal('window', {
    location: {
      hostname: 'localhost',
      origin: 'http://localhost:8666',
      port: '8666',
      protocol: 'http:',
    },
  })
  vi.stubGlobal('localStorage', {
    getItem: () => null,
    removeItem: () => undefined,
    setItem: () => undefined,
  })
  ;({ workflowQueuePollDelay, getQueueText } = await import('./WorkflowQueueDrawer'))
})

describe('workflow queue status copy', () => {
  it('does not invent a zero queue position before a real task is submitted', () => {
    expect(getQueueText({ status: 'pending', queue_ahead: 0 } as WorkflowItem)).toBe('等待调度')
  })

  it('marks a real pending task position as an estimate that includes processing work', () => {
    expect(getQueueText({
      status: 'pending',
      task_status: 'pending',
      queue_name: 'gpu',
      queue_position: 2,
    } as WorkflowItem)).toBe('GPU 队列当前预计第 2 位（含处理中）')
  })
})

describe('workflow queue polling policy', () => {
  it('keeps an open drawer near the existing 2.5 second cadence', () => {
    expect(workflowQueuePollDelay(true, 0, () => 0)).toBe(2500)
    expect(workflowQueuePollDelay(true, 0, () => 1)).toBe(2700)
  })

  it('slows a closed drawer to a low-pressure badge refresh cadence', () => {
    expect(workflowQueuePollDelay(false, 0, () => 0)).toBe(15_000)
    expect(workflowQueuePollDelay(false, 0, () => 1)).toBe(16_000)
  })

  it('backs off repeated errors and caps retries at one minute', () => {
    expect(workflowQueuePollDelay(true, 1, () => 0)).toBe(5000)
    expect(workflowQueuePollDelay(true, 2, () => 0)).toBe(10_000)
    expect(workflowQueuePollDelay(false, 1, () => 0)).toBe(30_000)
    expect(workflowQueuePollDelay(false, 2, () => 0)).toBe(60_000)
    expect(workflowQueuePollDelay(true, 99, () => 1)).toBe(60_000)
  })
})
