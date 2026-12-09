const test = require('node:test')
const assert = require('node:assert/strict')
const crypto = require('node:crypto')
const fs = require('node:fs')
const os = require('node:os')
const path = require('node:path')

const {
  SIGNED_PAYLOAD_SCHEMA,
  canonicalSignedPayload,
  verifyInstallerFile,
  verifySignedUpdateManifest,
} = require('../src/updateIntegrity')

function signedFixture(content = Buffer.from('trusted desktop installer')) {
  const { publicKey, privateKey } = crypto.generateKeyPairSync('ed25519')
  const filename = 'KB-AI-Desktop-Setup-1.5.3.exe'
  const sha512 = crypto.createHash('sha512').update(content).digest('base64')
  const payload = {
    schema: SIGNED_PAYLOAD_SCHEMA,
    channel: 'stable',
    version: '1.5.3',
    filename,
    size: content.length,
    sha512,
  }
  const payloadBytes = Buffer.from(canonicalSignedPayload(payload), 'utf8')
  const manifest = {
    version: payload.version,
    files: [{ url: filename, size: content.length, sha512 }],
    path: filename,
    sha512,
    kbSignedPayload: payloadBytes.toString('base64url'),
    kbSignatures: [{
      keyId: 'test-key-1',
      algorithm: 'ed25519',
      signature: crypto.sign(null, payloadBytes, privateKey).toString('base64url'),
    }],
  }
  const publicKeys = {
    'test-key-1': publicKey.export({ type: 'spki', format: 'der' }).toString('base64'),
  }
  return { content, manifest, payload, privateKey, publicKeys }
}

function clone(value) {
  return JSON.parse(JSON.stringify(value))
}

test('accepts a canonical manifest signed by a trusted Ed25519 key', () => {
  const fixture = signedFixture()
  const verified = verifySignedUpdateManifest(fixture.manifest, {
    expectedVersion: '1.5.3',
    expectedChannel: 'stable',
    publicKeys: fixture.publicKeys,
  })
  assert.equal(verified.version, '1.5.3')
  assert.equal(verified.filename, fixture.payload.filename)
  assert.equal(verified.size, fixture.content.length)
  assert.equal(verified.sha512, fixture.payload.sha512)
  assert.equal(verified.keyId, 'test-key-1')
})

test('rejects an unsigned manifest and a bad Ed25519 signature', () => {
  const fixture = signedFixture()
  const unsigned = clone(fixture.manifest)
  delete unsigned.kbSignedPayload
  delete unsigned.kbSignatures
  assert.throws(
    () => verifySignedUpdateManifest(unsigned, { expectedVersion: '1.5.3', publicKeys: fixture.publicKeys }),
    error => error.code === 'UPDATE_SIGNED_PAYLOAD_INVALID',
  )

  const badSignature = clone(fixture.manifest)
  const decoded = Buffer.from(badSignature.kbSignatures[0].signature, 'base64url')
  decoded[0] ^= 0xff
  badSignature.kbSignatures[0].signature = decoded.toString('base64url')
  assert.throws(
    () => verifySignedUpdateManifest(badSignature, { expectedVersion: '1.5.3', publicKeys: fixture.publicKeys }),
    error => error.code === 'UPDATE_SIGNATURE_INVALID',
  )
})

test('rejects a manifest signed only by an unknown key', () => {
  const fixture = signedFixture()
  assert.throws(
    () => verifySignedUpdateManifest(fixture.manifest, {
      expectedVersion: '1.5.3',
      publicKeys: { 'another-key': fixture.publicKeys['test-key-1'] },
    }),
    error => error.code === 'UPDATE_SIGNATURE_UNKNOWN_KEY',
  )
})

test('rejects signed-payload mismatches for version, path, size and hash', () => {
  const fixture = signedFixture()
  const cases = [
    ['version', manifest => { manifest.version = '1.5.4' }],
    ['path', manifest => {
      manifest.files[0].url = 'KB-AI-Desktop-Setup-1.5.3-other.exe'
      manifest.path = manifest.files[0].url
    }],
    ['size', manifest => { manifest.files[0].size += 1 }],
    ['hash', manifest => {
      manifest.files[0].sha512 = Buffer.alloc(64, 7).toString('base64')
      manifest.sha512 = manifest.files[0].sha512
    }],
  ]
  for (const [label, mutate] of cases) {
    const manifest = clone(fixture.manifest)
    mutate(manifest)
    assert.throws(
      () => verifySignedUpdateManifest(manifest, { publicKeys: fixture.publicKeys }),
      error => error.code?.includes('MISMATCH'),
      label,
    )
  }
})

test('rejects an unsigned web-installer package beside the signed full installer', () => {
  const fixture = signedFixture()
  fixture.manifest.packages = {
    x64: {
      path: 'attacker-package.7z',
      sha512: Buffer.alloc(64, 3).toString('base64'),
    },
  }
  assert.throws(
    () => verifySignedUpdateManifest(fixture.manifest, { publicKeys: fixture.publicKeys }),
    error => error.code === 'UPDATE_MANIFEST_WEB_INSTALLER_FORBIDDEN',
  )
})

test('rejects installer entry flags that could change execution privileges', () => {
  const fixture = signedFixture()
  fixture.manifest.files[0].isAdminRightsRequired = true
  assert.throws(
    () => verifySignedUpdateManifest(fixture.manifest, { publicKeys: fixture.publicKeys }),
    error => error.code === 'UPDATE_MANIFEST_INVALID_FILES',
  )
})

test('rejects non-canonical or oversized signed metadata', () => {
  const fixture = signedFixture()
  const nonCanonical = clone(fixture.manifest)
  const prettyPayload = Buffer.from(JSON.stringify(fixture.payload, null, 2), 'utf8')
  nonCanonical.kbSignedPayload = prettyPayload.toString('base64url')
  nonCanonical.kbSignatures[0].signature = crypto.sign(null, prettyPayload, fixture.privateKey).toString('base64url')
  assert.throws(
    () => verifySignedUpdateManifest(nonCanonical, { publicKeys: fixture.publicKeys }),
    error => error.code === 'UPDATE_SIGNED_PAYLOAD_NONCANONICAL',
  )

  const oversized = clone(fixture.manifest)
  oversized.kbSignedPayload = Buffer.alloc(4097, 1).toString('base64url')
  assert.throws(
    () => verifySignedUpdateManifest(oversized, { publicKeys: fixture.publicKeys }),
    error => error.code === 'UPDATE_SIGNED_PAYLOAD_INVALID',
  )
})

test('hashes the actual installer and rejects a tampered downloaded file', async () => {
  const fixture = signedFixture()
  const verified = verifySignedUpdateManifest(fixture.manifest, { publicKeys: fixture.publicKeys })
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'kb-update-integrity-'))
  const installer = path.join(root, fixture.payload.filename)
  try {
    fs.writeFileSync(installer, fixture.content)
    const valid = await verifyInstallerFile(installer, verified)
    assert.equal(valid.bytes, fixture.content.length)

    const tampered = Buffer.from(fixture.content)
    tampered[0] ^= 0xff
    fs.writeFileSync(installer, tampered)
    await assert.rejects(
      verifyInstallerFile(installer, verified),
      error => error.code === 'UPDATE_FILE_HASH_MISMATCH',
    )
  } finally {
    fs.rmSync(root, { recursive: true, force: true })
  }
})
