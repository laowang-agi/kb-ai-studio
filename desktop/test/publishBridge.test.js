const test = require('node:test')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const http = require('node:http')
const os = require('node:os')
const path = require('node:path')
const { spawn } = require('node:child_process')
const { once } = require('node:events')
const { Readable, Writable } = require('node:stream')
const { setTimeout: delay } = require('node:timers/promises')

const {
  __test,
  cancelPublishAccountLogin,
  cleanupStaleViewWorksTempDirs,
  getDesktopOperationState,
  releaseUpdateInstallReservation,
  reserveUpdateInstall,
  setUpdatePolicyBlock,
  viewPublishAccountWorks,
} = require('../src/publishBridge')
const validHandoffToken = 't'.repeat(48)

test('desktop local login leaves cleanup headroom before the one-time handoff expires', () => {
  assert.equal(__test.LOGIN_TIMEOUT_MS, 9 * 60 * 1000)
  assert.equal(__test.LOGIN_PREPARE_TIMEOUT_MS, 60 * 1000)
  assert.equal(__test.LOGIN_HANDOFF_TTL_MS, 10 * 60 * 1000)
  assert.ok(__test.LOGIN_PREPARE_TIMEOUT_MS < __test.LOGIN_TIMEOUT_MS)
  assert.ok(__test.LOGIN_TIMEOUT_MS < __test.LOGIN_HANDOFF_TTL_MS)
  assert.equal(__test.VIEW_WORKS_PREPARE_TIMEOUT_MS, 90 * 1000)
})

test('desktop publishing runtime uses the writable per-user data directory', () => {
  assert.equal(
    __test.resolveDesktopRuntimeDir({ userDataPath: path.join('Users', 'tester', 'Library', 'Application Support', 'KB-AI') }),
    path.join('Users', 'tester', 'Library', 'Application Support', 'KB-AI', 'runtime'),
  )
})

test('packaged desktop login resolves the bundled browser on Windows and macOS', () => {
  const resourcesPath = path.join('opt', 'kb-ai', 'resources')
  assert.equal(
    __test.resolvePackagedBrowserRoot({ packaged: true, platform: 'win32', resourcesPath }),
    path.join(resourcesPath, 'backend', 'libs', 'social_upload', 'third_party', 'playwright'),
  )
  assert.equal(
    __test.resolvePackagedBrowserRoot({ packaged: true, platform: 'darwin', resourcesPath }),
    path.join(resourcesPath, 'playwright-browsers'),
  )
  assert.equal(
    __test.resolvePackagedBrowserRoot({ packaged: false, platform: 'win32', resourcesPath }),
    '',
  )
})

test('desktop account login accepts the four supported platforms', () => {
  for (const platformKey of ['douyin', 'kuaishou', 'xhs', 'tencent']) {
    assert.deepEqual(
      __test.validateLoginPayload({
        sessionId: '0123456789abcdef',
        platformKey,
      }),
      {
        sessionId: '0123456789abcdef',
        platformKey,
      },
    )
  }
})

test('desktop account login rejects invalid session and platform input', () => {
  assert.throws(
    () => __test.validateLoginPayload({ sessionId: '../bad', platformKey: 'douyin' }),
    /登录会话无效/,
  )
  assert.throws(
    () => __test.validateLoginPayload({ sessionId: '0123456789abcdef', platformKey: 'unknown' }),
    /暂不支持/,
  )
})

test('desktop handoff token is validated only inside the main process', () => {
  const expected = { sessionId: '0123456789abcdef', platformKey: 'douyin' }
  assert.deepEqual(
    __test.validateHandoffPayload({
      session_id: expected.sessionId,
      platform_key: expected.platformKey,
      handoff_token: validHandoffToken,
    }, expected),
    { ...expected, handoffToken: validHandoffToken },
  )
  assert.throws(
    () => __test.validateHandoffPayload({
      session_id: expected.sessionId,
      platform_key: expected.platformKey,
      handoff_token: 'short',
    }, expected),
    /凭证无效/,
  )
})

test('desktop account login validates Playwright storage state shape', () => {
  const state = { cookies: [{ name: 'sid', value: 'secret' }], origins: [] }
  assert.equal(__test.validateStorageState(state), state)
  assert.throws(() => __test.validateStorageState({ cookies: [] }), /不完整/)
  assert.throws(
    () => __test.validateStorageState({ cookies: [{ name: 'sid', value: 'secret' }], origins: [], extra: 'x'.repeat(2 * 1024 * 1024) }),
    /过大/,
  )
})

test('desktop view-works accepts only a bounded opaque account id', () => {
  assert.deepEqual(
    __test.validateViewWorksPayload({ accountId: 'ce86743d' }),
    { accountId: 'ce86743d' },
  )
  assert.throws(
    () => __test.validateViewWorksPayload({ accountId: '../ce86743d' }),
    error => error?.code === 'INVALID_PUBLISH_ACCOUNT',
  )
  assert.throws(
    () => __test.validateViewWorksPayload({ accountId: 'a'.repeat(129) }),
    error => error?.code === 'INVALID_PUBLISH_ACCOUNT',
  )
})

test('desktop view-works filters browser state to the selected platform', () => {
  const sanitized = __test.sanitizeStorageStateForPlatform('tencent', {
    cookies: [
      { name: 'wx_sid', value: 'private', domain: '.channels.weixin.qq.com', path: '/' },
      { name: 'qq_sid', value: 'private-2', domain: 'qq.com', path: '/' },
      { name: 'dy_sid', value: 'wrong-platform', domain: '.douyin.com', path: '/' },
      { name: '', value: 'malformed', domain: '.weixin.qq.com', path: '/' },
    ],
    origins: [
      { origin: 'https://channels.weixin.qq.com', localStorage: [] },
      { origin: 'https://creator.douyin.com', localStorage: [] },
      { origin: 'file:///tmp/private', localStorage: [] },
    ],
  })
  assert.deepEqual(
    sanitized.cookies.map(cookie => cookie.name),
    ['wx_sid', 'qq_sid'],
  )
  assert.deepEqual(
    sanitized.origins.map(origin => origin.origin),
    ['https://channels.weixin.qq.com'],
  )
  assert.throws(
    () => __test.sanitizeStorageStateForPlatform('tencent', {
      cookies: [{ name: 'dy_sid', value: 'wrong-platform', domain: '.douyin.com', path: '/' }],
      origins: [],
    }),
    /不属于当前平台/,
  )
})

test('desktop view-works validates the exact exported account and builds no arbitrary URL', () => {
  const exported = __test.validateExportedViewAccount({
    id: 'ce86743d',
    platform_key: 'tencent',
    platform: 'untrusted-label',
    account_name: 'sp1',
    storage_state_json: JSON.stringify({
      cookies: [
        { name: 'wx_sid', value: 'private', domain: '.channels.weixin.qq.com', path: '/' },
        { name: 'dy_sid', value: 'wrong-platform', domain: '.douyin.com', path: '/' },
      ],
      origins: [],
    }),
  }, 'ce86743d')
  assert.equal(exported.platformLabel, '视频号')
  assert.deepEqual(exported.storageState.cookies.map(cookie => cookie.name), ['wx_sid'])

  const helperPayload = __test.buildViewWorksAgentPayload(exported)
  assert.equal(helperPayload.operation, 'view_publish_account_works')
  assert.equal(Object.hasOwn(helperPayload, 'url'), false)
  assert.equal(JSON.stringify(helperPayload).includes('wrong-platform'), false)
  assert.throws(
    () => __test.validateExportedViewAccount({
      ...exported,
      id: 'another-id',
      storage_state_json: JSON.stringify(exported.storageState),
    }, 'ce86743d'),
    error => error?.code === 'PUBLISH_ACCOUNT_MISMATCH',
  )
  assert.throws(
    () => __test.validateExportedViewAccount({
      id: 'ce86743d',
      platform_key: 'tencent',
      platform: '视频号',
      account_name: 'sp1',
      storage_state_json: `{${'x'.repeat((1024 * 1024) + 1)}`,
    }, 'ce86743d'),
    error => error?.code === 'STORAGE_STATE_TOO_LARGE',
  )
})

test('view-works caps its single-account response without breaking larger bounded desktop responses', async (t) => {
  const body = Buffer.from(JSON.stringify({ payload: 'x'.repeat(3 * 1024 * 1024) }))
  const url = 'http://localhost/response'
  const requestMock = t.mock.method(http, 'request', (target, options, onResponse) => {
    assert.equal(target.href, url)
    assert.equal(options.method, 'POST')
    const request = new Writable({
      write(_chunk, _encoding, done) { done() },
      final(done) {
        const response = Readable.from([body.subarray(0, 1024 * 1024), body.subarray(1024 * 1024)])
        response.statusCode = 200
        onResponse(response)
        done()
      },
    })
    request.setTimeout = () => request
    return request
  })
  const session = { origin: new URL(url).origin, cookie: '' }
  await assert.rejects(
    __test.requestJson(
      url,
      {},
      session,
      { maxResponseBytes: __test.MAX_VIEW_WORKS_RESPONSE_BYTES },
    ),
    error => error?.code === 'DESKTOP_RESPONSE_TOO_LARGE',
  )
  const response = await __test.requestJson(url, {}, session)
  assert.equal(response.payload.length, 3 * 1024 * 1024)
  assert.equal(requestMock.mock.callCount(), 2)
})

test('desktop helper parser accepts only the matching sanitized view-works ready event', () => {
  const events = []
  const parser = __test.createHelperOutputParser({
    expectedViewWorks: { accountId: 'ce86743d', platformKey: 'tencent' },
    onViewWorksEvent: event => events.push(event),
  })
  const eventLine = 'KB_DESKTOP_VIEW_WORKS_EVENT_JSON=' + JSON.stringify({
    status: 'opened',
    account_id: 'ce86743d',
    platform_key: 'tencent',
  })
  parser.push(`${eventLine}\n`)
  parser.finish()
  assert.deepEqual(events, [{
    status: 'opened',
    account_id: 'ce86743d',
    platform_key: 'tencent',
  }])

  const mismatched = __test.createHelperOutputParser({
    expectedViewWorks: { accountId: 'ce86743d', platformKey: 'tencent' },
  })
  assert.throws(
    () => mismatched.push(
      'KB_DESKTOP_VIEW_WORKS_EVENT_JSON={"status":"opened","account_id":"other","platform_key":"tencent"}\n',
    ),
    error => error?.code === 'DESKTOP_VIEW_WORKS_EVENT_MISMATCH',
  )
})

test('desktop view-works deduplicates repeat clicks while the local browser is active', async () => {
  __test.activeViewWorksAccountIds.add('ce86743d')
  try {
    assert.deepEqual(
      await viewPublishAccountWorks({ accountId: 'ce86743d' }),
      {
        success: true,
        code: 'DESKTOP_VIEW_WORKS_ALREADY_OPEN',
        message: '该账号作品页正在打开或已经打开。',
      },
    )
  } finally {
    __test.activeViewWorksAccountIds.delete('ce86743d')
  }
})

test('desktop startup removes only stale view-works credential directories', async () => {
  const tempRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'kb-view-cleanup-test-'))
  const staleDir = path.join(tempRoot, 'kb-ai-view-works-stale')
  const freshDir = path.join(tempRoot, 'kb-ai-view-works-fresh')
  const unrelatedDir = path.join(tempRoot, 'other-feature-stale')
  fs.mkdirSync(staleDir)
  fs.mkdirSync(freshDir)
  fs.mkdirSync(unrelatedDir)
  fs.writeFileSync(path.join(staleDir, 'view-works-payload.json'), 'private')
  const nowMs = Date.now()
  const staleDate = new Date(nowMs - (__test.VIEW_WORKS_STALE_TEMP_AGE_MS * 2))
  fs.utimesSync(staleDir, staleDate, staleDate)
  fs.utimesSync(unrelatedDir, staleDate, staleDate)

  try {
    assert.equal(
      await cleanupStaleViewWorksTempDirs({ tempRoot, nowMs }),
      1,
    )
    assert.equal(fs.existsSync(staleDir), false)
    assert.equal(fs.existsSync(freshDir), true)
    assert.equal(fs.existsSync(unrelatedDir), true)
  } finally {
    fs.rmSync(tempRoot, { recursive: true, force: true })
  }
})

test('desktop main and preload expose view-works only through the authenticated main-process bridge', () => {
  const mainSource = fs.readFileSync(path.join(__dirname, '..', 'src', 'main.js'), 'utf8')
  const preloadSource = fs.readFileSync(path.join(__dirname, '..', 'src', 'preload.js'), 'utf8')
  const publishBridgeSource = fs.readFileSync(path.join(__dirname, '..', 'src', 'publishBridge.js'), 'utf8')
  assert.match(mainSource, /localViewPublishAccountWorks:\s*true/)
  assert.match(mainSource, /ipcMain\.handle\('kb:viewPublishAccountWorks'/)
  assert.match(mainSource, /getTrustedApiBaseUrl\(event,\s*payload\?\.apiBaseUrl\)/)
  assert.match(mainSource, /getSessionCookie\(event,\s*apiBaseUrl\)/)
  assert.match(preloadSource, /viewPublishAccountWorks:\s*\(payload\)\s*=>\s*ipcRenderer\.invoke\('kb:viewPublishAccountWorks',\s*payload\)/)
  assert.match(
    publishBridgeSource,
    /onViewWorksEvent:\s*event\s*=>\s*\{\s*clearTimeout\(prepareTimeout\)/,
  )
})

test('embedded login helper payload contains no server token or renderer secret', () => {
  const payload = __test.buildEmbeddedLoginAgentPayload('0123456789abcdef', 'douyin')
  assert.deepEqual(payload, {
    operation: 'login_publish_account_embedded',
    session_id: '0123456789abcdef',
    platform_key: 'douyin',
  })
  const serialized = JSON.stringify(payload)
  assert.equal(serialized.includes('handoff'), false)
  assert.equal(serialized.includes('token'), false)
})

test('helper output parser streams bounded QR events across fragmented chunks', () => {
  const events = []
  const parser = __test.createHelperOutputParser({
    expectedLogin: { sessionId: '0123456789abcdef', platformKey: 'douyin' },
    onLoginEvent: event => events.push(event),
  })
  const eventLine = 'KB_DESKTOP_LOGIN_EVENT_JSON=' + JSON.stringify({
    session_id: '0123456789abcdef',
    platform_key: 'douyin',
    seq: 1,
    status: 'qr_ready',
    message: '请扫码',
    qr_image_data_url: 'data:image/png;base64,AA==',
    browser_visibility: 'hidden',
    can_reveal: false,
  })
  const resultLine = 'KB_DESKTOP_PUBLISH_RESULT_JSON=' + JSON.stringify({ status: 'completed', storage_state: { cookies: [{}], origins: [] } })
  parser.push(eventLine.slice(0, 25))
  parser.push(`${eventLine.slice(25)}\r\n${resultLine.slice(0, 20)}`)
  parser.push(resultLine.slice(20))
  assert.equal(parser.finish(), resultLine)
  assert.equal(events.length, 1)
  assert.deepEqual(events[0], {
    session_id: '0123456789abcdef',
    platform_key: 'douyin',
    seq: 1,
    status: 'qr_ready',
    message: '请扫码',
    qr_image_data_url: 'data:image/png;base64,AA==',
    browser_visibility: 'hidden',
    can_reveal: false,
    code: '',
    _hasQrImage: true,
  })
})

test('desktop helper Python subprocess protocol forces UTF-8 and preserves Chinese events', async () => {
  const env = __test.buildPythonUtf8Environment({
    EXISTING_VALUE: 'kept',
    PYTHONIOENCODING: 'cp936',
    PYTHONUTF8: '0',
  })
  assert.equal(env.PYTHONIOENCODING, 'utf-8')
  assert.equal(env.PYTHONUTF8, '1')
  assert.equal(env.EXISTING_VALUE, 'kept')

  const identity = { session_id: 'utf8-session-00001', platform_key: 'douyin' }
  const pythonScript = [
    'import json',
    'event={"session_id":"utf8-session-00001","platform_key":"douyin","seq":1,"status":"qr_ready","message":"\\u8bf7\\u4f7f\\u7528\\u6296\\u97f3\\u626b\\u7801","qr_image_data_url":"data:image/png;base64,AA==","browser_visibility":"hidden","can_reveal":False}',
    'print("KB_DESKTOP_LOGIN_EVENT_JSON="+json.dumps(event,ensure_ascii=False,separators=(",",":")),flush=True)',
  ].join(';')
  const child = spawn(__test.resolvePython(), ['-c', pythonScript], {
    env: { ...process.env, ...env },
    stdio: ['ignore', 'pipe', 'pipe'],
    windowsHide: true,
  })
  const events = []
  const parser = __test.createHelperOutputParser({
    expectedLogin: { sessionId: identity.session_id, platformKey: identity.platform_key },
    onLoginEvent: event => events.push(event),
  })
  child.stdout.on('data', chunk => parser.push(chunk))
  const [exitCode] = await once(child, 'close')
  parser.finish()
  assert.equal(exitCode, 0)
  assert.equal(events.length, 1)
  assert.equal(events[0].message, '请使用抖音扫码')
})

test('helper output parser preserves a Chinese character split between UTF-8 byte chunks', () => {
  const events = []
  const identity = { session_id: 'split-utf8-session1', platform_key: 'douyin' }
  const line = `KB_DESKTOP_LOGIN_EVENT_JSON=${JSON.stringify({
    ...identity,
    seq: 1,
    status: 'qr_ready',
    message: '请扫码',
    qr_image_data_url: 'data:image/png;base64,AA==',
    browser_visibility: 'hidden',
    can_reveal: false,
  })}\n`
  const encoded = Buffer.from(line, 'utf8')
  const scanBytes = Buffer.from('扫', 'utf8')
  const scanOffset = encoded.indexOf(scanBytes)
  assert.ok(scanOffset > 0)
  const parser = __test.createHelperOutputParser({
    expectedLogin: { sessionId: identity.session_id, platformKey: identity.platform_key },
    onLoginEvent: event => events.push(event),
  })
  parser.push(encoded.subarray(0, scanOffset + 1))
  parser.push(encoded.subarray(scanOffset + 1))
  parser.finish()
  assert.equal(events.length, 1)
  assert.equal(events[0].message, '请扫码')
})

test('helper output parser rejects malformed and oversized login events', () => {
  const malformed = __test.createHelperOutputParser()
  assert.throws(
    () => malformed.push('KB_DESKTOP_LOGIN_EVENT_JSON={bad}\n'),
    error => error?.code === 'DESKTOP_LOGIN_EVENT_INVALID',
  )

  assert.throws(
    () => __test.normalizeLoginEvent({
      seq: 1,
      status: 'qr_ready',
      message: '',
      qr_image_data_url: `data:image/png;base64,${'A'.repeat((2 * 1024 * 1024) + 1)}`,
      browser_visibility: 'hidden',
      can_reveal: false,
    }),
    error => error?.code === 'DESKTOP_LOGIN_EVENT_TOO_LARGE',
  )
})

test('desktop login state drops out-of-order helper events', () => {
  const sessionId = 'sequence-session-0001'
  const operation = { sessionId, platformKey: 'douyin', lastHelperSeq: 0 }
  __test.activeLoginOperations.set(sessionId, operation)
  __test.publishAccountLoginStates.set(sessionId, __test.createLoginSnapshot(sessionId, 'douyin'))
  try {
    const accepted = __test.applyHelperLoginEvent(sessionId, {
      session_id: sessionId,
      platform_key: 'douyin',
      seq: 2,
      status: 'qr_ready',
      message: '新二维码',
      qr_image_data_url: 'data:image/png;base64,AA==',
      browser_visibility: 'hidden',
      can_reveal: false,
    })
    const dropped = __test.applyHelperLoginEvent(sessionId, {
      session_id: sessionId,
      platform_key: 'douyin',
      seq: 1,
      status: 'failed',
      message: '过期事件',
      qr_image_data_url: '',
      browser_visibility: 'hidden',
      can_reveal: false,
    })
    assert.equal(accepted.status, 'qr_ready')
    assert.equal(dropped.status, 'qr_ready')
    assert.equal(dropped.message, '新二维码')
    assert.equal(operation.lastHelperSeq, 2)
  } finally {
    __test.activeLoginOperations.clear()
    __test.publishAccountLoginStates.clear()
  }
})

test('desktop login rejects cross-session and cross-platform helper events', () => {
  const sessionId = 'identity-session-0001'
  const operation = { sessionId, platformKey: 'douyin', lastHelperSeq: 0 }
  __test.activeLoginOperations.set(sessionId, operation)
  __test.publishAccountLoginStates.set(sessionId, __test.createLoginSnapshot(sessionId, 'douyin'))
  const baseEvent = {
    session_id: sessionId,
    platform_key: 'douyin',
    seq: 1,
    status: 'qr_ready',
    message: '请扫码',
    qr_image_data_url: 'data:image/png;base64,AA==',
    browser_visibility: 'hidden',
    can_reveal: false,
  }
  try {
    assert.throws(
      () => __test.applyHelperLoginEvent(sessionId, { ...baseEvent, session_id: 'different-session-01' }),
      error => error?.code === 'DESKTOP_LOGIN_EVENT_MISMATCH',
    )
    assert.throws(
      () => __test.applyHelperLoginEvent(sessionId, { ...baseEvent, platform_key: 'xhs' }),
      error => error?.code === 'DESKTOP_LOGIN_EVENT_MISMATCH',
    )
    const strictParser = __test.createHelperOutputParser({
      expectedLogin: { sessionId, platformKey: 'douyin' },
    })
    assert.throws(
      () => strictParser.push(`KB_DESKTOP_LOGIN_EVENT_JSON=${JSON.stringify({ ...baseEvent, platform_key: 'xhs' })}\n`),
      error => error?.code === 'DESKTOP_LOGIN_EVENT_MISMATCH',
    )
    assert.equal(operation.lastHelperSeq, 0)
  } finally {
    __test.activeLoginOperations.clear()
    __test.publishAccountLoginStates.clear()
  }
})

test('cancelled login cannot launch its helper after a delayed handoff response', () => {
  assert.throws(
    () => __test.ensureLoginOperationActive({ cancelled: true }),
    error => error?.code === 'DESKTOP_LOGIN_CANCELLED',
  )
  assert.doesNotThrow(() => __test.ensureLoginOperationActive({ cancelled: false }))
})

test('duplicate QR updates that omit the image preserve cache and visible browser cannot be revealed again', () => {
  const sessionId = 'cached-qr-session-01'
  const operation = { sessionId, platformKey: 'douyin', lastHelperSeq: 0 }
  __test.activeLoginOperations.set(sessionId, operation)
  __test.publishAccountLoginStates.set(sessionId, __test.createLoginSnapshot(sessionId, 'douyin'))
  const identity = { session_id: sessionId, platform_key: 'douyin' }
  try {
    __test.applyHelperLoginEvent(sessionId, {
      ...identity,
      seq: 1,
      status: 'qr_ready',
      message: '请扫码',
      qr_image_data_url: 'data:image/png;base64,AA==',
      browser_visibility: 'hidden',
      can_reveal: false,
    })
    const refreshed = __test.applyHelperLoginEvent(sessionId, {
      ...identity,
      seq: 2,
      status: 'qr_ready',
      message: '二维码仍有效',
      browser_visibility: 'hidden',
      can_reveal: false,
    })
    assert.equal(refreshed.qr_image_data_url, 'data:image/png;base64,AA==')

    const visible = __test.applyHelperLoginEvent(sessionId, {
      ...identity,
      seq: 3,
      status: 'browser_visible',
      message: '请完成验证',
      qr_image_data_url: '',
      browser_visibility: 'visible',
      can_reveal: true,
    })
    assert.equal(visible.can_reveal, false)
    assert.equal(visible.qr_image_data_url, '')

    const finalizing = __test.applyHelperLoginEvent(sessionId, {
      ...identity,
      seq: 4,
      status: 'finalizing',
      message: '正在保存',
      browser_visibility: 'visible',
      can_reveal: false,
    })
    assert.equal(finalizing.qr_image_data_url, '')
  } finally {
    __test.activeLoginOperations.clear()
    __test.publishAccountLoginStates.clear()
  }
})

test('reveal command sent to helper stdin is fixed and contains no token', () => {
  const writes = []
  __test.writeRevealCommand({
    stdin: {
      destroyed: false,
      writable: true,
      write: value => writes.push(value),
    },
  })
  assert.deepEqual(writes, ['{"command":"reveal"}\n'])
  assert.equal(writes[0].includes('token'), false)
})

test('cancel command is graceful, fixed, and force-kills only after the grace period', () => {
  const writes = []
  let forceCancel = null
  let unrefCalled = false
  const child = {
    killed: false,
    exitCode: null,
    signalCode: null,
    stdin: {
      destroyed: false,
      writable: true,
      write: value => writes.push(value),
    },
  }
  const state = { child, cancelled: false, cancelTimer: null }
  __test.requestLoginProcessCancellation(state, {
    graceMs: 25,
    setTimeout: callback => {
      forceCancel = callback
      return { unref: () => { unrefCalled = true } }
    },
  })

  assert.equal(state.cancelled, true)
  assert.deepEqual(writes, ['{"command":"cancel"}\n'])
  assert.equal(unrefCalled, true)
  assert.equal(typeof forceCancel, 'function')
  // A helper that already exited during the grace period must not be targeted
  // by PID after the operating system may have reused that number.
  child.exitCode = 0
  assert.doesNotThrow(() => forceCancel())
})

test('desktop login control rejects commands outside the fixed allowlist', () => {
  assert.throws(
    () => __test.writeLoginCommand({ stdin: { destroyed: false, writable: true, write() {} } }, 'open-url'),
    error => error?.code === 'DESKTOP_LOGIN_COMMAND_INVALID',
  )
})

test('desktop account login cancellation is scoped to one session', () => {
  const first = { child: { killed: true }, cancelled: false }
  const second = { child: { killed: true }, cancelled: false }
  const firstSessionId = 'first-session-0001'
  const secondSessionId = 'second-session-001'
  __test.activeLoginProcesses.set(firstSessionId, first)
  __test.activeLoginProcesses.set(secondSessionId, second)
  __test.activeLoginOperations.set(firstSessionId, {
    sessionId: firstSessionId,
    cancelled: false,
    serverCompleted: true,
    serverCleanupStarted: false,
  })
  __test.activeLoginOperations.set(secondSessionId, {
    sessionId: secondSessionId,
    cancelled: false,
    serverCompleted: true,
    serverCleanupStarted: false,
  })
  __test.publishAccountLoginStates.set(firstSessionId, __test.createLoginSnapshot(firstSessionId, 'douyin'))
  __test.publishAccountLoginStates.set(secondSessionId, __test.createLoginSnapshot(secondSessionId, 'xhs'))
  try {
    assert.deepEqual(cancelPublishAccountLogin(firstSessionId), { success: true, status: 'cancelling' })
    assert.equal(first.cancelled, true)
    assert.equal(second.cancelled, false)
  } finally {
    __test.activeLoginProcesses.clear()
    __test.activeLoginOperations.clear()
    __test.publishAccountLoginStates.clear()
  }
})

test('desktop updater cannot reserve installation while a local operation is active', () => {
  const finish = __test.beginDesktopOperation('publish_video')
  try {
    assert.deepEqual(getDesktopOperationState().activeKinds, ['publish_video'])
    const reservation = reserveUpdateInstall()
    assert.equal(reservation.success, false)
    assert.equal(reservation.code, 'DESKTOP_BUSY')
  } finally {
    finish()
  }
})

test('desktop update reservation rejects new local operations until released', () => {
  assert.equal(reserveUpdateInstall().success, true)
  try {
    assert.equal(reserveUpdateInstall().success, false)
    assert.throws(() => __test.beginDesktopOperation('account_login'), /准备安装更新/)
  } finally {
    releaseUpdateInstallReservation()
  }
  const finish = __test.beginDesktopOperation('account_login')
  finish()
  assert.equal(getDesktopOperationState().busy, false)
})

test('required desktop policy blocks new local operations until policy clears', () => {
  setUpdatePolicyBlock({ required: true, scope: 'local_features', targetVersion: '1.5.3' })
  try {
    assert.throws(() => __test.beginDesktopOperation('publish_video'), /更新到 1\.5\.3/)
    assert.equal(getDesktopOperationState().updatePolicyBlock.targetVersion, '1.5.3')
  } finally {
    setUpdatePolicyBlock({ required: false })
  }
  const finish = __test.beginDesktopOperation('publish_video')
  finish()
})

test('packaged desktop fails closed when the bundled publishing helper is missing', () => {
  assert.throws(
    () => __test.resolveAgentLaunch('/tmp/payload.json', {
      packaged: true,
      platform: 'darwin',
      resourcesPath: '/Applications/KB-AI.app/Contents/Resources',
      existsSync: () => false,
    }),
    error => error?.code === 'DESKTOP_HELPER_MISSING',
  )
})

test('packaged macOS resolves the extensionless arm64 publishing helper', () => {
  const resourcesPath = path.join('/Applications', 'KB-AI.app', 'Contents', 'Resources')
  const expected = path.join(resourcesPath, 'publish_agent', 'desktop_publish')
  const launch = __test.resolveAgentLaunch('/tmp/payload.json', {
    packaged: true,
    platform: 'darwin',
    resourcesPath,
    existsSync: candidate => candidate === expected,
  })
  assert.equal(launch.command, expected)
  assert.deepEqual(launch.args, ['/tmp/payload.json'])
})

test('macOS force-kills the original process group after its leader exits and ignores ESRCH', () => {
  const signals = []
  let forceKill = null
  const childSignals = []
  const child = {
    pid: 4321,
    killed: false,
    exitCode: 0,
    signalCode: null,
    kill: signal => childSignals.push(signal),
  }
  __test.terminateProcessTree(child, {
    platform: 'darwin',
    kill: (pid, signal) => {
      signals.push([pid, signal])
      if (signal === 'SIGKILL') {
        const error = new Error('process group is gone')
        error.code = 'ESRCH'
        throw error
      }
    },
    setTimeout: callback => {
      forceKill = callback
      return { unref() {} }
    },
  })
  assert.deepEqual(signals, [[-4321, 'SIGTERM']])
  assert.deepEqual(childSignals, [])
  assert.doesNotThrow(() => forceKill())
  assert.deepEqual(signals, [[-4321, 'SIGTERM'], [-4321, 'SIGKILL']])
  assert.deepEqual(childSignals, [])
})

test('macOS cancellation ignores an exited helper that never exposed a PID', () => {
  const child = {
    killed: false,
    exitCode: 0,
    signalCode: null,
  }
  assert.doesNotThrow(() => __test.terminateProcessTree(child, { platform: 'darwin' }))
})

async function waitFor(check, timeoutMs = 5000) {
  const deadline = Date.now() + timeoutMs
  while (Date.now() < deadline) {
    if (check()) return true
    await delay(20)
  }
  return false
}

function processExists(pid) {
  try {
    process.kill(pid, 0)
    return true
  } catch (error) {
    if (error?.code === 'ESRCH') return false
    throw error
  }
}

test('detached helper descendants are killed after the leader has really exited', {
  skip: process.platform === 'win32' ? 'POSIX process groups are unavailable on Windows' : false,
  timeout: 10000,
}, async () => {
  const tempDir = fs.mkdtempSync(path.join(os.tmpdir(), 'kb-process-group-'))
  const descendantPidPath = path.join(tempDir, 'descendant.pid')
  const descendantScript = [
    "const fs = require('node:fs')",
    "process.on('SIGTERM', () => {})",
    "fs.writeFileSync(process.argv[1], String(process.pid))",
    'setInterval(() => {}, 1000)',
  ].join(';')
  const leaderScript = [
    "const { spawn } = require('node:child_process')",
    `const child = spawn(process.execPath, ['-e', ${JSON.stringify(descendantScript)}, process.argv[1]], { stdio: 'ignore' })`,
    'child.unref()',
  ].join(';')
  const leader = spawn(process.execPath, ['-e', leaderScript, descendantPidPath], {
    detached: true,
    stdio: 'ignore',
  })
  let descendantPid = 0

  try {
    if (leader.exitCode == null) await once(leader, 'exit')
    assert.equal(leader.exitCode, 0)
    assert.equal(await waitFor(() => fs.existsSync(descendantPidPath)), true)
    descendantPid = Number.parseInt(fs.readFileSync(descendantPidPath, 'utf8'), 10)
    assert.equal(Number.isInteger(descendantPid) && descendantPid > 0, true)
    assert.equal(processExists(descendantPid), true)

    __test.terminateProcessTree(leader, { platform: 'darwin', graceMs: 150 })
    await delay(50)
    assert.equal(processExists(descendantPid), true, 'descendant should ignore the graceful SIGTERM')
    assert.equal(
      await waitFor(() => !processExists(descendantPid)),
      true,
      'the delayed SIGKILL should remove the surviving process-group descendant',
    )
  } finally {
    try {
      process.kill(-leader.pid, 'SIGKILL')
    } catch (error) {
      if (error?.code !== 'ESRCH') throw error
    }
    fs.rmSync(tempDir, { recursive: true, force: true })
  }
})
