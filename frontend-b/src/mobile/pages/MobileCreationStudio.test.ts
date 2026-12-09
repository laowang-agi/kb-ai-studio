import { describe, expect, it, vi } from 'vitest'

import type { ProjectState } from '../../api/project'
import { shouldOpenNewProjectDialog } from './mobileCreationNewProjectGate'
import {
  ensureRequestedMobileCreationProject,
  normalizeMobileCreationSearchParams,
} from './mobileCreationStudioDeepLink'

function project(projectName: string): ProjectState {
  return {
    project_name: projectName,
    created_at: '2026-07-01T00:00:00Z',
    last_updated: '2026-07-01T00:00:00Z',
    steps: {},
  }
}

describe('MobileCreationStudio deep-link project hydration', () => {
  it('preserves a valid requested project omitted from the list response', async () => {
    const loadProject = vi.fn().mockResolvedValue(project('summer-guide'))

    const result = await ensureRequestedMobileCreationProject(
      [project('11')],
      'summer-guide',
      loadProject,
    )

    expect(loadProject).toHaveBeenCalledWith('summer-guide')
    expect(result.map((item) => item.project_name)).toEqual(['summer-guide', '11'])
  })

  it('falls back to the list only after the requested project is confirmed missing', async () => {
    const loadProject = vi.fn().mockRejectedValue(
      { status: 404, message: '项目不存在' },
    )

    const result = await ensureRequestedMobileCreationProject(
      [project('11')],
      'missing-project',
      loadProject,
    )

    expect(result.map((item) => item.project_name)).toEqual(['11'])
  })

  it('does not refetch a requested project already present in the list', async () => {
    const loadProject = vi.fn()

    const result = await ensureRequestedMobileCreationProject(
      [project('summer-guide')],
      'summer-guide',
      loadProject,
    )

    expect(loadProject).not.toHaveBeenCalled()
    expect(result[0]?.project_name).toBe('summer-guide')
  })

  it('preserves an active editor while normalizing the live project selection', () => {
    const result = normalizeMobileCreationSearchParams(
      '?step=1&project=summer-guide&edit=1',
      'summer-guide',
      1,
    )

    expect(result.get('project')).toBe('summer-guide')
    expect(result.get('step')).toBe('1')
    expect(result.get('edit')).toBe('1')
  })
})

describe('MobileCreationStudio new-project compliance sequencing', () => {
  it('defers the new-project dialog until the creation notice is acknowledged', () => {
    expect(shouldOpenNewProjectDialog({
      loading: false,
      requested: true,
      noticeAcknowledged: false,
      noticeAcceptedThisSession: false,
    })).toBe(false)
  })

  it('opens after persisted or same-session acknowledgement', () => {
    expect(shouldOpenNewProjectDialog({
      loading: false,
      requested: true,
      noticeAcknowledged: true,
      noticeAcceptedThisSession: false,
    })).toBe(true)
    expect(shouldOpenNewProjectDialog({
      loading: false,
      requested: true,
      noticeAcknowledged: false,
      noticeAcceptedThisSession: true,
    })).toBe(true)
  })
})
