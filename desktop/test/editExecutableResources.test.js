const test = require('node:test')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const os = require('node:os')
const path = require('node:path')

const { __test } = require('../scripts/editExecutableResources')

test('signed builds require an updater publisher identity', () => {
  assert.throws(
    () => __test.writeUpdaterPublisherName('C:/missing', '', true),
    /KB_DESKTOP_PUBLISHER_NAME/,
  )
})

test('updater publisher identity is embedded in app-update.yml', () => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'kb-updater-config-'))
  const resources = path.join(root, 'resources')
  const config = path.join(resources, 'app-update.yml')
  fs.mkdirSync(resources, { recursive: true })
  fs.writeFileSync(config, 'provider: generic\nurl: https://updates.example.test/\n', 'utf8')
  try {
    assert.equal(__test.writeUpdaterPublisherName(root, 'CN=KB Test, O=KB AI', true), true)
    const updated = fs.readFileSync(config, 'utf8')
    assert.match(updated, /publisherName: "CN=KB Test, O=KB AI"/)
  } finally {
    fs.rmSync(root, { recursive: true, force: true })
  }
})

test('detached builds embed the fixed Ed25519 publisher sentinel', () => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'kb-updater-detached-config-'))
  const resources = path.join(root, 'resources')
  const config = path.join(resources, 'app-update.yml')
  fs.mkdirSync(resources, { recursive: true })
  fs.writeFileSync(config, 'provider: generic\nurl: https://updates.example.test/\n', 'utf8')
  try {
    assert.equal(__test.writeUpdaterPublisherName(root, '', false), true)
    const updated = fs.readFileSync(config, 'utf8')
    assert.match(updated, new RegExp(`publisherName: ${JSON.stringify(__test.DETACHED_PUBLISHER_SENTINEL)}`))
  } finally {
    fs.rmSync(root, { recursive: true, force: true })
  }
})

test('desktop update trust mode rejects contradictory signing configuration', () => {
  const previous = process.env.KB_DESKTOP_UPDATE_TRUST_MODE
  try {
    process.env.KB_DESKTOP_UPDATE_TRUST_MODE = 'authenticode'
    assert.throws(() => __test.resolveUpdateTrustMode(false), /KB_DESKTOP_REQUIRE_SIGNING=1/)
    process.env.KB_DESKTOP_UPDATE_TRUST_MODE = 'detached_ed25519'
    assert.throws(() => __test.resolveUpdateTrustMode(true), /must not enable Authenticode signing/)
    assert.equal(__test.resolveUpdateTrustMode(false), 'detached_ed25519')
  } finally {
    if (previous === undefined) delete process.env.KB_DESKTOP_UPDATE_TRUST_MODE
    else process.env.KB_DESKTOP_UPDATE_TRUST_MODE = previous
  }
})
