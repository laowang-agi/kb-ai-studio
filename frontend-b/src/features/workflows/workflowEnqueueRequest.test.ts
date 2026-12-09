import { describe, expect, it } from 'vitest'
import { WorkflowEnqueueRequest } from './workflowEnqueueRequest'

function responseError(status: number): Error & { status: number } {
  return Object.assign(new Error(`HTTP ${status}`), { status })
}

describe('WorkflowEnqueueRequest', () => {
  it('reuses one key until a confirmed success, then starts a distinct click', () => {
    const ids = ['wf-click-00000001', 'wf-click-00000002']
    const request = new WorkflowEnqueueRequest(() => ids.shift() ?? 'unexpected')

    expect(request.acquire()).toBe('wf-click-00000001')
    expect(request.acquire()).toBe('wf-click-00000001')
    request.clear()
    expect(request.acquire()).toBe('wf-click-00000002')
  })

  it('starts a new key when the user switches source projects after uncertainty', () => {
    const ids = ['wf-project-a-0001', 'wf-project-b-0001']
    const request = new WorkflowEnqueueRequest(() => ids.shift() ?? 'unexpected')

    expect(request.acquire('project-a')).toBe('wf-project-a-0001')
    request.handleFailure(new Error('network disconnected'))
    expect(request.acquire('project-a')).toBe('wf-project-a-0001')
    expect(request.acquire('project-b')).toBe('wf-project-b-0001')
    expect(request.acquire('project-a')).toBe('wf-project-a-0001')
  })

  it('restores an uncertain request key after a page reload', () => {
    const values = new Map<string, string>()
    const storage = {
      getItem: (key: string) => values.get(key) ?? null,
      setItem: (key: string, value: string) => { values.set(key, value) },
      removeItem: (key: string) => { values.delete(key) },
    }
    const firstPage = new WorkflowEnqueueRequest(() => 'wf-reload-00000001', storage)
    expect(firstPage.acquire('project-a')).toBe('wf-reload-00000001')
    firstPage.handleFailure(new Error('connection reset'))

    const reloadedPage = new WorkflowEnqueueRequest(() => 'must-not-be-used', storage)

    expect(reloadedPage.acquire('project-a')).toBe('wf-reload-00000001')
    reloadedPage.clear()
    expect(values.size).toBe(0)
  })

  it('retains the key after a network-uncertain or server failure', () => {
    const request = new WorkflowEnqueueRequest(() => 'wf-uncertain-0001')
    expect(request.acquire()).toBe('wf-uncertain-0001')

    request.handleFailure(new Error('network disconnected'))
    expect(request.pending()).toBe('wf-uncertain-0001')
    request.handleFailure(responseError(503))
    expect(request.acquire()).toBe('wf-uncertain-0001')
  })

  it('clears the key after an explicit business rejection', () => {
    const ids = ['wf-rejected-0001', 'wf-rejected-0002']
    const request = new WorkflowEnqueueRequest(() => ids.shift() ?? 'unexpected')
    expect(request.acquire()).toBe('wf-rejected-0001')

    request.handleFailure(responseError(429))

    expect(request.pending()).toBe('')
    expect(request.acquire()).toBe('wf-rejected-0002')
  })
})
