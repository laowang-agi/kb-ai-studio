const test = require('node:test')
const assert = require('node:assert/strict')
const { EventEmitter } = require('node:events')
const fs = require('node:fs')
const os = require('node:os')
const path = require('node:path')

const { DesktopUpdateService, __test: updateServiceTest } = require('../src/updateService')
const {
  DETACHED_PUBLISHER_SENTINEL,
  SIGNED_PAYLOAD_SCHEMA,
  verifyInstallerFile,
} = require('../src/updateIntegrity')

class FakeUpdater extends EventEmitter {
  constructor() {
    super()
    this.checkCalls = 0
    this.downloadCalls = 0
    this.installCalls = 0
  }

  async checkForUpdates() {
    this.checkCalls += 1
    return { updateInfo: { version: '1.5.3' } }
  }

  async downloadUpdate() {
    this.downloadCalls += 1
    return ['C:/updates/setup.exe']
  }

  quitAndInstall(isSilent, forceRunAfter) {
    this.installCalls += 1
    this.installArgs = [isSilent, forceRunAfter]
  }
}

function createService(options = {}) {
  const updater = options.updater || new FakeUpdater()
  const sent = []
  const timers = []
  const service = new DesktopUpdateService({
    app: options.app || {
      isPackaged: true,
      getVersion: () => '1.5.2',
      getPath: () => { throw new Error('no test user data') },
    },
    updater,
    platform: options.platform || 'win32',
    architecture: options.architecture || 'x64',
    random: () => 0,
    getWindows: () => [{
      isDestroyed: () => false,
      webContents: { send: (channel, state) => sent.push([channel, state]) },
    }],
    reserveUpdateInstall: options.reserveUpdateInstall || (() => ({ success: true })),
    releaseUpdateInstallReservation: options.releaseUpdateInstallReservation || (() => undefined),
    setUpdatePolicyBlock: options.setUpdatePolicyBlock || (() => undefined),
    policyBaseUrl: 'https://updates.example.test',
    fetch: options.fetch || (async () => ({
      ok: true,
      status: 200,
      json: async () => ({
        available: true,
        desktop_update_available: true,
        reason: 'update_available',
        configured_policy: 'recommended',
        effective_policy: 'recommended',
        required: false,
        force_scope: 'local_features',
        target_desktop_version: '1.5.3',
        staging_percentage: 100,
        staging_eligible: true,
      }),
    })),
    publicKeys: options.publicKeys,
    verifySignedUpdateManifest: options.verifySignedUpdateManifest || (info => ({
      schema: 'kb-ai-desktop-update/v1',
      channel: 'stable',
      version: String(info?.version || ''),
      filename: 'setup.exe',
      size: 1,
      sha512: Buffer.alloc(64).toString('base64'),
      keyId: 'test-key',
      signedPayload: `test-${String(info?.version || '')}`,
    })),
    verifyInstallerFile: options.verifyInstallerFile || (async () => ({ bytes: 1 })),
    setTimeout: (handler, delay) => {
      const timer = { handler, delay, unref() {} }
      timers.push(timer)
      return timer
    },
    setInterval: (handler, delay) => {
      const timer = { handler, delay, unref() {} }
      timers.push(timer)
      return timer
    },
    clearTimeout: () => undefined,
    clearInterval: () => undefined,
  })
  return { service, updater, sent, timers }
}

test('desktop updater enables only for packaged Windows and schedules checks', () => {
  const { service, updater, timers } = createService()
  const state = service.start()
  assert.equal(state.enabled, true)
  assert.equal(state.currentVersion, '1.5.2')
  assert.equal(updater.autoDownload, false)
  assert.equal(updater.autoInstallOnAppQuit, false)
  assert.equal(updater.allowPrerelease, false)
  assert.equal(updater.allowDowngrade, false)
  assert.equal(updater.disableWebInstaller, true)
  assert.equal(timers.length, 2)
  assert.equal(timers[0].delay, 30_000)
  assert.equal(timers[1].delay, 6 * 60 * 60 * 1000)
})

test('unsigned macOS builds expose manual download mode and never start native installation', async () => {
  const { service, updater, timers } = createService({ platform: 'darwin' })
  const state = service.start()
  assert.equal(service.getUpdateMode(), 'manual-download')
  assert.equal(service.supportsNativeAutoUpdate(), false)
  assert.equal(state.enabled, false)
  assert.equal(state.status, 'disabled')
  assert.equal(state.updateMode, 'manual-download')
  assert.equal(timers.length, 0)
  assert.equal(updater.checkCalls, 0)
  assert.equal((await service.check()).code, 'MANUAL_DOWNLOAD_REQUIRED')
  assert.equal((await service.download()).code, 'MANUAL_DOWNLOAD_REQUIRED')
  assert.equal((await service.install()).code, 'MANUAL_DOWNLOAD_REQUIRED')
  assert.equal(updater.installCalls, 0)
})

test('release policy target follows the desktop runtime instead of the Windows API default', async () => {
  assert.deepEqual(updateServiceTest.releaseTargetForRuntime('win32', 'x64'), {
    platform: 'windows',
    architecture: 'x64',
  })
  assert.deepEqual(updateServiceTest.releaseTargetForRuntime('darwin', 'arm64'), {
    platform: 'macos',
    architecture: 'arm64',
  })

  let requestedUrl = ''
  const { service } = createService({
    platform: 'darwin',
    architecture: 'arm64',
    fetch: async (url) => {
      requestedUrl = String(url)
      return {
        ok: true,
        status: 200,
        json: async () => ({ manual_download_available: true }),
      }
    },
  })
  await service._refreshPolicy()
  const parsed = new URL(requestedUrl)
  assert.equal(parsed.searchParams.get('platform'), 'macos')
  assert.equal(parsed.searchParams.get('architecture'), 'arm64')
})

test('desktop updater publishes available, progress and downloaded state', async () => {
  const { service, updater, sent } = createService()
  service.start()
  await service.check()
  updater.emit('update-available', { version: '1.5.3', releaseNotes: '修复本地发布' })
  assert.equal(service.getState().status, 'available')
  assert.equal(service.getState().availableVersion, '1.5.3')

  const result = await service.download()
  assert.equal(result.success, true)
  assert.equal(updater.downloadCalls, 1)
  updater.emit('download-progress', { percent: 42.5, bytesPerSecond: 1024, transferred: 10, total: 20 })
  assert.equal(service.getState().progress.percent, 42.5)
  updater.emit('update-downloaded', { version: '1.5.3' })
  assert.equal(service.getState().status, 'downloaded')
  assert.equal(service.getState().downloadedVersion, '1.5.3')
  assert.ok(sent.some(([channel, state]) => channel === 'kb:updateState' && state.status === 'downloaded'))
})

test('desktop updater defers installation while a local operation is active', async () => {
  let released = false
  const { service, updater } = createService({
    reserveUpdateInstall: () => ({ success: false, state: { busy: true, activeKinds: ['publish_video'] } }),
    releaseUpdateInstallReservation: () => { released = true },
  })
  service.start()
  await service.check()
  updater.emit('update-available', { version: '1.5.3' })
  updater.emit('update-downloaded', { version: '1.5.3' })
  const result = await service.install()
  assert.equal(result.success, false)
  assert.equal(result.code, 'DESKTOP_BUSY')
  assert.equal(updater.installCalls, 0)
  assert.equal(released, false)
  assert.match(service.getState().installDeferredReason, /任务结束后/)
})

test('desktop updater reserves the operation gate before starting installer', async () => {
  const { service, updater } = createService()
  service.start()
  await service.check()
  updater.emit('update-available', { version: '1.5.3' })
  updater.emit('update-downloaded', { version: '1.5.3' })
  const result = await service.install()
  assert.equal(result.success, true)
  assert.equal(updater.installCalls, 1)
  assert.deepEqual(updater.installArgs, [false, true])
  assert.equal(service.getState().status, 'installing')
})

test('desktop updater check failures remain recoverable', async () => {
  const updater = new FakeUpdater()
  updater.checkForUpdates = async () => { throw new Error('network offline') }
  const { service } = createService({
    updater,
    fetch: async () => ({
      ok: true,
      status: 200,
      json: async () => ({ desktop_update_available: true, target_desktop_version: '1.5.3' }),
    }),
  })
  service.start()
  const result = await service.check()
  assert.equal(result.success, false)
  assert.equal(result.code, 'UPDATE_CHECK_FAILED')
  assert.equal(service.getState().status, 'error')
  assert.match(service.getState().error, /network offline/)
})

test('desktop updater does not contact the generic feed outside backend rollout', async () => {
  let policyBlock = null
  const { service, updater } = createService({
    setUpdatePolicyBlock: (value) => { policyBlock = value },
    fetch: async () => ({
      ok: true,
      status: 200,
      json: async () => ({
        available: false,
        desktop_update_available: false,
        reason: 'outside_staging_rollout',
        required: false,
        force_scope: 'local_features',
        target_desktop_version: '1.5.3',
        staging_percentage: 10,
        staging_eligible: false,
      }),
    }),
  })
  service.start()
  const result = await service.check()
  assert.equal(result.success, true)
  assert.equal(updater.checkCalls, 0)
  assert.equal(service.getState().status, 'up-to-date')
  assert.equal(service.getState().policy.stagingEligible, false)
  assert.equal(policyBlock.required, false)
})

test('desktop updater blocks local features when the approved policy becomes required', async () => {
  let policyBlock = null
  const { service } = createService({
    setUpdatePolicyBlock: (value) => { policyBlock = value },
    fetch: async () => ({
      ok: true,
      status: 200,
      json: async () => ({
        available: true,
        desktop_update_available: true,
        reason: 'update_available',
        required: true,
        force_due: true,
        force_scope: 'local_features',
        target_desktop_version: '1.5.3',
        staging_percentage: 100,
        staging_eligible: true,
      }),
    }),
  })
  service.start()
  await service.check()
  assert.deepEqual(policyBlock, { required: true, scope: 'local_features', targetVersion: '1.5.3' })
})

test('desktop updater rejects a generic-feed version that differs from backend approval', async () => {
  const { service, updater } = createService()
  service.start()
  await service.check()

  updater.emit('update-available', { version: '1.5.4' })

  assert.equal(service.getState().status, 'error')
  assert.equal(service.getState().availableVersion, '')
  assert.match(service.getState().error, /1\.5\.4/)
  assert.match(service.getState().error, /1\.5\.3/)
})

test('a server pause after download prevents installation', async () => {
  let approved = true
  const { service, updater } = createService({
    fetch: async () => ({
      ok: true,
      status: 200,
      json: async () => approved
        ? { desktop_update_available: true, target_desktop_version: '1.5.3' }
        : { desktop_update_available: false, target_desktop_version: '', reason: 'release_paused' },
    }),
  })
  service.start()
  await service.check()
  updater.emit('update-available', { version: '1.5.3' })
  updater.emit('update-downloaded', { version: '1.5.3' })
  approved = false

  const result = await service.install()

  assert.equal(result.success, false)
  assert.equal(result.code, 'UPDATE_NOT_APPROVED')
  assert.equal(updater.installCalls, 0)
  assert.equal(service.getState().status, 'downloaded')
  assert.match(service.getState().installDeferredReason, /暂停/)
})

test('periodic checks cannot overwrite a downloaded update waiting to install', async () => {
  const { service, updater } = createService()
  service.start()
  await service.check()
  updater.emit('update-available', { version: '1.5.3' })
  updater.emit('update-downloaded', { version: '1.5.3' })
  const feedChecksBefore = updater.checkCalls

  const result = await service.check()

  assert.equal(result.success, true)
  assert.equal(result.skipped, true)
  assert.equal(result.code, 'UPDATE_OPERATION_IN_PROGRESS')
  assert.equal(updater.checkCalls, feedChecksBefore)
  assert.equal(service.getState().status, 'downloaded')
  assert.equal(service.getState().downloadedVersion, '1.5.3')
})

test('policy checks carry a bounded abort signal', async () => {
  let observedSignal = null
  const { service } = createService({
    fetch: async (_url, options) => {
      observedSignal = options.signal
      return {
        ok: true,
        status: 200,
        json: async () => ({ desktop_update_available: false, reason: 'current' }),
      }
    },
  })
  service.start()

  const result = await service.check()

  assert.equal(result.success, true)
  assert.ok(observedSignal instanceof AbortSignal)
  assert.equal(observedSignal.aborted, false)
})

test('synchronous updater install errors release the desktop operation gate', async () => {
  let released = 0
  const updater = new FakeUpdater()
  updater.quitAndInstall = function quitAndInstall() {
    this.installCalls += 1
    this.emit('error', new Error('installer could not start'))
  }
  const { service } = createService({
    updater,
    releaseUpdateInstallReservation: () => { released += 1 },
  })
  service.start()
  await service.check()
  updater.emit('update-available', { version: '1.5.3' })
  updater.emit('update-downloaded', { version: '1.5.3' })

  const result = await service.install()

  assert.equal(result.success, false)
  assert.equal(result.code, 'UPDATE_INSTALL_FAILED')
  assert.equal(released, 1)
  assert.equal(service.getState().status, 'downloaded')
  assert.match(service.getState().error, /installer could not start/)
})

test('concurrent install requests start the installer only once', async () => {
  const { service, updater } = createService()
  service.start()
  await service.check()
  updater.emit('update-available', { version: '1.5.3' })
  updater.emit('update-downloaded', { version: '1.5.3' })

  const [first, second] = await Promise.all([service.install(), service.install()])

  assert.equal(first.success, true)
  assert.equal(second.success, true)
  assert.equal(updater.installCalls, 1)
})

test('required client policy survives an offline restart and downloaded state is revalidated', async () => {
  const userData = fs.mkdtempSync(path.join(os.tmpdir(), 'kb-updater-restart-'))
  const policyBlocks = []
  fs.writeFileSync(path.join(userData, 'desktop-update-state.json'), JSON.stringify({
    status: 'downloaded',
    downloadedVersion: '2.0.0',
    lastCheckedAt: '2026-07-19T00:00:00.000Z',
    policy: {
      available: true,
      desktopUpdateAvailable: true,
      reason: 'update_available',
      configuredPolicy: 'required',
      effectivePolicy: 'required',
      required: true,
      forceDue: true,
      forceAfter: '',
      forceScope: 'client',
      belowMinimum: true,
      stagingPercentage: 100,
      stagingEligible: true,
      targetDesktopVersion: '2.0.0',
    },
  }))
  try {
    const { service } = createService({
      app: {
        isPackaged: true,
        getVersion: () => '1.5.2',
        getPath: () => userData,
      },
      setUpdatePolicyBlock: value => policyBlocks.push(value),
      fetch: async () => { throw new Error('offline') },
    })
    const state = service.start()
    assert.equal(state.status, 'idle')
    assert.equal(state.downloadedVersion, '')
    assert.match(state.installDeferredReason, /联网后重新校验/)
    assert.equal(state.policy.required, true)
    assert.deepEqual(policyBlocks.at(-1), {
      required: true,
      scope: 'client',
      targetVersion: '2.0.0',
    })

    const offline = await service.check()
    assert.equal(offline.success, false)
    assert.equal(service.getState().policy.required, true)
    assert.equal(policyBlocks.at(-1).required, true)
  } finally {
    fs.rmSync(userData, { recursive: true, force: true, maxRetries: 5, retryDelay: 50 })
  }
})

test('required policy recovers from an interrupted atomic state replacement', () => {
  const userData = fs.mkdtempSync(path.join(os.tmpdir(), 'kb-updater-recovery-'))
  const statePath = path.join(userData, 'desktop-update-state.json')
  fs.writeFileSync(`${statePath}.bak`, JSON.stringify({
    savedAt: '2026-07-19T00:00:00.000Z',
    status: 'idle',
    policy: {
      required: true,
      forceScope: 'client',
      targetDesktopVersion: '1.5.3',
    },
  }))
  fs.writeFileSync(`${statePath}.tmp`, JSON.stringify({
    savedAt: '2026-07-19T00:01:00.000Z',
    status: 'idle',
    policy: {
      required: true,
      forceScope: 'client',
      targetDesktopVersion: '1.5.4',
    },
  }))
  try {
    const { service } = createService({
      app: {
        isPackaged: true,
        getVersion: () => '1.5.2',
        getPath: () => userData,
      },
    })
    assert.equal(service.getState().policy.targetDesktopVersion, '1.5.4')
  } finally {
    fs.rmSync(userData, { recursive: true, force: true, maxRetries: 5, retryDelay: 50 })
  }
})

test('an asynchronous installer spawn error restores the downloaded retry state', async () => {
  let released = 0
  const { service, updater } = createService({
    releaseUpdateInstallReservation: () => { released += 1 },
  })
  service.start()
  await service.check()
  updater.emit('update-available', { version: '1.5.3' })
  updater.emit('update-downloaded', { version: '1.5.3' })

  const result = await service.install()
  assert.equal(result.success, true)
  assert.equal(service.getState().status, 'installing')

  updater.emit('error', new Error('installer spawn rejected later'))

  assert.equal(released, 1)
  assert.equal(service.getState().status, 'downloaded')
  assert.match(service.getState().error, /spawn rejected later/)
})

test('a successful no-update policy refresh clears an offline-restored block', async () => {
  const userData = fs.mkdtempSync(path.join(os.tmpdir(), 'kb-updater-unblock-'))
  const policyBlocks = []
  fs.writeFileSync(path.join(userData, 'desktop-update-state.json'), JSON.stringify({
    status: 'idle',
    policy: {
      required: true,
      forceScope: 'local_features',
      targetDesktopVersion: '2.0.0',
    },
  }))
  try {
    const { service } = createService({
      app: {
        isPackaged: true,
        getVersion: () => '1.5.2',
        getPath: () => userData,
      },
      setUpdatePolicyBlock: value => policyBlocks.push(value),
      fetch: async () => ({
        ok: true,
        status: 200,
        json: async () => ({
          available: false,
          desktop_update_available: false,
          reason: 'release_paused',
          required: false,
          target_desktop_version: '',
        }),
      }),
    })
    service.start()
    assert.equal(policyBlocks.at(-1).required, true)

    const refreshed = await service.check()
    assert.equal(refreshed.success, true)
    assert.equal(policyBlocks.at(-1).required, false)
    assert.equal(service.getState().policy.required, false)
  } finally {
    fs.rmSync(userData, { recursive: true, force: true, maxRetries: 5, retryDelay: 50 })
  }
})

test('desktop updater rejects an unverified manifest before download', async () => {
  const error = new Error('missing detached signature')
  error.code = 'UPDATE_SIGNED_PAYLOAD_INVALID'
  const { service, updater } = createService({
    verifySignedUpdateManifest: () => { throw error },
  })
  service.start()
  await service.check()
  updater.emit('update-available', { version: '1.5.3' })

  const result = await service.download()

  assert.equal(result.success, false)
  assert.equal(updater.downloadCalls, 0)
  assert.equal(service.getState().status, 'error')
  assert.match(service.getState().error, /完整性校验失败/)
})

test('custom electron-updater verifier hashes the actual temporary installer', async () => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'kb-updater-callback-'))
  const filename = 'setup.exe'
  const temporaryInstaller = path.join(root, `temp-${filename}`)
  const content = Buffer.from('verified installer content')
  const sha512 = require('node:crypto').createHash('sha512').update(content).digest('base64')
  const verifiedManifest = {
    schema: SIGNED_PAYLOAD_SCHEMA,
    channel: 'stable',
    version: '1.5.3',
    filename,
    size: content.length,
    sha512,
    keyId: 'test-key',
    signedPayload: 'signed-payload',
  }
  try {
    fs.writeFileSync(temporaryInstaller, content)
    const { service, updater } = createService({
      verifySignedUpdateManifest: () => verifiedManifest,
      verifyInstallerFile,
    })
    service.start()
    await service.check()
    updater.emit('update-available', { version: '1.5.3' })
    const verifier = service.getUpdateCodeSignatureVerifier()

    assert.equal(await verifier([DETACHED_PUBLISHER_SENTINEL], temporaryInstaller), null)
    assert.match(await verifier(['unexpected publisher'], temporaryInstaller), /sentinel mismatch/)

    let authenticodeCalls = 0
    const verifierWithFallback = service.getUpdateCodeSignatureVerifier(async (publisherNames, filePath) => {
      authenticodeCalls += 1
      assert.deepEqual(publisherNames, ['CN=KB AI'])
      assert.equal(filePath, temporaryInstaller)
      return null
    })
    assert.equal(await verifierWithFallback(['CN=KB AI'], temporaryInstaller), null)
    assert.equal(authenticodeCalls, 1)

    const tampered = Buffer.from(content)
    tampered[0] ^= 0xff
    fs.writeFileSync(temporaryInstaller, tampered)
    assert.match(await verifier([DETACHED_PUBLISHER_SENTINEL], temporaryInstaller), /UPDATE_FILE_HASH_MISMATCH/)
  } finally {
    fs.rmSync(root, { recursive: true, force: true, maxRetries: 5, retryDelay: 50 })
  }
})

test('pre-install verification catches an installer changed after download', async () => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'kb-updater-preinstall-'))
  const filename = 'setup.exe'
  const installer = path.join(root, filename)
  const content = Buffer.from('installer bytes before installation')
  const sha512 = require('node:crypto').createHash('sha512').update(content).digest('base64')
  const verifiedManifest = {
    schema: SIGNED_PAYLOAD_SCHEMA,
    channel: 'stable',
    version: '1.5.3',
    filename,
    size: content.length,
    sha512,
    keyId: 'test-key',
    signedPayload: 'signed-payload',
  }
  try {
    fs.writeFileSync(installer, content)
    const { service, updater } = createService({
      verifySignedUpdateManifest: () => verifiedManifest,
      verifyInstallerFile,
    })
    service.start()
    await service.check()
    updater.emit('update-available', { version: '1.5.3' })
    updater.emit('update-downloaded', { version: '1.5.3', downloadedFile: installer })

    const tampered = Buffer.from(content)
    tampered[tampered.length - 1] ^= 0xff
    fs.writeFileSync(installer, tampered)
    const result = await service.install()

    assert.equal(result.success, false)
    assert.equal(result.code, 'UPDATE_INTEGRITY_CHECK_FAILED')
    assert.equal(updater.installCalls, 0)
    assert.match(service.getState().error, /安装包完整性校验失败/)
  } finally {
    fs.rmSync(root, { recursive: true, force: true, maxRetries: 5, retryDelay: 50 })
  }
})
