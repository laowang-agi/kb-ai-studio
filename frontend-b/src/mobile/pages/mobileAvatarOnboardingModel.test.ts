import { describe, expect, it } from 'vitest'

import {
  AVATAR_VIDEO_MAX_BYTES,
  cameraPresentation,
  classifyAvatarVideoOrientation,
  classifyAvatarTaskStatus,
  defaultVideoGroupName,
  evaluateAvatarVideoDirections,
  normalizeAvatarUploadMode,
  validateAvatarFiles,
  type AvatarFileDescriptor,
} from './mobileAvatarOnboardingModel'

function video(
  name: string,
  patch: Partial<AvatarFileDescriptor> = {},
): AvatarFileDescriptor {
  return {
    name,
    size: 20 * 1024 * 1024,
    type: 'video/mp4',
    ...patch,
  }
}

describe('validateAvatarFiles', () => {
  it('accepts the exact single-camera count and size boundaries', () => {
    expect(validateAvatarFiles('single', [video('one.mp4')])).toBeNull()
    expect(validateAvatarFiles(
      'single',
      Array.from({ length: 5 }, (_, index) => video(`${index}.mp4`, {
        size: AVATAR_VIDEO_MAX_BYTES,
      })),
    )).toBeNull()
  })

  it('enforces 2–5 videos for multi-camera uploads', () => {
    expect(validateAvatarFiles('multi', [video('one.mp4')])).toContain('2–5')
    expect(validateAvatarFiles(
      'multi',
      Array.from({ length: 6 }, (_, index) => video(`${index}.mp4`)),
    )).toContain('最多')
    expect(validateAvatarFiles('multi', [video('a.mp4'), video('b.mp4')])).toBeNull()
  })

  it('rejects non-video and files above 500MB', () => {
    expect(validateAvatarFiles('single', [
      video('portrait.jpg', { type: 'image/jpeg' }),
    ])).toContain('不是可识别的视频')
    expect(validateAvatarFiles('single', [
      video('large.mp4', { size: AVATAR_VIDEO_MAX_BYTES + 1 }),
    ])).toContain('超过 500MB')
  })

  it('does not infer orientation from names or other client-only hints', () => {
    expect(validateAvatarFiles('multi', [
      video('portrait-camera.mp4'),
      video('landscape-camera.mp4'),
    ])).toBeNull()
  })
})

describe('mobile avatar presentation helpers', () => {
  it('falls back to single mode and preserves explicit multi mode', () => {
    expect(normalizeAvatarUploadMode(null)).toBe('single')
    expect(normalizeAvatarUploadMode('unknown')).toBe('single')
    expect(normalizeAvatarUploadMode('multi')).toBe('multi')
  })

  it('marks the first camera as primary, then labels auxiliary cameras from A', () => {
    expect(cameraPresentation(0)).toEqual({ label: '主机位', role: '主机位' })
    expect(cameraPresentation(1)).toEqual({ label: '机位 A', role: '辅助机位' })
    expect(cameraPresentation(2)).toEqual({ label: '机位 B', role: '辅助机位' })
  })

  it('derives direction only from real video dimensions', () => {
    expect(classifyAvatarVideoOrientation(1080, 1920)).toBe('portrait')
    expect(classifyAvatarVideoOrientation(1920, 1080)).toBe('landscape')
    expect(classifyAvatarVideoOrientation(1080, 1080)).toBe('square')
    expect(classifyAvatarVideoOrientation(null, 1080)).toBe('unknown')
  })

  it('waits for metadata and reports only real multi-camera direction mismatches', () => {
    expect(evaluateAvatarVideoDirections('multi', [
      { width: 1080, height: 1920, status: 'ready' },
      { width: null, height: null, status: 'loading' },
    ])).toMatchObject({ status: 'pending', issueCount: 0 })

    expect(evaluateAvatarVideoDirections('multi', [
      { width: 1080, height: 1920, status: 'ready' },
      { width: 1920, height: 1080, status: 'ready' },
      { width: 1080, height: 1920, status: 'ready' },
    ])).toEqual({
      status: 'invalid',
      issueCount: 1,
      message: '发现 1 个问题：所有机位必须保持相同方向。',
    })

    expect(evaluateAvatarVideoDirections('multi', [
      { width: 1080, height: 1920, status: 'ready' },
      { width: 720, height: 1280, status: 'ready' },
    ])).toMatchObject({ status: 'valid', issueCount: 0 })
  })

  it('classifies task states without inventing completion', () => {
    expect(classifyAvatarTaskStatus('running')).toBe('processing')
    expect(classifyAvatarTaskStatus('completed')).toBe('ready')
    expect(classifyAvatarTaskStatus('failed')).toBe('failed')
    expect(classifyAvatarTaskStatus('new-server-state')).toBe('processing')
  })

  it('creates a stable local-date group suggestion', () => {
    expect(defaultVideoGroupName(new Date(2026, 6, 24))).toBe('多机位数字分身_2026-07-24')
  })
})
