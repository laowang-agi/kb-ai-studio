import { describe, expect, it } from 'vitest'
import type { WorkflowExecutionLog, WorkflowExecutionTask } from '../../api/workflows'
import {
  executionEventMessage,
  executionEventStage,
  executionLogViewMode,
  executionProgress,
  executionTaskDuration,
  executionTaskLabel,
  executionTaskMessage,
  shouldPollExecutionLog,
  visibleExecutionTasks,
} from './workflowExecutionLogPresentation'

function task(input: Partial<WorkflowExecutionTask> & Pick<WorkflowExecutionTask, 'task_id' | 'task_type'>): WorkflowExecutionTask {
  return {
    step_index: 1,
    status: 'completed',
    created_at: '2026-07-15T08:00:00Z',
    events: [],
    ...input,
  }
}

function log(tasks: WorkflowExecutionTask[]): WorkflowExecutionLog {
  return {
    item_id: 'item-1',
    run_id: 'run-1',
    project_name: '口播项目',
    status: 'running',
    current_step: 3,
    current_phase: 'step_task',
    recovery_pending: false,
    tasks,
  }
}

describe('workflow execution log presentation', () => {
  it('filters internal workflow advance tasks and keeps the user timeline ordered', () => {
    const tasks = visibleExecutionTasks(log([
      task({ task_id: 'step-3', task_type: 'metahuman_generate', step_index: 3, created_at: '2026-07-15T08:03:00Z' }),
      task({ task_id: 'internal', task_type: 'workflow_advance', step_index: 2, created_at: '2026-07-15T08:02:00Z' }),
      task({ task_id: 'step-1', task_type: 'forbidden_word_check', step_index: 1, created_at: '2026-07-15T08:01:00Z' }),
    ]))
    expect(tasks.map((value) => value.task_id)).toEqual(['step-1', 'step-3'])
  })

  it('models loading, failure, empty and ready interaction states', () => {
    expect(executionLogViewMode({ loading: true, error: '', taskCount: 0 })).toBe('loading')
    expect(executionLogViewMode({ loading: false, error: '连接失败', taskCount: 0 })).toBe('error')
    expect(executionLogViewMode({ loading: false, error: '', taskCount: 0 })).toBe('empty')
    expect(executionLogViewMode({ loading: false, error: '', taskCount: 1 })).toBe('ready')
  })

  it('polls only non-terminal workflow logs', () => {
    expect(shouldPollExecutionLog('running')).toBe(true)
    expect(shouldPollExecutionLog('active')).toBe(true)
    expect(shouldPollExecutionLog('completed')).toBe(false)
    expect(shouldPollExecutionLog('failed')).toBe(false)
    expect(shouldPollExecutionLog('failed', [task({
      task_id: 'zombie',
      task_type: 'subtitle_render',
      status: 'running',
    })])).toBe(true)
    const completedTask = task({
      task_id: 'completed-after-timeout',
      task_type: 'subtitle_render',
      status: 'completed',
    })
    expect(shouldPollExecutionLog('failed', [completedTask], true)).toBe(true)
    expect(shouldPollExecutionLog('failed', [completedTask], false)).toBe(false)
  })

  it('uses product labels without exposing unknown task type codes', () => {
    expect(executionTaskLabel(task({ task_id: 'subtitle', task_type: 'subtitle_render', step_index: 5 }))).toBe('字幕渲染')
    expect(executionTaskLabel(task({ task_id: 'unknown', task_type: 'internal_vendor_code', step_index: 4 }))).toBe('智能剪辑处理')
  })

  it('calculates running and completed durations from started time', () => {
    expect(executionTaskDuration(task({
      task_id: 'running',
      task_type: 'tts_v3',
      status: 'running',
      started_at: '2026-07-15T08:00:00Z',
    }), Date.parse('2026-07-15T08:02:00Z'))).toBe('已运行 2 分钟')
    expect(executionTaskDuration(task({
      task_id: 'finished',
      task_type: 'tts_v3',
      started_at: '2026-07-15T08:00:00Z',
      finished_at: '2026-07-15T08:01:30Z',
    }))).toBe('耗时 1 分钟')
  })

  it('falls back to a friendly event message instead of exposing an event code', () => {
    expect(executionEventMessage({
      id: 1,
      event: 'vendor_opaque_running',
      message: '',
      created_at: '2026-07-15T08:00:00Z',
    })).toBe('开始处理当前阶段')
  })

  it('hides historical renderer brand names from task and event messages', () => {
    const taskMessage = executionTaskMessage('@hyperframes/player failed in hyperframes_renderer; HF preview unavailable')
    const eventMessage = executionEventMessage({
      id: 3,
      event: 'failed',
      message: 'HF caption failed after HyperFrames timeout',
      created_at: '2026-07-15T08:00:00Z',
    })

    expect(taskMessage).not.toMatch(/(?:HyperFrames|\bHF\b)/i)
    expect(eventMessage).not.toMatch(/(?:HyperFrames|\bHF\b)/i)
    expect(taskMessage).toContain('player failed')
    expect(eventMessage).toContain('caption failed')
  })

  it('supports fractional progress and preserves safe business stage labels', () => {
    expect(executionProgress(0.42)).toBe('42%')
    expect(executionProgress(42)).toBe('42%')
    expect(executionEventStage({
      id: 2,
      event: 'progress',
      message: '处理中',
      stage: '字幕合成',
      created_at: '2026-07-15T08:00:00Z',
    })).toBe('字幕合成')
  })
})
