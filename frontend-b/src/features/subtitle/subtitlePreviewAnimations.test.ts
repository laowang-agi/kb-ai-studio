import { describe, expect, it } from 'vitest'

import {
  resolveSubtitleAnimationReplayTime,
  resolveSubtitlePausedPreviewTime,
} from './subtitlePreviewAnimations'

describe('resolveSubtitlePausedPreviewTime', () => {
  const segment = { start: 0, end: 2.2 }

  it('moves an animated paused preview past the transparent enter frame', () => {
    expect(resolveSubtitlePausedPreviewTime(0, segment, 'float')).toBeCloseTo(0.52)
  })

  it('keeps a readable in-segment time unchanged', () => {
    expect(resolveSubtitlePausedPreviewTime(0.8, segment, 'float')).toBeCloseTo(0.8)
  })

  it('shows the completed typewriter text before the exit animation', () => {
    expect(resolveSubtitlePausedPreviewTime(0, segment, 'typewriter')).toBeCloseTo(2.06)
  })

  it('uses only a single frame offset when no enter animation is configured', () => {
    expect(resolveSubtitlePausedPreviewTime(0, segment, 'none')).toBeCloseTo(1 / 30)
  })
})

describe('resolveSubtitleAnimationReplayTime', () => {
  const segments = [
    { start: 0.4, end: 1.8 },
    { start: 2.2, end: 3.6 },
  ]

  it('replays the active cue from its HyperFrames lead-in frame', () => {
    expect(resolveSubtitleAnimationReplayTime(segments, 1.1)).toBeCloseTo(0.32)
  })

  it('uses the next cue while playback is between captions', () => {
    expect(resolveSubtitleAnimationReplayTime(segments, 2)).toBeCloseTo(2.12)
  })

  it('never seeks before the start of the video', () => {
    expect(resolveSubtitleAnimationReplayTime([{ start: 0.02, end: 1 }], 0.2)).toBe(0)
  })
})
