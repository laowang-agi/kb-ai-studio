const configuredApiBaseUrl = String(import.meta.env.VITE_API_URL || '').trim()
const frontendPort = window.location.port
const bundledBackendPorts = new Set(['', '80', '443', '8777', '10080', '10443'])
const isFileOrigin = window.location.protocol === 'file:'
const isBundledBackendOrigin =
  !isFileOrigin && (!import.meta.env.DEV || bundledBackendPorts.has(frontendPort))
const defaultApiBaseUrl = isFileOrigin
  ? 'http://127.0.0.1:8777'
  : isBundledBackendOrigin
    ? window.location.origin
    : `${window.location.protocol}//${window.location.hostname}:8777`
export const API_BASE_URL = configuredApiBaseUrl || defaultApiBaseUrl
const DEPLOYMENT_MODE = import.meta.env.VITE_DEPLOYMENT_MODE || 'local'
const isLocalMode = DEPLOYMENT_MODE === 'local'

const DEFAULT_TIMEOUT_MS = 30000
export const LIST_GET_CACHE_TTL_MS = 60_000
const API_USER_ID_STORAGE_KEY = 'kb_ai_user_id'
const LEGACY_AUTH_TOKEN_STORAGE_KEY = 'token'
export const AUTH_INVALID_EVENT = 'kb-ai-auth-invalid'
export const LEGAL_ACCEPTANCE_REQUIRED_EVENT = 'kb-ai-legal-acceptance-required'
export const SENSITIVE_CONSENT_REQUIRED_EVENT = 'kb-ai-sensitive-consent-required'
export const SENSITIVE_CONSENT_ACCEPTED_EVENT = 'kb-ai-sensitive-consent-accepted'

// Authentication is cookie-only. Remove bearer tokens left by older frontend builds.
try {
  localStorage.removeItem(LEGACY_AUTH_TOKEN_STORAGE_KEY)
} catch {
  // Storage can be unavailable in restricted browser contexts; requests still use the HttpOnly cookie.
}

type ApiErrorHandler = (message: string) => void

export class ApiResponseError extends Error {
  readonly status: number
  readonly code: string
  readonly detail: unknown

  constructor(message: string, status: number, code = '', detail: unknown = null) {
    super(message)
    this.name = 'ApiResponseError'
    this.status = status
    this.code = code
    this.detail = detail
  }
}

let apiErrorHandler: ApiErrorHandler | null = null

export function setApiErrorHandler(handler: ApiErrorHandler | null) {
  apiErrorHandler = handler
}

export type UploadProgressInfo = {
  loaded: number
  total: number
  percent: number
  bytesPerSecond: number
  elapsedMs: number
  remainingMs: number | null
}

export type RequestOptions = {
  timeoutMs?: number
  signal?: AbortSignal
  cacheTtlMs?: number
  cacheKey?: string
  forceRefresh?: boolean
  silentError?: boolean
  onUploadProgress?: (progress: UploadProgressInfo) => void
}

type GetCacheEntry = {
  expiresAt: number
  promise: Promise<unknown>
}

const getCache = new Map<string, GetCacheEntry>()

function showError(message: string) {
  if (apiErrorHandler) {
    apiErrorHandler(message)
    return
  }
  console.error(message)
}

function estimateFormDataSize(formData: FormData) {
  let total = 0
  formData.forEach((value) => {
    if (value instanceof Blob) {
      total += value.size
      return
    }
    total += new Blob([String(value)]).size
  })
  return total
}

function headersFromXhr(rawHeaders: string) {
  const headers = new Headers()
  rawHeaders
    .trim()
    .split(/[\r\n]+/)
    .filter(Boolean)
    .forEach((line) => {
      const separatorIndex = line.indexOf(':')
      if (separatorIndex <= 0) return
      headers.append(
        line.slice(0, separatorIndex).trim(),
        line.slice(separatorIndex + 1).trim(),
      )
    })
  return headers
}

function requestFormWithUploadProgress<T>(
  url: string,
  formData: FormData,
  options: RequestOptions,
): Promise<T> {
  const timeoutMs = options.timeoutMs ?? DEFAULT_TIMEOUT_MS
  const estimatedTotal = estimateFormDataSize(formData)
  const startedAt = performance.now()

  return new Promise<T>((resolve, reject) => {
    const xhr = new XMLHttpRequest()
    xhr.open('POST', `${API_BASE_URL}${url}`)
    xhr.withCredentials = true
    xhr.timeout = timeoutMs

    const authHeaders = getAuthHeaders()
    Object.entries(authHeaders).forEach(([key, value]) => {
      xhr.setRequestHeader(key, value)
    })

    xhr.upload.onprogress = (event) => {
      const elapsedMs = Math.max(performance.now() - startedAt, 1)
      const total = event.lengthComputable ? event.total : estimatedTotal
      const loaded = event.loaded
      const bytesPerSecond = loaded / (elapsedMs / 1000)
      const percent = total > 0 ? Math.min(1, Math.max(0, loaded / total)) : 0
      const remainingMs =
        total > loaded && bytesPerSecond > 0
          ? ((total - loaded) / bytesPerSecond) * 1000
          : null

      options.onUploadProgress?.({
        loaded,
        total,
        percent,
        bytesPerSecond,
        elapsedMs,
        remainingMs,
      })
    }

    xhr.onload = () => {
      const response = new Response(xhr.responseText, {
        status: xhr.status,
        statusText: xhr.statusText,
        headers: headersFromXhr(xhr.getAllResponseHeaders()),
      })
      handleResponse<T>(response, options).then(resolve, reject)
    }

    xhr.onerror = () => {
      reject(new Error('网络连接异常，请稍后重试'))
    }

    xhr.ontimeout = () => {
      const message = '请求超时，请稍后重试'
      showError(message)
      reject(new Error(message))
    }

    xhr.onabort = () => {
      reject(new Error('上传已取消'))
    }

    xhr.send(formData)
  })
}

function buildGetCacheKey(url: string, options?: RequestOptions) {
  const userId = getApiUserId() || 'anonymous'
  const authKey = `${isLocalMode ? 'local' : 'cookie'}:${userId}`
  return `${authKey}::${options?.cacheKey || url}`
}

export function clearApiGetCache(match?: string | RegExp) {
  if (!match) {
    getCache.clear()
    return
  }

  for (const key of getCache.keys()) {
    if (typeof match === 'string' ? key.includes(match) : match.test(key)) {
      getCache.delete(key)
    }
  }
}

async function request<T>(url: string, init: RequestInit, options?: RequestOptions): Promise<T> {
  const timeoutMs = options?.timeoutMs ?? DEFAULT_TIMEOUT_MS
  const controller = new AbortController()
  const timeout = setTimeout(() => controller.abort(), timeoutMs)
  const callerSignal = options?.signal
  const abortFromCaller = () => controller.abort()
  if (callerSignal?.aborted) controller.abort()
  else callerSignal?.addEventListener('abort', abortFromCaller, { once: true })

  try {
    const response = await fetch(`${API_BASE_URL}${url}`, {
      ...init,
      signal: controller.signal,
      credentials: 'include',
    })

    return handleResponse<T>(response, options)
  } catch (error: unknown) {
    if (error instanceof DOMException && error.name === 'AbortError') {
      if (callerSignal?.aborted) throw error
      const message = '请求超时，请稍后重试'
      showError(message)
      throw new Error(message)
    }
    throw error
  } finally {
    clearTimeout(timeout)
    callerSignal?.removeEventListener('abort', abortFromCaller)
  }
}

const api = {
  async get<T>(url: string, options?: RequestOptions): Promise<T> {
    const cacheTtlMs = options?.cacheTtlMs ?? 0
    if (cacheTtlMs > 0 && !options?.forceRefresh) {
      const cacheKey = buildGetCacheKey(url, options)
      const cached = getCache.get(cacheKey)
      const now = Date.now()
      if (cached && cached.expiresAt > now) {
        return cached.promise as Promise<T>
      }

      const promise = request<T>(
        url,
        {
          method: 'GET',
          headers: getHeaders(),
        },
        options,
      ).catch(error => {
        const current = getCache.get(cacheKey)
        if (current?.promise === promise) {
          getCache.delete(cacheKey)
        }
        throw error
      })
      getCache.set(cacheKey, { expiresAt: now + cacheTtlMs, promise })
      return promise
    }

    return request<T>(
      url,
      {
        method: 'GET',
        headers: getHeaders(),
      },
      options,
    )
  },

  async post<T>(url: string, data?: unknown, options?: RequestOptions): Promise<T> {
    return request<T>(
      url,
      {
        method: 'POST',
        headers: getHeaders(),
        body: data ? JSON.stringify(data) : undefined,
      },
      options,
    )
  },

  async postForm<T>(url: string, formData: FormData, options?: RequestOptions): Promise<T> {
    if (options?.onUploadProgress) {
      return requestFormWithUploadProgress<T>(url, formData, options)
    }

    const timeoutMs = options?.timeoutMs ?? DEFAULT_TIMEOUT_MS
    const controller = new AbortController()
    const timeout = setTimeout(() => controller.abort(), timeoutMs)

    try {
      const response = await fetch(`${API_BASE_URL}${url}`, {
        method: 'POST',
        headers: getAuthHeaders(),
        body: formData,
        signal: controller.signal,
        credentials: 'include',
      })
      return await handleResponse<T>(response, options)
    } catch (error: unknown) {
      if (error instanceof DOMException && error.name === 'AbortError') {
        const message = '请求超时，请稍后重试'
        showError(message)
        throw new Error(message)
      }
      throw error
    } finally {
      clearTimeout(timeout)
    }
  },

  async put<T>(url: string, data: unknown, options?: RequestOptions): Promise<T> {
    return request<T>(
      url,
      {
        method: 'PUT',
        headers: getHeaders(),
        body: JSON.stringify(data),
      },
      options,
    )
  },

  async patch<T>(url: string, data: unknown, options?: RequestOptions): Promise<T> {
    return request<T>(
      url,
      {
        method: 'PATCH',
        headers: getHeaders(),
        body: JSON.stringify(data),
      },
      options,
    )
  },

  async delete<T>(url: string, options?: RequestOptions): Promise<T> {
    return request<T>(
      url,
      {
        method: 'DELETE',
        headers: getHeaders(),
      },
      options,
    )
  },
}

function getHeaders(): Record<string, string> {
  return {
    'Content-Type': 'application/json',
    ...getAuthHeaders(),
  }
}

export function getAuthHeaders(): Record<string, string> {
  const headers: Record<string, string> = {}
  const userId = getApiUserId()
  if (userId && isLocalMode) {
    headers['X-User-Id'] = userId
  }
  return headers
}

export function getApiUserId(): string {
  try {
    return String(localStorage.getItem(API_USER_ID_STORAGE_KEY) || import.meta.env.VITE_API_USER_ID || '').trim()
  } catch {
    return String(import.meta.env.VITE_API_USER_ID || '').trim()
  }
}

export function setApiUserId(userId: string) {
  const normalized = String(userId || '').trim()
  try {
    if (normalized) {
      localStorage.setItem(API_USER_ID_STORAGE_KEY, normalized)
    } else {
      localStorage.removeItem(API_USER_ID_STORAGE_KEY)
    }
  } catch {
    // Cookie authentication remains available when browser storage is restricted.
  }
  clearApiGetCache()
}

export function clearAuthToken() {
  try {
    localStorage.removeItem(LEGACY_AUTH_TOKEN_STORAGE_KEY)
  } catch {
    // The legacy token is already unusable when browser storage is unavailable.
  }
  clearApiGetCache()
}

function extractErrorMessage(data: unknown): string {
  if (!data || typeof data !== 'object') {
    return '请求失败'
  }

  const obj = data as Record<string, unknown>
  const detail = obj.detail

  if (typeof detail === 'string' && detail.trim()) {
    return detail
  }

  if (detail && typeof detail === 'object') {
    const detailMessage = (detail as Record<string, unknown>).message
    if (typeof detailMessage === 'string' && detailMessage.trim()) {
      return detailMessage
    }
  }

  if (Array.isArray(detail) && detail.length > 0) {
    const first = detail[0]
    if (first && typeof first === 'object') {
      const msg = (first as Record<string, unknown>).msg
      if (typeof msg === 'string' && msg.trim()) {
        return msg
      }
    }
  }

  const error = obj.error
  if (typeof error === 'string' && error.trim()) {
    return error
  }

  const message = obj.message
  if (typeof message === 'string' && message.trim()) {
    return message
  }

  return '请求失败'
}

async function handleResponse<T>(response: Response, options?: RequestOptions): Promise<T> {
  const data = await response.json().catch(() => null)

  if (!response.ok) {
    const message = extractErrorMessage(data)
    const shouldShowError = !options?.silentError
    const detail = data && typeof data === 'object'
      ? (data as Record<string, unknown>).detail
      : null
    const detailRecord = detail && typeof detail === 'object'
      ? detail as Record<string, unknown>
      : null
    const errorCode = typeof detailRecord?.code === 'string'
      ? detailRecord.code
      : ''

    switch (response.status) {
      case 401:
        clearAuthToken()
        setApiUserId('')
        window.dispatchEvent(new Event(AUTH_INVALID_EVENT))
        if (shouldShowError) showError('未授权，请登录')
        break
      case 403:
        if (shouldShowError) showError('没有权限访问')
        break
      case 404:
        if (shouldShowError) showError('请求的资源不存在')
        break
      case 428:
        if (errorCode === 'legal_acceptance_required') {
          window.dispatchEvent(new CustomEvent(LEGAL_ACCEPTANCE_REQUIRED_EVENT, { detail }))
        } else if (errorCode === 'sensitive_consent_required') {
          window.dispatchEvent(new CustomEvent(SENSITIVE_CONSENT_REQUIRED_EVENT, { detail }))
        }
        if (shouldShowError && !['legal_acceptance_required', 'sensitive_consent_required'].includes(errorCode)) {
          showError(message)
        }
        break
      case 500:
        if (shouldShowError) showError('服务器错误')
        break
      default:
        if (shouldShowError) showError(message)
    }

    throw new ApiResponseError(message, response.status, errorCode, detail)
  }

  return data as T
}

export default api
