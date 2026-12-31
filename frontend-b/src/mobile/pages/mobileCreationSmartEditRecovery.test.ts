import { describe, expect, it } from 'vitest'

import { resolveSmartEditRecovery } from './mobileCreationSmartEditRecovery'

const base = {
  recovery: {
    phase: 'processing',
    task_id: 'task-current',
    project_name: 'project-a',
    step_key: 'step4_smart_edit',
  },
  projectName: 'project-a',
  stepKey: 'step4_smart_edit',
  sourceReady: true,
  sourceChanged: false,
  smartEditTaskId: 'task-current',
  manualTimelineTaskId: '',
  manualTimelineSource: '',
}

describe('resolveSmartEditRecovery', () => {
  it('restores only when local recovery matches the active server task', () => {
    expect(resolveSmartEditRecovery(base)).toEqual({
      taskId: 'task-current',
      stale: false,
    })
  })

  it('rejects and marks local-only or replaced task recovery as stale', () => {
    expect(resolveSmartEditRecovery({
      ...base,
      smartEditTaskId: '',
    })).toEqual({ taskId: '', stale: true })
    expect(resolveSmartEditRecovery({
      ...base,
      smartEditTaskId: 'task-new',
    })).toEqual({ taskId: '', stale: true })
  })

  it('restores a manual timeline only while the server says it is processing', () => {
    expect(resolveSmartEditRecovery({
      ...base,
      smartEditTaskId: '',
      manualTimelineTaskId: 'task-current',
      manualTimelineSource: 'processing',
    })).toEqual({ taskId: 'task-current', stale: false })
    expect(resolveSmartEditRecovery({
      ...base,
      smartEditTaskId: '',
      manualTimelineTaskId: 'task-current',
      manualTimelineSource: 'error',
    })).toEqual({ taskId: '', stale: true })
  })

  it('does not clear recovery belonging to another project', () => {
    expect(resolveSmartEditRecovery({
      ...base,
      projectName: 'project-b',
    })).toEqual({ taskId: '', stale: false })
  })

  it('rejects recovery when the source video is no longer usable', () => {
    expect(resolveSmartEditRecovery({
      ...base,
      sourceChanged: true,
    })).toEqual({ taskId: '', stale: true })
  })
})
