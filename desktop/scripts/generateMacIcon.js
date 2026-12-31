const fs = require('node:fs')
const path = require('node:path')
const { spawnSync } = require('node:child_process')

const projectDir = path.resolve(__dirname, '..')
const source = path.join(projectDir, 'src', 'assets', 'app-icon.png')
const iconset = path.join(projectDir, 'src', 'assets', 'app-icon.iconset')
const target = path.join(projectDir, 'src', 'assets', 'app-icon.icns')
const temporaryTarget = path.join(projectDir, 'src', 'assets', 'app-icon.tmp.icns')

const iconSizes = [
  ['icon_16x16.png', 16],
  ['icon_16x16@2x.png', 32],
  ['icon_32x32.png', 32],
  ['icon_32x32@2x.png', 64],
  ['icon_128x128.png', 128],
  ['icon_128x128@2x.png', 256],
  ['icon_256x256.png', 256],
  ['icon_256x256@2x.png', 512],
  ['icon_512x512.png', 512],
  ['icon_512x512@2x.png', 1024],
]

function run(command, args) {
  const result = spawnSync(command, args, { stdio: 'inherit' })
  if (result.error) throw result.error
  if (result.status !== 0) {
    throw new Error(`${command} failed with exit code ${result.status}`)
  }
}

function generateMacIcon(options = {}) {
  const platform = options.platform || process.platform
  if (platform !== 'darwin') {
    throw new Error('The macOS .icns icon must be generated on macOS')
  }
  if (!fs.existsSync(source)) throw new Error(`Icon source is missing: ${source}`)

  fs.rmSync(iconset, { recursive: true, force: true })
  fs.rmSync(temporaryTarget, { force: true })
  fs.mkdirSync(iconset, { recursive: true })
  try {
    for (const [filename, size] of iconSizes) {
      run('/usr/bin/sips', ['-z', String(size), String(size), source, '--out', path.join(iconset, filename)])
    }
    run('/usr/bin/iconutil', ['-c', 'icns', iconset, '-o', temporaryTarget])
    if (!fs.statSync(temporaryTarget).size) throw new Error('Generated macOS icon is empty')
    fs.rmSync(target, { force: true })
    fs.renameSync(temporaryTarget, target)
  } finally {
    fs.rmSync(iconset, { recursive: true, force: true })
    fs.rmSync(temporaryTarget, { force: true })
  }
  return target
}

if (require.main === module) {
  const output = generateMacIcon()
  process.stdout.write(`Generated ${output}\n`)
}

module.exports = { generateMacIcon, iconSizes }
