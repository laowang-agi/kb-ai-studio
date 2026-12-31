export const MOBILE_RECOVERY_CONTEXT_VERSION = 1 as const

export const MOBILE_RECOVERY_FEATURES = [
  'creation',
  'avatar_single',
  'avatar_multi',
  'voice',
  'emotion',
  'bgm',
  'material',
  'benchmark_template',
  'style_template',
] as const

export const MOBILE_RECOVERY_PHASES = [
  'processing',
  'ready_to_confirm',
  'committing',
] as const

export type MobileRecoveryFeature = (typeof MOBILE_RECOVERY_FEATURES)[number]
export type MobileRecoveryPhase = (typeof MOBILE_RECOVERY_PHASES)[number]

export type MobileRecoveryContext = {
  version: typeof MOBILE_RECOVERY_CONTEXT_VERSION
  user_id: string
  feature: MobileRecoveryFeature
  phase: MobileRecoveryPhase
  task_id?: string
  draft_id?: string
  project_name?: string
  step_key?: string
  updated_at: string
}

const STORAGE_KEY_PREFIX = `kb-ai:mobile-recovery:v${MOBILE_RECOVERY_CONTEXT_VERSION}`
const CONTEXT_FIELDS = new Set<PropertyKey>([
  'version',
  'user_id',
  'feature',
  'phase',
  'task_id',
  'draft_id',
  'project_name',
  'step_key',
  'updated_at',
])
const FEATURE_SET = new Set<string>(MOBILE_RECOVERY_FEATURES)
const PHASE_SET = new Set<string>(MOBILE_RECOVERY_PHASES)

function resolveStorage(storage?: Storage | null): Storage | null {
  if (storage !== undefined) return storage
  try {
    return typeof window === 'undefined' ? null : window.localStorage
  } catch {
    return null
  }
}

function isPlainRecord(value: unknown): value is Record<PropertyKey, unknown> {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return false
  const prototype = Object.getPrototypeOf(value)
  return prototype === Object.prototype || prototype === null
}

function ownDataValue(
  record: Record<PropertyKey, unknown>,
  key: keyof MobileRecoveryContext,
): unknown {
  const descriptor = Object.getOwnPropertyDescriptor(record, key)
  if (!descriptor || !('value' in descriptor)) return undefined
  return descriptor.value
}

function isRequiredText(value: unknown): value is string {
  return typeof value === 'string' && value.trim().length > 0
}

function optionalText(
  record: Record<PropertyKey, unknown>,
  key: 'task_id' | 'draft_id' | 'project_name' | 'step_key',
): string | undefined | null {
  const descriptor = Object.getOwnPropertyDescriptor(record, key)
  if (!descriptor) return undefined
  if (!('value' in descriptor) || descriptor.value === null) return null
  if (descriptor.value === undefined) return undefined
  return isRequiredText(descriptor.value) ? descriptor.value : null
}

function encodeUserId(userId: string): string | null {
  try {
    return encodeURIComponent(userId).replace(
      /[!'()*]/g,
      (character) => `%${character.charCodeAt(0).toString(16).toUpperCase()}`,
    )
  } catch {
    return null
  }
}

function storageKey(userId: string, feature: MobileRecoveryFeature): string | null {
  if (!isRequiredText(userId) || !FEATURE_SET.has(feature)) return null
  const encodedUserId = encodeUserId(userId)
  return encodedUserId ? `${STORAGE_KEY_PREFIX}:${encodedUserId}:${feature}` : null
}

function parseContext(value: unknown): MobileRecoveryContext | null {
  if (!isPlainRecord(value)) return null
  const keys = Reflect.ownKeys(value)
  if (keys.some((key) => !CONTEXT_FIELDS.has(key))) return null

  const version = ownDataValue(value, 'version')
  const userId = ownDataValue(value, 'user_id')
  const feature = ownDataValue(value, 'feature')
  const phase = ownDataValue(value, 'phase')
  const updatedAt = ownDataValue(value, 'updated_at')

  if (version !== MOBILE_RECOVERY_CONTEXT_VERSION) return null
  if (!isRequiredText(userId) || !encodeUserId(userId)) return null
  if (typeof feature !== 'string' || !FEATURE_SET.has(feature)) return null
  if (typeof phase !== 'string' || !PHASE_SET.has(phase)) return null
  if (!isRequiredText(updatedAt) || !Number.isFinite(Date.parse(updatedAt))) return null

  const taskId = optionalText(value, 'task_id')
  const draftId = optionalText(value, 'draft_id')
  const projectName = optionalText(value, 'project_name')
  const stepKey = optionalText(value, 'step_key')
  if (taskId === null || draftId === null || projectName === null || stepKey === null) {
    return null
  }

  const context: MobileRecoveryContext = {
    version: MOBILE_RECOVERY_CONTEXT_VERSION,
    user_id: userId,
    feature: feature as MobileRecoveryFeature,
    phase: phase as MobileRecoveryPhase,
    updated_at: updatedAt,
  }
  if (taskId !== undefined) context.task_id = taskId
  if (draftId !== undefined) context.draft_id = draftId
  if (projectName !== undefined) context.project_name = projectName
  if (stepKey !== undefined) context.step_key = stepKey
  return context
}

function removeStoredValue(storage: Storage, key: string): void {
  try {
    storage.removeItem(key)
  } catch {
    // Recovery persistence is best effort in restricted storage contexts.
  }
}

export function read(
  userId: string,
  feature: MobileRecoveryFeature,
  storage?: Storage | null,
): MobileRecoveryContext | null {
  const target = resolveStorage(storage)
  const key = storageKey(userId, feature)
  if (!target || !key) return null

  let raw: string | null
  try {
    raw = target.getItem(key)
  } catch {
    return null
  }
  if (raw === null) return null

  let parsed: unknown
  try {
    parsed = JSON.parse(raw)
  } catch {
    removeStoredValue(target, key)
    return null
  }

  const context = parseContext(parsed)
  if (!context || context.user_id !== userId || context.feature !== feature) {
    removeStoredValue(target, key)
    return null
  }
  return context
}

export function write(
  context: MobileRecoveryContext,
  storage?: Storage | null,
): boolean {
  const normalized = parseContext(context)
  if (!normalized) return false

  const target = resolveStorage(storage)
  const key = storageKey(normalized.user_id, normalized.feature)
  if (!target || !key) return false

  try {
    target.setItem(key, JSON.stringify(normalized))
    return true
  } catch {
    return false
  }
}

export function clearFeature(
  userId: string,
  feature: MobileRecoveryFeature,
  storage?: Storage | null,
): void {
  const target = resolveStorage(storage)
  const key = storageKey(userId, feature)
  if (target && key) removeStoredValue(target, key)
}

export function clearUser(userId: string, storage?: Storage | null): void {
  const target = resolveStorage(storage)
  if (!target || !isRequiredText(userId)) return
  MOBILE_RECOVERY_FEATURES.forEach((feature) => {
    const key = storageKey(userId, feature)
    if (key) removeStoredValue(target, key)
  })
}

export function listUser(
  userId: string,
  storage?: Storage | null,
): MobileRecoveryContext[] {
  const target = resolveStorage(storage)
  if (!target || !isRequiredText(userId)) return []
  return MOBILE_RECOVERY_FEATURES.flatMap((feature) => {
    const context = read(userId, feature, target)
    return context ? [context] : []
  })
}
