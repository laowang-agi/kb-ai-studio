const test = require('node:test')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const os = require('node:os')
const path = require('node:path')

const packageJson = require('../package.json')
const { preflightMacPython, resolveMacPython } = require('../scripts/macPython')
const { prepareMacRuntime } = require('../scripts/prepareMacRuntime')
const { iconSizes, generateMacIcon } = require('../scripts/generateMacIcon')
const { hasChromiumRuntime, prepareMacBrowser } = require('../scripts/prepareMacBrowser')
const { __test: afterPackTest } = require('../scripts/editExecutableResources')

test('desktop package keeps Windows delivery stable and defines an isolated macOS arm64 lane', () => {
  const build = packageJson.build
  assert.equal(build.win.artifactName, 'KB-AI-Desktop-Setup-${version}.${ext}')
  assert.equal(build.win.publish[0].url, 'https://your-domain.example:10443/downloads/desktop/windows/update/')
  assert.ok(build.win.extraResources.some(item => item.from === 'publish_agent/dist/win-x64/desktop_publish.exe'))
  assert.ok(build.win.extraResources.some(item => item.from === 'publish_agent/local_qr_login.py'))
  assert.match(packageJson.scripts['build:agent:win'], /--paths \.\.\/backend(?:\s|$)/)
  assert.match(packageJson.scripts['build:agent:win'], /app\.services\.publish_account_service/)

  assert.equal(build.mac.artifactName, 'KB-AI-Desktop-${version}-mac-${arch}.${ext}')
  assert.equal(build.mac.identity, null)
  assert.equal(build.mac.publish[0].url, 'https://your-domain.example:10443/downloads/desktop/macos/arm64/update/')
  assert.deepEqual(
    build.mac.target.map(item => [item.target, item.arch]),
    [['dmg', ['arm64']], ['zip', ['arm64']]],
  )
  assert.ok(build.mac.extraResources.some(item => item.from === 'publish_agent/dist/mac-arm64/desktop_publish'))
  assert.ok(build.mac.extraResources.some(item => item.to === 'playwright-browsers'))
  assert.match(packageJson.scripts['dist:mac'], /--mac --arm64/)
  assert.equal(packageJson.scripts['build:agent:mac'], 'node scripts/buildMacAgent.js')
  assert.match(packageJson.scripts['dist:mac'], /build:runtime:mac/)
  assert.doesNotMatch(packageJson.scripts['dist:mac'], /python3/)
})

test('Windows and macOS social_upload resources exclude local runtime data', () => {
  const requiredExclusions = [
    '!cookies/**',
    '!**/cookies/**',
    '!**/cookiesFile/**',
    '!**/screenshots/**',
    '!accounts.json',
    '!**/account.json',
    '!**/*cookie*.json',
    '!**/.env.*',
    '!**/*.db',
    '!**/*.pem',
    '!**/*.pfx',
    '!**/*.wav',
    '!**/*.mp4',
    '!temp_gradio/**',
    '!**/*.log',
    '!**/__pycache__',
    '!**/__pycache__/**',
    '!**/__pycache__/**/*.pyc',
    '!**/*.pyc',
    '!**/*.pyo',
  ]
  for (const platform of ['win', 'mac']) {
    const resource = packageJson.build[platform].extraResources
      .find(item => item.to === 'backend/libs/social_upload')
    assert.ok(resource, `${platform} must package social_upload explicitly`)
    for (const exclusion of requiredExclusions) {
      assert.ok(resource.filter.includes(exclusion), `${platform} is missing ${exclusion}`)
    }
  }

  const macResource = packageJson.build.mac.extraResources
    .find(item => item.to === 'backend/libs/social_upload')
  assert.ok(macResource.filter.includes('!third_party/playwright'))
  assert.ok(macResource.filter.includes('!third_party/playwright/**'))
})

test('packaged social_upload artifact scan rejects credentials, logs, and Python caches', () => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'kb-social-upload-artifact-'))
  try {
    const socialUploadRoot = path.join(root, 'backend', 'libs', 'social_upload')
    const runtimeFiles = [
      'accounts.json',
      'cookies/douyin.json',
      'temp_gradio/screenshots/failure.png',
      'uploader/publish.log',
      'uploader/__pycache__/main.cpython-312.pyc',
      'uploader/douyin_uploader/account.json',
      'uploader/douyin_uploader/session_cookie.json',
      'uploader/douyin_uploader/cookiesFile/account-1.json',
      'screenshots/login-qr.png',
      'uploader/.env.local',
      'uploader/session.sqlite3',
      'uploader/private-key.pem',
      'uploader/client.pfx',
      'uploader/user-video.mp4',
    ]
    fs.mkdirSync(path.join(socialUploadRoot, 'uploader'), { recursive: true })
    fs.writeFileSync(path.join(socialUploadRoot, 'uploader', 'main.py'), '# safe source')
    assert.equal(afterPackTest.assertNoSensitiveSocialUploadArtifacts(root), socialUploadRoot)
    for (const relativePath of runtimeFiles) {
      const target = path.join(socialUploadRoot, relativePath)
      fs.mkdirSync(path.dirname(target), { recursive: true })
      fs.writeFileSync(target, 'must not ship')
    }

    assert.deepEqual(
      afterPackTest.findSensitiveSocialUploadArtifacts(socialUploadRoot),
      [
        'accounts.json',
        'cookies',
        'screenshots',
        'temp_gradio',
        'uploader/.env.local',
        'uploader/__pycache__',
        'uploader/client.pfx',
        'uploader/douyin_uploader/account.json',
        'uploader/douyin_uploader/cookiesFile',
        'uploader/douyin_uploader/session_cookie.json',
        'uploader/private-key.pem',
        'uploader/publish.log',
        'uploader/session.sqlite3',
        'uploader/user-video.mp4',
      ],
    )
    assert.throws(
      () => afterPackTest.assertNoSensitiveSocialUploadArtifacts(root),
      /Packaged social_upload contains runtime data/,
    )
  } finally {
    fs.rmSync(root, { recursive: true, force: true })
  }
})

test('macOS icon generator defines every iconutil slot and refuses a non-macOS host', () => {
  assert.deepEqual(iconSizes.map(item => item[1]), [16, 32, 32, 64, 128, 256, 256, 512, 512, 1024])
  assert.throws(() => generateMacIcon({ platform: 'win32' }), /must be generated on macOS/)
})

test('macOS browser preparation detects Chromium and refuses a non-macOS host', () => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'kb-mac-browser-'))
  try {
    assert.equal(hasChromiumRuntime(root), false)
    fs.mkdirSync(path.join(root, 'chromium-1234'))
    assert.equal(hasChromiumRuntime(root), true)
    assert.throws(() => prepareMacBrowser({ platform: 'win32', arch: 'x64' }), /must be prepared on macOS/)
  } finally {
    fs.rmSync(root, { recursive: true, force: true })
  }
})

test('macOS Python preflight honors KB_DESKTOP_PYTHON and rejects non-arm64 runtimes', () => {
  const configuredPython = '/opt/kb-ai-build/bin/python'
  assert.equal(resolveMacPython({ KB_DESKTOP_PYTHON: `  ${configuredPython}  ` }), configuredPython)
  assert.equal(resolveMacPython({}), 'python3')

  let invokedCommand = ''
  const runtime = preflightMacPython({
    platform: 'darwin',
    arch: 'arm64',
    env: { KB_DESKTOP_PYTHON: configuredPython },
    spawnSync: command => {
      invokedCommand = command
      return {
        status: 0,
        stdout: JSON.stringify({
          executable: '/opt/kb-ai-build/bin/python3.12',
          machine: 'arm64',
          pointer_bits: 64,
          version: '3.12.4',
        }),
        stderr: '',
      }
    },
  })
  assert.equal(invokedCommand, configuredPython)
  assert.equal(runtime.executable, '/opt/kb-ai-build/bin/python3.12')
  assert.throws(
    () => preflightMacPython({ platform: 'darwin', arch: 'x64' }),
    /requires an arm64 Node\.js host/,
  )
  assert.throws(
    () => preflightMacPython({
      platform: 'darwin',
      arch: 'arm64',
      spawnSync: () => ({
        status: 0,
        stdout: JSON.stringify({ executable: '/usr/bin/python3', machine: 'x86_64', pointer_bits: 64 }),
      }),
    }),
    /must be native arm64/,
  )
})

test('macOS runtime preparation uses one preflighted interpreter for Playwright and PyInstaller', () => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'kb-mac-runtime-'))
  const browserRoot = path.join(root, 'publish_agent', 'runtime', 'ms-playwright')
  const distPath = path.join(root, 'publish_agent', 'dist', 'mac-arm64')
  const calls = []
  const configuredPython = '/configured/python'
  const resolvedPython = '/resolved/venv/bin/python3.12'
  const run = (command, args, options = {}) => {
    calls.push({ command, args })
    if (args[0] === '-c') {
      return {
        status: 0,
        stdout: JSON.stringify({
          executable: resolvedPython,
          machine: 'arm64',
          pointer_bits: 64,
          version: '3.12.4',
        }),
        stderr: '',
      }
    }
    if (args[0] === '-m' && args[1] === 'playwright') {
      fs.mkdirSync(path.join(options.env.PLAYWRIGHT_BROWSERS_PATH, 'chromium-1234'), { recursive: true })
      return { status: 0 }
    }
    if (args[0] === '-m' && args[1] === 'PyInstaller') {
      const outputRoot = args[args.indexOf('--distpath') + 1]
      fs.mkdirSync(outputRoot, { recursive: true })
      fs.writeFileSync(path.join(outputRoot, 'desktop_publish'), 'mach-o fixture')
      return { status: 0 }
    }
    if (command === '/usr/bin/file') {
      return { status: 0, stdout: 'Mach-O 64-bit executable arm64\n' }
    }
    throw new Error(`Unexpected command: ${command} ${args.join(' ')}`)
  }

  try {
    const output = prepareMacRuntime({
      platform: 'darwin',
      arch: 'arm64',
      env: { KB_DESKTOP_PYTHON: configuredPython },
      projectDir: root,
      browserRoot,
      distPath,
      spawnSync: run,
    })
    assert.equal(output.python, resolvedPython)
    assert.equal(output.browserRoot, browserRoot)
    assert.equal(output.agentPath, path.join(distPath, 'desktop_publish'))
    const preflight = calls.find(call => call.args[0] === '-c')
    const playwright = calls.find(call => call.args[1] === 'playwright')
    const pyinstaller = calls.find(call => call.args[1] === 'PyInstaller')
    assert.equal(preflight.command, configuredPython)
    assert.equal(playwright.command, resolvedPython)
    assert.equal(pyinstaller.command, resolvedPython)
    assert.equal(calls.filter(call => call.args[0] === '-c').length, 1)
    assert.deepEqual(pyinstaller.args.slice(
      pyinstaller.args.indexOf('--target-architecture'),
      pyinstaller.args.indexOf('--target-architecture') + 2,
    ), ['--target-architecture', 'arm64'])
    assert.ok(pyinstaller.args.includes(path.join(root, '..', 'backend')))
    assert.ok(pyinstaller.args.includes('app.services.publish_account_service'))
  } finally {
    fs.rmSync(root, { recursive: true, force: true })
  }
})

test('macOS bundle discovery finds nested Chromium applications', () => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'kb-mac-bundles-'))
  try {
    const chromium = path.join(root, 'chromium-1234', 'chrome-mac-arm64', 'Chromium.app')
    fs.mkdirSync(chromium, { recursive: true })
    assert.deepEqual(afterPackTest.findAppBundles(root), [chromium])
  } finally {
    fs.rmSync(root, { recursive: true, force: true })
  }
})
