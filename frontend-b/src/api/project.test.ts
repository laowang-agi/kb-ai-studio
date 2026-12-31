import { beforeEach, describe, expect, it, vi } from 'vitest'

const clientMocks = vi.hoisted(() => ({
  post: vi.fn(),
  put: vi.fn(),
}))

vi.mock('./client', () => ({
  default: {
    delete: vi.fn(),
    get: vi.fn(),
    post: clientMocks.post,
    postForm: vi.fn(),
    put: clientMocks.put,
  },
  API_BASE_URL: '/api',
  getAuthHeaders: vi.fn(() => ({})),
}))

import { createProject, updateProjectStep, validateProjectName, type ProjectState, type UpdateProjectStepRequest } from './project'

function project(value: string): ProjectState {
  return {
    project_name: '草稿竞态项目',
    created_at: '2026-07-15T00:00:00Z',
    last_updated: '2026-07-15T00:00:00Z',
    steps: {
      step2_tts: {
        completed: false,
        selected_value: value,
      },
    },
  }
}

function request(value: string): UpdateProjectStepRequest {
  return {
    step_key: 'step2_tts',
    updates: { selected_value: value },
  }
}

describe('updateProjectStep write ordering', () => {
  beforeEach(() => {
    clientMocks.put.mockReset()
  })

  it('waits for an in-flight older autosave before flushing the newest visible value', async () => {
    let releaseOldResponse!: () => void
    const oldResponse = new Promise<void>((resolve) => {
      releaseOldResponse = resolve
    })
    const calls: string[] = []
    let persistedValue = ''

    clientMocks.put
      .mockImplementationOnce(async (_path: string, payload: UpdateProjectStepRequest) => {
        calls.push(`sent:${String(payload.updates.selected_value)}`)
        await oldResponse
        persistedValue = String(payload.updates.selected_value)
        calls.push(`stored:${persistedValue}`)
        return project(persistedValue)
      })
      .mockImplementationOnce(async (_path: string, payload: UpdateProjectStepRequest) => {
        calls.push(`sent:${String(payload.updates.selected_value)}`)
        persistedValue = String(payload.updates.selected_value)
        calls.push(`stored:${persistedValue}`)
        return project(persistedValue)
      })

    const oldAutosave = updateProjectStep('草稿竞态项目', request('旧值'))
    await vi.waitFor(() => expect(clientMocks.put).toHaveBeenCalledTimes(1))

    let flushResolved = false
    const newestFlush = updateProjectStep('草稿竞态项目', request('新值'))
      .then((result) => {
        flushResolved = true
        return result
      })

    await Promise.resolve()
    expect(clientMocks.put).toHaveBeenCalledTimes(1)
    expect(flushResolved).toBe(false)

    releaseOldResponse()
    await oldAutosave
    const flushedProject = await newestFlush

    expect(calls).toEqual(['sent:旧值', 'stored:旧值', 'sent:新值', 'stored:新值'])
    expect(persistedValue).toBe('新值')
    expect(flushedProject.steps.step2_tts.selected_value).toBe('新值')
  })

  it('continues with the next save after an earlier write fails', async () => {
    clientMocks.put
      .mockRejectedValueOnce(new Error('旧保存失败'))
      .mockResolvedValueOnce(project('失败后的新值'))

    const failedSave = updateProjectStep('失败恢复项目', request('旧值'))
    const recoverySave = updateProjectStep('失败恢复项目', request('失败后的新值'))

    await expect(failedSave).rejects.toThrow('旧保存失败')
    await expect(recoverySave).resolves.toMatchObject({
      steps: { step2_tts: { selected_value: '失败后的新值' } },
    })
    expect(clientMocks.put).toHaveBeenCalledTimes(2)
  })

  it('does not serialize writes for different project steps', async () => {
    let releaseStep2!: () => void
    const step2Response = new Promise<void>((resolve) => {
      releaseStep2 = resolve
    })

    clientMocks.put
      .mockImplementationOnce(async () => {
        await step2Response
        return project('配音值')
      })
      .mockResolvedValueOnce(project('字幕值'))

    const step2Save = updateProjectStep('并行步骤项目', request('配音值'))
    const step5Save = updateProjectStep('并行步骤项目', {
      step_key: 'step5_subtitle',
      updates: { selected_value: '字幕值' },
    })

    await expect(step5Save).resolves.toMatchObject({ project_name: '草稿竞态项目' })
    expect(clientMocks.put).toHaveBeenCalledTimes(2)
    releaseStep2()
    await expect(step2Save).resolves.toMatchObject({ project_name: '草稿竞态项目' })
  })
})

describe('validateProjectName', () => {
  beforeEach(() => {
    clientMocks.post.mockReset()
  })

  it('accepts normal Chinese, hyphenated, and dated project names', () => {
    expect(validateProjectName('1207-新品种草')).toBeNull()
    expect(validateProjectName('AI 口播实测 #01')).toBeNull()
  })

  it('rejects empty, dot segments, slashes, control characters, and overly long names', () => {
    expect(validateProjectName('   ')).toBe('项目名称不能为空')
    expect(validateProjectName('.')).toContain('斜杠')
    expect(validateProjectName('..')).toContain('斜杠')
    expect(validateProjectName('2026/12/07 新品')).toContain('斜杠')
    expect(validateProjectName('2026\\12\\07 新品')).toContain('斜杠')
    expect(validateProjectName('bad\nname')).toContain('斜杠')
    expect(validateProjectName('a'.repeat(121))).toContain('120')
  })

  it('rejects createProject client-side before sending network request when name has slash', async () => {
    await expect(createProject({ name: '12/07-新品种草' })).rejects.toThrow('斜杠')
    expect(clientMocks.post).not.toHaveBeenCalled()
  })
})
