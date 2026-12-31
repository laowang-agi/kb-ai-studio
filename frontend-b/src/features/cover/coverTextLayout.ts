import {
  DEFAULT_COVER_STYLE,
  type CoverStyleDraft,
  type CoverTextLayer,
  type CoverTextLayerStyle,
  type CoverTextLayout,
} from '../../api/cover'
import { mergeCoverStyle } from './coverShared'

export const MAX_COVER_TEXT_LAYERS = 20
export const MAX_COVER_TEXT_LAYER_LENGTH = 500
export const MAX_COVER_TEXT_TOTAL_LENGTH = 4000

let fallbackIdCounter = 0

function createLayerId() {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return `cover-text-${crypto.randomUUID()}`
  }
  fallbackIdCounter += 1
  return `cover-text-${Date.now().toString(36)}-${fallbackIdCounter.toString(36)}`
}

function finiteNumber(value: unknown, fallback: number) {
  const parsed = Number(value)
  return Number.isFinite(parsed) ? parsed : fallback
}

export function toCoverTextLayerStyle(style?: Partial<CoverStyleDraft> | null): CoverTextLayerStyle {
  const { image_blur_strength: _canvasBlur, ...layerStyle } = mergeCoverStyle(style)
  return layerStyle
}

export function composeCoverLayerStyle(
  style: CoverTextLayerStyle | null | undefined,
  imageBlurStrength: number,
): CoverStyleDraft {
  return { ...mergeCoverStyle(style), image_blur_strength: imageBlurStrength }
}

export function createPrimaryCoverTextLayout(
  style: Partial<CoverStyleDraft> | null | undefined = DEFAULT_COVER_STYLE,
): CoverTextLayout {
  const merged = mergeCoverStyle(style)
  return {
    schema_version: 2,
    canvas: { image_blur_strength: merged.image_blur_strength },
    layers: [{
      id: 'main-title',
      name: '主标题',
      role: 'primary',
      visible: true,
      locked: false,
      content: { type: 'binding', key: 'generated_title' },
      style: toCoverTextLayerStyle(merged),
    }],
  }
}

export function normalizeCoverTextLayout(
  value: unknown,
  legacyStyle?: Partial<CoverStyleDraft> | null,
  legacyTitle = '',
): CoverTextLayout {
  const fallbackStyle = mergeCoverStyle(legacyStyle)
  if (!value || typeof value !== 'object') {
    return createPrimaryCoverTextLayout(fallbackStyle)
  }

  const candidate = value as Partial<CoverTextLayout>
  const sourceLayers = Array.isArray(candidate.layers) ? candidate.layers.slice(0, MAX_COVER_TEXT_LAYERS) : []
  const ids = new Set<string>()
  let primarySeen = false
  let totalLiteralLength = 0
  const layers = sourceLayers.flatMap((raw, index): CoverTextLayer[] => {
    if (!raw || typeof raw !== 'object') return []
    const source = raw as Partial<CoverTextLayer>
    let id = String(source.id || '').trim() || createLayerId()
    while (ids.has(id)) id = createLayerId()
    ids.add(id)

    const wantsPrimary = source.role === 'primary'
    const role: CoverTextLayer['role'] = wantsPrimary && !primarySeen ? 'primary' : 'free'
    if (role === 'primary') primarySeen = true
    const rawContent = source.content
    const rawLiteralText = rawContent?.type === 'literal' ? String(rawContent.text || '') : legacyTitle
    const availableLiteralLength = Math.max(0, MAX_COVER_TEXT_TOTAL_LENGTH - totalLiteralLength)
    const literalText = rawLiteralText.slice(0, Math.min(MAX_COVER_TEXT_LAYER_LENGTH, availableLiteralLength))
    if (role === 'free') totalLiteralLength += literalText.length
    const content = role === 'primary'
      ? { type: 'binding' as const, key: 'generated_title' as const }
      : { type: 'literal' as const, text: literalText }
    return [{
      id,
      name: String(source.name || '').trim() || (role === 'primary' ? '主标题' : `文字 ${index + 1}`),
      role,
      visible: source.visible !== false,
      locked: Boolean(source.locked),
      content,
      style: toCoverTextLayerStyle(source.style || fallbackStyle),
    }]
  })

  const canvasStyle = mergeCoverStyle({
    image_blur_strength: finiteNumber(
      candidate.canvas?.image_blur_strength,
      fallbackStyle.image_blur_strength,
    ),
  })

  return {
    schema_version: 2,
    canvas: {
      image_blur_strength: canvasStyle.image_blur_strength,
    },
    layers,
  }
}

export function resolveCoverTextLayerText(layer: CoverTextLayer, generatedTitle: string) {
  return layer.content.type === 'binding' ? generatedTitle : layer.content.text
}

export function resolvePrimaryCoverLayer(layout: CoverTextLayout) {
  return layout.layers.find((layer) => layer.role === 'primary') || null
}

export function getCoverTextLayoutRenderSignature(layout: CoverTextLayout) {
  return JSON.stringify({
    canvas: layout.canvas,
    layers: layout.layers.map(({ id, role, visible, content, style }) => ({ id, role, visible, content, style })),
  })
}

export function deriveLegacyCoverFields(layout: CoverTextLayout, generatedTitle: string) {
  const primary = resolvePrimaryCoverLayer(layout)
  return {
    style: primary
      ? composeCoverLayerStyle(primary.style, layout.canvas.image_blur_strength)
      : { ...DEFAULT_COVER_STYLE, image_blur_strength: layout.canvas.image_blur_strength },
    titleText: '',
    renderTitleText: primary ? generatedTitle : '',
  }
}

export function updateCoverTextLayer(
  layout: CoverTextLayout,
  layerId: string,
  updater: (layer: CoverTextLayer) => CoverTextLayer,
): CoverTextLayout {
  return { ...layout, layers: layout.layers.map((layer) => layer.id === layerId ? updater(layer) : layer) }
}

export function getRemainingCoverLiteralTextBudget(layout: CoverTextLayout) {
  const used = layout.layers.reduce((total, layer) => (
    total + (layer.content.type === 'literal' ? layer.content.text.length : 0)
  ), 0)
  return Math.max(0, MAX_COVER_TEXT_TOTAL_LENGTH - used)
}

export function addCoverTextLayer(layout: CoverTextLayout, selectedLayerId?: string | null) {
  if (layout.layers.length >= MAX_COVER_TEXT_LAYERS) return layout
  const remainingBudget = getRemainingCoverLiteralTextBudget(layout)
  if (remainingBudget <= 0) return layout
  const selected = layout.layers.find((layer) => layer.id === selectedLayerId)
  const sourceStyle = selected?.style || toCoverTextLayerStyle(DEFAULT_COVER_STYLE)
  const initialText = '新文字'.slice(0, remainingBudget)
  const next: CoverTextLayer = {
    id: createLayerId(),
    name: '新文字',
    role: 'free',
    visible: true,
    locked: false,
    content: { type: 'literal', text: initialText },
    style: toCoverTextLayerStyle({
      ...sourceStyle,
      position_x: finiteNumber(sourceStyle.position_x, 0) + 24,
      position_y: finiteNumber(sourceStyle.position_y, 0) + 24,
    }),
  }
  return { ...layout, layers: [...layout.layers, next] }
}

export function restorePrimaryCoverTextLayer(layout: CoverTextLayout) {
  if (layout.layers.some((layer) => layer.role === 'primary') || layout.layers.length >= MAX_COVER_TEXT_LAYERS) return layout
  const style = layout.layers[layout.layers.length - 1]?.style || toCoverTextLayerStyle(DEFAULT_COVER_STYLE)
  const primary: CoverTextLayer = {
    id: createLayerId(),
    name: '主标题',
    role: 'primary',
    visible: true,
    locked: false,
    content: { type: 'binding', key: 'generated_title' },
    style: toCoverTextLayerStyle(style),
  }
  return { ...layout, layers: [...layout.layers, primary] }
}

export function duplicateCoverTextLayer(layout: CoverTextLayout, layerId: string, generatedTitle: string) {
  if (layout.layers.length >= MAX_COVER_TEXT_LAYERS) return layout
  const remainingBudget = getRemainingCoverLiteralTextBudget(layout)
  if (remainingBudget <= 0) return layout
  const index = layout.layers.findIndex((layer) => layer.id === layerId)
  if (index < 0) return layout
  const source = layout.layers[index]
  const copiedText = resolveCoverTextLayerText(source, generatedTitle).slice(
    0,
    Math.min(MAX_COVER_TEXT_LAYER_LENGTH, remainingBudget),
  )
  const copy: CoverTextLayer = {
    ...source,
    id: createLayerId(),
    name: `${source.name} 副本`,
    role: 'free',
    locked: false,
    content: { type: 'literal', text: copiedText },
    style: toCoverTextLayerStyle({
      ...source.style,
      position_x: source.style.position_x + 24,
      position_y: source.style.position_y + 24,
    }),
  }
  const layers = [...layout.layers]
  layers.splice(index + 1, 0, copy)
  return { ...layout, layers }
}

export type CoverLayerMove = 'top' | 'up' | 'down' | 'bottom'

export function moveCoverTextLayer(layout: CoverTextLayout, layerId: string, move: CoverLayerMove) {
  const index = layout.layers.findIndex((layer) => layer.id === layerId)
  if (index < 0 || layout.layers[index].locked) return layout
  let target = index
  if (move === 'top') target = layout.layers.length - 1
  if (move === 'up') target = Math.min(layout.layers.length - 1, index + 1)
  if (move === 'down') target = Math.max(0, index - 1)
  if (move === 'bottom') target = 0
  if (target === index) return layout
  const layers = [...layout.layers]
  const [layer] = layers.splice(index, 1)
  layers.splice(target, 0, layer)
  return { ...layout, layers }
}

export function removeCoverTextLayer(layout: CoverTextLayout, layerId: string) {
  const target = layout.layers.find((layer) => layer.id === layerId)
  if (!target || target.locked) return layout
  return { ...layout, layers: layout.layers.filter((layer) => layer.id !== layerId) }
}
