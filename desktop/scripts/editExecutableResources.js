const fs = require('fs')
const path = require('path')
const PELibrary = require('pe-library')
const ResEdit = require('resedit')
const { spawnSync } = require('child_process')
const { DETACHED_PUBLISHER_SENTINEL } = require('../src/updateIntegrity')

function numericVersion(value) {
  const parts = String(value || '').split('.').map(part => Number.parseInt(part, 10) || 0)
  while (parts.length < 4) parts.push(0)
  return parts.slice(0, 4)
}

function findSignTool() {
  const configured = String(process.env.KB_DESKTOP_SIGNTOOL || '').trim()
  if (configured && fs.existsSync(configured)) return configured
  const kitsRoot = path.join(process.env['ProgramFiles(x86)'] || 'C:\\Program Files (x86)', 'Windows Kits', '10', 'bin')
  if (!fs.existsSync(kitsRoot)) return ''
  const versions = fs.readdirSync(kitsRoot, { withFileTypes: true })
    .filter(item => item.isDirectory())
    .map(item => item.name)
    .sort((left, right) => right.localeCompare(left, undefined, { numeric: true }))
  for (const version of versions) {
    const candidate = path.join(kitsRoot, version, 'x64', 'signtool.exe')
    if (fs.existsSync(candidate)) return candidate
  }
  return ''
}

function signExecutable(target) {
  const thumbprint = String(process.env.KB_DESKTOP_SIGN_CERT_SHA1 || '').replace(/\s+/g, '')
  const pfxPath = String(process.env.KB_DESKTOP_SIGN_PFX || '').trim()
  const requireSigning = process.env.KB_DESKTOP_REQUIRE_SIGNING === '1'
  if (!thumbprint && !pfxPath) {
    if (requireSigning) throw new Error('Desktop signing is required, but no certificate was configured')
    return false
  }
  const signTool = findSignTool()
  if (!signTool) throw new Error('signtool.exe was not found')
  const args = ['sign', '/fd', 'SHA256', '/td', 'SHA256', '/tr', process.env.KB_DESKTOP_TIMESTAMP_URL || 'http://timestamp.digicert.com']
  if (thumbprint) {
    args.push('/sha1', thumbprint)
  } else {
    if (!fs.existsSync(pfxPath)) throw new Error('Configured desktop signing PFX does not exist')
    args.push('/f', pfxPath)
    const password = String(process.env.KB_DESKTOP_SIGN_PFX_PASSWORD || '')
    if (password) args.push('/p', password)
  }
  args.push(target)
  const result = spawnSync(signTool, args, { windowsHide: true, stdio: 'inherit' })
  if (result.status !== 0) throw new Error(`Authenticode signing failed for ${path.basename(target)}`)
  return true
}

function resolveUpdateTrustMode(requireSigning) {
  const configured = String(process.env.KB_DESKTOP_UPDATE_TRUST_MODE || '').trim().toLowerCase()
  const mode = configured || (requireSigning ? 'authenticode' : 'detached_ed25519')
  if (!['authenticode', 'detached_ed25519'].includes(mode)) {
    throw new Error('KB_DESKTOP_UPDATE_TRUST_MODE must be authenticode or detached_ed25519')
  }
  if (mode === 'authenticode' && !requireSigning) {
    throw new Error('Authenticode update mode requires KB_DESKTOP_REQUIRE_SIGNING=1')
  }
  if (mode === 'detached_ed25519' && requireSigning) {
    throw new Error('Detached Ed25519 update mode must not enable Authenticode signing')
  }
  return mode
}

function writeUpdaterPublisherName(appOutDir, publisherName, requireSigning, trustMode = resolveUpdateTrustMode(requireSigning)) {
  const configPath = path.join(appOutDir, 'resources', 'app-update.yml')
  const effectivePublisherName = trustMode === 'detached_ed25519' ? DETACHED_PUBLISHER_SENTINEL : publisherName
  if (!effectivePublisherName) {
    if (requireSigning) {
      throw new Error('KB_DESKTOP_PUBLISHER_NAME must contain the signing certificate subject')
    }
    return false
  }
  if (!fs.existsSync(configPath)) {
    throw new Error(`Updater configuration is missing: ${configPath}`)
  }
  const current = fs.readFileSync(configPath, 'utf8')
  const line = `publisherName: ${JSON.stringify(effectivePublisherName)}`
  const updated = /(?:^|\n)publisherName:[^\r\n]*/.test(current)
    ? current.replace(/(^|\n)publisherName:[^\r\n]*/, `$1${line}`)
    : `${current.replace(/\s*$/, '')}\n${line}\n`
  fs.writeFileSync(configPath, updated, 'utf8')
  return true
}

function findAppBundles(root) {
  if (!fs.existsSync(root)) return []
  const found = []
  const visit = current => {
    for (const entry of fs.readdirSync(current, { withFileTypes: true })) {
      const candidate = path.join(current, entry.name)
      if (!entry.isDirectory()) continue
      if (entry.name.endsWith('.app')) {
        found.push(candidate)
      } else {
        visit(candidate)
      }
    }
  }
  visit(root)
  return found
}

function findSensitiveSocialUploadArtifacts(socialUploadRoot) {
  if (!fs.existsSync(socialUploadRoot)) return []
  const found = []
  const visit = (current, relativeDirectory = '') => {
    for (const entry of fs.readdirSync(current, { withFileTypes: true })) {
      const relativePath = path.posix.join(relativeDirectory, entry.name)
      const normalized = relativePath.toLowerCase()
      const segments = normalized.split('/')
      const basename = segments[segments.length - 1]
      const sensitiveExtensions = ['.db', '.sqlite', '.sqlite3', '.pem', '.key', '.pfx', '.p12', '.wav', '.mp3', '.mp4', '.mov', '.mkv', '.avi']
      const isRuntimeData = segments.some(segment => ['cookies', 'cookiesfile', 'screenshots', 'temp_gradio', '__pycache__'].includes(segment))
        || ['account.json', 'accounts.json'].includes(basename)
        || (basename.includes('cookie') && basename.endsWith('.json'))
        || basename === '.env'
        || basename.startsWith('.env.')
        || sensitiveExtensions.some(extension => basename.endsWith(extension))
        || normalized.endsWith('.log')
        || normalized.endsWith('.pyc')
        || normalized.endsWith('.pyo')
      if (isRuntimeData) found.push(relativePath)
      if (entry.isDirectory() && !entry.isSymbolicLink() && !isRuntimeData) {
        visit(path.join(current, entry.name), relativePath)
      }
    }
  }
  visit(socialUploadRoot)
  return found.sort()
}

function assertNoSensitiveSocialUploadArtifacts(resourcesRoot) {
  const socialUploadRoot = path.join(resourcesRoot, 'backend', 'libs', 'social_upload')
  const forbidden = findSensitiveSocialUploadArtifacts(socialUploadRoot)
  if (forbidden.length) {
    throw new Error(`Packaged social_upload contains runtime data: ${forbidden.join(', ')}`)
  }
  return socialUploadRoot
}

function resolvePackagedResourcesRoot(context) {
  if (context.electronPlatformName === 'darwin') {
    const productFilename = context.packager.appInfo.productFilename
    return path.join(context.appOutDir, `${productFilename}.app`, 'Contents', 'Resources')
  }
  return path.join(context.appOutDir, 'resources')
}

function runAdHocCodesign(target, options = {}) {
  const args = ['--force', '--sign', '-', '--timestamp=none']
  if (options.deep) args.push('--deep')
  if (options.entitlements) args.push('--entitlements', options.entitlements)
  args.push(target)
  const result = spawnSync('/usr/bin/codesign', args, { stdio: 'inherit' })
  if (result.error) throw result.error
  if (result.status !== 0) throw new Error(`Ad-hoc codesign failed for ${target}`)
}

function prepareMacBundle(context) {
  if (process.platform !== 'darwin') {
    throw new Error('macOS bundles must be prepared on a macOS build host')
  }
  const productFilename = context.packager.appInfo.productFilename
  const appBundle = path.join(context.appOutDir, `${productFilename}.app`)
  const resources = path.join(appBundle, 'Contents', 'Resources')
  const helper = path.join(resources, 'publish_agent', 'desktop_publish')
  const browserRoot = path.join(resources, 'playwright-browsers')
  const entitlements = path.resolve(context.packager.projectDir, 'scripts', 'macEntitlements.plist')

  if (!fs.existsSync(appBundle)) throw new Error(`macOS application bundle is missing: ${appBundle}`)
  if (!fs.existsSync(helper)) throw new Error(`Bundled macOS publishing helper is missing: ${helper}`)
  if (!fs.existsSync(browserRoot)) throw new Error(`Bundled macOS browser runtime is missing: ${browserRoot}`)
  const browserApps = findAppBundles(browserRoot)
  if (!browserApps.length) throw new Error(`Bundled macOS Chromium application is missing under ${browserRoot}`)
  if (!fs.existsSync(entitlements)) throw new Error(`macOS entitlements file is missing: ${entitlements}`)

  fs.chmodSync(helper, 0o755)
  runAdHocCodesign(helper)
  for (const browserApp of browserApps) runAdHocCodesign(browserApp, { deep: true })
  runAdHocCodesign(appBundle, { deep: true, entitlements })
}

module.exports = async function editExecutableResources(context) {
  if (context.electronPlatformName === 'darwin' || context.electronPlatformName === 'win32') {
    assertNoSensitiveSocialUploadArtifacts(resolvePackagedResourcesRoot(context))
  }
  if (context.electronPlatformName === 'darwin') {
    prepareMacBundle(context)
    return
  }
  if (context.electronPlatformName !== 'win32') return

  const requireSigning = process.env.KB_DESKTOP_REQUIRE_SIGNING === '1'
  const trustMode = resolveUpdateTrustMode(requireSigning)
  const publisherName = String(process.env.KB_DESKTOP_PUBLISHER_NAME || '').trim()

  const productFilename = context.packager.appInfo.productFilename
  const target = path.join(context.appOutDir, `${productFilename}.exe`)
  const iconPath = path.resolve(context.packager.projectDir, 'src', 'assets', 'app-icon.ico')
  const source = fs.readFileSync(target)
  const executable = PELibrary.NtExecutable.from(source, { ignoreCert: true })
  const resources = PELibrary.NtExecutableResource.from(executable)
  const iconFile = ResEdit.Data.IconFile.from(fs.readFileSync(iconPath))
  const existingIconGroups = ResEdit.Resource.IconGroupEntry.fromEntries(resources.entries)
  const iconGroupId = existingIconGroups[0]?.id || 1
  const iconLanguage = existingIconGroups[0]?.lang || 1033

  ResEdit.Resource.IconGroupEntry.replaceIconsForResource(
    resources.entries,
    iconGroupId,
    iconLanguage,
    iconFile.icons.map(item => item.data),
  )

  const version = numericVersion(context.packager.appInfo.version)
  const versionInfo = ResEdit.Resource.VersionInfo.fromEntries(resources.entries)[0]
  if (!versionInfo) throw new Error(`Version resource is missing from ${target}`)
  versionInfo.setFileVersion(...version, 1033)
  versionInfo.setProductVersion(...version, 1033)
  versionInfo.setStringValues(
    { lang: 1033, codepage: 1200 },
    {
      CompanyName: 'KB-AI',
      FileDescription: 'KB-AI desktop shell with local auto publishing',
      FileVersion: context.packager.appInfo.version,
      InternalName: `${productFilename}.exe`,
      LegalCopyright: `Copyright © ${new Date().getUTCFullYear()} KB-AI`,
      OriginalFilename: `${productFilename}.exe`,
      ProductName: context.packager.appInfo.productName,
      ProductVersion: context.packager.appInfo.version,
    },
  )
  versionInfo.outputToResourceEntries(resources.entries)
  resources.outputResource(executable)

  const output = Buffer.from(executable.generate())
  const temp = `${target}.resource-edit.tmp`
  fs.writeFileSync(temp, output)
  fs.rmSync(target, { force: true })
  fs.renameSync(temp, target)

  signExecutable(target)
  const helper = path.join(context.appOutDir, 'resources', 'publish_agent', 'desktop_publish.exe')
  if (fs.existsSync(helper)) signExecutable(helper)
  writeUpdaterPublisherName(context.appOutDir, publisherName, requireSigning, trustMode)
}

module.exports.__test = {
  DETACHED_PUBLISHER_SENTINEL,
  assertNoSensitiveSocialUploadArtifacts,
  findSensitiveSocialUploadArtifacts,
  numericVersion,
  findAppBundles,
  prepareMacBundle,
  resolvePackagedResourcesRoot,
  resolveUpdateTrustMode,
  runAdHocCodesign,
  writeUpdaterPublisherName,
}
