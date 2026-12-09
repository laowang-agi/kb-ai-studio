import { describe, expect, it } from 'vitest'

import {
  DEFAULT_CUSTOM_TEMPLATE_LIMIT,
  normalizeTemplateLibrary,
} from './templateQuota'

describe('template quota normalization', () => {
  it('does not count system templates toward the custom limit', () => {
    const result = normalizeTemplateLibrary({
      templates: [
        { id: 'system-a', isSystem: true },
        { id: 'custom-a', isSystem: false },
        { id: 'custom-b' },
      ],
    })

    expect(result.quota).toEqual({
      customCount: 2,
      customLimit: DEFAULT_CUSTOM_TEMPLATE_LIMIT,
      remaining: 38,
    })
  })

  it('uses authoritative server quota metadata when present', () => {
    const result = normalizeTemplateLibrary({
      templates: [{ id: 'visible-system', isSystem: true }],
      customCount: 40,
      customLimit: 40,
      remaining: 0,
    })

    expect(result.quota).toEqual({ customCount: 40, customLimit: 40, remaining: 0 })
  })

  it('clamps inconsistent remaining capacity to the actual limit', () => {
    const result = normalizeTemplateLibrary({
      templates: [],
      customCount: 39,
      customLimit: 40,
      remaining: 99,
    })

    expect(result.quota.remaining).toBe(1)
  })
})
