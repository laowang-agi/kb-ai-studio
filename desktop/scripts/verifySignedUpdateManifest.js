const fs = require('fs')
const path = require('path')

const { readSignedManifestInfo } = require('./signUpdateManifest')
const {
  STABLE_CHANNEL,
  verifyInstallerFile,
  verifySignedUpdateManifest,
} = require('../src/updateIntegrity')

function argument(name) {
  const index = process.argv.indexOf(name)
  return index >= 0 ? String(process.argv[index + 1] || '') : ''
}

async function verifyFiles(metadataPath, installerPath) {
  const info = readSignedManifestInfo(fs.readFileSync(metadataPath, 'utf8'))
  const verified = verifySignedUpdateManifest(info, {
    expectedVersion: info.version,
    expectedChannel: STABLE_CHANNEL,
  })
  const file = await verifyInstallerFile(installerPath, verified)
  return {
    version: verified.version,
    filename: verified.filename,
    size: verified.size,
    sha512: verified.sha512,
    verifiedKeyId: verified.keyId,
    installerBytes: file.bytes,
  }
}

async function main() {
  const metadata = argument('--metadata')
  const installer = argument('--installer')
  if (!metadata || !installer) throw new Error('--metadata and --installer are required')
  const result = await verifyFiles(path.resolve(metadata), path.resolve(installer))
  process.stdout.write(`${JSON.stringify(result, null, 2)}\n`)
}

if (require.main === module) {
  main().catch(error => {
    process.stderr.write(`signed update verification failed: ${error.code || 'ERROR'} ${error.message}\n`)
    process.exitCode = 1
  })
}

module.exports = { verifyFiles }
