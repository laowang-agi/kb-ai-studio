const fs = require('node:fs')
const path = require('node:path')
const { spawnSync } = require('node:child_process')
const { preflightMacPython } = require('./macPython')

const projectDir = path.resolve(__dirname, '..')
const browserRoot = path.join(projectDir, 'publish_agent', 'runtime', 'ms-playwright')

function hasChromiumRuntime(root) {
  if (!fs.existsSync(root)) return false
  return fs.readdirSync(root, { withFileTypes: true })
    .some(entry => entry.isDirectory() && /^chromium(?:_headless_shell)?-/.test(entry.name))
}

function prepareMacBrowser(options = {}) {
  const platform = options.platform || process.platform
  const arch = options.arch || process.arch
  if (platform !== 'darwin') throw new Error('The macOS browser runtime must be prepared on macOS')
  if (arch !== 'arm64') throw new Error(`This build lane only supports macOS arm64, received ${arch}`)

  const effectiveProjectDir = options.projectDir || projectDir
  const effectiveBrowserRoot = options.browserRoot || path.join(effectiveProjectDir, 'publish_agent', 'runtime', 'ms-playwright')
  const run = options.spawnSync || spawnSync
  const runtime = options.preflightResult || preflightMacPython({
    platform,
    arch,
    env: options.env,
    python: options.python,
    cwd: effectiveProjectDir,
    spawnSync: run,
  })
  const python = runtime.executable
  fs.rmSync(effectiveBrowserRoot, { recursive: true, force: true })
  fs.mkdirSync(effectiveBrowserRoot, { recursive: true })
  const result = run(python, ['-m', 'playwright', 'install', 'chromium'], {
    cwd: effectiveProjectDir,
    env: { ...(options.env || process.env), PLAYWRIGHT_BROWSERS_PATH: effectiveBrowserRoot },
    stdio: 'inherit',
  })
  if (result.error) throw result.error
  if (result.status !== 0) throw new Error(`Playwright Chromium installation failed with exit code ${result.status}`)
  if (!hasChromiumRuntime(effectiveBrowserRoot)) {
    throw new Error(`Playwright did not install a Chromium runtime under ${effectiveBrowserRoot}`)
  }
  return effectiveBrowserRoot
}

if (require.main === module) {
  const output = prepareMacBrowser()
  process.stdout.write(`Prepared ${output}\n`)
}

module.exports = { browserRoot, hasChromiumRuntime, prepareMacBrowser }
