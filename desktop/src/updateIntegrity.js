const crypto = require('crypto')
const fs = require('fs')
const path = require('path')

const UPDATE_PUBLIC_KEYS = require('./updatePublicKeys.json')

const SIGNED_PAYLOAD_SCHEMA = 'kb-ai-desktop-update/v1'
const STABLE_CHANNEL = 'stable'
const DETACHED_PUBLISHER_SENTINEL = 'KB-AI Detached Ed25519 Update'
const MAX_SIGNED_PAYLOAD_ENCODED_BYTES = 4096
const MAX_SIGNED_PAYLOAD_BYTES = 2048
const MAX_SIGNATURES = 32
const MAX_MANIFEST_FILES = 16
const MAX_INSTALLER_BYTES = 8 * 1024 * 1024 * 1024
const MAX_KEY_COUNT = 64

class UpdateIntegrityError extends Error {
  constructor(code, message) {
    super(message)
    this.name = 'UpdateIntegrityError'
    this.code = code
  }
}

function fail(code, message) {
  throw new UpdateIntegrityError(code, message)
}

function isPlainObject(value) {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return false
  const prototype = Object.getPrototypeOf(value)
  return prototype === Object.prototype || prototype === null
}

function requireExactKeys(value, keys, code, label) {
  if (!isPlainObject(value)) fail(code, `${label} must be an object`)
  const actual = Object.keys(value).sort()
  const expected = [...keys].sort()
  if (actual.length !== expected.length || actual.some((key, index) => key !== expected[index])) {
    fail(code, `${label} contains unexpected or missing fields`)
  }
}

function decodeBase64Url(value, maxEncodedBytes, maxDecodedBytes, code, label) {
  if (typeof value !== 'string' || value.length === 0 || value.length > maxEncodedBytes) {
    fail(code, `${label} is missing or too large`)
  }
  if (!/^[A-Za-z0-9_-]+$/.test(value)) fail(code, `${label} is not canonical base64url`)
  let decoded
  try {
    decoded = Buffer.from(value, 'base64url')
  } catch {
    fail(code, `${label} is not valid base64url`)
  }
  if (decoded.length === 0 || decoded.length > maxDecodedBytes || decoded.toString('base64url') !== value) {
    fail(code, `${label} is not canonical base64url`)
  }
  return decoded
}

function decodeBase64(value, maxDecodedBytes, code, label) {
  if (typeof value !== 'string' || value.length === 0 || value.length > Math.ceil(maxDecodedBytes / 3) * 4 + 4) {
    fail(code, `${label} is missing or too large`)
  }
  if (!/^(?:[A-Za-z0-9+/]{4})*(?:[A-Za-z0-9+/]{2}==|[A-Za-z0-9+/]{3}=)?$/.test(value)) {
    fail(code, `${label} is not canonical base64`)
  }
  const decoded = Buffer.from(value, 'base64')
  if (decoded.length === 0 || decoded.length > maxDecodedBytes || decoded.toString('base64') !== value) {
    fail(code, `${label} is not canonical base64`)
  }
  return decoded
}

function validateVersion(value, label = 'version') {
  if (typeof value !== 'string' || value.length === 0 || value.length > 64 || !/^[0-9A-Za-z][0-9A-Za-z.+-]*$/.test(value)) {
    fail('UPDATE_MANIFEST_INVALID_VERSION', `${label} is invalid`)
  }
  return value
}

function validateFilename(value) {
  if (typeof value !== 'string' || value.length === 0 || Buffer.byteLength(value, 'utf8') > 255) {
    fail('UPDATE_MANIFEST_INVALID_PATH', 'installer filename is missing or too long')
  }
  if (
    value === '.' ||
    value === '..' ||
    value !== path.posix.basename(value) ||
    value !== path.win32.basename(value) ||
    /[\x00-\x1f\x7f]/.test(value) ||
    !value.toLowerCase().endsWith('.exe')
  ) {
    fail('UPDATE_MANIFEST_INVALID_PATH', 'installer filename must be a plain .exe basename')
  }
  return value
}

function validateSha512(value, label = 'sha512') {
  const decoded = decodeBase64(value, 64, 'UPDATE_MANIFEST_INVALID_HASH', label)
  if (decoded.length !== 64) fail('UPDATE_MANIFEST_INVALID_HASH', `${label} must contain a SHA-512 digest`)
  return value
}

function selectInstallerFile(updateInfo) {
  // This product ships a full NSIS installer only. electron-updater treats a
  // top-level `packages` object as a web-installer payload and can pass that
  // separately to the installer. It is intentionally outside our signed v1
  // payload, so fail closed instead of allowing an unsigned second artifact.
  if (updateInfo?.packages != null) {
    fail('UPDATE_MANIFEST_WEB_INSTALLER_FORBIDDEN', 'web-installer packages are not supported')
  }
  const files = updateInfo?.files
  if (!Array.isArray(files) || files.length !== 1 || files.length > MAX_MANIFEST_FILES) {
    fail('UPDATE_MANIFEST_INVALID_FILES', 'manifest must contain exactly one full installer file')
  }
  const installer = files[0]
  requireExactKeys(installer, ['url', 'sha512', 'size'], 'UPDATE_MANIFEST_INVALID_FILES', 'installer file entry')
  const filename = validateFilename(installer.url)
  const size = installer.size
  if (!Number.isSafeInteger(size) || size <= 0 || size > MAX_INSTALLER_BYTES) {
    fail('UPDATE_MANIFEST_INVALID_SIZE', 'installer size is invalid')
  }
  const sha512 = validateSha512(installer.sha512, 'installer sha512')
  if (updateInfo.path !== undefined && updateInfo.path !== filename) {
    fail('UPDATE_MANIFEST_PATH_MISMATCH', 'legacy manifest path does not match the signed installer')
  }
  if (updateInfo.sha512 !== undefined && updateInfo.sha512 !== sha512) {
    fail('UPDATE_MANIFEST_HASH_MISMATCH', 'legacy manifest hash does not match the signed installer')
  }
  return { filename, size, sha512 }
}

function canonicalSignedPayload(payload) {
  return JSON.stringify({
    schema: payload.schema,
    channel: payload.channel,
    version: payload.version,
    filename: payload.filename,
    size: payload.size,
    sha512: payload.sha512,
  })
}

function publicKeyFor(publicKeys, keyId) {
  if (!isPlainObject(publicKeys) || Object.keys(publicKeys).length > MAX_KEY_COUNT) {
    fail('UPDATE_KEYRING_INVALID', 'update public-key map is invalid')
  }
  const encoded = publicKeys[keyId]
  if (encoded === undefined) return null
  const der = decodeBase64(encoded, 256, 'UPDATE_PUBLIC_KEY_INVALID', `public key ${keyId}`)
  let key
  try {
    key = crypto.createPublicKey({ key: der, format: 'der', type: 'spki' })
  } catch {
    fail('UPDATE_PUBLIC_KEY_INVALID', `public key ${keyId} is not valid SPKI`)
  }
  if (key.asymmetricKeyType !== 'ed25519') {
    fail('UPDATE_PUBLIC_KEY_INVALID', `public key ${keyId} is not Ed25519`)
  }
  return key
}

function verifySignedUpdateManifest(updateInfo, options = {}) {
  if (!isPlainObject(updateInfo)) fail('UPDATE_MANIFEST_INVALID', 'update manifest must be an object')
  const manifestVersion = validateVersion(updateInfo.version, 'manifest version')
  const expectedVersion = String(options.expectedVersion || '')
  if (expectedVersion && manifestVersion !== expectedVersion) {
    fail('UPDATE_MANIFEST_VERSION_MISMATCH', 'manifest version does not match the approved version')
  }
  const expectedChannel = String(options.expectedChannel || STABLE_CHANNEL)
  if (expectedChannel !== STABLE_CHANNEL) fail('UPDATE_CHANNEL_INVALID', 'only the stable update channel is supported')
  const installer = selectInstallerFile(updateInfo)

  const payloadBytes = decodeBase64Url(
    updateInfo.kbSignedPayload,
    MAX_SIGNED_PAYLOAD_ENCODED_BYTES,
    MAX_SIGNED_PAYLOAD_BYTES,
    'UPDATE_SIGNED_PAYLOAD_INVALID',
    'kbSignedPayload',
  )
  let payload
  try {
    payload = JSON.parse(new TextDecoder('utf-8', { fatal: true }).decode(payloadBytes))
  } catch {
    fail('UPDATE_SIGNED_PAYLOAD_INVALID', 'kbSignedPayload is not valid UTF-8 JSON')
  }
  requireExactKeys(
    payload,
    ['schema', 'channel', 'version', 'filename', 'size', 'sha512'],
    'UPDATE_SIGNED_PAYLOAD_INVALID',
    'signed payload',
  )
  if (Buffer.from(canonicalSignedPayload(payload), 'utf8').compare(payloadBytes) !== 0) {
    fail('UPDATE_SIGNED_PAYLOAD_NONCANONICAL', 'signed payload is not canonical JSON')
  }
  if (payload.schema !== SIGNED_PAYLOAD_SCHEMA) fail('UPDATE_SIGNED_PAYLOAD_SCHEMA_MISMATCH', 'signed payload schema is unsupported')
  if (payload.channel !== expectedChannel) fail('UPDATE_SIGNED_PAYLOAD_CHANNEL_MISMATCH', 'signed payload channel does not match')
  if (validateVersion(payload.version, 'signed version') !== manifestVersion) {
    fail('UPDATE_SIGNED_PAYLOAD_VERSION_MISMATCH', 'signed payload version does not match the manifest')
  }
  if (validateFilename(payload.filename) !== installer.filename) {
    fail('UPDATE_SIGNED_PAYLOAD_PATH_MISMATCH', 'signed payload filename does not match the manifest')
  }
  if (payload.size !== installer.size) fail('UPDATE_SIGNED_PAYLOAD_SIZE_MISMATCH', 'signed payload size does not match the manifest')
  if (validateSha512(payload.sha512, 'signed sha512') !== installer.sha512) {
    fail('UPDATE_SIGNED_PAYLOAD_HASH_MISMATCH', 'signed payload hash does not match the manifest')
  }

  const signatures = updateInfo.kbSignatures
  if (!Array.isArray(signatures) || signatures.length === 0 || signatures.length > MAX_SIGNATURES) {
    fail('UPDATE_SIGNATURES_INVALID', 'kbSignatures must be a bounded non-empty array')
  }
  const seenKeyIds = new Set()
  let knownKeyCount = 0
  let validKeyId = ''
  for (const signatureInfo of signatures) {
    requireExactKeys(signatureInfo, ['keyId', 'algorithm', 'signature'], 'UPDATE_SIGNATURE_INVALID', 'signature entry')
    const keyId = signatureInfo.keyId
    if (typeof keyId !== 'string' || !/^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$/.test(keyId) || seenKeyIds.has(keyId)) {
      fail('UPDATE_SIGNATURE_INVALID', 'signature keyId is invalid or duplicated')
    }
    seenKeyIds.add(keyId)
    if (signatureInfo.algorithm !== 'ed25519') fail('UPDATE_SIGNATURE_INVALID', 'signature algorithm must be ed25519')
    const signature = decodeBase64Url(signatureInfo.signature, 128, 64, 'UPDATE_SIGNATURE_INVALID', `signature ${keyId}`)
    if (signature.length !== 64) fail('UPDATE_SIGNATURE_INVALID', 'Ed25519 signature must be 64 bytes')
    const key = publicKeyFor(options.publicKeys || UPDATE_PUBLIC_KEYS, keyId)
    if (!key) continue
    knownKeyCount += 1
    if (!validKeyId && crypto.verify(null, payloadBytes, key, signature)) validKeyId = keyId
  }
  if (knownKeyCount === 0) fail('UPDATE_SIGNATURE_UNKNOWN_KEY', 'manifest is not signed by a known update key')
  if (!validKeyId) fail('UPDATE_SIGNATURE_INVALID', 'manifest signature verification failed')

  return Object.freeze({
    schema: SIGNED_PAYLOAD_SCHEMA,
    channel: expectedChannel,
    version: manifestVersion,
    filename: installer.filename,
    size: installer.size,
    sha512: installer.sha512,
    keyId: validKeyId,
    signedPayload: updateInfo.kbSignedPayload,
  })
}

async function verifyInstallerFile(filePath, verifiedManifest, options = {}) {
  if (typeof filePath !== 'string' || filePath.length === 0 || filePath.length > 32767) {
    fail('UPDATE_FILE_INVALID', 'downloaded installer path is invalid')
  }
  if (!verifiedManifest || verifiedManifest.schema !== SIGNED_PAYLOAD_SCHEMA) {
    fail('UPDATE_MANIFEST_NOT_VERIFIED', 'no verified update manifest is available')
  }
  const actualFilename = path.basename(filePath).toLowerCase()
  const expectedFilename = verifiedManifest.filename.toLowerCase()
  const temporaryPrefixPattern = /^(?:[0-2]-){0,3}temp-/
  const allowedTemporaryFilename = options.allowTemporaryFilename === true &&
    temporaryPrefixPattern.test(actualFilename) &&
    actualFilename.replace(temporaryPrefixPattern, '') === expectedFilename
  if (actualFilename !== expectedFilename && !allowedTemporaryFilename) {
    fail('UPDATE_FILE_PATH_MISMATCH', 'downloaded installer filename does not match the signed manifest')
  }
  let before
  try {
    before = await fs.promises.lstat(filePath)
  } catch {
    fail('UPDATE_FILE_MISSING', 'downloaded installer is missing')
  }
  if (!before.isFile() || before.isSymbolicLink() || before.size !== verifiedManifest.size) {
    fail('UPDATE_FILE_SIZE_MISMATCH', 'downloaded installer size does not match the signed manifest')
  }

  const hash = crypto.createHash('sha512')
  let bytesRead = 0
  try {
    for await (const chunk of fs.createReadStream(filePath, { highWaterMark: 1024 * 1024 })) {
      bytesRead += chunk.length
      if (bytesRead > verifiedManifest.size) fail('UPDATE_FILE_SIZE_MISMATCH', 'downloaded installer grew while being verified')
      hash.update(chunk)
    }
  } catch (error) {
    if (error instanceof UpdateIntegrityError) throw error
    fail('UPDATE_FILE_READ_FAILED', 'downloaded installer could not be read')
  }
  let after
  try {
    after = await fs.promises.lstat(filePath)
  } catch {
    fail('UPDATE_FILE_MISSING', 'downloaded installer disappeared during verification')
  }
  if (
    bytesRead !== verifiedManifest.size ||
    after.size !== verifiedManifest.size ||
    after.mtimeMs !== before.mtimeMs ||
    after.ctimeMs !== before.ctimeMs ||
    !after.isFile() ||
    after.isSymbolicLink()
  ) {
    fail('UPDATE_FILE_CHANGED', 'downloaded installer changed during verification')
  }
  const actualDigest = hash.digest()
  const expectedDigest = Buffer.from(verifiedManifest.sha512, 'base64')
  if (actualDigest.length !== expectedDigest.length || !crypto.timingSafeEqual(actualDigest, expectedDigest)) {
    fail('UPDATE_FILE_HASH_MISMATCH', 'downloaded installer hash does not match the signed manifest')
  }
  return { bytes: bytesRead, sha512: actualDigest.toString('base64') }
}

module.exports = {
  DETACHED_PUBLISHER_SENTINEL,
  SIGNED_PAYLOAD_SCHEMA,
  STABLE_CHANNEL,
  UPDATE_PUBLIC_KEYS,
  UpdateIntegrityError,
  canonicalSignedPayload,
  verifyInstallerFile,
  verifySignedUpdateManifest,
}
