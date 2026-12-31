import { describe, expect, it } from 'vitest'

import type { ProjectState, ProjectStepState } from '../api/project'
import type { TaskResult } from '../api/tasks'
import type { MobileRecoveryContext } from '../features/tasks/mobileRecoveryContext'
import {
  resolveMobileRecoveryActions,
  resolveMobileRecoveryFlowHref,
  resolveMobileRecoveryProjectStep,
  resolveMobileRecoveryView,
  visibleMobileRecoveryProgress,
} from './mobileRecoveryPresentation'

function context(
  patch: Partial<MobileRecoveryContext> = {},
): MobileRecoveryContext {
  return {
    version: 1,
    user_id: 'user-1',
    feature: 'voice',
    phase: 'processing',
    task_id: 'task-1',
    updated_at: '2026-07-24T09:00:00.000Z',
    ...patch,
  }
}

function task(
  status: string,
  patch: Partial<TaskResult<unknown>> = {},
): TaskResult<unknown> {
  return {
    task_id: 'task-1',
    task_type: 'voice_process',
    status,
    created_at: '2026-07-24T09:00:00.000Z',
    ...patch,
  }
}

function project(
  stepKey: string,
  step: ProjectStepState,
): ProjectState {
  return {
    project_name: '夏日项目 A',
    created_at: '2026-07-24T09:00:00.000Z',
    last_updated: '2026-07-24T09:10:00.000Z',
    steps: { [stepKey]: step },
  }
}

describe('mobile recovery presentation', () => {
  it('keeps an active server task in processing and offers both real destinations', () => {
    const recovery = context({
      feature: 'creation',
      project_name: '夏日项目 A',
      step_key: 'step4_smart_edit',
    })
    const runningTask = task('running', {
      project_name: '夏日项目 A',
      step_key: 'step4_smart_edit',
    })
    const view = resolveMobileRecoveryView(recovery, runningTask)
    const actions = resolveMobileRecoveryActions(recovery, view, runningTask)

    expect(view).toMatchObject({
      kind: 'processing',
      statusLabel: '处理中',
    })
    expect(view.description).toContain('离开本页都不会取消')
    expect(view.description).not.toMatch(/分钟|秒|ETA/i)
    expect(actions).toEqual([
      expect.objectContaining({
        id: 'task',
        href: '/tasks/task-1',
        label: '查看任务详情',
      }),
      expect.objectContaining({
        id: 'flow',
        href: '/creation?project=%E5%A4%8F%E6%97%A5%E9%A1%B9%E7%9B%AE+A&step=4&edit=4',
        label: '进入对应项目',
      }),
    ])
  })

  it('lets a live active task win over an older ready pointer or completed step', () => {
    const recovery = context({
      feature: 'creation',
      phase: 'ready_to_confirm',
      draft_id: 'old-draft',
      step_key: 'step3_metahuman',
    })
    const view = resolveMobileRecoveryView(
      recovery,
      task('processing'),
      false,
      { completed: true, status: 'completed' },
    )
    expect(view.kind).toBe('processing')
  })

  it('restores a completed asset task to the actual waiting-for-confirm flow', () => {
    const recovery = context({
      feature: 'avatar_single',
      phase: 'ready_to_confirm',
      draft_id: 'avatar-draft-1',
    })
    const completedTask = task('completed', {
      task_type: 'avatar_single_prepare',
      result: { items: [{ temp_id: 'avatar-draft-1' }] },
    })
    const view = resolveMobileRecoveryView(recovery, completedTask)
    const actions = resolveMobileRecoveryActions(recovery, view, completedTask)

    expect(view.kind).toBe('ready')
    expect(view.description).toContain('确认保存前不会写入素材库')
    expect(actions[0]).toMatchObject({
      id: 'flow',
      label: '继续确认',
      href: '/avatars/new?mode=single',
    })
    expect(actions[1]).toMatchObject({
      id: 'dismiss',
      label: '稍后处理',
    })
  })

  it('returns completed AI-template analysis to the exact editor for saving', () => {
    const recovery = context({
      feature: 'style_template',
      draft_id: 'style A',
    })
    const completedTask = task('completed', {
      task_type: 'style_template_analyze',
      result: { prompt: '短句、强节奏' },
    })
    const view = resolveMobileRecoveryView(recovery, completedTask)
    const actions = resolveMobileRecoveryActions(recovery, view, completedTask)

    expect(view).toMatchObject({
      kind: 'ready',
      statusLabel: '待保存',
    })
    expect(view.description).toContain('自动回填并保存')
    expect(actions[0]).toMatchObject({
      id: 'flow',
      href: '/settings/templates/style/style%20A',
    })
  })

  it('does not claim a review draft is ready when a completed task returned no result', () => {
    const recovery = context({
      feature: 'emotion',
      phase: 'processing',
      draft_id: undefined,
    })
    const view = resolveMobileRecoveryView(
      recovery,
      task('completed', { task_type: 'emotion_process', result: null }),
    )

    expect(view).toMatchObject({
      kind: 'failed',
      statusLabel: '结果缺失',
    })
    expect(view.description).toContain('没有返回可确认的临时草稿')
  })

  it('uses a persisted draft for ready state but expires an empty ready pointer', () => {
    expect(resolveMobileRecoveryView(context({
      phase: 'ready_to_confirm',
      task_id: undefined,
      draft_id: 'draft-1',
    })).kind).toBe('ready')

    expect(resolveMobileRecoveryView(context({
      phase: 'ready_to_confirm',
      task_id: undefined,
      draft_id: undefined,
    })).kind).toBe('expired')
  })

  it('uses the real project step when a server task record has expired', () => {
    const recovery = context({
      feature: 'creation',
      project_name: '夏日项目 A',
      step_key: 'step5_subtitle',
    })
    const savedProject = project('step5_subtitle', {
      completed: true,
      status: 'completed',
      generated_video_url: '/subtitle.mp4',
    })
    const step = resolveMobileRecoveryProjectStep(
      recovery,
      null,
      savedProject,
    )
    const view = resolveMobileRecoveryView(recovery, null, true, step)

    expect(step?.generated_video_url).toBe('/subtitle.mp4')
    expect(view).toMatchObject({
      kind: 'ready',
      statusLabel: '可继续',
    })
    expect(resolveMobileRecoveryFlowHref(recovery)).toBe(
      '/creation?project=%E5%A4%8F%E6%97%A5%E9%A1%B9%E7%9B%AE+A&step=5&edit=5',
    )
  })

  it('does not pretend a missing processing task is recoverable', () => {
    const recovery = context({
      feature: 'creation',
      project_name: '夏日项目 A',
      step_key: 'step5_subtitle',
    })
    const staleStep = {
      completed: false,
      status: 'processing',
      task_id: 'task-1',
    } satisfies ProjectStepState
    const view = resolveMobileRecoveryView(recovery, null, true, staleStep)

    expect(view.kind).toBe('expired')
    expect(view.description).toContain('不能继续恢复')
  })

  it('shows the real task or project error for failed recovery', () => {
    const taskFailure = resolveMobileRecoveryView(
      context(),
      task('failed', { error: '音频格式无法解析' }),
    )
    expect(taskFailure).toMatchObject({
      kind: 'failed',
      description: '音频格式无法解析',
    })

    const projectFailure = resolveMobileRecoveryView(
      context({ feature: 'creation' }),
      null,
      false,
      {
        completed: false,
        status: 'error',
        error_message: '字幕渲染失败',
      },
    )
    expect(projectFailure.description).toBe('字幕渲染失败')
  })

  it('describes a browser-only upload marker as interrupted from zero', () => {
    const recovery = context({
      feature: 'voice',
      task_id: undefined,
    })
    const view = resolveMobileRecoveryView(recovery, null)
    const actions = resolveMobileRecoveryActions(recovery, view)

    expect(view.kind).toBe('interrupted')
    expect(view.description).toContain('从 0 重新上传')
    expect(view.description).toContain('不支持断点续传')
    expect(actions[0]).toMatchObject({
      id: 'flow',
      label: '重新上传',
      href: '/voices/new?type=voice',
    })
    expect(actions[1]).toMatchObject({ id: 'clear', label: '取消' })
  })

  it('marks a missing persisted task as expired and never invents progress', () => {
    const view = resolveMobileRecoveryView(context(), null, true)
    expect(view.kind).toBe('expired')
    expect(resolveMobileRecoveryView(context(), task('expired')).kind).toBe('expired')

    expect(visibleMobileRecoveryProgress(task('running', {
      progress: 68,
      progress_visible: false,
    }))).toBeNull()
    expect(visibleMobileRecoveryProgress(task('running', {
      progress: 68,
      progress_visible: true,
    }))).toBe(68)
    expect(visibleMobileRecoveryProgress(task('running', {
      progress: 240,
      progress_visible: true,
    }))).toBe(100)
  })

  it('preserves case-sensitive task and project ids in encoded routes', () => {
    const recovery = context({
      feature: 'creation',
      task_id: 'Task-A/7',
      project_name: 'Project-A',
      step_key: 'step6_bgm',
    })
    const actions = resolveMobileRecoveryActions(
      recovery,
      resolveMobileRecoveryView(recovery, task('running', {
        task_id: 'Task-A/7',
      })),
      task('running', { task_id: 'Task-A/7' }),
    )

    expect(actions[0].href).toBe('/tasks/Task-A%2F7')
    expect(actions[1].href).toContain('project=Project-A')
    expect(actions[1].href).toContain('step=6')
  })
})
