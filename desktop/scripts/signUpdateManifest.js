const crypto = require('crypto')
const fs = require('fs')
const path = require('path')

const PAYLOAD_SCHEMA = 'kb-ai-desktop-update/v1'

function argumentsFor(name) {
  const values = []
  for (let index = 0; index < process.argv.length; index += 1) {
    if (process.argv[index] === name) values.push(String(process.argv[index + 1] || ''))
  }
  return values
}

function argument(name, fallback = '') {
  return argumentsFor(name)[0] || fallback
}

function yamlScalar(value) {
  const text = String(value || '').trim()
  if ((text.startsWith("'") && text.endsWith("'")) || (text.startsWith('"') && text.endsWith('"'))) {
    return text.slice(1, -1)
  }
  return text
}

function uniqueMatch(text, pattern, label) {
  const matches = [...text.matchAll(pattern)]
  if (matches.length !== 1) throw new Error(`latest.yml must contain exactly one ${label}`)
  return yamlScalar(matches[0][1])
}

function readManifestFields(text) {
  if (/^packages\s*:/m.test(text)) {
    throw new Error('latest.yml web-installer packages are not supported')
  }
  const filesBlock = text.match(/^files:\s*\r?\n((?:[ \t].*(?:\r?\n|$))*)/m)
  const fileLines = String(filesBlock?.[1] || '')
    .split(/\r?\n/)
    .filter(line => line.length > 0)
  if (
    fileLines.length !== 3 ||
    !/^ {2}- url:\s*\S+\s*$/.test(fileLines[0]) ||
    !/^ {4}sha512:\s*\S+\s*$/.test(fileLines[1]) ||
    !/^ {4}size:\s*\d+\s*$/.test(fileLines[2])
  ) {
    throw new Error('latest.yml must contain one full installer entry with only url, sha512, and size')
  }
  const version = uniqueMatch(text, /^version:\s*(.+?)\s*$/gm, 'root version')
  const rootPath = uniqueMatch(text, /^path:\s*(.+?)\s*$/gm, 'root path')
  const rootSha512 = uniqueMatch(text, /^sha512:\s*(.+?)\s*$/gm, 'root SHA-512')
  const fileUrl = uniqueMatch(text, /^\s{2}-\s+url:\s*(.+?)\s*$/gm, 'installer file entry')
  const fileSha512 = uniqueMatch(text, /^\s{4}sha512:\s*(.+?)\s*$/gm, 'installer entry SHA-512')
  const fileSizeText = uniqueMatch(text, /^\s{4}size:\s*(.+?)\s*$/gm, 'installer entry size')
  const size = Number(fileSizeText)
  if (!Number.isSafeInteger(size) || size <= 0) throw new Error('installer entry size must be a positive safe integer')
  if (rootPath !== fileUrl || path.basename(fileUrl) !== fileUrl) {
    throw new Error('latest.yml installer path must be one plain filename')
  }
  if (rootSha512 !== fileSha512 || !/^[A-Za-z0-9+/]{86}==$/.test(rootSha512)) {
    throw new Error('latest.yml installer SHA-512 fields must contain the same base64 digest')
  }
  return { version, filename: fileUrl, size, sha512: rootSha512 }
}

function readSignedManifestInfo(text) {
  const fields = readManifestFields(text)
  const kbSignedPayload = uniqueMatch(text, /^kbSignedPayload:\s*(.+?)\s*$/gm, 'kbSignedPayload')
  if (!/^[A-Za-z0-9_-]{1,4096}$/.test(kbSignedPayload)) {
    throw new Error('kbSignedPayload must be bounded canonical base64url')
  }
  const signatures = []
  const signaturePattern = /^\s{2}-\s+keyId:\s*([A-Za-z0-9._-]+)\s*\r?\n\s{4}algorithm:\s*([^\s]+)\s*\r?\n\s{4}signature:\s*([A-Za-z0-9_-]+)\s*$/gm
  for (const match of text.matchAll(signaturePattern)) {
    signatures.push({ keyId: match[1], algorithm: match[2], signature: match[3] })
  }
  const declaredEntries = (text.match(/^\s{2}-\s+keyId:/gm) || []).length
  if (!signatures.length || signatures.length !== declaredEntries) {
    throw new Error('kbSignatures is missing or malformed')
  }
  return {
    version: fields.version,
    files: [{ url: fields.filename, size: fields.size, sha512: fields.sha512 }],
    path: fields.filename,
    sha512: fields.sha512,
    kbSignedPayload,
    kbSignatures: signatures,
  }
}

function parseSigner(value) {
  const separator = value.indexOf('=')
  const keyId = separator > 0 ? value.slice(0, separator) : ''
  const privateKeyPath = separator > 0 ? value.slice(separator + 1) : ''
  if (!/^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$/.test(keyId) || !privateKeyPath) {
    throw new Error('--signer must use KEY_ID=ABSOLUTE_PRIVATE_KEY_PATH')
  }
  return { keyId, privateKeyPath: path.resolve(privateKeyPath) }
}

function signManifest({ metadataPath, channel, signers }) {
  const original = fs.readFileSync(metadataPath, 'utf8')
  if (/^kbSignedPayload:/m.test(original) || /^kbSignatures:/m.test(original)) {
    throw new Error('latest.yml is already signed; rebuild it before signing again')
  }
  const fields = readManifestFields(original)
  if (!/^[a-z0-9._-]{1,32}$/.test(channel)) throw new Error('channel is invalid')
  if (!signers.length) throw new Error('at least one --signer is required')
  if (signers.length > 32) throw new Error('at most 32 update signatures are supported')

  const payload = Buffer.from(JSON.stringify({
    schema: PAYLOAD_SCHEMA,
    channel,
    version: fields.version,
    filename: fields.filename,
    size: fields.size,
    sha512: fields.sha512,
  }), 'utf8')
  const seen = new Set()
  const signatures = signers.map(({ keyId, privateKeyPath }) => {
    if (seen.has(keyId)) throw new Error(`duplicate signer key id: ${keyId}`)
    seen.add(keyId)
    const privateKey = crypto.createPrivateKey(fs.readFileSync(privateKeyPath))
    if (privateKey.asymmetricKeyType !== 'ed25519') throw new Error(`${keyId} is not an Ed25519 private key`)
    const signature = crypto.sign(null, payload, privateKey)
    if (signature.length !== 64) throw new Error(`${keyId} produced an invalid Ed25519 signature`)
    return { keyId, algorithm: 'ed25519', signature: signature.toString('base64url') }
  })

  const appended = [
    original.replace(/\s*$/, ''),
    `kbSignedPayload: ${payload.toString('base64url')}`,
    'kbSignatures:',
    ...signatures.flatMap(item => [
      `  - keyId: ${item.keyId}`,
      `    algorithm: ${item.algorithm}`,
      `    signature: ${item.signature}`,
    ]),
    '',
  ].join('\n')
  const temp = `${metadataPath}.signed-${process.pid}.tmp`
  fs.writeFileSync(temp, appended, { encoding: 'utf8', flag: 'wx' })
  fs.renameSync(temp, metadataPath)
  return { ...fields, schema: PAYLOAD_SCHEMA, channel, keyIds: signatures.map(item => item.keyId) }
}

function main() {
  const metadataPath = path.resolve(argument('--metadata'))
  if (!argument('--metadata')) throw new Error('--metadata is required')
  const signers = argumentsFor('--signer').map(parseSigner)
  const result = signManifest({ metadataPath, channel: argument('--channel', 'stable'), signers })
  process.stdout.write(`${JSON.stringify({ metadataPath, ...result }, null, 2)}\n`)
}

if (require.main === module) {
  try {
    main()
  } catch (error) {
    process.stderr.write(`update manifest signing failed: ${error.message}\n`)
    process.exitCode = 1
  }
}

module.exports = { PAYLOAD_SCHEMA, readManifestFields, readSignedManifestInfo, signManifest }
