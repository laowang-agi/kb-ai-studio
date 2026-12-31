import { describe, expect, it } from 'vitest'

import {
  isLikelyIosCompatibilityCopy,
  parseVideoResolution,
} from './iosCompatibilityCopy'

describe('iOS compatibility-copy detection', () => {
  it('recognizes the trim MOV proxy produced by the Photos/Safari path', () => {
    expect(isLikelyIosCompatibilityCopy('trim.8B98C459-1137-4F59-BCAD-FA96CF6E24AF.MOV', 720, 1280)).toBe(true)
    expect(isLikelyIosCompatibilityCopy('trim.8B98C459-1137-4F59-BCAD-FA96CF6E24AF.MOV')).toBe(true)
  })

  it('does not warn for ordinary videos or a trim file that is still high resolution', () => {
    expect(isLikelyIosCompatibilityCopy('camera.mov', 720, 1280)).toBe(false)
    expect(isLikelyIosCompatibilityCopy('trim.original-video.MOV', 2160, 3840)).toBe(false)
  })

  it('parses server resolution labels safely', () => {
    expect(parseVideoResolution('720 x 1280')).toEqual([720, 1280])
    expect(parseVideoResolution('2160x3840')).toEqual([2160, 3840])
    expect(parseVideoResolution('unknown')).toBeNull()
  })
})
