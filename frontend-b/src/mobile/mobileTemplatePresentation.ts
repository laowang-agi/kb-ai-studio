export type MobileTemplateRecord = {
  id: string
  isDefault: boolean
  updatedAt?: string | null
}

export type MobileCoverPreviewState = 'loading' | 'ready' | 'failed'
export type MobileCoverImageState = 'loading' | 'ready' | 'failed'

type PreviewStateRoot = {
  querySelector: (selector: string) => unknown
}

export function sortMobileTemplates<T extends MobileTemplateRecord>(templates: readonly T[]): T[] {
  return [...templates].sort((left, right) => (
    Number(right.isDefault) - Number(left.isDefault)
    || String(right.updatedAt || '').localeCompare(String(left.updatedAt || ''))
    || left.id.localeCompare(right.id)
  ))
}

export function setMobileDefaultTemplate<T extends MobileTemplateRecord>(
  templates: readonly T[],
  templateId: string,
): T[] {
  return templates.map((template) => {
    const isDefault = template.id === templateId
    return template.isDefault === isDefault
      ? template
      : { ...template, isDefault }
  })
}

export function removeMobileTemplate<T extends MobileTemplateRecord>(
  templates: readonly T[],
  templateId: string,
): T[] {
  return templates.filter((template) => template.id !== templateId)
}

export function reconcileMobileTemplatesAfterDelete<T extends MobileTemplateRecord>(
  current: readonly T[],
  templateId: string,
  authoritativeTemplates?: readonly T[],
): T[] {
  const source = authoritativeTemplates ?? current
  return source.filter((template) => template.id !== templateId)
}

export function resolveMobileCoverPreviewState(
  root: PreviewStateRoot | null,
): MobileCoverPreviewState {
  if (!root) return 'loading'
  if (root.querySelector('[data-hf-preview-error="true"], .fa-triangle-exclamation')) {
    return 'failed'
  }
  if (root.querySelector('[data-hf-buffer-role="active"]')) return 'ready'
  return 'loading'
}

export function shouldRenderMobileCoverComposition(
  baseImageUrl: string,
  imageState: MobileCoverImageState,
): boolean {
  return Boolean(baseImageUrl.trim()) && imageState === 'ready'
}
