import { describe, expect, it } from 'vitest'
import type { ProjectState } from '../../api/project'
import type { WorkflowItem, WorkflowRun } from '../../api/workflows'
import {
  getEditableWorkflowProjects,
  resolveEditableProjectName,
  workflowQueueOpensResultProject,
  workflowQueueProjectActionLabel,
  workflowQueueProjectTarget,
} from './workflowProjectAccess'

function project(
  name: string,
  status: 'active' | 'batch_running' = 'active',
  sourceProjectName = '',
): ProjectState {
  return {
    project_name: name,
    created_at: '2026-07-15T00:00:00Z',
    last_updated: '2026-07-15T00:00:00Z',
    project_status: status,
    batch_running: status === 'batch_running',
    batch_context: status === 'batch_running'
      ? {
          run: { run_id: 'run-1', source_project_name: sourceProjectName },
          item: { item_id: 'item-1', status: 'running', current_step: 3, version: 1 },
        }
      : null,
    steps: {},
  }
}

function run(sourceProjectName = '源项目'): WorkflowRun {
  return {
    run_id: 'run-1',
    status: 'active',
    source_project_name: sourceProjectName,
    item_total: 1,
    item_done: 0,
    item_failed: 0,
    version: 1,
    created_at: '2026-07-15T00:00:00Z',
    items: [],
  }
}

function item(status: string): WorkflowItem {
  return {
    item_id: 'item-1',
    run_id: 'run-1',
    project_name: '源项目-后台任务-1',
    copy_text: '文案',
    current_step: 3,
    status,
    version: 1,
  }
}

describe('workflow project access', () => {
  it('keeps running task clones out of the editable project list', () => {
    const source = project('源项目')
    const clone = project('源项目-后台任务-1', 'batch_running', '源项目')

    expect(getEditableWorkflowProjects([clone, source])).toEqual([source])
    expect(resolveEditableProjectName([clone, source], clone.project_name)).toBe(source.project_name)
  })

  it('keeps the requested source selected while more tasks are added', () => {
    const source = project('源项目')
    const firstClone = project('源项目-后台任务-1', 'batch_running', '源项目')
    const secondClone = project('源项目-后台任务-2', 'batch_running', '源项目')

    expect(resolveEditableProjectName([secondClone, firstClone, source], source.project_name)).toBe(source.project_name)
  })

  it.each(['pending', 'running', 'paused', 'failed'])('%s tasks return to the source project', (status) => {
    const workflowItem = item(status)
    expect(workflowQueueProjectTarget(run(), workflowItem)).toBe('源项目')
    expect(workflowQueueProjectActionLabel(workflowItem)).toBe('继续添加')
    expect(workflowQueueOpensResultProject(workflowItem)).toBe(false)
  })

  it.each([
    ['completed', '查看成果'],
    ['cancelled', '查看项目'],
  ])('%s tasks may open their unlocked result project', (status, label) => {
    const workflowItem = item(status)
    expect(workflowQueueProjectTarget(run(), workflowItem)).toBe(workflowItem.project_name)
    expect(workflowQueueProjectActionLabel(workflowItem)).toBe(label)
    expect(workflowQueueOpensResultProject(workflowItem)).toBe(true)
  })
})
