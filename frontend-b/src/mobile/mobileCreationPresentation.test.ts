import { describe, expect, it } from 'vitest'

import type { ProjectState } from '../api/project'
import {
  MOBILE_CREATION_STEPS,
  getMobileCreationStepStatus,
  getMobileCreationStepSummary,
  getMobileProjectCompletedCount,
  getMobileProjectCurrentStep,
  resolveMobileCreationSelection,
  sortMobileCreationProjects,
} from './mobileCreationPresentation'

function project(
  name: string,
  completedSteps: number,
  overrides: Partial<ProjectState> = {},
): ProjectState {
  return {
    project_name: name,
    created_at: '2026-07-01 09:00:00',
    last_updated: '2026-07-01 09:00:00',
    steps: Object.fromEntries(MOBILE_CREATION_STEPS.map((step) => [
      step.key,
      {
        completed: step.index <= completedSteps,
        status: step.index <= completedSteps ? 'completed' : 'pending',
      },
    ])),
    ...overrides,
  }
}

describe('mobile creation presentation', () => {
  it('derives the first incomplete project step and completed count from persisted step data', () => {
    const state = project('真实项目', 3)

    expect(getMobileProjectCurrentStep(state)).toBe(4)
    expect(getMobileProjectCompletedCount(state)).toBe(3)
  })

  it('uses the active batch item current step when the project is workflow managed', () => {
    const state = project('批处理项目', 1, {
      batch_running: true,
      project_status: 'batch_running',
      batch_context: {
        run: { run_id: 'run-1', status: 'running' },
        item: {
          item_id: 'item-1',
          status: 'running',
          current_step: 6,
          version: 2,
        },
      },
    })

    expect(getMobileProjectCurrentStep(state)).toBe(6)
  })

  it('does not infer processing from a task id when persisted status is still pending', () => {
    expect(getMobileCreationStepStatus({
      completed: false,
      status: 'pending',
      task_id: 'task-1',
    })).toBe('pending')
    expect(getMobileCreationStepStatus({
      completed: false,
      status: 'processing',
    })).toBe('processing')
  })

  it('preserves a valid project and step from the URL across refresh', () => {
    const older = project('旧项目', 0)
    const newer = project('新项目', 4, { last_updated: '2026-07-20 10:00:00' })

    expect(resolveMobileCreationSelection([older, newer], '旧项目', '7')).toEqual({
      projectName: '旧项目',
      step: 7,
    })
  })

  it('falls back to the latest project and its real current step for invalid URL state', () => {
    const older = project('旧项目', 0)
    const newer = project('新项目', 4, { last_updated: '2026-07-20 10:00:00' })

    expect(resolveMobileCreationSelection([older, newer], '不存在', 'bad')).toEqual({
      projectName: '新项目',
      step: 5,
    })
    expect(resolveMobileCreationSelection([older, newer], '已删除项目', '1')).toEqual({
      projectName: '新项目',
      step: 5,
    })
  })

  it('sorts projects by persisted update time without mutating the response', () => {
    const older = project('旧项目', 0)
    const newer = project('新项目', 0, { last_updated: '2026-07-20 10:00:00' })

    expect(sortMobileCreationProjects([older, newer]).map((item) => item.project_name)).toEqual(['新项目', '旧项目'])
    expect([older, newer].map((item) => item.project_name)).toEqual(['旧项目', '新项目'])
  })

  it('builds user-facing step summaries only from persisted payload fields', () => {
    expect(getMobileCreationStepSummary(MOBILE_CREATION_STEPS[0], {
      completed: true,
      status: 'completed',
      generated_title: '夏季新品发布',
      final_copy_text: '这是一段真实保存的文案',
      method: 'custom',
    })).toEqual([
      '标题：夏季新品发布',
      '已保存 11 字文案',
      '文案来源：手动输入',
    ])

    expect(getMobileCreationStepSummary(MOBILE_CREATION_STEPS[5], {
      completed: false,
      status: 'pending',
    })).toEqual(['尚未保存本步骤设置'])
  })
})
