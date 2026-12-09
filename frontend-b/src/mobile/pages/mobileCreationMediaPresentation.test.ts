import { describe, expect, it } from 'vitest'

import {
  formatMediaClock,
  getMobileMediaResultPresentation,
  mediaProgressPercent,
  mediaTimeFromPointer,
} from './mobileCreationMediaPresentation'

describe('mobile creation media presentation', () => {
  it('never presents a missing result as completed or playable', () => {
    expect(getMobileMediaResultPresentation({
      hasResult: false,
      stale: false,
      busy: false,
    })).toEqual({
      label: '待生成',
      canPlay: false,
      canContinue: false,
      tone: 'neutral',
    })
  })

  it('allows playback and continuation only for a current result', () => {
    expect(getMobileMediaResultPresentation({
      hasResult: true,
      stale: false,
      busy: false,
    })).toMatchObject({
      label: '已生成',
      canPlay: true,
      canContinue: true,
    })
    expect(getMobileMediaResultPresentation({
      hasResult: true,
      stale: true,
      busy: false,
    })).toMatchObject({
      label: '需重新生成',
      canPlay: true,
      canContinue: false,
    })
  })

  it('maps pointer and keyboard seek values to bounded media time', () => {
    expect(mediaTimeFromPointer(150, 100, 200, 80)).toBe(20)
    expect(mediaTimeFromPointer(20, 100, 200, 80)).toBe(0)
    expect(mediaTimeFromPointer(400, 100, 200, 80)).toBe(80)
    expect(mediaTimeFromPointer(100, 100, 0, 80)).toBe(0)
    expect(mediaTimeFromPointer(100, 100, 100, 0)).toBe(0)
    expect(mediaProgressPercent(20, 80)).toBe(25)
    expect(mediaProgressPercent(-1, 80)).toBe(0)
    expect(mediaProgressPercent(90, 80)).toBe(100)
    expect(mediaProgressPercent(Number.NaN, 80)).toBe(0)
    expect(formatMediaClock(65.9)).toBe('01:05')
  })
})
