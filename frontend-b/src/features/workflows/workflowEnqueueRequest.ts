export type WorkflowClientRequestIdFactory = () => string
export type WorkflowEnqueueRequestStorage = Pick<Storage, 'getItem' | 'setItem' | 'removeItem'>

const STORAGE_KEY = 'kb-workflow-enqueue-requests-v1'
const VALID_REQUEST_ID = /^[A-Za-z0-9][A-Za-z0-9._:-]{7,127}$/

export function createWorkflowClientRequestId(): string {
  const randomUuid = globalThis.crypto?.randomUUID?.()
  if (randomUuid) return `wf-${randomUuid}`
  return `wf-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 14)}`
}

export function isDefinitiveWorkflowEnqueueFailure(error: unknown): boolean {
  if (!(error instanceof Error)) return false
  const status = Number((error as Error & { status?: unknown }).status)
  return Number.isInteger(status) && status >= 400 && status < 500
}

function getSessionStorage(): WorkflowEnqueueRequestStorage | null {
  try {
    return typeof window === 'undefined' ? null : window.sessionStorage
  } catch {
    return null
  }
}

/**
 * Keeps one id across response-uncertain retries while making separate clicks
 * distinct after a confirmed success or business rejection.
 */
export class WorkflowEnqueueRequest {
  private readonly requestIds = new Map<string, string>()
  private activeScope = ''

  constructor(
    private readonly createId: WorkflowClientRequestIdFactory = createWorkflowClientRequestId,
    private readonly storage: WorkflowEnqueueRequestStorage | null = getSessionStorage(),
  ) {
    this.restore()
  }

  acquire(scope = ''): string {
    const normalizedScope = String(scope || '').trim()
    this.activeScope = normalizedScope
    let requestId = this.requestIds.get(normalizedScope) ?? ''
    if (!requestId) {
      requestId = this.createId()
      this.requestIds.set(normalizedScope, requestId)
      this.persist()
    }
    return requestId
  }

  clear(scope = this.activeScope): void {
    this.requestIds.delete(String(scope || '').trim())
    this.persist()
  }

  handleFailure(error: unknown): void {
    if (isDefinitiveWorkflowEnqueueFailure(error)) this.clear()
  }

  pending(scope = this.activeScope): string {
    return this.requestIds.get(String(scope || '').trim()) ?? ''
  }

  private restore(): void {
    if (!this.storage) return
    try {
      const parsed = JSON.parse(this.storage.getItem(STORAGE_KEY) || '{}') as unknown
      if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) return
      Object.entries(parsed as Record<string, unknown>).forEach(([scope, requestId]) => {
        if (typeof requestId === 'string' && VALID_REQUEST_ID.test(requestId)) {
          this.requestIds.set(scope, requestId)
        }
      })
    } catch {
      try {
        this.storage.removeItem(STORAGE_KEY)
      } catch {
        // Ignore unavailable/corrupt session storage and keep in-memory state.
      }
    }
  }

  private persist(): void {
    if (!this.storage) return
    try {
      if (!this.requestIds.size) {
        this.storage.removeItem(STORAGE_KEY)
        return
      }
      this.storage.setItem(STORAGE_KEY, JSON.stringify(Object.fromEntries(this.requestIds)))
    } catch {
      // Idempotency still works for retries in this page when storage is unavailable.
    }
  }
}
