const fs = require('fs')
const path = require('path')

const DEFAULT_REMOTE_URL = 'http://127.0.0.1:8777'
const SERVER_CONFIG_FILENAME = 'server-config.json'
const MAX_SERVER_URL_LENGTH = 512
const MAX_RECENT_URLS = 5
const DEFAULT_PROBE_TIMEOUT_MS = 5000

function normalizeServerUrl(rawValue) {
  const trimmed = String(rawValue || '').trim()
  if (!trimmed) {
    throw new Error('请输入口播系统服务器地址，例如 http://服务器IP:8777 或 http://127.0.0.1:8777。')
  }
  if (trimmed.length > MAX_SERVER_URL_LENGTH) {
    throw new Error('服务器地址过长，请检查后重新输入。')
  }
  if (/^[a-zA-Z][a-zA-Z0-9+.-]*:(?!\d+(?:[/?#]|$))/.test(trimmed) && !/^https?:\/\//i.test(trimmed)) {
    throw new Error('仅支持 http:// 或 https:// 开头的服务器地址。')
  }
  const candidate = /^https?:\/\//i.test(trimmed)
    ? trimmed
    : `http://${trimmed}`
  let parsed
  try {
    parsed = new URL(candidate)
  } catch {
    throw new Error('服务器地址格式不正确，请填写如 http://服务器IP:8777 或 http://127.0.0.1:8777。')
  }
  if (!['http:', 'https:'].includes(parsed.protocol)) {
    throw new Error('仅支持 http:// 或 https:// 开头的服务器地址。')
  }
  if (parsed.username || parsed.password) {
    throw new Error('服务器地址中请勿包含账号或密码。')
  }
  if (!parsed.hostname) {
    throw new Error('服务器地址缺少主机名或 IP。')
  }
  return parsed.origin
}

function getServerConfigPath(userDataDir) {
  const root = String(userDataDir || '').trim()
  return root ? path.join(root, SERVER_CONFIG_FILENAME) : ''
}

function readSavedServerConfig(userDataDir) {
  const target = getServerConfigPath(userDataDir)
  if (!target || !fs.existsSync(target)) return null
  try {
    const parsed = JSON.parse(fs.readFileSync(target, 'utf8'))
    if (!parsed || typeof parsed !== 'object') return null
    const remoteUrl = parsed.remoteUrl ? normalizeServerUrl(parsed.remoteUrl) : ''
    const recentUrls = []
    for (const item of Array.isArray(parsed.recentUrls) ? parsed.recentUrls : []) {
      try {
        const normalized = normalizeServerUrl(item)
        if (!recentUrls.includes(normalized)) recentUrls.push(normalized)
      } catch {
        // Ignore stale or invalid history entry.
      }
      if (recentUrls.length >= MAX_RECENT_URLS) break
    }
    if (remoteUrl && !recentUrls.includes(remoteUrl)) {
      recentUrls.unshift(remoteUrl)
      if (recentUrls.length > MAX_RECENT_URLS) recentUrls.length = MAX_RECENT_URLS
    }
    if (!remoteUrl) return null
    return {
      remoteUrl,
      recentUrls,
      updatedAt: String(parsed.updatedAt || ''),
    }
  } catch {
    return null
  }
}

function writeSavedServerConfig(userDataDir, rawUrl) {
  const remoteUrl = normalizeServerUrl(rawUrl)
  const target = getServerConfigPath(userDataDir)
  if (!target) {
    throw new Error('无法定位本地桌面配置目录。')
  }
  const existing = readSavedServerConfig(userDataDir)
  const recentUrls = [
    remoteUrl,
    ...((existing?.recentUrls || []).filter(item => item !== remoteUrl)),
  ].slice(0, MAX_RECENT_URLS)
  const payload = {
    remoteUrl,
    recentUrls,
    updatedAt: new Date().toISOString(),
  }
  fs.mkdirSync(path.dirname(target), { recursive: true })
  const temp = `${target}.${process.pid}.tmp`
  fs.writeFileSync(temp, `${JSON.stringify(payload, null, 2)}\n`, 'utf8')
  fs.renameSync(temp, target)
  return payload
}

function clearSavedServerConfig(userDataDir) {
  const target = getServerConfigPath(userDataDir)
  if (target && fs.existsSync(target)) {
    fs.rmSync(target, { force: true })
  }
}

function resolveEffectiveRemoteUrl(options = {}) {
  const env = options.env || process.env
  const userDataDir = options.userDataDir || ''
  const saved = readSavedServerConfig(userDataDir)
  const recentUrls = saved?.recentUrls || []
  const envUrlRaw = String(env.KB_DESKTOP_REMOTE_URL || '').trim()
  if (envUrlRaw) {
    try {
      return {
        url: normalizeServerUrl(envUrlRaw),
        source: 'env',
        lockedByEnv: true,
        hasSavedConfig: Boolean(saved?.remoteUrl),
        recentUrls,
      }
    } catch {
      // Fall through to saved/default if env var is malformed.
    }
  }
  if (saved?.remoteUrl) {
    return {
      url: saved.remoteUrl,
      source: 'saved',
      lockedByEnv: false,
      hasSavedConfig: true,
      recentUrls,
    }
  }
  return {
    url: DEFAULT_REMOTE_URL,
    source: 'default',
    lockedByEnv: false,
    hasSavedConfig: false,
    recentUrls,
  }
}

async function probeServerHealth(rawUrl, options = {}) {
  let normalizedUrl
  try {
    normalizedUrl = normalizeServerUrl(rawUrl)
  } catch (error) {
    return {
      ok: false,
      url: '',
      message: String(error?.message || '服务器地址格式不正确。'),
    }
  }

  const fetchImpl = options.fetchImpl || globalThis.fetch
  if (typeof fetchImpl !== 'function') {
    return {
      ok: false,
      url: normalizedUrl,
      message: '当前运行环境不支持网络连通性探测。',
    }
  }

  const timeoutMs = Number.isFinite(options.timeoutMs) && options.timeoutMs > 0
    ? Number(options.timeoutMs)
    : DEFAULT_PROBE_TIMEOUT_MS

  for (const probePath of ['/health', '/api/branding']) {
    const controller = new AbortController()
    const timer = setTimeout(() => controller.abort(), timeoutMs)
    timer?.unref?.()
    try {
      const response = await fetchImpl(new URL(probePath, normalizedUrl), {
        method: 'GET',
        headers: { Accept: 'application/json, text/plain, */*' },
        cache: 'no-store',
        signal: controller.signal,
      })
      if (response && response.ok) {
        return {
          ok: true,
          url: normalizedUrl,
          status: Number(response.status || 200),
          message: '服务器连接正常',
        }
      }
      if (response && response.status !== 404) {
        return {
          ok: false,
          url: normalizedUrl,
          status: Number(response.status || 0),
          message: `服务器已响应但状态异常（HTTP ${response.status}），请确认该地址是否为口播系统工作台端口（默认 8777）。`,
        }
      }
    } catch (error) {
      const aborted = error?.name === 'AbortError'
      return {
        ok: false,
        url: normalizedUrl,
        message: aborted
          ? `连接 ${normalizedUrl} 超时，请确认服务器已启动且安全组/防火墙已放行该端口。`
          : `无法连接到 ${normalizedUrl}，请确认 IP 与端口（默认 8777）是否正确、服务是否正在运行。`,
      }
    } finally {
      clearTimeout(timer)
    }
  }

  return {
    ok: false,
    url: normalizedUrl,
    message: `未在 ${normalizedUrl} 检测到口播系统接口，请确认端口号是否正确（默认 8777，AutoDL 默认 6006）。`,
  }
}

module.exports = {
  DEFAULT_REMOTE_URL,
  SERVER_CONFIG_FILENAME,
  clearSavedServerConfig,
  getServerConfigPath,
  normalizeServerUrl,
  probeServerHealth,
  readSavedServerConfig,
  resolveEffectiveRemoteUrl,
  writeSavedServerConfig,
}
