import { describe, expect, it } from 'vitest'

import {
  changelogTimelineVersionForIndex,
  formatChangelogTimelineVersion,
} from './timelineVersion'

describe('formatChangelogTimelineVersion', () => {
  it('starts at 1.0 and rolls over after 1.9', () => {
    expect(formatChangelogTimelineVersion(0)).toBe('kb-口播-1.0')
    expect(formatChangelogTimelineVersion(9)).toBe('kb-口播-1.9')
    expect(formatChangelogTimelineVersion(10)).toBe('kb-口播-2.0')
    expect(formatChangelogTimelineVersion(19)).toBe('kb-口播-2.9')
    expect(formatChangelogTimelineVersion(20)).toBe('kb-口播-3.0')
  })

  it('keeps every public label to exactly one decimal place', () => {
    expect(formatChangelogTimelineVersion(44)).toBe('kb-口播-5.4')
    expect(formatChangelogTimelineVersion(45)).toBe('kb-口播-5.5')
  })

  it('normalizes invalid ordinals safely', () => {
    expect(formatChangelogTimelineVersion(-1)).toBe('kb-口播-1.0')
    expect(formatChangelogTimelineVersion(Number.NaN)).toBe('kb-口播-1.0')
  })
})

describe('changelogTimelineVersionForIndex', () => {
  it('maps newest-first API rows without changing chronological numbering', () => {
    expect(changelogTimelineVersionForIndex(0, 45)).toBe('kb-口播-5.4')
    expect(changelogTimelineVersionForIndex(44, 45)).toBe('kb-口播-1.0')
  })
})
