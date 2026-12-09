import type { CoverTemplate } from '../../api/coverTemplate'

export function createCoverTemplateDraftSignature(
  template: CoverTemplate,
  previewTitleText: string,
) {
  return JSON.stringify({
    id: template.id,
    name: template.name,
    description: template.description,
    style: template.style,
    layoutVersion: template.layoutVersion,
    textLayout: template.textLayout,
    sourceMode: template.sourceMode,
    customCoverMode: template.customCoverMode,
    coverImagePath: template.coverImagePath,
    previewTitleText,
    previewClassName: template.previewClassName,
    compositionTemplate: template.compositionTemplate,
  })
}

export function syncCoverTemplateDraftDefault(
  draft: CoverTemplate | null,
  authoritativeTemplates: readonly CoverTemplate[],
): CoverTemplate | null {
  if (!draft) return null
  const authoritative = authoritativeTemplates.find(
    (template) => template.id === draft.id,
  )
  if (!authoritative || authoritative.isDefault === draft.isDefault) {
    return draft
  }
  return {
    ...draft,
    isDefault: authoritative.isDefault,
  }
}

export function shouldShowCoverTemplateInitialLoadError(
  errorMessage: string,
  templates: readonly CoverTemplate[],
): boolean {
  return Boolean(errorMessage.trim() && templates.length === 0)
}
