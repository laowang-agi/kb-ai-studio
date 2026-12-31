export const DEFAULT_CUSTOM_TEMPLATE_LIMIT = 40

export type TemplateQuota = {
  customCount: number
  customLimit: number
  remaining: number
}

export type TemplateLibraryResponse<T> = {
  templates?: T[]
  customCount?: number
  customLimit?: number
  remaining?: number
}

function toNonNegativeInteger(value: unknown): number | null {
  const parsed = Number(value)
  return Number.isFinite(parsed) && parsed >= 0 ? Math.floor(parsed) : null
}

export function normalizeTemplateLibrary<T extends { isSystem?: boolean }>(
  data: TemplateLibraryResponse<T> | null | undefined,
): { templates: T[]; quota: TemplateQuota } {
  const templates = Array.isArray(data?.templates) ? data.templates : []
  const derivedCustomCount = templates.filter((template) => template.isSystem !== true).length
  const customLimit = toNonNegativeInteger(data?.customLimit) ?? DEFAULT_CUSTOM_TEMPLATE_LIMIT
  const customCount = toNonNegativeInteger(data?.customCount) ?? derivedCustomCount
  const remaining = toNonNegativeInteger(data?.remaining)
    ?? Math.max(0, customLimit - customCount)

  return {
    templates,
    quota: {
      customCount,
      customLimit,
      remaining: Math.min(remaining, Math.max(0, customLimit - customCount)),
    },
  }
}
