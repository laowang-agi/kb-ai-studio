import { describe, expect, it } from 'vitest'
import { hasPlayableProjectVideo } from './projectVideoValidation'

describe('hasPlayableProjectVideo', () => {
  it('rejects an interrupted render that only left a file path', () => {
    expect(hasPlayableProjectVideo({ has_final_video: true, final_video_duration_seconds: null })).toBe(false)
    expect(hasPlayableProjectVideo({ has_final_video: true, final_video_duration_seconds: 0 })).toBe(false)
  })

  it('allows a probed final video with a positive duration', () => {
    expect(hasPlayableProjectVideo({ has_final_video: true, final_video_duration_seconds: 344.2 })).toBe(true)
  })

  it('never offers playback when the backend reports no final video', () => {
    expect(hasPlayableProjectVideo({ has_final_video: false, final_video_duration_seconds: 60 })).toBe(false)
  })
})
