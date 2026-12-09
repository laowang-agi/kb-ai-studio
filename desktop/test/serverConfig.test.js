const test = require('node:test')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const os = require('node:os')
const path = require('node:path')
const { EventEmitter } = require('node:events')

const {
  DEFAULT_REMOTE_URL,
  clearSavedServerConfig,
  normalizeServerUrl,
  probeServerHealth,
  readSavedServerConfig,
  resolveEffectiveRemoteUrl,
  writeSavedServerConfig,
} = require('../src/serverConfig')
const { DesktopUpdateService } = require('../src/updateService')

test('normalizeServerUrl accepts bare host:port, pasted studio routes, and rejects unsafe schemes or credentials', () => {
  assert.equal(normalizeServerUrl('127.0.0.1:8777'), 'http://127.0.0.1:8777')
  assert.equal(normalizeServerUrl('http://203.0.113.10:8777/login?next=/studio'), 'http://203.0.113.10:8777')
  assert.equal(normalizeServerUrl('https://studio.example.com/download'), 'https://studio.example.com')

  assert.throws(() => normalizeServerUrl(''), /请输入口播系统服务器地址/)
  assert.throws(() => normalizeServerUrl('file:///etc/passwd'), /仅支持/)
  assert.throws(() => normalizeServerUrl('javascript:alert(1)'), /仅支持/)
  assert.throws(() => normalizeServerUrl('http://admin:secret@127.0.0.1:8777'), /请勿包含账号或密码/)
})

test('server-config persistence tracks recent URLs and honors KB_DESKTOP_REMOTE_URL precedence', () => {
  const userDataDir = fs.mkdtempSync(path.join(os.tmpdir(), 'kb-server-config-test-'))
  try {
    assert.deepEqual(
      resolveEffectiveRemoteUrl({ env: {}, userDataDir }),
      {
        url: DEFAULT_REMOTE_URL,
        source: 'default',
        lockedByEnv: false,
        hasSavedConfig: false,
        recentUrls: [],
      },
    )

    writeSavedServerConfig(userDataDir, '203.0.113.25:8777')
    writeSavedServerConfig(userDataDir, 'https://gpu.example.org:6006/studio')
    const saved = readSavedServerConfig(userDataDir)
    assert.equal(saved.remoteUrl, 'https://gpu.example.org:6006')
    assert.deepEqual(saved.recentUrls, [
      'https://gpu.example.org:6006',
      'http://203.0.113.25:8777',
    ])

    const resolvedSaved = resolveEffectiveRemoteUrl({ env: {}, userDataDir })
    assert.equal(resolvedSaved.url, 'https://gpu.example.org:6006')
    assert.equal(resolvedSaved.source, 'saved')
    assert.equal(resolvedSaved.lockedByEnv, false)

    const resolvedEnv = resolveEffectiveRemoteUrl({
      env: { KB_DESKTOP_REMOTE_URL: 'http://127.0.0.1:18777/login' },
      userDataDir,
    })
    assert.equal(resolvedEnv.url, 'http://127.0.0.1:18777')
    assert.equal(resolvedEnv.source, 'env')
    assert.equal(resolvedEnv.lockedByEnv, true)

    clearSavedServerConfig(userDataDir)
    assert.equal(readSavedServerConfig(userDataDir), null)
  } finally {
    fs.rmSync(userDataDir, { recursive: true, force: true })
  }
})

test('probeServerHealth verifies /health endpoint and reports clear errors on unreachable hosts', async () => {
  const seen = []
  const okResult = await probeServerHealth('203.0.113.88:8777', {
    fetchImpl: async (url) => {
      seen.push(String(url))
      return { ok: true, status: 200 }
    },
  })
  assert.equal(okResult.ok, true)
  assert.equal(okResult.url, 'http://203.0.113.88:8777')
  assert.deepEqual(seen, ['http://203.0.113.88:8777/health'])

  const failResult = await probeServerHealth('203.0.113.99:8777', {
    fetchImpl: async () => {
      throw new Error('ECONNREFUSED')
    },
  })
  assert.equal(failResult.ok, false)
  assert.match(failResult.message, /无法连接到 http:\/\/203\.0\.113\.99:8777/)
})

test('DesktopUpdateService dynamically updates generic updater feed URL when server URL changes', () => {
  const feeds = []
  const updater = Object.assign(new EventEmitter(), {
    setFeedURL: (config) => feeds.push(config),
  })
  const userDataDir = fs.mkdtempSync(path.join(os.tmpdir(), 'kb-updater-feed-test-'))
  try {
    const service = new DesktopUpdateService({
      app: {
        isPackaged: true,
        getVersion: () => '1.6.0',
        getPath: () => userDataDir,
      },
      updater,
      platform: 'win32',
      architecture: 'x64',
      policyBaseUrl: 'http://127.0.0.1:8777',
      reserveUpdateInstall: () => ({ success: true }),
      releaseUpdateInstallReservation: () => undefined,
      setTimeout: () => ({ unref() {} }),
      setInterval: () => ({ unref() {} }),
    })
    service.start()
    assert.deepEqual(feeds[0], {
      provider: 'generic',
      url: 'http://127.0.0.1:8777/downloads/desktop/windows/update/',
    })

    service.setPolicyBaseUrl('http://203.0.113.50:8777')
    assert.deepEqual(feeds[1], {
      provider: 'generic',
      url: 'http://203.0.113.50:8777/downloads/desktop/windows/update/',
    })
  } finally {
    fs.rmSync(userDataDir, { recursive: true, force: true })
  }
})

test('desktop main and preload isolate server configuration IPC strictly to local connect.html', () => {
  const mainSource = fs.readFileSync(path.join(__dirname, '..', 'src', 'main.js'), 'utf8')
  const preloadSource = fs.readFileSync(path.join(__dirname, '..', 'src', 'preload.js'), 'utf8')
  assert.match(mainSource, /requireConnectPageSender\(event\)/)
  assert.match(mainSource, /ipcMain\.handle\('kb:saveAndOpenServerUrl'/)
  assert.match(preloadSource, /window\.location\?\.protocol === 'file:'/)
  assert.match(preloadSource, /exposeInMainWorld\('kbServerSetup'/)
})
