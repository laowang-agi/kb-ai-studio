const { app, BrowserWindow, Menu, ipcMain, screen, shell } = require('electron')
const { autoUpdater } = require('electron-updater')
const path = require('path')
const { fileURLToPath } = require('url')
const {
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
} = require('./publishBridge')
const {
  DEFAULT_REMOTE_URL,
  probeServerHealth,
  resolveEffectiveRemoteUrl,
  writeSavedServerConfig,
} = require('./serverConfig')
const { DesktopUpdateService } = require('./updateService')

const AUTH_COOKIE_NAME = process.env.KB_DESKTOP_AUTH_COOKIE_NAME || 'kb_auth_token'
const CONNECT_PAGE_PATH = path.resolve(__dirname, 'connect.html')
let updateService = null

function getUserDataDir() {
  try {
    return app.getPath('userData')
  } catch {
    return ''
  }
}

function getServerResolution() {
  return resolveEffectiveRemoteUrl({
    env: process.env,
    userDataDir: getUserDataDir(),
  })
}

function getRemoteUrl() {
  return getServerResolution().url
}

function getTrustedOrigins() {
  const trustedOrigins = new Set([new URL(getRemoteUrl()).origin])
  for (const value of String(process.env.KB_DESKTOP_TRUSTED_API_ORIGINS || '').split(',')) {
    try {
      if (value.trim()) trustedOrigins.add(new URL(value.trim()).origin)
    } catch {
      // Ignore invalid optional configuration instead of weakening the check.
    }
  }
  return trustedOrigins
}

function getTrustedApiBaseUrl(event, value) {
  let requested
  try {
    requested = new URL(String(value || '').trim() || getRemoteUrl())
  } catch {
    throw new Error('服务器地址无效。')
  }
  if (!['http:', 'https:'].includes(requested.protocol)) {
    throw new Error('服务器地址无效。')
  }
  const trustedOrigins = getTrustedOrigins()
  const senderOrigin = getSenderOrigin(event)
  if (!trustedOrigins.has(senderOrigin) || !trustedOrigins.has(requested.origin)) {
    throw new Error('桌面版拒绝向未授权服务器发送登录状态。')
  }
  return requested.origin
}

function getSenderUrl(event) {
  return String(event.senderFrame?.url || event.sender?.getURL() || '')
}

function getSenderOrigin(event) {
  try {
    const senderUrl = getSenderUrl(event)
    if (!senderUrl) return ''
    const parsed = new URL(senderUrl)
    return ['http:', 'https:'].includes(parsed.protocol) ? parsed.origin : ''
  } catch {
    return ''
  }
}

function isConnectPageUrl(rawUrl) {
  try {
    const parsed = new URL(String(rawUrl || ''))
    if (parsed.protocol !== 'file:') return false
    return path.resolve(fileURLToPath(parsed)) === CONNECT_PAGE_PATH
  } catch {
    return false
  }
}

function requireTrustedSender(event) {
  if (!getTrustedOrigins().has(getSenderOrigin(event))) {
    throw new Error('桌面版拒绝来自未授权页面的本地操作。')
  }
}

function requireConnectPageSender(event) {
  if (!isConnectPageUrl(getSenderUrl(event))) {
    throw new Error('仅允许在本地服务器连接向导页面修改服务器配置。')
  }
}

function broadcastPublishAccountLoginState(state) {
  for (const win of BrowserWindow.getAllWindows()) {
    const contents = win?.webContents
    if (!contents || contents.isDestroyed()) continue
    try {
      const parsed = new URL(contents.getURL())
      if (!['http:', 'https:'].includes(parsed.protocol)) continue
      if (!getTrustedOrigins().has(parsed.origin)) continue
    } catch {
      continue
    }
    contents.send('kb:publishAccountLoginState', state)
  }
}

async function getSessionCookie(event, apiBaseUrl) {
  const url = String(apiBaseUrl || '').trim()
  if (!url) return ''
  const cookies = await event.sender.session.cookies.get({ url })
  const authCookie = cookies.find(cookie => cookie.name === AUTH_COOKIE_NAME)
  return authCookie ? `${authCookie.name}=${authCookie.value}` : ''
}

function getInitialWindowBounds() {
  const { workAreaSize } = screen.getPrimaryDisplay()
  const width = Math.min(workAreaSize.width, Math.max(1500, Math.floor(workAreaSize.width * 0.92)))
  const height = Math.min(workAreaSize.height, Math.max(1000, Math.floor(workAreaSize.height * 0.96)))
  return { width, height }
}

function openConnectPage(win, query = {}) {
  if (!win || win.isDestroyed()) return
  void win.loadFile(CONNECT_PAGE_PATH, { query })
}

function buildApplicationMenu() {
  const getPrimaryWindow = () => BrowserWindow.getFocusedWindow() || BrowserWindow.getAllWindows()[0] || null
  const template = []

  if (process.platform === 'darwin') {
    template.push({
      label: app.name,
      submenu: [
        { role: 'about', label: '关于 KB-口播系统' },
        { type: 'separator' },
        {
          label: '切换口播服务器地址…',
          accelerator: 'CmdOrCtrl+Shift+S',
          click: () => openConnectPage(getPrimaryWindow(), { reason: 'switch' }),
        },
        { type: 'separator' },
        { role: 'hide', label: '隐藏' },
        { role: 'hideOthers', label: '隐藏其他' },
        { role: 'unhide', label: '全部显示' },
        { type: 'separator' },
        { role: 'quit', label: '退出 KB-口播系统' },
      ],
    })
  }

  template.push(
    {
      label: '编辑',
      submenu: [
        { role: 'undo', label: '撤销' },
        { role: 'redo', label: '重做' },
        { type: 'separator' },
        { role: 'cut', label: '剪切' },
        { role: 'copy', label: '复制' },
        { role: 'paste', label: '粘贴' },
        { role: 'selectAll', label: '全选' },
      ],
    },
    {
      label: '服务器',
      submenu: [
        {
          label: '切换口播服务器地址…',
          accelerator: 'CmdOrCtrl+Shift+S',
          click: () => openConnectPage(getPrimaryWindow(), { reason: 'switch' }),
        },
        {
          label: '重新加载当前页面',
          accelerator: 'CmdOrCtrl+R',
          click: () => {
            const win = getPrimaryWindow()
            if (win && !win.isDestroyed()) win.webContents.reload()
          },
        },
        { type: 'separator' },
        {
          label: '连接本机默认服务 (127.0.0.1:8777)',
          click: async () => {
            const win = getPrimaryWindow()
            if (!win || win.isDestroyed()) return
            const probe = await probeServerHealth(DEFAULT_REMOTE_URL, { timeoutMs: 2500 })
            if (!probe.ok) {
              openConnectPage(win, { reason: 'unreachable', failedUrl: DEFAULT_REMOTE_URL })
              return
            }
            if (!getServerResolution().lockedByEnv) {
              writeSavedServerConfig(getUserDataDir(), DEFAULT_REMOTE_URL)
            }
            updateService?.setPolicyBaseUrl(getRemoteUrl())
            await win.loadURL(getRemoteUrl())
          },
        },
      ],
    },
  )

  return Menu.buildFromTemplate(template)
}

async function loadInitialDestination(win) {
  const resolution = getServerResolution()
  if (resolution.source === 'default' && !resolution.hasSavedConfig) {
    const localProbe = await probeServerHealth(resolution.url, { timeoutMs: 1200 })
    if (!localProbe.ok) {
      openConnectPage(win, { reason: 'setup' })
      return
    }
  }
  await win.loadURL(resolution.url).catch(() => {
    openConnectPage(win, { reason: 'unreachable', failedUrl: resolution.url })
  })
}

function createWindow() {
  const { width, height } = getInitialWindowBounds()
  const win = new BrowserWindow({
    width,
    height,
    minWidth: 1280,
    minHeight: 820,
    title: 'KB-\u53e3\u64ad\u7cfb\u7edf',
    icon: path.join(__dirname, 'assets', 'app-icon.png'),
    autoHideMenuBar: process.platform !== 'darwin',
    webPreferences: {
      preload: path.join(__dirname, 'preload.js'),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: false,
    },
  })
  if (process.platform !== 'darwin') {
    win.setMenuBarVisibility(false)
  }

  win.webContents.setWindowOpenHandler(({ url }) => {
    if (/^https?:\/\//i.test(url)) shell.openExternal(url)
    return { action: 'deny' }
  })

  win.webContents.on('will-navigate', (event, url) => {
    if (isConnectPageUrl(url)) return
    try {
      const parsed = new URL(url)
      if (['http:', 'https:'].includes(parsed.protocol) && getTrustedOrigins().has(parsed.origin)) return
    } catch {
      // Invalid navigation targets are denied below.
    }
    event.preventDefault()
    if (/^https?:\/\//i.test(url)) shell.openExternal(url)
  })

  win.webContents.on('did-fail-load', (_event, errorCode, _errorDescription, validatedURL, isMainFrame) => {
    if (!isMainFrame || errorCode === -3) return
    if (isConnectPageUrl(validatedURL)) return
    openConnectPage(win, {
      reason: 'unreachable',
      failedUrl: validatedURL || getRemoteUrl(),
    })
  })

  win.webContents.on('before-input-event', (event, input) => {
    const isMod = process.platform === 'darwin' ? input.meta : input.control
    if (input.type === 'keyDown' && isMod && input.shift && !input.alt && String(input.key || '').toLowerCase() === 's') {
      event.preventDefault()
      openConnectPage(win, { reason: 'switch' })
    }
  })

  void loadInitialDestination(win)
}

app.whenReady().then(() => {
  Menu.setApplicationMenu(buildApplicationMenu())
  void cleanupStaleViewWorksTempDirs().catch(() => undefined)

  ipcMain.handle('kb:getServerConfig', async (event) => {
    requireConnectPageSender(event)
    const resolution = getServerResolution()
    return {
      url: resolution.url,
      source: resolution.source,
      lockedByEnv: resolution.lockedByEnv,
      recentUrls: resolution.recentUrls,
      platform: process.platform,
      version: app.getVersion(),
    }
  })

  ipcMain.handle('kb:probeServerUrl', async (event, rawUrl) => {
    requireConnectPageSender(event)
    return probeServerHealth(rawUrl, { timeoutMs: 5000 })
  })

  ipcMain.handle('kb:saveAndOpenServerUrl', async (event, rawUrl) => {
    requireConnectPageSender(event)
    const probe = await probeServerHealth(rawUrl, { timeoutMs: 5000 })
    if (!probe.ok) return probe
    const resolution = getServerResolution()
    if (!resolution.lockedByEnv) {
      writeSavedServerConfig(getUserDataDir(), probe.url)
    }
    const targetUrl = resolution.lockedByEnv ? resolution.url : probe.url
    updateService?.setPolicyBaseUrl(targetUrl)
    const win = BrowserWindow.fromWebContents(event.sender)
    if (win && !win.isDestroyed()) {
      await win.loadURL(targetUrl)
    }
    return { ok: true, url: targetUrl }
  })

  ipcMain.handle('kb:openCurrentServerUrl', async (event) => {
    requireConnectPageSender(event)
    const win = BrowserWindow.fromWebContents(event.sender)
    const targetUrl = getRemoteUrl()
    if (win && !win.isDestroyed()) {
      await win.loadURL(targetUrl)
    }
    return { ok: true, url: targetUrl }
  })

  ipcMain.handle('kb:openServerSwitcher', async (event) => {
    requireTrustedSender(event)
    const win = BrowserWindow.fromWebContents(event.sender)
    openConnectPage(win, { reason: 'switch' })
    return { ok: true }
  })

  ipcMain.handle('kb:getCapabilities', async (event) => {
    requireTrustedSender(event)
    return {
      available: true,
      autoPublish: true,
      publishAccountLogin: true,
      publishAccountLoginProtocol: 2,
      localEmbeddedQrLogin: true,
      localLoginReveal: true,
      localViewPublishAccountWorks: true,
      configurableServerUrl: true,
      serverUrl: getRemoteUrl(),
      autoUpdate: updateService?.supportsNativeAutoUpdate?.() ?? (process.platform === 'win32'),
      updateMode: updateService?.getUpdateMode?.()
        || (process.platform === 'win32' ? 'native-auto-update' : (process.platform === 'darwin' ? 'manual-download' : 'unsupported')),
      platform: process.platform,
      arch: process.arch,
      version: app.getVersion(),
      installationId: updateService?.getInstallationId() || '',
    }
  })

  ipcMain.handle('kb:publishVideo', async (event, payload) => {
    const apiBaseUrl = getTrustedApiBaseUrl(event, payload?.apiBaseUrl)
    const sessionCookie = await getSessionCookie(event, apiBaseUrl)
    return publishVideo({ ...payload, apiBaseUrl, sessionCookie })
  })

  ipcMain.handle('kb:startPublishAccountLogin', async (event, payload) => {
    const apiBaseUrl = getTrustedApiBaseUrl(event, getRemoteUrl())
    const sessionCookie = await getSessionCookie(event, apiBaseUrl)
    return startPublishAccountLogin({
      sessionId: payload?.sessionId,
      platformKey: payload?.platformKey,
      apiBaseUrl,
      sessionCookie,
      onState: broadcastPublishAccountLoginState,
    })
  })

  ipcMain.handle('kb:getPublishAccountLoginState', async (event, payload) => {
    requireTrustedSender(event)
    return getPublishAccountLoginState(payload?.sessionId)
  })

  ipcMain.handle('kb:revealPublishAccountLogin', async (event, payload) => {
    requireTrustedSender(event)
    return revealPublishAccountLogin(payload?.sessionId)
  })

  ipcMain.handle('kb:cancelPublishAccountLogin', async (event, payload) => {
    requireTrustedSender(event)
    return cancelPublishAccountLogin(payload?.sessionId)
  })

  ipcMain.handle('kb:viewPublishAccountWorks', async (event, payload) => {
    const apiBaseUrl = getTrustedApiBaseUrl(event, payload?.apiBaseUrl)
    const sessionCookie = await getSessionCookie(event, apiBaseUrl)
    return viewPublishAccountWorks({
      accountId: payload?.accountId,
      apiBaseUrl,
      sessionCookie,
    })
  })

  ipcMain.handle('kb:getUpdateState', async (event) => {
    requireTrustedSender(event)
    return updateService?.getState() || { enabled: false, status: 'starting', currentVersion: app.getVersion() }
  })

  ipcMain.handle('kb:checkForUpdates', async (event) => {
    requireTrustedSender(event)
    return updateService?.check() || { success: false, code: 'UPDATER_STARTING' }
  })

  ipcMain.handle('kb:downloadUpdate', async (event) => {
    requireTrustedSender(event)
    return updateService?.download() || { success: false, code: 'UPDATER_STARTING' }
  })

  ipcMain.handle('kb:installUpdate', async (event) => {
    requireTrustedSender(event)
    return updateService?.install() || { success: false, code: 'UPDATER_STARTING' }
  })

  ipcMain.handle('kb:getDesktopOperationState', async (event) => {
    requireTrustedSender(event)
    return getDesktopOperationState()
  })

  createWindow()
  const authenticodeUpdateVerifier = typeof autoUpdater.verifyUpdateCodeSignature === 'function'
    ? autoUpdater.verifyUpdateCodeSignature.bind(autoUpdater)
    : null
  updateService = new DesktopUpdateService({
    app,
    updater: autoUpdater,
    getWindows: () => BrowserWindow.getAllWindows(),
    reserveUpdateInstall,
    releaseUpdateInstallReservation,
    setUpdatePolicyBlock,
    policyBaseUrl: getRemoteUrl(),
  })
  if (updateService.supportsNativeAutoUpdate()) {
    autoUpdater.verifyUpdateCodeSignature = updateService.getUpdateCodeSignatureVerifier(authenticodeUpdateVerifier)
  }
  updateService.start()

  app.on('activate', () => {
    if (BrowserWindow.getAllWindows().length === 0) createWindow()
  })
})

app.on('window-all-closed', () => {
  if (process.platform !== 'darwin') app.quit()
})

app.on('before-quit', () => {
  updateService?.dispose()
  cancelAllDesktopOperations()
})
