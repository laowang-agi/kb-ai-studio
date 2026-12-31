import { beforeAll, describe, expect, it } from 'vitest'

let helpers: typeof import('./coverTextLayout')

beforeAll(async () => {
  Object.defineProperty(globalThis, 'window', {
    configurable: true,
    value: { location: { port: '5173', origin: 'http://localhost:5173', protocol: 'http:', hostname: 'localhost' } },
  })
  Object.defineProperty(globalThis, 'localStorage', {
    configurable: true,
    value: { removeItem: () => undefined },
  })
  helpers = await import('./coverTextLayout')
})

describe('coverTextLayout', () => {
  it('upgrades the legacy title and style without inventing defaults', () => {
    const layout = helpers.normalizeCoverTextLayout(null, { font_size: 88 }, '旧标题')
    expect(layout.schema_version).toBe(2)
    expect(layout.layers).toHaveLength(1)
    expect(layout.layers[0].style.font_size).toBe(88)
    expect('image_blur_strength' in layout.layers[0].style).toBe(false)
    expect(layout.layers[0].content).toEqual({ type: 'binding', key: 'generated_title' })
  })

  it('derives the entire initial v2 layout from the backend-owned cover defaults', async () => {
    const { DEFAULT_COVER_STYLE } = await import('../../api/cover')
    const { image_blur_strength, ...expectedLayerStyle } = DEFAULT_COVER_STYLE
    const layout = helpers.createPrimaryCoverTextLayout(DEFAULT_COVER_STYLE)

    expect(layout.canvas).toEqual({ image_blur_strength })
    expect(layout.layers).toHaveLength(1)
    expect(layout.layers[0].style).toEqual(expectedLayerStyle)
  })

  it('stores bottom-to-top and moves a layer toward the visual top', () => {
    let layout = helpers.createPrimaryCoverTextLayout()
    layout = helpers.addCoverTextLayer(layout, layout.layers[0].id)
    const primaryId = layout.layers[0].id
    expect(helpers.moveCoverTextLayer(layout, primaryId, 'top').layers.at(-1)?.id).toBe(primaryId)
  })

  it('duplicates a binding using the supplied effective manual title', () => {
    const layout = helpers.createPrimaryCoverTextLayout()
    const duplicated = helpers.duplicateCoverTextLayer(layout, 'main-title', '手动标题')
    expect(duplicated.layers[1].role).toBe('free')
    expect(duplicated.layers[1].content).toEqual({ type: 'literal', text: '手动标题' })
  })

  it('can delete and restore the single primary binding', () => {
    const empty = helpers.removeCoverTextLayer(helpers.createPrimaryCoverTextLayout(), 'main-title')
    expect(empty.layers).toHaveLength(0)
    const restored = helpers.restorePrimaryCoverTextLayer(empty)
    expect(restored.layers[0].role).toBe('primary')
    expect(restored.layers[0].content.type).toBe('binding')
  })

  it('derives legacy compatibility fields only from the primary layer', () => {
    const layout = helpers.normalizeCoverTextLayout(null, { font_size: 77 }, '')
    expect(helpers.deriveLegacyCoverFields(layout, '自动标题')).toMatchObject({
      titleText: '',
      renderTitleText: '自动标题',
      style: { font_size: 77 },
    })
  })

  it('never projects a free layer style into the legacy primary style', () => {
    let layout = helpers.createPrimaryCoverTextLayout()
    layout = helpers.addCoverTextLayer(layout, 'main-title')
    layout = { ...layout, layers: layout.layers.map((layer) => layer.role === 'free' ? { ...layer, style: { ...layer.style, font_size: 88 } } : layer) }
    layout = helpers.removeCoverTextLayer(layout, 'main-title')
    const fields = helpers.deriveLegacyCoverFields(layout, '自动标题')
    expect(fields.style.font_size).not.toBe(layout.layers[0].style.font_size)
    expect(fields.titleText).toBe('')
    expect(fields.renderTitleText).toBe('')
  })

  it('caps each fixed layer at 500 characters and the layout at 4000', () => {
    const raw = {
      schema_version: 2,
      canvas: { image_blur_strength: 0 },
      layers: Array.from({ length: 10 }, (_, index) => ({
        id: `fixed-${index}`,
        name: `固定文字 ${index}`,
        role: 'free',
        visible: true,
        locked: false,
        content: { type: 'literal', text: '字'.repeat(700) },
        style: {},
      })),
    }

    const layout = helpers.normalizeCoverTextLayout(raw)
    const lengths = layout.layers.map((layer) => layer.content.type === 'literal' ? layer.content.text.length : 0)
    expect(Math.max(...lengths)).toBe(500)
    expect(lengths.reduce((total, value) => total + value, 0)).toBe(4000)
  })

  it('clamps persisted numeric style values to the editor contract', () => {
    const layout = helpers.normalizeCoverTextLayout({
      schema_version: 2,
      canvas: { image_blur_strength: 999 },
      layers: [{
        id: 'main-title',
        name: '主标题',
        role: 'primary',
        visible: true,
        locked: false,
        content: { type: 'binding', key: 'generated_title' },
        style: { font_size: 9999, position_x: -9999, stroke_width: 99 },
      }],
    })

    expect(layout.canvas.image_blur_strength).toBe(100)
    expect(layout.layers[0].style.font_size).toBe(500)
    expect(layout.layers[0].style.position_x).toBe(-1000)
    expect(layout.layers[0].style.stroke_width).toBe(15)
  })

  it('keeps add within the remaining 4000-character literal budget', () => {
    const layout = helpers.normalizeCoverTextLayout({
      schema_version: 2,
      canvas: { image_blur_strength: 0 },
      layers: Array.from({ length: 8 }, (_, index) => ({
        id: `fixed-${index}`,
        name: `固定文字 ${index}`,
        role: 'free',
        visible: true,
        locked: false,
        content: { type: 'literal', text: '字'.repeat(index === 7 ? 498 : 500) },
        style: {},
      })),
    })

    const added = helpers.addCoverTextLayer(layout)
    const last = added.layers.at(-1)
    expect(last?.content).toEqual({ type: 'literal', text: '新文' })
    expect(added.layers.reduce((total, layer) => (
      total + (layer.content.type === 'literal' ? layer.content.text.length : 0)
    ), 0)).toBe(4000)
  })

  it('truncates a duplicate to the remaining total literal budget', () => {
    const layout = helpers.normalizeCoverTextLayout({
      schema_version: 2,
      canvas: { image_blur_strength: 0 },
      layers: Array.from({ length: 8 }, (_, index) => ({
        id: `fixed-${index}`,
        name: `固定文字 ${index}`,
        role: 'free',
        visible: true,
        locked: false,
        content: { type: 'literal', text: '字'.repeat(index === 7 ? 400 : 500) },
        style: {},
      })),
    })

    const duplicated = helpers.duplicateCoverTextLayer(layout, 'fixed-0', '')
    const copy = duplicated.layers[1]
    expect(copy.content.type === 'literal' ? copy.content.text.length : -1).toBe(100)
    expect(duplicated.layers.reduce((total, layer) => (
      total + (layer.content.type === 'literal' ? layer.content.text.length : 0)
    ), 0)).toBe(4000)
  })

  it('does not create an unusable empty layer when the literal budget is exhausted', () => {
    const layout = helpers.normalizeCoverTextLayout({
      schema_version: 2,
      canvas: { image_blur_strength: 0 },
      layers: Array.from({ length: 8 }, (_, index) => ({
        id: `full-${index}`,
        name: `固定文字 ${index}`,
        role: 'free',
        visible: true,
        locked: false,
        content: { type: 'literal', text: '字'.repeat(500) },
        style: {},
      })),
    })

    expect(helpers.getRemainingCoverLiteralTextBudget(layout)).toBe(0)
    expect(helpers.addCoverTextLayer(layout)).toBe(layout)
    expect(helpers.duplicateCoverTextLayer(layout, 'full-0', '')).toBe(layout)
  })
})
