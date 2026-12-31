import { describe, expect, it } from 'vitest'

import {
  reconcileMobileTemplatesAfterDelete,
  removeMobileTemplate,
  resolveMobileCoverPreviewState,
  setMobileDefaultTemplate,
  shouldRenderMobileCoverComposition,
  sortMobileTemplates,
} from './mobileTemplatePresentation'

type Fixture = {
  id: string
  name: string
  isDefault: boolean
  updatedAt: string
}

const fixtures: Fixture[] = [
  { id: 'older', name: '较早模板', isDefault: false, updatedAt: '2026-05-01 09:00' },
  { id: 'default', name: '默认模板', isDefault: true, updatedAt: '2026-04-01 09:00' },
  { id: 'newer', name: '较新模板', isDefault: false, updatedAt: '2026-06-01 09:00' },
]

describe('mobile template presentation', () => {
  it('sorts the default first and then uses the latest update without mutating input', () => {
    const originalOrder = fixtures.map((item) => item.id)

    expect(sortMobileTemplates(fixtures).map((item) => item.id)).toEqual([
      'default',
      'newer',
      'older',
    ])
    expect(fixtures.map((item) => item.id)).toEqual(originalOrder)
  })

  it('moves the default marker to exactly one requested template', () => {
    const result = setMobileDefaultTemplate(fixtures, 'newer')

    expect(result.filter((item) => item.isDefault).map((item) => item.id)).toEqual(['newer'])
    expect(fixtures.find((item) => item.id === 'default')?.isDefault).toBe(true)
  })

  it('removes only the requested template', () => {
    expect(removeMobileTemplate(fixtures, 'default').map((item) => item.id)).toEqual([
      'older',
      'newer',
    ])
  })

  it('uses the refreshed backend list after deleting the current default', () => {
    const refreshed = [
      { ...fixtures[0], isDefault: true },
      { ...fixtures[2], isDefault: false },
    ]

    const result = reconcileMobileTemplatesAfterDelete(fixtures, 'default', refreshed)

    expect(result.map((item) => item.id)).toEqual(['older', 'newer'])
    expect(result.filter((item) => item.isDefault).map((item) => item.id)).toEqual(['older'])
    expect(refreshed[0].isDefault).toBe(true)
  })

  it('falls back to a local removal when the authoritative refresh is unavailable', () => {
    expect(reconcileMobileTemplatesAfterDelete(fixtures, 'default').map((item) => item.id)).toEqual([
      'older',
      'newer',
    ])
  })

  it('derives loading, ready, and failed states from the shared Hyperframes preview', () => {
    const root = (matches: string[]) => ({
      querySelector: (selector: string) => (
        matches.some((match) => selector.includes(match)) ? {} : null
      ),
    })

    expect(resolveMobileCoverPreviewState(null)).toBe('loading')
    expect(resolveMobileCoverPreviewState(root(['data-hf-buffer-role="active"']))).toBe('ready')
    expect(resolveMobileCoverPreviewState(root(['fa-triangle-exclamation']))).toBe('failed')
    expect(resolveMobileCoverPreviewState(root([
      'data-hf-buffer-role="active"',
      'data-hf-preview-error="true"',
    ]))).toBe('failed')
  })

  it('does not request a composition until a non-empty fallback image has loaded', () => {
    expect(shouldRenderMobileCoverComposition('', 'ready')).toBe(false)
    expect(shouldRenderMobileCoverComposition('   ', 'ready')).toBe(false)
    expect(shouldRenderMobileCoverComposition('/cover.jpg', 'loading')).toBe(false)
    expect(shouldRenderMobileCoverComposition('/cover.jpg', 'failed')).toBe(false)
    expect(shouldRenderMobileCoverComposition('/cover.jpg', 'ready')).toBe(true)
  })
})
