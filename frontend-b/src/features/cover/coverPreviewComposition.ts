import type { CoverStyleDraft, CoverTextLayout } from '../../api/cover'

export type CoverPreviewCompositionStructure = {
  contextId?: string
  sourceKey: string
  titleText: string
  overlayText: boolean
  compositionTemplate?: string
  templateId?: string
  style: Pick<CoverStyleDraft, 'font'>
  textLayout?: Pick<CoverTextLayout, 'layers'>
}

export function getCoverPreviewCompositionStructureKey({
  contextId = '',
  sourceKey,
  titleText,
  overlayText,
  compositionTemplate = 'classic-title',
  templateId = '',
  style,
  textLayout,
}: CoverPreviewCompositionStructure) {
  return JSON.stringify({
    context_id: String(contextId || ''),
    source_key: String(sourceKey || ''),
    title_text: String(titleText || '').trim(),
    overlay_text: Boolean(overlayText),
    font: String(style.font || 'arial'),
    layers: textLayout?.layers.map((layer, order) => ({
      id: layer.id,
      role: layer.role,
      content_type: layer.content.type,
      text: layer.content.type === 'binding' ? String(titleText || '').trim() : layer.content.text,
      font: layer.style.font,
      visible: layer.visible,
      order,
    })) || [],
    composition_template: String(compositionTemplate || 'classic-title'),
    template_id: String(templateId || ''),
  })
}
