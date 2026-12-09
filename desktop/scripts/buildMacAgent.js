const fs = require('node:fs')
const path = require('node:path')
const { spawnSync } = require('node:child_process')
const { preflightMacPython } = require('./macPython')

const projectDir = path.resolve(__dirname, '..')

function verifyArm64Executable(target, options = {}) {
  if (!fs.existsSync(target)) throw new Error(`PyInstaller did not create the macOS publishing helper: ${target}`)
  const run = options.spawnSync || spawnSync
  const result = run('/usr/bin/file', ['-b', target], { encoding: 'utf8' })
  if (result.error) throw result.error
  if (result.status !== 0) throw new Error(`Unable to inspect macOS publishing helper architecture: ${target}`)
  const description = String(result.stdout || '').trim()
  if (!/(?:^|\W)arm64(?:\W|$)/i.test(description)) {
    throw new Error(`macOS publishing helper is not arm64: ${description || 'unknown architecture'}`)
  }
  return description
}

function buildMacAgent(options = {}) {
  const effectiveProjectDir = options.projectDir || projectDir
  const run = options.spawnSync || spawnSync
  const runtime = options.preflightResult || preflightMacPython({
    platform: options.platform,
    arch: options.arch,
    env: options.env,
    python: options.python,
    cwd: effectiveProjectDir,
    spawnSync: run,
  })
  const python = runtime.executable
  const distPath = options.distPath || path.join(effectiveProjectDir, 'publish_agent', 'dist', 'mac-arm64')
  const workPath = options.workPath || path.join(effectiveProjectDir, 'publish_agent', 'build', 'mac-arm64')
  const specPath = options.specPath || path.join(effectiveProjectDir, 'publish_agent')
  const sourcePath = options.sourcePath || path.join(effectiveProjectDir, 'publish_agent', 'desktop_publish.py')
  const backendRootPath = options.backendRootPath || path.resolve(effectiveProjectDir, '..', 'backend')
  const backendLibsPath = options.backendLibsPath || path.resolve(effectiveProjectDir, '..', 'backend', 'libs')
  const args = [
    '-m', 'PyInstaller',
    '--noconfirm',
    '--onefile',
    '--clean',
    '--target-architecture', 'arm64',
    '--name', 'desktop_publish',
    '--paths', backendRootPath,
    '--paths', backendLibsPath,
    '--collect-all', 'playwright',
    '--hidden-import', 'app.services.publish_account_service',
    '--hidden-import', 'cryptography.fernet',
    '--hidden-import', 'PIL.Image',
    '--hidden-import', 'numpy',
    '--hidden-import', 'playwright.async_api',
    '--hidden-import', 'playwright.sync_api',
    '--hidden-import', 'loguru',
    '--hidden-import', 'cv2',
    '--hidden-import', 'requests',
    sourcePath,
    '--distpath', distPath,
    '--workpath', workPath,
    '--specpath', specPath,
  ]
  const result = run(python, args, {
    cwd: effectiveProjectDir,
    env: options.env || process.env,
    stdio: 'inherit',
  })
  if (result.error) throw result.error
  if (result.status !== 0) throw new Error(`PyInstaller failed with exit code ${result.status}`)

  const target = path.join(distPath, 'desktop_publish')
  verifyArm64Executable(target, { spawnSync: run })
  return target
}

if (require.main === module) {
  const output = buildMacAgent()
  process.stdout.write(`Built ${output}\n`)
}

module.exports = { buildMacAgent, projectDir, verifyArm64Executable }
