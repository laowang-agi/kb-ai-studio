import { normalizeReleaseReloadGuardResult } from './releasePolicy'

export const RELEASE_RELOAD_GUARD_EVENT = 'kb-release-reload-guard'

const INSTALLATION_ID_KEY = 'kb_desktop_installation_id'
const LOADED_PRODUCT_VERSION_KEY = 'kb_loaded_product_version'
const PENDING_INSTALL_KEY = 'kb_desktop_pending_install'
const LOCAL_FEATURE_UPDATE_BLOCK_KEY = 'kb_desktop_local_feature_update_required'
const POSTPONED_UPDATE_KEY = 'kb_product_update_postponed'
const DEFAULT_POSTPONE_TTL_MS = 24 * 60 * 60 * 1000

export type PendingDesktopInstall = {
  fromVersion: string
  toVersion: string
  startedAt: string
}

type PostponedUpdate = {
  key: string
  until: number
}

export type ReloadGuardDetail = {
  reasons: string[]
}

function randomId() {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return crypto.randomUUID()
  }
  return `${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}-${Math.random().toString(36).slice(2)}`
}

export function getOrCreateInstallationId() {
  try {
    const current = String(localStorage.getItem(INSTALLATION_ID_KEY) || '').trim()
    if (current) return current
    const created = randomId()
    localStorage.setItem(INSTALLATION_ID_KEY, created)
    return created
  } catch {
    return randomId()
  }
}

export function getLoadedProductVersion() {
  try {
    return String(sessionStorage.getItem(LOADED_PRODUCT_VERSION_KEY) || '').trim()
  } catch {
    return ''
  }
}

export function setLoadedProductVersion(version: string) {
  try {
    if (version.trim()) sessionStorage.setItem(LOADED_PRODUCT_VERSION_KEY, version.trim())
  } catch {
    // Reload still works in restricted storage contexts; only duplicate prompting is possible.
  }
}

export function savePendingDesktopInstall(value: PendingDesktopInstall) {
  try {
    localStorage.setItem(PENDING_INSTALL_KEY, JSON.stringify(value))
  } catch {
    // Update installation must not depend on telemetry storage.
  }
}

export function readPendingDesktopInstall(): PendingDesktopInstall | null {
  try {
    const parsed = JSON.parse(String(localStorage.getItem(PENDING_INSTALL_KEY) || 'null')) as Partial<PendingDesktopInstall> | null
    if (!parsed?.fromVersion || !parsed.toVersion || !parsed.startedAt) return null
    return {
      fromVersion: String(parsed.fromVersion),
      toVersion: String(parsed.toVersion),
      startedAt: String(parsed.startedAt),
    }
  } catch {
    return null
  }
}

export function clearPendingDesktopInstall() {
  try {
    localStorage.removeItem(PENDING_INSTALL_KEY)
  } catch {
    // Telemetry cleanup is best effort.
  }
}

export function setLocalFeatureUpdateRequired(required: boolean) {
  try {
    if (required) localStorage.setItem(LOCAL_FEATURE_UPDATE_BLOCK_KEY, '1')
    else localStorage.removeItem(LOCAL_FEATURE_UPDATE_BLOCK_KEY)
  } catch {
    // The visible coordinator still enforces the policy for this session.
  }
}

export function isLocalFeatureUpdateRequired() {
  try {
    return localStorage.getItem(LOCAL_FEATURE_UPDATE_BLOCK_KEY) === '1'
  } catch {
    return false
  }
}

export function postponeUpdateKey(
  key: string,
  ttlMs = DEFAULT_POSTPONE_TTL_MS,
  now = Date.now(),
) {
  const normalized = key.trim()
  if (!normalized) return ''
  const value: PostponedUpdate = {
    key: normalized,
    until: now + Math.max(0, ttlMs),
  }
  try {
    localStorage.setItem(POSTPONED_UPDATE_KEY, JSON.stringify(value))
  } catch {
    // The in-memory coordinator state still postpones for the current page.
  }
  return normalized
}

export function readPostponedUpdateKey(now = Date.now()) {
  try {
    const value = JSON.parse(
      String(localStorage.getItem(POSTPONED_UPDATE_KEY) || 'null'),
    ) as Partial<PostponedUpdate> | null
    const key = String(value?.key || '').trim()
    const until = Number(value?.until || 0)
    if (!key || !Number.isFinite(until) || until <= now) {
      localStorage.removeItem(POSTPONED_UPDATE_KEY)
      return ''
    }
    return key
  } catch {
    return ''
  }
}

export function queryReleaseReloadGuard() {
  const detail: ReloadGuardDetail = { reasons: [] }
  const event = new CustomEvent<ReloadGuardDetail>(RELEASE_RELOAD_GUARD_EVENT, {
    cancelable: true,
    detail,
  })
  const allowed = window.dispatchEvent(event)
  return normalizeReleaseReloadGuardResult(allowed, detail.reasons)
}

export function addReleaseReloadGuard(blocked: boolean, reason: string) {
  if (!blocked) return () => undefined
  const listener = (rawEvent: Event) => {
    const event = rawEvent as CustomEvent<ReloadGuardDetail>
    event.preventDefault()
    if (reason.trim() && !event.detail.reasons.includes(reason.trim())) {
      event.detail.reasons.push(reason.trim())
    }
  }
  window.addEventListener(RELEASE_RELOAD_GUARD_EVENT, listener)
  return () => window.removeEventListener(RELEASE_RELOAD_GUARD_EVENT, listener)
}
