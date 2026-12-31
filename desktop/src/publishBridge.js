const { app } = require('electron')
const fs = require('fs')
const fsp = fs.promises
const http = require('http')
const https = require('https')
const os = require('os')
const path = require('path')
const { spawn } = require('child_process')
const { StringDecoder } = require('string_decoder')

const RESULT_MARKER = 'KB_DESKTOP_PUBLISH_RESULT_JSON='
const LOGIN_EVENT_MARKER = 'KB_DESKTOP_LOGIN_EVENT_JSON='
const VIEW_WORKS_EVENT_MARKER = 'KB_DESKTOP_VIEW_WORKS_EVENT_JSON='
// The server's one-time desktop handoff expires after 10 minutes. Keep the
// helper below that boundary while leaving enough time for a near-expiry QR
// scan followed by an interactive platform challenge.
const LOGIN_HANDOFF_TTL_MS = 10 * 60 * 1000
const LOGIN_TIMEOUT_MS = 9 * 60 * 1000
const LOGIN_PREPARE_TIMEOUT_MS = 60 * 1000
const LOGIN_GRACEFUL_CANCEL_MS = 1500
const MAX_HELPER_OUTPUT_BYTES = 4 * 1024 * 1024
const MAX_SERVER_JSON_BYTES = 64 * 1024 * 1024
const MAX_VIEW_WORKS_RESPONSE_BYTES = 2 * 1024 * 1024
const MAX_LOGIN_EVENT_BYTES = 2 * 1024 * 1024
const MAX_HELPER_LINE_BYTES = MAX_LOGIN_EVENT_BYTES + (64 * 1024)
const MAX_LOGIN_MESSAGE_CHARS = 2000
const MAX_STORAGE_STATE_BYTES = 1024 * 1024
const VIEW_WORKS_TEMP_PREFIX = 'kb-ai-view-works-'
const VIEW_WORKS_STALE_TEMP_AGE_MS = 10 * 60 * 1000
const LOGIN_PLATFORMS = new Set(['douyin', 'kuaishou', 'xhs', 'tencent'])
const VIEW_WORKS_TIMEOUT_MS = 12 * 60 * 60 * 1000
const VIEW_WORKS_PREPARE_TIMEOUT_MS = 90 * 1000
const VIEW_WORKS_PLATFORMS = new Set(LOGIN_PLATFORMS)
const VIEW_WORKS_PLATFORM_LABELS = {
  douyin: '抖音',
  kuaishou: '快手',
  xhs: '小红书',
  tencent: '视频号',
}
const VIEW_WORKS_COOKIE_DOMAIN_SUFFIXES = {
  douyin: ['douyin.com', 'bytedance.com', 'snssdk.com'],
  kuaishou: ['kuaishou.com', 'gifshow.com'],
  xhs: ['xiaohongshu.com'],
  tencent: ['weixin.qq.com', 'qq.com'],
}
const LOGIN_EVENT_STATUSES = new Set([
  'starting',
  'qr_ready',
  'pending_confirm',
  'desktop_required',
  'browser_visible',
  'finalizing',
  'success',
  'failed',
  'expired',
  'cancelled',
])
const LOGIN_TERMINAL_STATUSES = new Set(['success', 'failed', 'expired', 'cancelled'])
const activeLoginProcesses = new Map()
const activeLoginOperations = new Map()
const publishAccountLoginStates = new Map()
const activeAgentProcesses = new Set()
const activeDesktopOperations = new Map()
const activeViewWorksAccountIds = new Set()
let nextDesktopOperationId = 1
let updateInstallReserved = false
let updatePolicyBlock = null

function getDesktopOperationState() {
  return {
    busy: activeDesktopOperations.size > 0 || activeAgentProcesses.size > 0 || updateInstallReserved,
    activeCount: activeDesktopOperations.size,
    activeKinds: Array.from(activeDesktopOperations.values()),
    updateInstallReserved,
    updatePolicyBlock,
  }
}

function beginDesktopOperation(kind) {
  if (updatePolicyBlock?.required) {
    throw publicError(
      'DESKTOP_UPDATE_REQUIRED',
      `桌面端需要更新到 ${updatePolicyBlock.targetVersion || '最新版'} 后才能继续本地操作。`,
    )
  }
  if (updateInstallReserved) {
    throw publicError('DESKTOP_UPDATE_PENDING', '桌面版正在准备安装更新，请完成更新后再操作。')
  }
  const operationId = nextDesktopOperationId++
  activeDesktopOperations.set(operationId, String(kind || 'desktop'))
  let released = false
  return () => {
    if (released) return
    released = true
    activeDesktopOperations.delete(operationId)
  }
}

function setUpdatePolicyBlock(policy) {
  const required = Boolean(policy?.required)
  const scope = String(policy?.scope || '')
  updatePolicyBlock = required && ['local_features', 'client'].includes(scope)
    ? {
        required: true,
        scope,
        targetVersion: String(policy?.targetVersion || ''),
      }
    : null
  return getDesktopOperationState()
}

function reserveUpdateInstall() {
  const state = getDesktopOperationState()
  if (state.busy) return { success: false, code: 'DESKTOP_BUSY', state }
  updateInstallReserved = true
  return { success: true, state: getDesktopOperationState() }
}

function releaseUpdateInstallReservation() {
  updateInstallReserved = false
  return getDesktopOperationState()
}

function requireString(value, label) {
  const normalized = String(value || '').trim()
  if (!normalized) throw new Error(`${label} is required`)
  return normalized
}

function resolveUrl(baseUrl, value) {
  const raw = requireString(value, 'Download URL')
  if (/^https?:\/\//i.test(raw)) return raw
  return new URL(raw, requireString(baseUrl, 'Server URL')).toString()
}

function sessionHeaders(url, sessionContext) {
  const cookie = String(sessionContext?.cookie || '').trim()
  if (!cookie) return {}
  try {
    if (new URL(url).origin !== sessionContext.origin) return {}
  } catch {
    return {}
  }
  return { Cookie: cookie }
}

function requestJson(url, body, sessionContext, options = {}) {
  return new Promise((resolve, reject) => {
    const parsed = new URL(url)
    const hasBody = body !== undefined
    const data = hasBody ? Buffer.from(JSON.stringify(body ?? {})) : Buffer.alloc(0)
    const client = parsed.protocol === 'https:' ? https : http
    const requestedResponseLimit = Number(options.maxResponseBytes || MAX_SERVER_JSON_BYTES)
    const maxResponseBytes = Number.isFinite(requestedResponseLimit) && requestedResponseLimit > 0
      ? Math.min(requestedResponseLimit, MAX_SERVER_JSON_BYTES)
      : MAX_SERVER_JSON_BYTES
    const req = client.request(
      parsed,
      {
        method: String(options.method || 'POST').toUpperCase(),
        headers: {
          ...sessionHeaders(url, sessionContext),
          ...(hasBody ? {
            'Content-Type': 'application/json',
            'Content-Length': data.length,
          } : {}),
        },
        rejectUnauthorized: process.env.KB_DESKTOP_ALLOW_INSECURE_TLS !== '1',
      },
      (res) => {
        const chunks = []
        let responseBytes = 0
        let responseTooLarge = false
        res.on('data', chunk => {
          if (responseTooLarge) return
          responseBytes += chunk.length
          if (responseBytes > maxResponseBytes) {
            responseTooLarge = true
            res.destroy()
            reject(publicError('DESKTOP_RESPONSE_TOO_LARGE', '服务器返回的数据过大，已停止本机操作。'))
            return
          }
          chunks.push(chunk)
        })
        res.on('end', () => {
          if (responseTooLarge) return
          const text = Buffer.concat(chunks).toString('utf8')
          if ((res.statusCode || 0) >= 300) {
            reject(new Error(text || `Request failed: HTTP ${res.statusCode}`))
            return
          }
          try {
            resolve(text ? JSON.parse(text) : {})
          } catch (error) {
            reject(error)
          }
        })
      },
    )
    req.on('error', reject)
    req.setTimeout(30_000, () => {
      req.destroy(publicError('DESKTOP_REQUEST_TIMEOUT', '服务器响应超时，请稍后重试。'))
    })
    if (hasBody) req.write(data)
    req.end()
  })
}

function publicError(code, message) {
  const error = new Error(message)
  error.code = code
  return error
}

function validateLoginSessionId(value) {
  const sessionId = requireString(value, 'Login session')
  if (!/^[A-Za-z0-9_-]{16,128}$/.test(sessionId)) {
    throw publicError('INVALID_LOGIN_SESSION', '登录会话无效，请重新发起授权。')
  }
  return sessionId
}

function validateLoginPayload(payload) {
  const sessionId = validateLoginSessionId(payload?.sessionId)
  const platformKey = requireString(payload?.platformKey, 'Publishing platform').toLowerCase()
  if (!LOGIN_PLATFORMS.has(platformKey)) {
    throw publicError('UNSUPPORTED_LOGIN_PLATFORM', '桌面版暂不支持该发布平台。')
  }
  return { sessionId, platformKey }
}

function validatePublishAccountId(value) {
  const accountId = requireString(value, 'Publish account')
  if (!/^[A-Za-z0-9_-]{1,128}$/.test(accountId)) {
    throw publicError('INVALID_PUBLISH_ACCOUNT', '发布账号无效，请刷新账号列表后重试。')
  }
  return accountId
}

function validateViewWorksPayload(payload) {
  return {
    accountId: validatePublishAccountId(payload?.accountId),
  }
}

function validateExportedViewAccount(value, expectedAccountId) {
  if (!value || typeof value !== 'object' || Array.isArray(value)) {
    throw publicError('PUBLISH_ACCOUNT_NOT_FOUND', '发布账号不存在或已被删除。')
  }
  const accountId = validatePublishAccountId(value.id)
  if (accountId !== expectedAccountId) {
    throw publicError('PUBLISH_ACCOUNT_MISMATCH', '服务器返回了不属于当前请求的发布账号。')
  }
  const platformKey = requireString(value.platform_key, 'Publishing platform').toLowerCase()
  if (!VIEW_WORKS_PLATFORMS.has(platformKey)) {
    throw publicError('UNSUPPORTED_VIEW_WORKS_PLATFORM', '桌面版暂不支持查看该平台作品。')
  }
  const accountName = String(value.account_name || '').trim()
  if (!accountName || accountName.length > 200) {
    throw publicError('INVALID_PUBLISH_ACCOUNT', '发布账号信息无效，请重新授权后重试。')
  }
  const rawStorageState = requireString(value.storage_state_json, 'Publish account session')
  if (Buffer.byteLength(rawStorageState, 'utf8') > MAX_STORAGE_STATE_BYTES) {
    throw publicError('STORAGE_STATE_TOO_LARGE', '账号登录状态过大，请重新扫码授权。')
  }
  let storageState
  try {
    storageState = JSON.parse(rawStorageState)
  } catch {
    throw publicError('INVALID_STORAGE_STATE', '账号登录状态无效，请重新扫码授权。')
  }
  storageState = sanitizeStorageStateForPlatform(platformKey, storageState)
  return {
    id: accountId,
    platformKey,
    platformLabel: VIEW_WORKS_PLATFORM_LABELS[platformKey],
    accountName,
    storageState,
  }
}

function storageDomainMatches(value, allowedSuffixes) {
  const domain = String(value || '').trim().toLowerCase().replace(/^\.+|\.+$/g, '')
  return Boolean(domain) && allowedSuffixes.some(
    suffix => domain === suffix || domain.endsWith(`.${suffix}`),
  )
}

function sanitizeStorageStateForPlatform(platformKey, storageState) {
  const normalizedPlatform = String(platformKey || '').trim().toLowerCase()
  const allowedSuffixes = VIEW_WORKS_COOKIE_DOMAIN_SUFFIXES[normalizedPlatform]
  if (!allowedSuffixes) {
    throw publicError('UNSUPPORTED_VIEW_WORKS_PLATFORM', '桌面版暂不支持查看该平台作品。')
  }
  validateStorageState(storageState)
  const cookies = storageState.cookies
    .filter(cookie => (
      cookie
      && typeof cookie === 'object'
      && !Array.isArray(cookie)
      && typeof cookie.name === 'string'
      && cookie.name.length > 0
      && cookie.name.length <= 1024
      && typeof cookie.value === 'string'
      && typeof cookie.path === 'string'
      && cookie.path.startsWith('/')
      && storageDomainMatches(cookie.domain, allowedSuffixes)
    ))
    .map(cookie => ({ ...cookie }))
  if (!cookies.length) {
    throw publicError('INVALID_STORAGE_STATE', '账号登录状态不属于当前平台，请重新扫码授权。')
  }
  const origins = storageState.origins
    .filter(origin => {
      if (!origin || typeof origin !== 'object' || Array.isArray(origin)) return false
      try {
        const parsed = new URL(String(origin.origin || ''))
        return ['http:', 'https:'].includes(parsed.protocol)
          && storageDomainMatches(parsed.hostname, allowedSuffixes)
      } catch {
        return false
      }
    })
    .map(origin => ({ ...origin }))
  return validateStorageState({ cookies, origins })
}

function buildViewWorksAgentPayload(account) {
  const platformKey = requireString(account?.platformKey, 'Publishing platform').toLowerCase()
  if (!VIEW_WORKS_PLATFORMS.has(platformKey)) {
    throw publicError('UNSUPPORTED_VIEW_WORKS_PLATFORM', '桌面版暂不支持查看该平台作品。')
  }
  const accountName = requireString(account?.accountName, 'Publish account name')
  if (accountName.length > 200) {
    throw publicError('INVALID_PUBLISH_ACCOUNT', '发布账号信息无效，请重新授权后重试。')
  }
  return {
    operation: 'view_publish_account_works',
    account_id: validatePublishAccountId(account?.id),
    platform_key: platformKey,
    account_name: accountName,
    storage_state: validateStorageState(account?.storageState),
  }
}

function validateHandoffPayload(payload, expected) {
  const sessionId = validateLoginSessionId(payload?.session_id)
  const platformKey = requireString(payload?.platform_key, 'Desktop handoff platform').toLowerCase()
  const handoffToken = requireString(payload?.handoff_token, 'Desktop handoff token')
  if (sessionId !== expected.sessionId || platformKey !== expected.platformKey) {
    throw publicError('DESKTOP_HANDOFF_MISMATCH', '桌面授权会话与当前扫码请求不一致。')
  }
  if (handoffToken.length < 32 || handoffToken.length > 256) {
    throw publicError('INVALID_HANDOFF_TOKEN', '桌面授权凭证无效，请重新发起授权。')
  }
  return { sessionId, platformKey, handoffToken }
}

function buildEmbeddedLoginAgentPayload(sessionId, platformKey) {
  const normalizedSessionId = validateLoginSessionId(sessionId)
  const normalizedPlatform = requireString(platformKey, 'Publishing platform').toLowerCase()
  if (!LOGIN_PLATFORMS.has(normalizedPlatform)) {
    throw publicError('UNSUPPORTED_LOGIN_PLATFORM', '桌面版暂不支持该发布平台。')
  }
  return {
    operation: 'login_publish_account_embedded',
    session_id: normalizedSessionId,
    platform_key: normalizedPlatform,
  }
}

function normalizeLoginEvent(raw, expected = null) {
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) {
    throw publicError('DESKTOP_LOGIN_EVENT_INVALID', '本机扫码助手返回了无效状态。')
  }
  const encoded = Buffer.from(JSON.stringify(raw), 'utf8')
  if (encoded.length > MAX_LOGIN_EVENT_BYTES) {
    throw publicError('DESKTOP_LOGIN_EVENT_TOO_LARGE', '本机扫码助手返回的二维码数据过大。')
  }
  const seq = Number(raw.seq)
  if (!Number.isSafeInteger(seq) || seq < 1) {
    throw publicError('DESKTOP_LOGIN_EVENT_INVALID', '本机扫码助手返回了无效状态序号。')
  }
  const status = String(raw.status || '').trim().toLowerCase()
  if (!LOGIN_EVENT_STATUSES.has(status)) {
    throw publicError('DESKTOP_LOGIN_EVENT_INVALID', '本机扫码助手返回了未知状态。')
  }
  const message = String(raw.message || '').trim()
  if (message.length > MAX_LOGIN_MESSAGE_CHARS) {
    throw publicError('DESKTOP_LOGIN_EVENT_INVALID', '本机扫码助手返回的状态说明过长。')
  }
  const code = String(raw.code || '').trim()
  if (code.length > 128 || (code && !/^[A-Za-z0-9_.:-]+$/.test(code))) {
    throw publicError('DESKTOP_LOGIN_EVENT_INVALID', '本机扫码助手返回了无效状态码。')
  }
  const hasQrImage = Object.prototype.hasOwnProperty.call(raw, 'qr_image_data_url')
  const qrImageDataUrl = hasQrImage ? String(raw.qr_image_data_url || '').trim() : ''
  if (Buffer.byteLength(qrImageDataUrl, 'utf8') > MAX_LOGIN_EVENT_BYTES) {
    throw publicError('DESKTOP_LOGIN_EVENT_TOO_LARGE', '本机扫码助手返回的二维码数据过大。')
  }
  if (qrImageDataUrl && !/^data:image\/(?:png|jpeg|webp);base64,[A-Za-z0-9+/=\s]+$/i.test(qrImageDataUrl)) {
    throw publicError('DESKTOP_LOGIN_EVENT_INVALID', '本机扫码助手返回的二维码格式无效。')
  }
  const browserVisibility = String(raw.browser_visibility || 'hidden').trim().toLowerCase()
  if (!['hidden', 'visible'].includes(browserVisibility)) {
    throw publicError('DESKTOP_LOGIN_EVENT_INVALID', '本机扫码助手返回的浏览器状态无效。')
  }
  const eventSessionId = String(raw.session_id || '').trim()
  const eventPlatformKey = String(raw.platform_key || '').trim().toLowerCase()
  if (expected) {
    if (
      eventSessionId !== String(expected.sessionId || '').trim()
      || eventPlatformKey !== String(expected.platformKey || '').trim().toLowerCase()
    ) {
      throw publicError('DESKTOP_LOGIN_EVENT_MISMATCH', '本机扫码助手返回了不属于当前请求的登录状态。')
    }
  }
  return {
    session_id: eventSessionId,
    platform_key: eventPlatformKey,
    seq,
    status,
    message,
    qr_image_data_url: qrImageDataUrl,
    browser_visibility: browserVisibility,
    can_reveal: Boolean(raw.can_reveal) && status === 'desktop_required' && browserVisibility === 'hidden',
    code,
    _hasQrImage: hasQrImage,
  }
}

function normalizeViewWorksEvent(raw, expected = null) {
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) {
    throw publicError('DESKTOP_VIEW_WORKS_EVENT_INVALID', '本机浏览器返回了无效的作品页状态。')
  }
  const status = String(raw.status || '').trim().toLowerCase()
  if (status !== 'opened') {
    throw publicError('DESKTOP_VIEW_WORKS_EVENT_INVALID', '本机浏览器返回了未知的作品页状态。')
  }
  const accountId = validatePublishAccountId(raw.account_id)
  const platformKey = requireString(raw.platform_key, 'Publishing platform').toLowerCase()
  if (!VIEW_WORKS_PLATFORMS.has(platformKey)) {
    throw publicError('DESKTOP_VIEW_WORKS_EVENT_INVALID', '本机浏览器返回了不受支持的平台。')
  }
  if (expected) {
    if (
      accountId !== String(expected.accountId || '').trim()
      || platformKey !== String(expected.platformKey || '').trim().toLowerCase()
    ) {
      throw publicError('DESKTOP_VIEW_WORKS_EVENT_MISMATCH', '本机浏览器返回了不属于当前账号的作品页状态。')
    }
  }
  return {
    status,
    account_id: accountId,
    platform_key: platformKey,
  }
}

function createHelperOutputParser(options = {}) {
  let pending = ''
  let ordinaryOutputBytes = 0
  let resultMarkerLine = ''
  let decoder = new StringDecoder('utf8')

  const processLine = (line) => {
    if (Buffer.byteLength(line, 'utf8') > MAX_HELPER_LINE_BYTES) {
      throw publicError('DESKTOP_HELPER_OUTPUT_LIMIT', '本机浏览器返回的数据异常。')
    }
    if (line.startsWith(LOGIN_EVENT_MARKER)) {
      let parsed
      try {
        parsed = JSON.parse(line.slice(LOGIN_EVENT_MARKER.length))
      } catch {
        throw publicError('DESKTOP_LOGIN_EVENT_INVALID', '本机扫码助手返回了无法解析的状态。')
      }
      const normalizedEvent = normalizeLoginEvent(parsed, options.expectedLogin)
      options.onLoginEvent?.(normalizedEvent)
      return
    }
    if (line.startsWith(VIEW_WORKS_EVENT_MARKER)) {
      let parsed
      try {
        parsed = JSON.parse(line.slice(VIEW_WORKS_EVENT_MARKER.length))
      } catch {
        throw publicError('DESKTOP_VIEW_WORKS_EVENT_INVALID', '本机浏览器返回了无法解析的作品页状态。')
      }
      const normalizedEvent = normalizeViewWorksEvent(parsed, options.expectedViewWorks)
      options.onViewWorksEvent?.(normalizedEvent)
      return
    }
    ordinaryOutputBytes += Buffer.byteLength(line, 'utf8') + 1
    if (ordinaryOutputBytes > MAX_HELPER_OUTPUT_BYTES) {
      throw publicError('DESKTOP_HELPER_OUTPUT_LIMIT', '本机浏览器返回的数据异常。')
    }
    if (line.startsWith(RESULT_MARKER)) resultMarkerLine = line
  }

  return {
    push(chunk) {
      if (Buffer.isBuffer(chunk)) {
        // Pipe chunks can split a multi-byte Chinese character. StringDecoder
        // holds incomplete trailing bytes until the next chunk instead of
        // corrupting the JSON with U+FFFD replacement characters.
        pending += decoder.write(chunk)
      } else {
        pending += decoder.end()
        decoder = new StringDecoder('utf8')
        pending += String(chunk || '')
      }
      if (Buffer.byteLength(pending, 'utf8') > MAX_HELPER_LINE_BYTES && !/[\r\n]/.test(pending)) {
        throw publicError('DESKTOP_HELPER_OUTPUT_LIMIT', '本机浏览器返回的数据异常。')
      }
      const lines = pending.split(/\r?\n/)
      pending = lines.pop() || ''
      for (const line of lines) processLine(line)
      if (Buffer.byteLength(pending, 'utf8') > MAX_HELPER_LINE_BYTES) {
        throw publicError('DESKTOP_HELPER_OUTPUT_LIMIT', '本机浏览器返回的数据异常。')
      }
    },
    finish() {
      pending += decoder.end()
      decoder = new StringDecoder('utf8')
      if (pending) processLine(pending)
      pending = ''
      return resultMarkerLine
    },
    getResultMarkerLine() {
      return resultMarkerLine
    },
  }
}

function createLoginSnapshot(sessionId, platformKey) {
  return {
    sessionId,
    platformKey,
    seq: 0,
    status: 'starting',
    message: '正在本机准备二维码，请稍候...',
    qr_image_data_url: '',
    browser_visibility: 'hidden',
    can_reveal: false,
    running: true,
    success: false,
    code: '',
  }
}

function cloneLoginSnapshot(snapshot) {
  return snapshot ? { ...snapshot } : null
}

function publishLoginSnapshot(sessionId, patch, options = {}) {
  const current = publishAccountLoginStates.get(sessionId)
  if (!current) return null
  const requestedSeq = Number(options.seq)
  const nextSeq = Number.isSafeInteger(requestedSeq) && requestedSeq > current.seq
    ? requestedSeq
    : current.seq + 1
  const next = {
    ...current,
    ...patch,
    seq: nextSeq,
  }
  next.running = !LOGIN_TERMINAL_STATUSES.has(next.status)
  next.success = next.status === 'success'
  publishAccountLoginStates.set(sessionId, next)
  const operation = activeLoginOperations.get(sessionId)
  try {
    operation?.onState?.(cloneLoginSnapshot(next))
  } catch {
    // UI notifications must never terminate the local login helper.
  }
  return cloneLoginSnapshot(next)
}

function applyHelperLoginEvent(sessionId, event) {
  const operation = activeLoginOperations.get(sessionId)
  const current = publishAccountLoginStates.get(sessionId)
  if (!operation || !current) return null
  const normalized = normalizeLoginEvent(event, {
    sessionId: operation.sessionId,
    platformKey: operation.platformKey,
  })
  if (normalized.seq <= operation.lastHelperSeq) return cloneLoginSnapshot(current)
  operation.lastHelperSeq = normalized.seq
  const status = normalized.status === 'success' ? 'finalizing' : normalized.status
  const patch = {
    status,
    message: normalized.message,
    browser_visibility: normalized.browser_visibility,
    can_reveal: normalized.can_reveal,
    code: normalized.code,
  }
  // The helper omits a repeated QR image; tolerate an empty legacy value too.
  // Keep the cache until an explicit terminal/visible status clears it so the
  // QR cannot flicker or disappear during countdown-only updates.
  if (normalized._hasQrImage && normalized.qr_image_data_url) {
    patch.qr_image_data_url = normalized.qr_image_data_url
  }
  if (['desktop_required', 'browser_visible', 'finalizing', 'failed', 'expired', 'cancelled'].includes(status)) {
    patch.qr_image_data_url = ''
  }
  return publishLoginSnapshot(sessionId, patch, { seq: Math.max(current.seq + 1, normalized.seq) })
}

function extensionFromUrl(url, fallback) {
  try {
    const parsed = new URL(url)
    const ext = path.extname(parsed.pathname)
    return ext || fallback
  } catch {
    return fallback
  }
}

async function cleanupStaleViewWorksTempDirs(options = {}) {
  const tempRoot = path.resolve(options.tempRoot || os.tmpdir())
  const nowMs = Number(options.nowMs ?? Date.now())
  const staleAgeMs = Number(options.staleAgeMs ?? VIEW_WORKS_STALE_TEMP_AGE_MS)
  let entries
  try {
    entries = await fsp.readdir(tempRoot, { withFileTypes: true })
  } catch {
    return 0
  }
  let removed = 0
  for (const entry of entries) {
    if (!entry.isDirectory() || !entry.name.startsWith(VIEW_WORKS_TEMP_PREFIX)) continue
    const candidate = path.resolve(tempRoot, entry.name)
    if (path.dirname(candidate) !== tempRoot) continue
    let stats
    try {
      stats = await fsp.stat(candidate)
    } catch {
      continue
    }
    if (!Number.isFinite(staleAgeMs) || staleAgeMs < 0 || nowMs - stats.mtimeMs < staleAgeMs) {
      continue
    }
    try {
      await fsp.rm(candidate, { recursive: true, force: true })
      removed += 1
    } catch {
      // Cleanup is best-effort; a currently running helper may still own files.
    }
  }
  return removed
}

function downloadFile(url, targetPath, sessionContext, redirectCount = 0) {
  return new Promise((resolve, reject) => {
    if (redirectCount > 5) {
      reject(new Error('Too many download redirects'))
      return
    }
    const parsed = new URL(url)
    const client = parsed.protocol === 'https:' ? https : http
    const req = client.get(
      parsed,
      {
        headers: sessionHeaders(url, sessionContext),
        rejectUnauthorized: process.env.KB_DESKTOP_ALLOW_INSECURE_TLS !== '1',
      },
      (res) => {
        if ([301, 302, 303, 307, 308].includes(res.statusCode || 0) && res.headers.location) {
          res.resume()
          const nextUrl = new URL(res.headers.location, url).toString()
          downloadFile(nextUrl, targetPath, sessionContext, redirectCount + 1).then(resolve, reject)
          return
        }
        if ((res.statusCode || 0) >= 300) {
          const chunks = []
          res.on('data', chunk => chunks.push(chunk))
          res.on('end', () => reject(new Error(Buffer.concat(chunks).toString('utf8') || `Download failed: HTTP ${res.statusCode}`)))
          return
        }
        const file = fs.createWriteStream(targetPath)
        res.pipe(file)
        file.on('finish', () => file.close(() => resolve(targetPath)))
        file.on('error', reject)
      },
    )
    req.on('error', reject)
  })
}

function resolvePython() {
  return process.env.KB_DESKTOP_PYTHON || (process.platform === 'win32' ? 'python' : 'python3')
}

function resolveAgentExecutablePath(options = {}) {
  const packaged = options.packaged ?? app.isPackaged
  const platform = options.platform || process.platform
  const resourcesPath = options.resourcesPath || process.resourcesPath
  if (packaged) {
    const suffix = platform === 'win32' ? '.exe' : ''
    return path.join(resourcesPath, 'publish_agent', `desktop_publish${suffix}`)
  }
  const suffix = platform === 'win32' ? '.exe' : ''
  const platformDirectory = platform === 'darwin' ? 'mac-arm64' : 'win-x64'
  return path.resolve(__dirname, '..', 'publish_agent', 'dist', platformDirectory, `desktop_publish${suffix}`)
}

function resolveAgentPath(options = {}) {
  const packaged = options.packaged ?? app.isPackaged
  const resourcesPath = options.resourcesPath || process.resourcesPath
  if (packaged) {
    return path.join(resourcesPath, 'publish_agent', 'desktop_publish.py')
  }
  return path.resolve(__dirname, '..', 'publish_agent', 'desktop_publish.py')
}

function resolveBackendLibsPath(options = {}) {
  const packaged = options.packaged ?? app.isPackaged
  const resourcesPath = options.resourcesPath || process.resourcesPath
  if (packaged) {
    return path.join(resourcesPath, 'backend', 'libs')
  }
  return path.resolve(__dirname, '..', '..', 'backend', 'libs')
}

function resolveDesktopRuntimeDir(options = {}) {
  const userDataPath = options.userDataPath || app.getPath('userData')
  return path.join(userDataPath, 'runtime')
}

function resolvePackagedBrowserRoot(options = {}) {
  const packaged = options.packaged ?? app.isPackaged
  if (!packaged) return ''
  const platform = options.platform || process.platform
  const resourcesPath = options.resourcesPath || process.resourcesPath
  if (platform === 'darwin') {
    return path.join(resourcesPath, 'playwright-browsers')
  }
  if (platform === 'win32') {
    const backendLibsPath = options.backendLibsPath || resolveBackendLibsPath({
      packaged,
      resourcesPath,
    })
    return path.join(backendLibsPath, 'social_upload', 'third_party', 'playwright')
  }
  return ''
}

function buildPythonUtf8Environment(baseEnvironment = process.env) {
  return {
    ...baseEnvironment,
    // Windows commonly inherits cp936 from the interactive user. The helper
    // protocol is UTF-8 JSON on every platform, including frozen Python apps.
    PYTHONIOENCODING: 'utf-8',
    PYTHONUTF8: '1',
  }
}

function resolveAgentLaunch(payloadPath, options = {}) {
  const packaged = options.packaged ?? app.isPackaged
  const platform = options.platform || process.platform
  const existsSync = options.existsSync || fs.existsSync
  const agentExecutablePath = resolveAgentExecutablePath({ ...options, packaged, platform })
  if (existsSync(agentExecutablePath)) {
    return { command: agentExecutablePath, args: [payloadPath], agentPath: agentExecutablePath }
  }
  if (packaged) {
    throw publicError(
      'DESKTOP_HELPER_MISSING',
      '桌面安装文件不完整，缺少本地发布助手，请重新下载安装桌面版。',
    )
  }
  const agentPath = resolveAgentPath({ ...options, packaged })
  return { command: resolvePython(), args: [agentPath, payloadPath], agentPath }
}

function terminateProcessTree(child, options = {}) {
  if (!child || child.killed) return
  const platform = options.platform || process.platform
  // Windows targets a PID directly, so never touch an already-exited leader
  // after the OS may have reused its PID. POSIX intentionally still targets
  // the detached process group because Chromium descendants may survive.
  if (platform === 'win32' && (child.exitCode != null || child.signalCode != null)) return
  const spawnProcess = options.spawn || spawn
  if (platform === 'win32' && child.pid) {
    const killer = spawnProcess('taskkill', ['/pid', String(child.pid), '/T', '/F'], {
      windowsHide: true,
      stdio: 'ignore',
    })
    killer.unref()
    return
  }
  if (!child.pid) {
    // A ChildProcess normally has both pid and kill(), but an early spawn or
    // close race can leave neither available. Once that leader has exited
    // there is also no detached POSIX process group we can address safely.
    if (child.exitCode != null || child.signalCode != null) return
    if (typeof child.kill === 'function') child.kill('SIGTERM')
    return
  }
  if (child.pid) {
    const killProcess = options.kill || process.kill.bind(process)
    const processGroupId = child.pid
    const signalProcessGroup = signal => {
      try {
        killProcess(-processGroupId, signal)
      } catch (error) {
        // The process group may already be gone. In particular, do not signal a
        // reused leader PID when the original PGID no longer exists.
        if (error?.code === 'ESRCH') return
        try {
          child.kill(signal)
        } catch (fallbackError) {
          if (fallbackError?.code !== 'ESRCH') throw fallbackError
        }
      }
    }
    signalProcessGroup('SIGTERM')
    const schedule = options.setTimeout || setTimeout
    const timer = schedule(() => {
      // Chromium can outlive its helper leader. Always target the original
      // detached PGID after the grace period, even when the leader has exited.
      signalProcessGroup('SIGKILL')
    }, options.graceMs ?? 3000)
    timer?.unref?.()
    return
  }
}

function runDesktopAgent(payloadPath, options = {}) {
  return new Promise((resolve, reject) => {
    const backendLibsPath = resolveBackendLibsPath()
    const desktopRuntimeDir = resolveDesktopRuntimeDir()
    fs.mkdirSync(desktopRuntimeDir, { recursive: true })
    const env = {
      ...buildPythonUtf8Environment(process.env),
      KB_DESKTOP_BACKEND_LIBS: backendLibsPath,
      KB_DESKTOP_RUNTIME_DIR: desktopRuntimeDir,
      PYTHONPATH: [backendLibsPath, process.env.PYTHONPATH || ''].filter(Boolean).join(path.delimiter),
    }
    if (app.isPackaged) {
      const browserRoot = resolvePackagedBrowserRoot({ backendLibsPath })
      if (!fs.existsSync(browserRoot)) {
        reject(publicError(
          'DESKTOP_BROWSER_RUNTIME_MISSING',
          '桌面安装文件不完整，缺少本地浏览器组件，请重新下载安装桌面版。',
        ))
        return
      }
      env.PLAYWRIGHT_BROWSERS_PATH = browserRoot
    }
    let launch
    try {
      launch = resolveAgentLaunch(payloadPath)
    } catch (error) {
      reject(error)
      return
    }
    const { command, args, agentPath } = launch
    const child = spawn(command, args, {
      env,
      cwd: path.dirname(agentPath),
      windowsHide: true,
      detached: process.platform !== 'win32',
    })
    const operationKey = String(options.operationKey || '').trim()
    const processState = { child, cancelled: false, operationKey, cancelTimer: null }
    activeAgentProcesses.add(processState)
    if (operationKey) activeLoginProcesses.set(operationKey, processState)
    // The helper can exit between a reveal-state check and the tiny stdin
    // command write. Consume that pipe race here; the child close path remains
    // authoritative and reports the login failure without crashing Electron.
    child.stdin?.on('error', () => undefined)
    let stderr = ''
    let settled = false
    let timeout = null
    let prepareTimeout = null
    const finish = (callback, value) => {
      if (settled) return
      settled = true
      clearTimeout(timeout)
      clearTimeout(prepareTimeout)
      clearTimeout(processState.cancelTimer)
      if (operationKey && activeLoginProcesses.get(operationKey) === processState) {
        activeLoginProcesses.delete(operationKey)
      }
      activeAgentProcesses.delete(processState)
      callback(value)
    }
    const armPrepareTimeout = () => {
      clearTimeout(prepareTimeout)
      const prepareTimeoutMs = Number(options.prepareTimeoutMs || 0)
      if (!Number.isFinite(prepareTimeoutMs) || prepareTimeoutMs <= 0) return
      prepareTimeout = setTimeout(() => {
        terminateProcessTree(child)
        const waitingForViewWorks = Boolean(options.expectedViewWorks)
        finish(
          reject,
          publicError(
            waitingForViewWorks ? 'DESKTOP_VIEW_WORKS_PREPARE_TIMEOUT' : 'DESKTOP_QR_PREPARE_TIMEOUT',
            waitingForViewWorks
              ? '本机作品页打开超时，请检查网络后重试。'
              : '本机二维码准备超时，本次授权已停止，请检查网络后重试。',
          ),
        )
      }, prepareTimeoutMs)
      prepareTimeout?.unref?.()
    }
    const outputParser = createHelperOutputParser({
      onLoginEvent: event => {
        if (event.status === 'starting') armPrepareTimeout()
        else clearTimeout(prepareTimeout)
        return options.onLoginEvent?.(event)
      },
      expectedLogin: options.expectedLogin,
      onViewWorksEvent: event => {
        clearTimeout(prepareTimeout)
        return options.onViewWorksEvent?.(event)
      },
      expectedViewWorks: options.expectedViewWorks,
    })
    timeout = setTimeout(() => {
      terminateProcessTree(child)
      finish(reject, publicError('DESKTOP_HELPER_TIMEOUT', '本机浏览器登录超时，请重新尝试。'))
    }, Number(options.timeoutMs || 0) || 30 * 60 * 1000)
    timeout?.unref?.()
    armPrepareTimeout()
    child.stdout.on('data', chunk => {
      try {
        outputParser.push(chunk)
      } catch (error) {
        terminateProcessTree(child)
        finish(reject, error)
      }
    })
    child.stderr.on('data', chunk => {
      stderr += chunk.toString('utf8')
      if (Buffer.byteLength(stderr, 'utf8') > MAX_HELPER_OUTPUT_BYTES) {
        stderr = stderr.slice(-MAX_HELPER_OUTPUT_BYTES)
      }
    })
    child.on('error', () => {
      finish(reject, publicError('DESKTOP_HELPER_LAUNCH_FAILED', '无法启动本机浏览器，请重新安装桌面版后重试。'))
    })
    child.on('close', code => {
      if (processState.cancelled) {
        finish(reject, publicError('DESKTOP_LOGIN_CANCELLED', '已取消本机浏览器登录。'))
        return
      }
      let markerLine = ''
      try {
        markerLine = outputParser.finish()
      } catch (error) {
        finish(reject, error)
        return
      }
      if (!markerLine) {
        finish(reject, publicError('DESKTOP_HELPER_FAILED', '本机浏览器操作失败，请关闭浏览器后重试。'))
        return
      }
      try {
        finish(resolve, JSON.parse(markerLine.slice(RESULT_MARKER.length)))
      } catch {
        finish(reject, publicError('DESKTOP_HELPER_INVALID_RESULT', '本机浏览器返回的数据无效。'))
      }
    })
  })
}

function validateStorageState(storageState) {
  if (!storageState || typeof storageState !== 'object' || Array.isArray(storageState)) {
    throw publicError('INVALID_STORAGE_STATE', '本机浏览器没有返回有效登录状态。')
  }
  if (!Array.isArray(storageState.cookies) || !storageState.cookies.length || !Array.isArray(storageState.origins)) {
    throw publicError('INVALID_STORAGE_STATE', '本机浏览器返回的登录状态不完整。')
  }
  if (storageState.cookies.length > 500 || storageState.origins.length > 200) {
    throw publicError('INVALID_STORAGE_STATE', '本机浏览器返回的登录状态条目过多。')
  }
  if (Buffer.byteLength(JSON.stringify(storageState), 'utf8') > MAX_STORAGE_STATE_BYTES) {
    throw publicError('STORAGE_STATE_TOO_LARGE', '本机浏览器返回的登录状态过大。')
  }
  return storageState
}

function getPublishAccountLoginState(sessionId) {
  const normalized = validateLoginSessionId(sessionId)
  return cloneLoginSnapshot(publishAccountLoginStates.get(normalized))
}

function ensureLoginOperationActive(operation) {
  if (operation?.cancelled) {
    throw publicError('DESKTOP_LOGIN_CANCELLED', '已取消本机扫码登录。')
  }
}

async function cleanupServerLoginSession(operation) {
  if (!operation || operation.serverCompleted || operation.serverCleanupStarted) return
  operation.serverCleanupStarted = true
  const cancelUrl = new URL(
    `/api/publish/accounts/login-session/${encodeURIComponent(operation.sessionId)}`,
    operation.apiBaseUrl,
  ).toString()
  try {
    await requestJson(cancelUrl, undefined, operation.sessionContext, { method: 'DELETE' })
  } catch {
    // The server may already have finalized or expired the session. Local
    // process cleanup must not be blocked by a best-effort remote cleanup.
  }
}

async function disposeLoginOperation(operation) {
  if (!operation || operation.disposed) return
  operation.disposed = true
  if (activeLoginOperations.get(operation.sessionId) === operation) {
    activeLoginOperations.delete(operation.sessionId)
  }
  if (operation.tempDir) {
    await fsp.rm(operation.tempDir, { recursive: true, force: true }).catch(() => undefined)
  }
  operation.finishOperation?.()
}

async function settlePublishAccountLogin(operation, helperPromise) {
  const { sessionId } = operation
  try {
    const helperResult = await helperPromise
    if (operation.cancelled) {
      throw publicError('DESKTOP_LOGIN_CANCELLED', '已取消本机扫码登录。')
    }
    if (helperResult?.status !== 'completed') {
      const helperStatus = String(helperResult?.status || '').trim().toLowerCase()
      const code = String(helperResult?.code || 'LOGIN_NOT_COMPLETED')
      const message = String(helperResult?.message || '登录未完成，请重新尝试。')
      if (helperStatus === 'cancelled') throw publicError('DESKTOP_LOGIN_CANCELLED', message)
      if (helperStatus === 'expired') throw publicError('DESKTOP_LOGIN_EXPIRED', message)
      throw publicError(code, message)
    }
    const storageState = validateStorageState(helperResult.storage_state)
    publishLoginSnapshot(sessionId, {
      status: 'finalizing',
      message: '本机扫码已完成，正在安全保存账号授权...',
      qr_image_data_url: '',
      can_reveal: false,
    })
    const completeUrl = new URL(
      `/api/publish/accounts/login-session/${encodeURIComponent(sessionId)}/desktop-complete`,
      operation.apiBaseUrl,
    ).toString()
    const response = await requestJson(
      completeUrl,
      { handoff_token: operation.handoffToken, storage_state: storageState },
      operation.sessionContext,
    )
    if (String(response?.status || '').trim().toLowerCase() !== 'success') {
      throw publicError('DESKTOP_LOGIN_SAVE_FAILED', String(response?.message || '账号授权保存失败，请重新扫码。'))
    }
    operation.serverCompleted = true
    publishLoginSnapshot(sessionId, {
      status: 'success',
      message: String(response?.message || '账号授权成功。'),
      qr_image_data_url: '',
      can_reveal: false,
      code: '',
    })
  } catch (error) {
    const cancelled = operation.cancelled || error?.code === 'DESKTOP_LOGIN_CANCELLED'
    const expired = error?.code === 'DESKTOP_LOGIN_EXPIRED'
    const status = cancelled ? 'cancelled' : (expired ? 'expired' : 'failed')
    const message = cancelled
      ? '已取消本机扫码登录。'
      : String(error?.message || (expired ? '二维码已过期，请重新发起授权。' : '本机扫码登录失败，请重试。'))
    publishLoginSnapshot(sessionId, {
      status,
      message,
      qr_image_data_url: '',
      can_reveal: false,
      code: cancelled ? 'DESKTOP_LOGIN_CANCELLED' : String(error?.code || 'DESKTOP_LOGIN_FAILED'),
    })
    await cleanupServerLoginSession(operation)
  } finally {
    // Keep the one-time token only for the lifetime of this main-process
    // operation. It is never serialized into renderer/helper state.
    operation.handoffToken = ''
    await disposeLoginOperation(operation)
  }
}

async function startPublishAccountLogin(payload) {
  const { sessionId, platformKey } = validateLoginPayload(payload)
  const existing = activeLoginOperations.get(sessionId)
  if (existing) return getPublishAccountLoginState(sessionId)
  if (activeLoginOperations.size > 0) {
    throw publicError('DESKTOP_LOGIN_BUSY', '已有账号正在本机扫码，请完成或取消后再试。')
  }
  const apiBaseUrl = requireString(payload?.apiBaseUrl, 'Server URL')
  const sessionContext = {
    origin: new URL(apiBaseUrl).origin,
    cookie: String(payload?.sessionCookie || '').trim(),
  }
  if (!sessionContext.cookie) {
    throw publicError('DESKTOP_AUTH_REQUIRED', '登录状态已失效，请重新登录桌面版。')
  }
  const snapshot = createLoginSnapshot(sessionId, platformKey)
  publishAccountLoginStates.set(sessionId, snapshot)
  const operation = {
    sessionId,
    platformKey,
    apiBaseUrl,
    sessionContext,
    handoffToken: '',
    lastHelperSeq: 0,
    cancelled: false,
    revealRequested: false,
    serverCleanupStarted: false,
    serverCompleted: false,
    disposed: false,
    tempDir: '',
    finishOperation: null,
    onState: typeof payload?.onState === 'function' ? payload.onState : null,
  }
  activeLoginOperations.set(sessionId, operation)
  try {
    operation.onState?.(cloneLoginSnapshot(snapshot))
  } catch {
    // Renderer notification failure cannot own the helper lifecycle.
  }
  try {
    operation.finishOperation = beginDesktopOperation('account_login')
    const handoffUrl = new URL(
      `/api/publish/accounts/login-session/${encodeURIComponent(sessionId)}/desktop-handoff`,
      apiBaseUrl,
    ).toString()
    const handoffResponse = await requestJson(handoffUrl, {}, sessionContext)
    const handoff = validateHandoffPayload(handoffResponse, { sessionId, platformKey })
    operation.handoffToken = handoff.handoffToken
    ensureLoginOperationActive(operation)

    operation.tempDir = await fsp.mkdtemp(path.join(os.tmpdir(), 'kb-ai-account-login-'))
    const helperPayloadPath = path.join(operation.tempDir, 'login-payload.json')
    await fsp.writeFile(
      helperPayloadPath,
      JSON.stringify(buildEmbeddedLoginAgentPayload(sessionId, platformKey)),
      'utf8',
    )
    ensureLoginOperationActive(operation)
    const helperPromise = runDesktopAgent(helperPayloadPath, {
      operationKey: sessionId,
      timeoutMs: LOGIN_TIMEOUT_MS,
      prepareTimeoutMs: LOGIN_PREPARE_TIMEOUT_MS,
      expectedLogin: { sessionId, platformKey },
      onLoginEvent: event => applyHelperLoginEvent(sessionId, event),
    })
    // Do not await the full scan. The renderer receives the initial snapshot
    // immediately and follows bounded state events/query calls.
    void settlePublishAccountLogin(operation, helperPromise)
    return getPublishAccountLoginState(sessionId)
  } catch (error) {
    const cancelled = operation.cancelled || error?.code === 'DESKTOP_LOGIN_CANCELLED'
    publishLoginSnapshot(sessionId, {
      status: cancelled ? 'cancelled' : 'failed',
      message: cancelled
        ? '已取消本机扫码登录。'
        : String(error?.message || '无法启动本机扫码，请重试。'),
      qr_image_data_url: '',
      can_reveal: false,
      code: cancelled ? 'DESKTOP_LOGIN_CANCELLED' : String(error?.code || 'DESKTOP_LOGIN_START_FAILED'),
    })
    await cleanupServerLoginSession(operation)
    operation.handoffToken = ''
    await disposeLoginOperation(operation)
    return getPublishAccountLoginState(sessionId)
  }
}

function writeLoginCommand(child, command) {
  if (!child?.stdin || child.stdin.destroyed || !child.stdin.writable) {
    throw publicError('DESKTOP_LOGIN_NOT_RUNNING', '本机扫码进程已经结束，请重新发起授权。')
  }
  const normalized = String(command || '').trim().toLowerCase()
  if (!['reveal', 'cancel'].includes(normalized)) {
    throw publicError('DESKTOP_LOGIN_COMMAND_INVALID', '本机扫码控制指令无效。')
  }
  child.stdin.write(`${JSON.stringify({ command: normalized })}\n`)
}

function writeRevealCommand(child) {
  writeLoginCommand(child, 'reveal')
}

function requestLoginProcessCancellation(processState, options = {}) {
  if (!processState) return
  processState.cancelled = true
  try {
    writeLoginCommand(processState.child, 'cancel')
  } catch {
    terminateProcessTree(processState.child)
    return
  }
  const schedule = options.setTimeout || setTimeout
  processState.cancelTimer = schedule(
    () => terminateProcessTree(processState.child),
    options.graceMs ?? LOGIN_GRACEFUL_CANCEL_MS,
  )
  processState.cancelTimer?.unref?.()
}

function revealPublishAccountLogin(sessionId) {
  const normalized = validateLoginSessionId(sessionId)
  const operation = activeLoginOperations.get(normalized)
  const current = publishAccountLoginStates.get(normalized)
  if (!operation || !current) {
    throw publicError('DESKTOP_LOGIN_NOT_RUNNING', '本机扫码进程已经结束，请重新发起授权。')
  }
  if (!current.can_reveal || current.browser_visibility === 'visible') {
    return cloneLoginSnapshot(current)
  }
  if (operation.revealRequested) return cloneLoginSnapshot(current)
  const processState = activeLoginProcesses.get(normalized)
  writeRevealCommand(processState?.child)
  operation.revealRequested = true
  return publishLoginSnapshot(normalized, {
    message: '正在本机打开验证窗口，请稍候...',
    can_reveal: false,
  })
}

function cancelPublishAccountLogin(sessionId) {
  const normalized = validateLoginSessionId(sessionId)
  const operation = activeLoginOperations.get(normalized)
  const current = publishAccountLoginStates.get(normalized)
  if (!operation) return { success: true, status: current?.status || 'idle' }
  if (current?.status === 'finalizing') {
    return { success: false, status: 'finalizing', message: '授权结果正在保存，当前不能取消。' }
  }
  operation.cancelled = true
  const processState = activeLoginProcesses.get(normalized)
  if (processState) {
    requestLoginProcessCancellation(processState)
  }
  publishLoginSnapshot(normalized, {
    status: 'cancelled',
    message: '已取消本机扫码登录。',
    qr_image_data_url: '',
    can_reveal: false,
    code: 'DESKTOP_LOGIN_CANCELLED',
  })
  void cleanupServerLoginSession(operation)
  return { success: true, status: 'cancelling' }
}

function cancelAllDesktopOperations() {
  for (const operation of activeLoginOperations.values()) {
    operation.cancelled = true
    publishLoginSnapshot(operation.sessionId, {
      status: 'cancelled',
      message: '桌面版已关闭，本机扫码已取消。',
      qr_image_data_url: '',
      can_reveal: false,
      code: 'DESKTOP_LOGIN_CANCELLED',
    })
    void cleanupServerLoginSession(operation)
  }
  for (const state of activeAgentProcesses) {
    if (state.operationKey) requestLoginProcessCancellation(state)
    else {
      state.cancelled = true
      terminateProcessTree(state.child)
    }
  }
}

async function viewPublishAccountWorks(payload) {
  const { accountId } = validateViewWorksPayload(payload)
  if (activeViewWorksAccountIds.has(accountId)) {
    return {
      success: true,
      code: 'DESKTOP_VIEW_WORKS_ALREADY_OPEN',
      message: '该账号作品页正在打开或已经打开。',
    }
  }
  const finishOperation = beginDesktopOperation('view_works')
  activeViewWorksAccountIds.add(accountId)
  let tempDir = ''
  let released = false
  const releaseResources = async () => {
    if (released) return
    released = true
    activeViewWorksAccountIds.delete(accountId)
    if (tempDir) await fsp.rm(tempDir, { recursive: true, force: true }).catch(() => undefined)
    finishOperation()
  }

  try {
    const apiBaseUrl = requireString(payload?.apiBaseUrl, 'Server URL')
    const sessionContext = {
      origin: new URL(apiBaseUrl).origin,
      cookie: String(payload?.sessionCookie || '').trim(),
    }
    if (!sessionContext.cookie) {
      throw publicError('DESKTOP_AUTH_REQUIRED', '登录状态已失效，请重新登录桌面版。')
    }

    const accountExportUrl = new URL('/api/publish/accounts/desktop-export', apiBaseUrl).toString()
    const accountExport = await requestJson(
      accountExportUrl,
      { account_ids: [accountId] },
      sessionContext,
      { maxResponseBytes: MAX_VIEW_WORKS_RESPONSE_BYTES },
    )
    const exportedAccounts = Array.isArray(accountExport?.accounts) ? accountExport.accounts : []
    if (exportedAccounts.length !== 1) {
      throw publicError('PUBLISH_ACCOUNT_NOT_FOUND', '发布账号不存在、已失效或需要重新授权。')
    }
    const account = validateExportedViewAccount(exportedAccounts[0], accountId)

    tempDir = await fsp.mkdtemp(path.join(os.tmpdir(), 'kb-ai-view-works-'))
    const helperPayloadPath = path.join(tempDir, 'view-works-payload.json')
    await fsp.writeFile(
      helperPayloadPath,
      JSON.stringify(buildViewWorksAgentPayload(account)),
      { encoding: 'utf8', mode: 0o600 },
    )

    let openedEvent = null
    let resolveOpened
    const openedPromise = new Promise(resolve => {
      resolveOpened = resolve
    })
    const helperPromise = runDesktopAgent(helperPayloadPath, {
      timeoutMs: VIEW_WORKS_TIMEOUT_MS,
      prepareTimeoutMs: VIEW_WORKS_PREPARE_TIMEOUT_MS,
      expectedViewWorks: {
        accountId: account.id,
        platformKey: account.platformKey,
      },
      onViewWorksEvent: event => {
        if (openedEvent) return
        openedEvent = event
        void fsp.unlink(helperPayloadPath).catch(() => undefined)
        resolveOpened(event)
      },
    })
    void helperPromise.then(releaseResources, releaseResources)

    const terminalBeforeOpen = helperPromise.then(result => {
      if (openedEvent) return openedEvent
      const code = String(result?.code || 'DESKTOP_VIEW_WORKS_FAILED')
      const message = String(result?.message || '本机浏览器未能打开作品页，请重试。')
      throw publicError(code, message)
    })
    const handledTerminalBeforeOpen = terminalBeforeOpen.catch(error => {
      if (openedEvent) return openedEvent
      throw error
    })
    await Promise.race([openedPromise, handledTerminalBeforeOpen])
    return {
      success: true,
      message: `已在本机浏览器打开${account.platformLabel}作品页。`,
    }
  } catch (error) {
    await releaseResources()
    throw error
  }
}

async function publishVideo(payload) {
  const finishOperation = beginDesktopOperation('publish_video')
  let tempDir = ''

  try {
    const apiBaseUrl = requireString(payload?.apiBaseUrl, 'Server URL')
    const sessionContext = {
      origin: new URL(apiBaseUrl).origin,
      cookie: String(payload?.sessionCookie || '').trim(),
    }
    const prepared = payload?.prepared || {}
    const request = payload?.request || {}
    tempDir = await fsp.mkdtemp(path.join(os.tmpdir(), 'kb-ai-publish-'))
    const videoUrl = resolveUrl(apiBaseUrl, prepared.video_url)
    const videoPath = path.join(tempDir, `video${extensionFromUrl(videoUrl, '.mp4')}`)
    await downloadFile(videoUrl, videoPath, sessionContext)

    let coverPath = ''
    if (prepared.cover_url) {
      const coverUrl = resolveUrl(apiBaseUrl, prepared.cover_url)
      coverPath = path.join(tempDir, `cover${extensionFromUrl(coverUrl, '.jpg')}`)
      await downloadFile(coverUrl, coverPath, sessionContext)
    }

    const accountExportUrl = new URL('/api/publish/accounts/desktop-export', apiBaseUrl).toString()
    const requestedAccountIds = Array.isArray(request.account_ids) ? request.account_ids : []
    const accountExport = await requestJson(
      accountExportUrl,
      { account_ids: requestedAccountIds },
      sessionContext,
      {
        maxResponseBytes: Math.min(
          MAX_SERVER_JSON_BYTES,
          MAX_VIEW_WORKS_RESPONSE_BYTES + (requestedAccountIds.length * MAX_STORAGE_STATE_BYTES),
        ),
      },
    )
    const accounts = Array.isArray(accountExport.accounts) ? accountExport.accounts : []
    if (!accounts.length) {
      throw new Error('No verified publish account sessions are available. Please bind and validate a publish account first.')
    }

    const agentPayloadPath = path.join(tempDir, 'publish-payload.json')
    await fsp.writeFile(
      agentPayloadPath,
      JSON.stringify(
        {
          video_path: videoPath,
          cover_path: coverPath,
          title: request.title || '',
          tags: request.tags || [],
          publish_at: request.publish_at || null,
          declaration_type: request.declaration_type || null,
          accounts,
        },
        null,
        2,
      ),
      'utf8',
    )

    const result = await runDesktopAgent(agentPayloadPath)
    if (result?.status !== 'completed') {
      throw publicError('DESKTOP_PUBLISH_FAILED', '桌面发布助手执行失败，请重试。')
    }
    if (
      result.updated_storage_states
      && typeof result.updated_storage_states === 'object'
      && Object.keys(result.updated_storage_states).length > 0
    ) {
      const syncUrl = new URL('/api/publish/accounts/desktop-sync-states', apiBaseUrl).toString()
      await requestJson(
        syncUrl,
        { states: result.updated_storage_states },
        sessionContext,
      ).catch(() => undefined)
    }
    return { results: result.results || {} }
  } finally {
    if (tempDir) await fsp.rm(tempDir, { recursive: true, force: true }).catch(() => undefined)
    finishOperation()
  }
}

module.exports = {
  cancelAllDesktopOperations,
  cancelPublishAccountLogin,
  cleanupStaleViewWorksTempDirs,
  getDesktopOperationState,
  getPublishAccountLoginState,
  publishVideo,
  releaseUpdateInstallReservation,
  revealPublishAccountLogin,
  reserveUpdateInstall,
  setUpdatePolicyBlock,
  startPublishAccountLogin,
  viewPublishAccountWorks,
  __test: {
    LOGIN_HANDOFF_TTL_MS,
    LOGIN_PREPARE_TIMEOUT_MS,
    LOGIN_TIMEOUT_MS,
    MAX_SERVER_JSON_BYTES,
    MAX_VIEW_WORKS_RESPONSE_BYTES,
    VIEW_WORKS_PREPARE_TIMEOUT_MS,
    VIEW_WORKS_STALE_TEMP_AGE_MS,
    activeAgentProcesses,
    activeDesktopOperations,
    activeLoginOperations,
    activeLoginProcesses,
    activeViewWorksAccountIds,
    applyHelperLoginEvent,
    beginDesktopOperation,
    buildPythonUtf8Environment,
    buildEmbeddedLoginAgentPayload,
    buildViewWorksAgentPayload,
    createHelperOutputParser,
    createLoginSnapshot,
    ensureLoginOperationActive,
    normalizeLoginEvent,
    normalizeViewWorksEvent,
    publishAccountLoginStates,
    requestJson,
    requestLoginProcessCancellation,
    resolveAgentExecutablePath,
    resolveAgentLaunch,
    resolveDesktopRuntimeDir,
    resolvePackagedBrowserRoot,
    resolvePython,
    sanitizeStorageStateForPlatform,
    terminateProcessTree,
    validateHandoffPayload,
    validateLoginPayload,
    validateExportedViewAccount,
    validateStorageState,
    validateViewWorksPayload,
    writeLoginCommand,
    writeRevealCommand,
  },
}
