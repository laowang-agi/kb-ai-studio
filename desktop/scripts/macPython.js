const { spawnSync } = require('node:child_process')

const DEFAULT_MAC_PYTHON = 'python3'
const PREFLIGHT_CODE = [
  'import json, platform, struct, sys',
  'import PyInstaller, playwright, loguru, cv2, requests, numpy, PIL, cryptography',
  'print(json.dumps({',
  '  "executable": sys.executable,',
  '  "machine": platform.machine(),',
  '  "pointer_bits": struct.calcsize("P") * 8,',
  '  "version": platform.python_version(),',
  '}))',
].join('\n')

function resolveMacPython(env = process.env) {
  return String(env.KB_DESKTOP_PYTHON || '').trim() || DEFAULT_MAC_PYTHON
}

function isArm64Machine(machine) {
  return ['arm64', 'aarch64'].includes(String(machine || '').trim().toLowerCase())
}

function preflightMacPython(options = {}) {
  const platform = options.platform || process.platform
  const arch = options.arch || process.arch
  if (platform !== 'darwin') throw new Error('The macOS runtime must be built on macOS')
  if (arch !== 'arm64') throw new Error(`This build lane requires an arm64 Node.js host, received ${arch}`)

  const env = options.env || process.env
  const configuredPython = options.python || resolveMacPython(env)
  const run = options.spawnSync || spawnSync
  const result = run(configuredPython, ['-c', PREFLIGHT_CODE], {
    cwd: options.cwd,
    env,
    encoding: 'utf8',
    windowsHide: true,
  })
  if (result.error) {
    throw new Error(`Unable to run KB_DESKTOP_PYTHON (${configuredPython}): ${result.error.message}`)
  }
  if (result.status !== 0) {
    const detail = String(result.stderr || '').trim()
    throw new Error(`macOS Python preflight failed for ${configuredPython}${detail ? `: ${detail}` : ''}`)
  }

  let metadata
  try {
    metadata = JSON.parse(String(result.stdout || '').trim())
  } catch {
    throw new Error(`macOS Python preflight returned invalid metadata for ${configuredPython}`)
  }
  if (!metadata.executable) throw new Error('macOS Python preflight did not report sys.executable')
  if (!isArm64Machine(metadata.machine) || metadata.pointer_bits !== 64) {
    throw new Error(
      `KB_DESKTOP_PYTHON must be native arm64 (reported ${metadata.machine || 'unknown'}, ${metadata.pointer_bits || 'unknown'}-bit)`,
    )
  }
  return {
    configuredPython,
    executable: metadata.executable,
    machine: metadata.machine,
    pointerBits: metadata.pointer_bits,
    version: metadata.version,
  }
}

module.exports = {
  DEFAULT_MAC_PYTHON,
  PREFLIGHT_CODE,
  isArm64Machine,
  preflightMacPython,
  resolveMacPython,
}
