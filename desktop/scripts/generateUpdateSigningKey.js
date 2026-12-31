const crypto = require('crypto')
const fs = require('fs')
const path = require('path')
const { spawnSync } = require('child_process')

function argument(name, fallback = '') {
  const index = process.argv.indexOf(name)
  return index >= 0 ? String(process.argv[index + 1] || '') : fallback
}

function isInside(parent, candidate) {
  const relative = path.relative(parent, candidate)
  return relative === '' || (!relative.startsWith('..') && !path.isAbsolute(relative))
}

function main() {
  const keyId = argument('--key-id')
  const outputDirectory = path.resolve(argument('--output-dir'))
  if (!/^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$/.test(keyId)) {
    throw new Error('--key-id must start with a letter or digit and contain at most 128 safe characters')
  }
  if (!argument('--output-dir')) throw new Error('--output-dir is required')

  const repositoryRoot = path.resolve(__dirname, '..', '..')
  if (isInside(repositoryRoot, outputDirectory)) {
    throw new Error('The private update key must be generated outside the Git repository')
  }

  fs.mkdirSync(outputDirectory, { recursive: true, mode: 0o700 })
  const privateKeyPath = path.join(outputDirectory, `${keyId}.private.pem`)
  const publicKeyPath = path.join(outputDirectory, `${keyId}.public.spki.base64`)
  if (fs.existsSync(privateKeyPath) || fs.existsSync(publicKeyPath)) {
    throw new Error(`Refusing to overwrite an existing key: ${keyId}`)
  }

  const { privateKey, publicKey } = crypto.generateKeyPairSync('ed25519')
  const privatePem = privateKey.export({ format: 'pem', type: 'pkcs8' })
  const publicDer = publicKey.export({ format: 'der', type: 'spki' })
  fs.writeFileSync(privateKeyPath, privatePem, { encoding: 'utf8', flag: 'wx', mode: 0o600 })
  fs.writeFileSync(publicKeyPath, publicDer.toString('base64'), { encoding: 'utf8', flag: 'wx', mode: 0o644 })
  if (process.platform === 'win32') {
    const account = String(process.env.USERNAME || '').trim()
    const secured = account && spawnSync(
      'icacls.exe',
      [privateKeyPath, '/inheritance:r', '/grant:r', `${account}:F`],
      { windowsHide: true, stdio: 'ignore' },
    )
    if (!secured || secured.status !== 0) {
      fs.rmSync(privateKeyPath, { force: true })
      fs.rmSync(publicKeyPath, { force: true })
      throw new Error('failed to restrict the Windows ACL on the private update key')
    }
  }

  process.stdout.write(`${JSON.stringify({
    keyId,
    privateKeyPath,
    publicKeyPath,
    publicKeySpkiBase64: publicDer.toString('base64'),
  }, null, 2)}\n`)
}

if (require.main === module) {
  try {
    main()
  } catch (error) {
    process.stderr.write(`update key generation failed: ${error.message}\n`)
    process.exitCode = 1
  }
}

module.exports = { isInside }
