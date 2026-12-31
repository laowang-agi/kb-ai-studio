import { describe, expect, it } from 'vitest'

import type { TaskResult } from '../api/tasks'
import {
  groupMobileTasks,
  selectHomeActiveTask,
  taskFailureDescription,
  taskFailureDetail,
  taskFailureSummary,
  taskPrimaryMessage,
  taskProgressPercent,
  taskQueueText,
  taskTimingLabel,
} from './mobileTaskPresentation'

function task(input: Partial<TaskResult<unknown>> & Pick<TaskResult<unknown>, 'task_id'>): TaskResult<unknown> {
  return {
    task_type: 'subtitle_generate',
    status: 'pending',
    created_at: '2026-07-24T08:00:00Z',
    ...input,
  }
}

describe('mobile task presentation', () => {
  it('groups project tasks under one parent and keeps unnamed tasks independent', () => {
    const groups = groupMobileTasks([
      task({ task_id: 'project-old', project_name: '防晒科普', status: 'completed' }),
      task({ task_id: 'project-active', project_name: '防晒科普', status: 'running', updated_at: '2026-07-24T09:00:00Z' }),
      task({ task_id: 'standalone-a', project_name: '' }),
      task({ task_id: 'standalone-b' }),
    ])

    const projectGroup = groups.find((group) => group.projectName === '防晒科普')
    expect(projectGroup?.tasks).toHaveLength(2)
    expect(projectGroup?.representative.task_id).toBe('project-active')
    expect(groups.filter((group) => group.projectName === null)).toHaveLength(2)
  })

  it('uses the newest active task on the home page', () => {
    const active = selectHomeActiveTask([
      task({ task_id: 'completed-newest', status: 'completed', updated_at: '2026-07-24T10:00:00Z' }),
      task({ task_id: 'running-newer', status: 'running', updated_at: '2026-07-24T09:00:00Z' }),
      task({ task_id: 'pending-older', updated_at: '2026-07-24T08:30:00Z' }),
    ])
    expect(active?.task_id).toBe('running-newer')
  })

  it('never exposes a percentage unless the backend marks it visible', () => {
    expect(taskProgressPercent(task({ task_id: 'hidden', progress: 0.63, progress_visible: false }))).toBeNull()
    expect(taskProgressPercent(task({ task_id: 'unknown', progress: 0.63 }))).toBeNull()
    expect(taskProgressPercent(task({ task_id: 'visible', progress: 0.63, progress_visible: true }))).toBe(63)
    expect(taskProgressPercent(task({ task_id: 'whole', progress: 64, progress_visible: true }))).toBe(64)
    expect(taskProgressPercent(task({
      task_id: 'failed',
      status: 'failed',
      progress: 100,
      progress_visible: true,
    }))).toBeNull()
    expect(taskProgressPercent(task({
      task_id: 'cancelled',
      status: 'cancelled',
      progress: 0.63,
      progress_visible: true,
    }))).toBeNull()
  })

  it('shows queue position without promising an ETA', () => {
    const label = taskQueueText(task({
      task_id: 'queued',
      status: 'pending',
      queue_name: 'gpu',
      queue_position: 2,
    }))
    expect(label).toBe('GPU 队列 · 预计第 2 位')
    expect(label).not.toMatch(/分钟|小时|ETA/i)
  })

  it('keeps technical task errors concise in the mobile failure list', () => {
    expect(taskFailureSummary(task({
      task_id: 'unsupported-voice',
      status: 'failed',
      error: "Unsupported instruct items found in 粤语: '粤语' (unsupported) Valid English items: american accent, australian accent",
    }))).toBe('当前声音参数不受支持，请返回配音页调整方言或音色设置后重试。')

    const summary = taskFailureSummary(task({
      task_id: 'long-error',
      status: 'failed',
      error: `目标站点返回异常：${'诊断信息'.repeat(80)}`,
    }))
    expect(summary.length).toBeLessThan(130)
    expect(summary).toContain('完整信息请查看详情')
  })

  it('sanitizes failed TTS diagnostics in every mobile task presentation', () => {
    const failedTts = task({
      task_id: 'tts-oom',
      task_type: 'tts_v2_library_clone',
      status: 'failed',
      error: 'CUDA out of memory. Tried to allocate 2.70 GiB.',
      message: 'CUDA worker failed with 2.70 GiB still allocated.',
      error_code: 'GPU_OOM',
    })

    for (const message of [
      taskPrimaryMessage(failedTts),
      taskFailureDescription(failedTts),
      taskFailureDetail(failedTts),
      taskFailureSummary(failedTts),
    ]) {
      expect(message).toContain('系统已自动回收资源')
      expect(message).not.toContain('CUDA')
      expect(message).not.toContain('GiB')
    }
  })

  it('sanitizes a failed TTS task when diagnostics only exist in task.message', () => {
    const failedTts = task({
      task_id: 'tts-message-only',
      task_type: 'tts_v3_library_clone',
      status: 'failed',
      error: null,
      message: 'CUDA out of memory while loading model checkpoint.',
    })

    expect(taskPrimaryMessage(failedTts)).not.toContain('CUDA')
    expect(taskFailureDetail(failedTts)).not.toContain('checkpoint')
    expect(taskFailureSummary(failedTts)).toContain('系统已自动回收资源')
  })

  it('keeps non-TTS and non-failed task messages unchanged', () => {
    const rawError = 'CUDA encoder failed at /app/models/private.bin'
    const rawMessage = '渲染器返回了原始诊断信息'
    const failedVideo = task({
      task_id: 'video-failed',
      task_type: 'metahuman_generate',
      status: 'failed',
      error: rawError,
      message: rawMessage,
      error_code: 'GPU_OOM',
    })
    const runningTts = task({
      task_id: 'tts-running',
      task_type: 'tts_next_engine',
      status: 'running',
      message: 'CUDA engine is warming up',
    })

    expect(taskPrimaryMessage(failedVideo)).toBe(rawMessage)
    expect(taskFailureDescription(failedVideo)).toBe(rawMessage)
    expect(taskFailureDetail(failedVideo)).toBe(rawError)
    expect(taskFailureSummary(failedVideo)).toBe(rawError)
    expect(taskPrimaryMessage(runningTts)).toBe('CUDA engine is warming up')
  })

  it('does not describe an old completed task as still running', () => {
    const completed = task({
      task_id: 'done',
      status: 'completed',
      created_at: '2026-01-01T00:00:00Z',
    })
    expect(taskTimingLabel(completed, Date.parse('2026-07-29T00:00:00Z'))).toBe('已完成')

    const running = task({
      task_id: 'running',
      status: 'running',
      created_at: '2026-07-29T00:00:00Z',
    })
    expect(taskTimingLabel(running, Date.parse('2026-07-29T00:45:00Z'))).toBe('已运行 45 分钟')
  })
})
