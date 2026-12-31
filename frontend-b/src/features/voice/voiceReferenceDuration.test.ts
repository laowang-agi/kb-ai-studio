import { describe, expect, it } from 'vitest'

import {
  classifyVoiceReferenceDuration,
  optimizedVoiceReferenceMessage,
  voiceReferenceDurationMessage,
} from './voiceReferenceDuration'

describe('voice reference duration rules', () => {
  it('rejects references shorter than three seconds', () => {
    expect(classifyVoiceReferenceDuration(2.99)).toBe('too-short')
    expect(voiceReferenceDurationMessage(2.5)?.tone).toBe('error')
    expect(voiceReferenceDurationMessage(2.5)?.text).toContain('至少需要 3 秒')
  })

  it('accepts references from three through ten seconds', () => {
    expect(classifyVoiceReferenceDuration(3)).toBe('ready')
    expect(classifyVoiceReferenceDuration(10)).toBe('ready')
    expect(voiceReferenceDurationMessage(5)).toBeNull()
  })

  it('explains that overlong references will be optimized', () => {
    expect(classifyVoiceReferenceDuration(10.01)).toBe('will-optimize')
    expect(voiceReferenceDurationMessage(18)?.text).toContain('约 9 秒')
    expect(optimizedVoiceReferenceMessage(67.448, 9)).toBe('原音频 67.4 秒，已自动优化为 9 秒参考片段。')
  })

  it('lets the backend decide when browser metadata is unavailable', () => {
    expect(classifyVoiceReferenceDuration(null)).toBe('unknown')
    expect(classifyVoiceReferenceDuration(Number.NaN)).toBe('unknown')
  })
})
