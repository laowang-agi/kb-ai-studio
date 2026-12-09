const test = require('node:test')
const assert = require('node:assert/strict')
const crypto = require('node:crypto')
const fs = require('node:fs')
const os = require('node:os')
const path = require('node:path')

const { PAYLOAD_SCHEMA, readSignedManifestInfo, signManifest } = require('../scripts/signUpdateManifest')

test('release signer binds exact electron-updater fields and supports rotation signatures', () => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'kb-update-sign-'))
  try {
    const metadataPath = path.join(root, 'latest.yml')
    fs.writeFileSync(metadataPath, [
      'version: 2.0.0',
      'files:',
      '  - url: KB-AI-Desktop-Setup-2.0.0.exe',
      `    sha512: ${Buffer.alloc(64, 7).toString('base64')}`,
      '    size: 123456',
      'path: KB-AI-Desktop-Setup-2.0.0.exe',
      `sha512: ${Buffer.alloc(64, 7).toString('base64')}`,
      '',
    ].join('\n'))
    const signers = ['k1', 'k2'].map(keyId => {
      const { privateKey } = crypto.generateKeyPairSync('ed25519')
      const privateKeyPath = path.join(root, `${keyId}.pem`)
      fs.writeFileSync(privateKeyPath, privateKey.export({ format: 'pem', type: 'pkcs8' }))
      return { keyId, privateKeyPath }
    })

    const report = signManifest({ metadataPath, channel: 'stable', signers })
    const text = fs.readFileSync(metadataPath, 'utf8')

    assert.equal(report.schema, PAYLOAD_SCHEMA)
    assert.deepEqual(report.keyIds, ['k1', 'k2'])
    assert.match(text, /^kbSignedPayload: [A-Za-z0-9_-]+$/m)
    assert.equal((text.match(/algorithm: ed25519/g) || []).length, 2)
    const parsed = readSignedManifestInfo(text)
    assert.equal(parsed.version, '2.0.0')
    assert.equal(parsed.kbSignatures.length, 2)
    assert.throws(() => signManifest({ metadataPath, channel: 'stable', signers }), /already signed/)
  } finally {
    fs.rmSync(root, { recursive: true, force: true })
  }
})

test('release signer refuses web-installer package metadata', () => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'kb-update-sign-web-'))
  try {
    const metadataPath = path.join(root, 'latest.yml')
    fs.writeFileSync(metadataPath, [
      'version: 2.0.0',
      'files:',
      '  - url: KB-AI-Desktop-Setup-2.0.0.exe',
      `    sha512: ${Buffer.alloc(64, 7).toString('base64')}`,
      '    size: 123456',
      'path: KB-AI-Desktop-Setup-2.0.0.exe',
      `sha512: ${Buffer.alloc(64, 7).toString('base64')}`,
      'packages:',
      '  x64:',
      '    path: untrusted-package.7z',
      '',
    ].join('\n'))
    const { privateKey } = crypto.generateKeyPairSync('ed25519')
    const privateKeyPath = path.join(root, 'k1.pem')
    fs.writeFileSync(privateKeyPath, privateKey.export({ format: 'pem', type: 'pkcs8' }))

    assert.throws(
      () => signManifest({ metadataPath, channel: 'stable', signers: [{ keyId: 'k1', privateKeyPath }] }),
      /web-installer packages are not supported/,
    )
  } finally {
    fs.rmSync(root, { recursive: true, force: true })
  }
})

test('release signer refuses installer execution-control fields', () => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'kb-update-sign-admin-'))
  try {
    const metadataPath = path.join(root, 'latest.yml')
    fs.writeFileSync(metadataPath, [
      'version: 2.0.0',
      'files:',
      '  - url: KB-AI-Desktop-Setup-2.0.0.exe',
      `    sha512: ${Buffer.alloc(64, 7).toString('base64')}`,
      '    size: 123456',
      '    isAdminRightsRequired: true',
      'path: KB-AI-Desktop-Setup-2.0.0.exe',
      `sha512: ${Buffer.alloc(64, 7).toString('base64')}`,
      '',
    ].join('\n'))
    const { privateKey } = crypto.generateKeyPairSync('ed25519')
    const privateKeyPath = path.join(root, 'k1.pem')
    fs.writeFileSync(privateKeyPath, privateKey.export({ format: 'pem', type: 'pkcs8' }))

    assert.throws(
      () => signManifest({ metadataPath, channel: 'stable', signers: [{ keyId: 'k1', privateKeyPath }] }),
      /only url, sha512, and size/,
    )
  } finally {
    fs.rmSync(root, { recursive: true, force: true })
  }
})
