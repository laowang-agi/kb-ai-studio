import { describe, expect, it } from 'vitest'

import { getCoverPreviewCompositionStructureKey } from './coverPreviewComposition'

const DEFAULT_STYLE = {
  font: 'arial',
  position_x: 0,
  position_y: 0,
  font_size: 50,
  angle: 0,
  letter_spacing: 3,
  font_color: '#ffd200',
  bg_opacity: 0,
}

function buildKey(overrides: Record<string, unknown> = {}) {
  return getCoverPreviewCompositionStructureKey({
    contextId: 'project-a',
    sourceKey: 'first-frame-v1',
    titleText: 'Cover title',
    overlayText: true,
    compositionTemplate: 'classic-title',
    templateId: 'template-a',
    style: DEFAULT_STYLE,
    ...overrides,
  })
}

describe('cover preview composition structure key', () => {
  it('keeps one HyperFrames player for live drag, resize, rotation, and style changes', () => {
    const liveStyle = {
      ...DEFAULT_STYLE,
      position_x: 180,
      position_y: -240,
      font_size: 96,
      angle: 18,
      letter_spacing: 8,
      font_color: '#00ff88',
      bg_opacity: 80,
    }

    expect(buildKey({ style: liveStyle })).toBe(buildKey())
  })

  it('rebuilds only when an embedded composition asset or DOM structure changes', () => {
    expect(buildKey({ style: { ...DEFAULT_STYLE, font: 'another-font.ttf' } })).not.toBe(buildKey())
    expect(buildKey({ sourceKey: 'first-frame-v2' })).not.toBe(buildKey())
    expect(buildKey({ titleText: 'Another title' })).not.toBe(buildKey())
    expect(buildKey({ overlayText: false })).not.toBe(buildKey())
    expect(buildKey({ compositionTemplate: 'launch-lockup' })).not.toBe(buildKey())
  })
})
