const fs = require('fs')
const fsp = fs.promises
const path = require('path')
const crypto = require('crypto')
const {
  DETACHED_PUBLISHER_SENTINEL,
  STABLE_CHANNEL,
  UPDATE_PUBLIC_KEYS,
  verifyInstallerFile,
  verifySignedUpdateManifest,
} = require('./updateIntegrity')

const DEFAULT_CHECK_INTERVAL_MS = 6 * 60 * 60 * 1000
const DEFAULT_START_DELAY_MIN_MS = 30 * 1000
const DEFAULT_START_DELAY_MAX_MS = 120 * 1000
const DEFAULT_POLICY_TIMEOUT_MS = 15 * 1000
const MAX_LOG_BYTES = 2 * 1024 * 1024

function nowIso() {
  return new Date().toISOString()
}

function publicMessage(error) {
  const value = String(error?.message || error || '').trim()
  if (!value) return '检查桌面更新失败，请稍后重试。'
  return value.length > 500 ? `${value.slice(0, 500)}…` : value
}

function releaseNotesFrom(info) {
  const notes = info?.releaseNotes
  if (Array.isArray(notes)) {
    return notes.map(item => String(item?.note || item || '').trim()).filter(Boolean).join('\n')
  }
  return String(notes || '').trim()
}

function numericEnv(name, fallback) {
  const parsed = Number(process.env[name])
  return Number.isFinite(parsed) && parsed >= 0 ? parsed : fallback
}

function isVersionNewer(candidate, current) {
  const parse = value => String(value || '').split(/[+-]/, 1)[0].split('.').map(part => Number(part) || 0)
  const left = parse(candidate)
  const right = parse(current)
  for (let index = 0; index < Math.max(left.length, right.length, 3); index += 1) {
    const delta = (left[index] || 0) - (right[index] || 0)
    if (delta !== 0) return delta > 0
  }
  return false
}

function releaseTargetForRuntime(platform, architecture) {
  const normalizedPlatform = String(platform || '').trim().toLowerCase()
  if (normalizedPlatform === 'darwin') {
    return { platform: 'macos', architecture: 'arm64' }
  }
  return {
    platform: 'windows',
    architecture: 'x64',
  }
}

class DesktopUpdateService {
  constructor(options) {
    this.app = options.app
    this.updater = options.updater
    this.getWindows = options.getWindows
    this.reserveUpdateInstall = options.reserveUpdateInstall
    this.releaseUpdateInstallReservation = options.releaseUpdateInstallReservation
    this.setUpdatePolicyBlock = options.setUpdatePolicyBlock || (() => undefined)
    this.policyBaseUrl = String(options.policyBaseUrl || '').trim()
    this.fetch = options.fetch || globalThis.fetch
    this.platform = options.platform || process.platform
    this.architecture = options.architecture || process.arch
    this.releaseTarget = releaseTargetForRuntime(this.platform, this.architecture)
    this.updateMode = this.platform === 'win32'
      ? 'native-auto-update'
      : (this.platform === 'darwin' ? 'manual-download' : 'unsupported')
    this.random = options.random || Math.random
    this.setTimeout = options.setTimeout || setTimeout
    this.setInterval = options.setInterval || setInterval
    this.clearTimeout = options.clearTimeout || clearTimeout
    this.clearInterval = options.clearInterval || clearInterval
    this.fetchSetTimeout = options.fetchSetTimeout || setTimeout
    this.fetchClearTimeout = options.fetchClearTimeout || clearTimeout
    this.publicKeys = options.publicKeys || UPDATE_PUBLIC_KEYS
    this.verifySignedUpdateManifest = options.verifySignedUpdateManifest || verifySignedUpdateManifest
    this.verifyInstallerFile = options.verifyInstallerFile || verifyInstallerFile
    this.started = false
    this.startTimer = null
    this.intervalTimer = null
    this.checkPromise = null
    this.downloadPromise = null
    this.installPromise = null
    this.policyPromise = null
    this.policy = null
    this.manifestVersionMismatch = false
    this.manifestIntegrityError = null
    this.verifiedManifest = null
    this.downloadedInstallerPath = ''
    this.logWrite = Promise.resolve()
    this.installationId = this._installationId()
    const currentVersion = String(this.app?.getVersion?.() || '')
    const persisted = this._readPersistedState(currentVersion)
    this.state = {
      enabled: false,
      updateMode: this.updateMode,
      status: 'idle',
      currentVersion,
      availableVersion: String(persisted?.policy?.targetDesktopVersion || ''),
      downloadedVersion: '',
      releaseNotes: '',
      progress: null,
      lastCheckedAt: String(persisted?.lastCheckedAt || ''),
      error: '',
      installDeferredReason: persisted?.wasDownloaded
        ? '已下载的更新将在联网后重新校验，再继续安装。'
        : '',
      policy: persisted?.policy || null,
    }
  }

  getState() {
    return JSON.parse(JSON.stringify(this.state))
  }

  getInstallationId() {
    return this.installationId
  }

  getUpdateMode() {
    return this.updateMode
  }

  supportsNativeAutoUpdate() {
    return this.updateMode === 'native-auto-update'
  }

  setPolicyBaseUrl(url) {
    this.policyBaseUrl = String(url || '').trim()
    this._configureUpdaterFeed()
  }

  _configureUpdaterFeed() {
    if (!this.policyBaseUrl || !this.supportsNativeAutoUpdate()) return
    if (typeof this.updater?.setFeedURL !== 'function') return
    try {
      const feedUrl = new URL('/downloads/desktop/windows/update/', this.policyBaseUrl).toString()
      this.updater.setFeedURL({ provider: 'generic', url: feedUrl })
    } catch {
      // Ignore malformed base URL; _refreshPolicy reports a clear user-facing error.
    }
  }

  getUpdateCodeSignatureVerifier(authenticodeFallback = null) {
    return async (publisherNames, installerPath) => {
      const names = Array.isArray(publisherNames) ? publisherNames : []
      if (names.length !== 1 || names[0] !== DETACHED_PUBLISHER_SENTINEL) {
        if (typeof authenticodeFallback === 'function') {
          return authenticodeFallback(names, installerPath)
        }
        this._log('download-integrity-failed', { code: 'UPDATE_PUBLISHER_SENTINEL_MISMATCH' })
        return 'detached update publisher sentinel mismatch'
      }
      try {
        await this.verifyInstallerFile(installerPath, this.verifiedManifest, { allowTemporaryFilename: true })
        this._log('download-integrity-verified', {
          version: String(this.verifiedManifest?.version || ''),
          stage: 'electron-updater-callback',
        })
        return null
      } catch (error) {
        const code = String(error?.code || 'UPDATE_FILE_VERIFICATION_FAILED')
        this._log('download-integrity-failed', { code, stage: 'electron-updater-callback' })
        return `detached update integrity verification failed (${code})`
      }
    }
  }

  _updateState(patch) {
    this.state = { ...this.state, ...patch }
    this._persistState()
    for (const win of this.getWindows?.() || []) {
      if (!win?.isDestroyed?.()) win.webContents?.send?.('kb:updateState', this.getState())
    }
  }

  _userDataPath(filename) {
    try {
      return path.join(this.app.getPath('userData'), filename)
    } catch {
      return ''
    }
  }

  _installationId() {
    const target = this._userDataPath('desktop-installation-id')
    if (!target) return crypto.randomUUID()
    try {
      const current = String(fs.readFileSync(target, 'utf8') || '').trim()
      if (current) return current
    } catch {
      // Create the stable random identifier below.
    }
    const created = crypto.randomUUID()
    try {
      fs.mkdirSync(path.dirname(target), { recursive: true })
      fs.writeFileSync(target, created, { encoding: 'utf8', flag: 'wx' })
      return created
    } catch {
      try {
        return String(fs.readFileSync(target, 'utf8') || '').trim() || created
      } catch {
        return created
      }
    }
  }

  _readPersistedState(currentVersion) {
    const target = this._userDataPath('desktop-update-state.json')
    if (!target) return null
    try {
      const candidates = [target, `${target}.tmp`, `${target}.bak`]
        .map(candidate => {
          try {
            const parsed = JSON.parse(fs.readFileSync(candidate, 'utf8'))
            const savedAt = Date.parse(String(parsed?.savedAt || ''))
            const modifiedAt = fs.statSync(candidate).mtimeMs
            return {
              parsed,
              timestamp: Number.isFinite(savedAt) ? savedAt : modifiedAt,
            }
          } catch {
            return null
          }
        })
        .filter(Boolean)
        .sort((left, right) => right.timestamp - left.timestamp)
      const parsed = candidates[0]?.parsed
      if (!parsed) return null
      const policy = parsed?.policy
      const targetVersion = String(policy?.targetDesktopVersion || '')
      if (!policy?.required || !targetVersion || !isVersionNewer(targetVersion, currentVersion)) {
        return null
      }
      return {
        policy,
        lastCheckedAt: String(parsed?.lastCheckedAt || ''),
        wasDownloaded: parsed?.status === 'downloaded' && parsed?.downloadedVersion === targetVersion,
      }
    } catch {
      return null
    }
  }

  _publicPolicy(policy) {
    if (!policy || typeof policy !== 'object') return null
    return {
      available: Boolean(policy.available),
      desktopUpdateAvailable: Boolean(policy.desktop_update_available),
      reason: String(policy.reason || ''),
      configuredPolicy: String(policy.configured_policy || 'optional'),
      effectivePolicy: String(policy.effective_policy || 'optional'),
      required: Boolean(policy.required),
      forceDue: Boolean(policy.force_due),
      forceAfter: String(policy.force_after || ''),
      forceScope: String(policy.force_scope || 'local_features'),
      belowMinimum: Boolean(policy.below_minimum),
      stagingPercentage: Number(policy.staging_percentage || 0),
      stagingEligible: Boolean(policy.staging_eligible),
      targetDesktopVersion: String(policy.target_desktop_version || ''),
    }
  }

  async _refreshPolicy() {
    if (!this.policyBaseUrl || typeof this.fetch !== 'function') {
      throw new Error('桌面更新策略服务尚未配置。')
    }
    if (this.policyPromise) return this.policyPromise
    this.policyPromise = (async () => {
      const endpoint = new URL('/api/releases/policy', this.policyBaseUrl)
      endpoint.searchParams.set('desktop_version', this.state.currentVersion)
      endpoint.searchParams.set('installation_id', this.installationId)
      endpoint.searchParams.set('channel', 'stable')
      endpoint.searchParams.set('platform', this.releaseTarget.platform)
      endpoint.searchParams.set('architecture', this.releaseTarget.architecture)
      const controller = new AbortController()
      const timeoutMs = numericEnv('KB_DESKTOP_UPDATE_POLICY_TIMEOUT_MS', DEFAULT_POLICY_TIMEOUT_MS)
      const timeout = this.fetchSetTimeout(() => controller.abort(), timeoutMs)
      timeout?.unref?.()
      let response
      try {
        response = await this.fetch(endpoint, {
          method: 'GET',
          headers: { Accept: 'application/json' },
          cache: 'no-store',
          signal: controller.signal,
        })
      } finally {
        this.fetchClearTimeout(timeout)
      }
      if (!response?.ok) throw new Error(`桌面更新策略检查失败（HTTP ${response?.status || 0}）。`)
      const policy = await response.json()
      this.policy = policy && typeof policy === 'object' ? policy : null
      const publicPolicy = this._publicPolicy(this.policy)
      this.setUpdatePolicyBlock({
        required: Boolean(publicPolicy?.required),
        scope: String(publicPolicy?.forceScope || ''),
        targetVersion: String(publicPolicy?.targetDesktopVersion || ''),
      })
      this._updateState({ policy: publicPolicy })
      this._log('policy', publicPolicy || {})
      return this.policy
    })().finally(() => {
      this.policyPromise = null
    })
    return this.policyPromise
  }

  _persistState() {
    const target = this._userDataPath('desktop-update-state.json')
    if (!target) return
    const payload = JSON.stringify({ ...this.state, savedAt: nowIso() }, null, 2)
    this.logWrite = this.logWrite
      .then(async () => {
        await fsp.mkdir(path.dirname(target), { recursive: true })
        const temp = `${target}.tmp`
        const backup = `${target}.bak`
        const handle = await fsp.open(temp, 'w')
        try {
          await handle.writeFile(payload, 'utf8')
          await handle.sync()
        } finally {
          await handle.close()
        }
        await fsp.rm(backup, { force: true })
        try {
          await fsp.rename(target, backup)
        } catch (error) {
          if (error?.code !== 'ENOENT') throw error
        }
        try {
          await fsp.rename(temp, target)
        } catch (error) {
          try {
            await fsp.rename(backup, target)
          } catch {
            // Startup recovery also reads the backup and temp candidates.
          }
          throw error
        }
        await fsp.rm(backup, { force: true })
      })
      .catch(() => undefined)
  }

  _log(event, details = {}) {
    const target = this._userDataPath(path.join('logs', 'desktop-updater.log'))
    if (!target) return
    const line = `${JSON.stringify({ at: nowIso(), event, ...details })}\n`
    this.logWrite = this.logWrite
      .then(async () => {
        await fsp.mkdir(path.dirname(target), { recursive: true })
        try {
          const stat = await fsp.stat(target)
          if (stat.size > MAX_LOG_BYTES) {
            await fsp.rename(target, `${target}.1`).catch(() => undefined)
          }
        } catch {
          // The log is created by appendFile below.
        }
        await fsp.appendFile(target, line, 'utf8')
      })
      .catch(() => undefined)
  }

  _attachEvents() {
    this.updater.on('checking-for-update', () => {
      this._updateState({ status: 'checking', error: '', installDeferredReason: '' })
      this._log('checking')
    })
    this.updater.on('update-available', info => {
      const availableVersion = String(info?.version || '')
      const policyTarget = String(this.policy?.target_desktop_version || '')
      if (!this.policy?.desktop_update_available || !policyTarget || availableVersion !== policyTarget) {
        this.manifestVersionMismatch = true
        this.manifestIntegrityError = null
        this.verifiedManifest = null
        this.downloadedInstallerPath = ''
        const message = policyTarget
          ? `更新清单版本 ${availableVersion || '未知'} 与已批准版本 ${policyTarget} 不一致。`
          : '更新清单存在版本，但当前客户端不在批准下发范围内。'
        this._updateState({ status: 'error', availableVersion: '', error: message })
        this._log('manifest-policy-mismatch', { availableVersion, policyTarget })
        return
      }
      this.manifestVersionMismatch = false
      try {
        this.verifiedManifest = this.verifySignedUpdateManifest(info, {
          expectedVersion: policyTarget,
          expectedChannel: STABLE_CHANNEL,
          publicKeys: this.publicKeys,
        })
        this.manifestIntegrityError = null
      } catch (error) {
        const code = String(error?.code || 'UPDATE_MANIFEST_INTEGRITY_FAILED')
        this.manifestIntegrityError = error
        this.verifiedManifest = null
        this.downloadedInstallerPath = ''
        this._updateState({
          status: 'error',
          availableVersion: '',
          downloadedVersion: '',
          progress: null,
          error: '更新清单完整性校验失败，已停止下载。',
        })
        this._log('manifest-integrity-failed', { availableVersion, policyTarget, code })
        return
      }
      this._updateState({
        status: 'available',
        availableVersion,
        releaseNotes: releaseNotesFrom(info),
        error: '',
      })
      this._log('available', { version: availableVersion })
    })
    this.updater.on('update-not-available', () => {
      this.manifestIntegrityError = null
      this.verifiedManifest = null
      this.downloadedInstallerPath = ''
      this._updateState({ status: 'up-to-date', availableVersion: '', progress: null, error: '' })
      this._log('not-available')
    })
    this.updater.on('download-progress', progress => {
      this._updateState({
        status: 'downloading',
        progress: {
          percent: Number(progress?.percent || 0),
          bytesPerSecond: Number(progress?.bytesPerSecond || 0),
          transferred: Number(progress?.transferred || 0),
          total: Number(progress?.total || 0),
        },
        error: '',
      })
    })
    this.updater.on('update-downloaded', info => {
      const version = String(info?.version || this.state.availableVersion || '')
      if (!this.verifiedManifest || version !== this.verifiedManifest.version) {
        this.downloadedInstallerPath = ''
        this._updateState({
          status: 'error',
          downloadedVersion: '',
          progress: null,
          error: '下载的更新与已验证清单不一致，已停止安装。',
        })
        this._log('download-integrity-failed', { code: 'UPDATE_DOWNLOADED_VERSION_MISMATCH', version })
        return
      }
      this.downloadedInstallerPath = String(info?.downloadedFile || '')
      this._updateState({
        status: 'downloaded',
        availableVersion: version,
        downloadedVersion: version,
        progress: this.state.progress ? { ...this.state.progress, percent: 100 } : null,
        error: '',
      })
      this._log('downloaded', { version })
    })
    this.updater.on('update-cancelled', () => {
      this.downloadedInstallerPath = ''
      this._updateState({ status: 'available', progress: null, error: '' })
      this._log('cancelled')
    })
    this.updater.on('error', error => {
      const message = publicMessage(error)
      if (this.state.status === 'installing') {
        this.releaseUpdateInstallReservation()
        this._updateState({ status: 'downloaded', error: message, progress: null })
      } else {
        this._updateState({ status: 'error', error: message, progress: null })
      }
      this._log('error', { message })
    })
  }

  start() {
    if (this.started) return this.getState()
    this.started = true
    const enabled = Boolean(this.app?.isPackaged) && this.supportsNativeAutoUpdate() && process.env.KB_DESKTOP_DISABLE_UPDATES !== '1'
    if (!enabled) {
      this._updateState({
        enabled: false,
        status: 'disabled',
        updateMode: this.updateMode,
      })
      return this.getState()
    }
    this.updater.autoDownload = false
    this.updater.autoInstallOnAppQuit = false
    this.updater.allowPrerelease = false
    this.updater.allowDowngrade = false
    // Full NSIS packages only. Keep electron-updater from resolving or passing
    // an unsigned web-installer package alongside the verified installer.
    this.updater.disableWebInstaller = true
    this._configureUpdaterFeed()
    this._attachEvents()
    if (this.state.policy?.required) {
      this.setUpdatePolicyBlock({
        required: true,
        scope: String(this.state.policy.forceScope || ''),
        targetVersion: String(this.state.policy.targetDesktopVersion || ''),
      })
      this._log('restored-required-policy', {
        targetVersion: String(this.state.policy.targetDesktopVersion || ''),
        scope: String(this.state.policy.forceScope || ''),
      })
    }
    this._updateState({ enabled: true, status: 'idle' })

    const minDelay = numericEnv('KB_DESKTOP_UPDATE_START_DELAY_MIN_MS', DEFAULT_START_DELAY_MIN_MS)
    const maxDelay = Math.max(minDelay, numericEnv('KB_DESKTOP_UPDATE_START_DELAY_MAX_MS', DEFAULT_START_DELAY_MAX_MS))
    const startDelay = minDelay + Math.floor(this.random() * (maxDelay - minDelay + 1))
    this.startTimer = this.setTimeout(() => this.check().catch(() => undefined), startDelay)
    this.startTimer?.unref?.()

    const interval = numericEnv('KB_DESKTOP_UPDATE_CHECK_INTERVAL_MS', DEFAULT_CHECK_INTERVAL_MS)
    this.intervalTimer = this.setInterval(() => this.check().catch(() => undefined), interval)
    this.intervalTimer?.unref?.()
    this._log('started', { currentVersion: this.state.currentVersion, startDelay, interval })
    return this.getState()
  }

  async check() {
    if (!this.state.enabled) {
      return {
        success: false,
        state: this.getState(),
        code: this.updateMode === 'manual-download' ? 'MANUAL_DOWNLOAD_REQUIRED' : 'UPDATER_DISABLED',
      }
    }
    if (this.checkPromise) return this.checkPromise
    if (['downloading', 'downloaded', 'installing'].includes(this.state.status)) {
      this._log('check-skipped', { reason: 'update-operation-in-progress', status: this.state.status })
      return {
        success: true,
        skipped: true,
        code: 'UPDATE_OPERATION_IN_PROGRESS',
        state: this.getState(),
      }
    }
    this._updateState({ status: 'checking', lastCheckedAt: nowIso(), error: '' })
    this.checkPromise = this._refreshPolicy()
      .then(policy => {
        if (!policy?.desktop_update_available) {
          this.manifestVersionMismatch = false
          this.manifestIntegrityError = null
          this.verifiedManifest = null
          this.downloadedInstallerPath = ''
          this._updateState({
            status: 'up-to-date',
            availableVersion: '',
            downloadedVersion: '',
            progress: null,
            error: '',
          })
          this._log('policy-no-update', { reason: String(policy?.reason || '') })
          return { skipped: true, policy }
        }
        return this.updater.checkForUpdates()
      })
      .then(result => ({
        success: !this.manifestVersionMismatch && !this.manifestIntegrityError,
        result: result || null,
        state: this.getState(),
        code: this.manifestVersionMismatch
          ? 'UPDATE_MANIFEST_POLICY_MISMATCH'
          : (this.manifestIntegrityError ? 'UPDATE_MANIFEST_INTEGRITY_FAILED' : undefined),
      }))
      .catch(error => {
        const message = publicMessage(error)
        this._updateState({ status: 'error', error: message })
        this._log('check-failed', { message })
        return { success: false, code: 'UPDATE_CHECK_FAILED', message, state: this.getState() }
      })
      .finally(() => {
        this.checkPromise = null
      })
    return this.checkPromise
  }

  async download() {
    if (!this.state.enabled) {
      return {
        success: false,
        state: this.getState(),
        code: this.updateMode === 'manual-download' ? 'MANUAL_DOWNLOAD_REQUIRED' : 'UPDATER_DISABLED',
      }
    }
    if (this.manifestIntegrityError) {
      return { success: false, state: this.getState(), code: 'UPDATE_MANIFEST_INTEGRITY_FAILED' }
    }
    try {
      const policy = await this._refreshPolicy()
      const target = String(policy?.target_desktop_version || '')
      if (!policy?.desktop_update_available || !target || target !== this.state.availableVersion) {
        this._updateState({ status: 'idle', availableVersion: '', progress: null, error: '' })
        return { success: false, state: this.getState(), code: 'UPDATE_NOT_APPROVED' }
      }
    } catch (error) {
      const message = publicMessage(error)
      this._updateState({ status: 'error', error: message, progress: null })
      return { success: false, state: this.getState(), code: 'UPDATE_POLICY_CHECK_FAILED', message }
    }
    if (!['available', 'error'].includes(this.state.status) || !this.state.availableVersion) {
      return { success: false, state: this.getState(), code: 'UPDATE_NOT_AVAILABLE' }
    }
    if (!this.verifiedManifest || this.verifiedManifest.version !== this.state.availableVersion) {
      this._updateState({ status: 'error', progress: null, error: '更新清单尚未通过完整性校验，已停止下载。' })
      return { success: false, state: this.getState(), code: 'UPDATE_MANIFEST_INTEGRITY_FAILED' }
    }
    if (this.downloadPromise) return this.downloadPromise
    this.downloadedInstallerPath = ''
    this._updateState({ status: 'downloading', error: '', progress: this.state.progress || { percent: 0, bytesPerSecond: 0, transferred: 0, total: 0 } })
    this._log('download-started', { version: this.state.availableVersion })
    const verifiedManifest = this.verifiedManifest
    this.downloadPromise = Promise.resolve(this.updater.downloadUpdate())
      .then(async paths => {
        const resolvedPaths = Array.isArray(paths) ? paths.map(item => String(item || '')).filter(Boolean) : []
        const installerPath = resolvedPaths.find(item => path.basename(item).toLowerCase() === verifiedManifest.filename.toLowerCase()) || this.downloadedInstallerPath
        await this.verifyInstallerFile(installerPath, verifiedManifest)
        if (this.verifiedManifest?.signedPayload !== verifiedManifest.signedPayload) {
          const error = new Error('verified update manifest changed during download')
          error.code = 'UPDATE_MANIFEST_CHANGED'
          throw error
        }
        this.downloadedInstallerPath = installerPath
        this._log('download-integrity-verified', { version: verifiedManifest.version, stage: 'post-download' })
        return { success: true, paths: resolvedPaths, state: this.getState() }
      })
      .catch(error => {
        const message = publicMessage(error)
        this.downloadedInstallerPath = ''
        this._updateState({ status: 'error', error: message, progress: null })
        this._log('download-failed', { message })
        return { success: false, code: 'UPDATE_DOWNLOAD_FAILED', message, state: this.getState() }
      })
      .finally(() => {
        this.downloadPromise = null
      })
    return this.downloadPromise
  }

  async install() {
    if (this.installPromise) return this.installPromise
    this.installPromise = this._installOnce().finally(() => {
      this.installPromise = null
    })
    return this.installPromise
  }

  async _installOnce() {
    if (this.updateMode === 'manual-download') {
      return { success: false, code: 'MANUAL_DOWNLOAD_REQUIRED', state: this.getState() }
    }
    if (this.state.status !== 'downloaded') {
      return { success: false, code: 'UPDATE_NOT_DOWNLOADED', state: this.getState() }
    }
    try {
      const policy = await this._refreshPolicy()
      const target = String(policy?.target_desktop_version || '')
      if (!policy?.desktop_update_available || !target || target !== this.state.downloadedVersion) {
        this._updateState({
          status: 'downloaded',
          installDeferredReason: '该版本的发布已暂停或不再属于当前灰度范围，暂不安装。',
        })
        return { success: false, code: 'UPDATE_NOT_APPROVED', state: this.getState() }
      }
    } catch (error) {
      const message = publicMessage(error)
      this._updateState({ status: 'downloaded', error: message })
      return { success: false, code: 'UPDATE_POLICY_CHECK_FAILED', message, state: this.getState() }
    }
    try {
      if (!this.verifiedManifest || this.verifiedManifest.version !== this.state.downloadedVersion) {
        const error = new Error('verified update manifest is unavailable')
        error.code = 'UPDATE_MANIFEST_NOT_VERIFIED'
        throw error
      }
      await this.verifyInstallerFile(this.downloadedInstallerPath, this.verifiedManifest)
      this._log('download-integrity-verified', { version: this.verifiedManifest.version, stage: 'pre-install' })
    } catch (error) {
      const code = String(error?.code || 'UPDATE_FILE_VERIFICATION_FAILED')
      this.downloadedInstallerPath = ''
      this._updateState({
        status: 'error',
        downloadedVersion: '',
        progress: null,
        error: '安装包完整性校验失败，请重新下载更新。',
      })
      this._log('download-integrity-failed', { code, stage: 'pre-install' })
      return { success: false, code: 'UPDATE_INTEGRITY_CHECK_FAILED', state: this.getState() }
    }
    const reservation = this.reserveUpdateInstall()
    if (!reservation?.success) {
      this._updateState({ status: 'downloaded', installDeferredReason: '当前正在扫码或发布，任务结束后即可安装。' })
      this._log('install-deferred', { reason: 'desktop-busy' })
      return { success: false, code: 'DESKTOP_BUSY', state: this.getState(), operationState: reservation?.state || null }
    }
    this._updateState({ status: 'installing', installDeferredReason: '', error: '' })
    this._log('installing', { version: this.state.downloadedVersion })
    try {
      this.updater.quitAndInstall(false, true)
      if (this.state.status !== 'installing') {
        return {
          success: false,
          code: 'UPDATE_INSTALL_FAILED',
          message: this.state.error || '更新安装程序未能启动。',
          state: this.getState(),
        }
      }
      return { success: true, state: this.getState() }
    } catch (error) {
      this.releaseUpdateInstallReservation()
      const message = publicMessage(error)
      this._updateState({ status: 'downloaded', error: message })
      this._log('install-failed', { message })
      return { success: false, code: 'UPDATE_INSTALL_FAILED', message, state: this.getState() }
    }
  }

  dispose() {
    if (this.startTimer) this.clearTimeout(this.startTimer)
    if (this.intervalTimer) this.clearInterval(this.intervalTimer)
    this.startTimer = null
    this.intervalTimer = null
  }
}

module.exports = {
  DesktopUpdateService,
  __test: {
    isVersionNewer,
    publicMessage,
    releaseTargetForRuntime,
    releaseNotesFrom,
  },
}
