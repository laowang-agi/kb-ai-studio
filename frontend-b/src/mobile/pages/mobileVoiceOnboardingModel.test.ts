import { describe, expect, it } from 'vitest'

import {
  MOBILE_AUDIO_MAX_BYTES,
  appendBgmRecoveryTaskId,
  audioFormatLabel,
  classifyAudioTaskStatus,
  fileStem,
  isSupportedAudioFile,
  mobileVoiceReferenceDurationError,
  mobileVoiceReferenceDurationInfo,
  nextBgmQueueIndex,
  normalizeBgmRecoveryTaskIds,
  normalizeMobileAudioType,
  resolveEmotionName,
  validateAudioFiles,
  type AudioFileDescriptor,
} from './mobileVoiceOnboardingModel'

function audio(
  name: string,
  patch: Partial<AudioFileDescriptor> = {},
): AudioFileDescriptor {
  return {
    name,
    size: 8 * 1024 * 1024,
    type: 'audio/wav',
    ...patch,
  }
}

describe('validateAudioFiles', () => {
  it('allows exactly one voice or emotion audio', () => {
    expect(validateAudioFiles('voice', [audio('voice.wav')])).toBeNull()
    expect(validateAudioFiles('emotion', [audio('emotion.mp3')])).toBeNull()
    expect(validateAudioFiles('voice', [audio('a.wav'), audio('b.wav')])).toContain('只能处理 1 个')
  })

  it('allows a BGM queue without inventing a client-side count limit', () => {
    const queue = Array.from({ length: 12 }, (_, index) => audio(`track-${index}.mp3`))
    expect(validateAudioFiles('bgm', queue)).toBeNull()
  })

  it('accepts supported desktop and phone recorder formats', () => {
    expect(isSupportedAudioFile(audio('music.flac', { type: '' }))).toBe(true)
    expect(isSupportedAudioFile(audio('phone.amr', { type: 'audio/amr' }))).toBe(true)
    expect(isSupportedAudioFile(audio('phone.3gp', { type: 'video/3gpp' }))).toBe(true)
    expect(isSupportedAudioFile(audio('phone.amr', { type: 'audio/amr' }), 'bgm')).toBe(false)
    expect(validateAudioFiles('bgm', [audio('phone.3gp', { type: 'video/3gpp' })])).toContain('不是支持的音频格式')
    expect(isSupportedAudioFile(audio('recording.bin', { type: 'audio/x-custom' }))).toBe(false)
    expect(isSupportedAudioFile(audio('notes.txt', { type: 'text/plain' }))).toBe(false)
  })

  it('enforces the shared 50MB audio boundary', () => {
    expect(validateAudioFiles('voice', [
      audio('limit.wav', { size: MOBILE_AUDIO_MAX_BYTES }),
    ])).toBeNull()
    expect(validateAudioFiles('bgm', [
      audio('large.mp3', { size: MOBILE_AUDIO_MAX_BYTES + 1 }),
    ])).toContain('超过 50MB')
  })
})

describe('mobile voice onboarding helpers', () => {
  it('blocks only too-short voice references and keeps long references uploadable', () => {
    expect(mobileVoiceReferenceDurationError(2.9)).toContain('至少需要 3 秒')
    expect(mobileVoiceReferenceDurationError(3)).toBeNull()
    expect(mobileVoiceReferenceDurationError(10)).toBeNull()
    expect(mobileVoiceReferenceDurationError(10.1)).toBeNull()

    expect(mobileVoiceReferenceDurationInfo(10)).toBeNull()
    expect(mobileVoiceReferenceDurationInfo(10.1)).toContain('自动截取并优化为约 9 秒')
  })

  it('normalizes query types safely', () => {
    expect(normalizeMobileAudioType(null)).toBe('voice')
    expect(normalizeMobileAudioType('emotion')).toBe('emotion')
    expect(normalizeMobileAudioType('bgm')).toBe('bgm')
    expect(normalizeMobileAudioType('unknown')).toBe('voice')
  })

  it('uses custom emotion labels before presets', () => {
    expect(resolveEmotionName('  温柔坚定  ', '激动狂喜')).toBe('温柔坚定')
    expect(resolveEmotionName('', '悲伤哽咽')).toBe('悲伤哽咽')
  })

  it('advances a serial BGM queue without running past the end', () => {
    expect(nextBgmQueueIndex(0, 3)).toBe(1)
    expect(nextBgmQueueIndex(2, 3)).toBeNull()
  })

  it('normalizes the persisted BGM task prefix without duplicates', () => {
    expect(normalizeBgmRecoveryTaskIds([' task-a ', 'task-b', 'task-a'])).toEqual([
      'task-a',
      'task-b',
    ])
    expect(normalizeBgmRecoveryTaskIds(['task-a', ''])).toBeNull()
    expect(normalizeBgmRecoveryTaskIds({ task_id: 'task-a' })).toBeNull()
  })

  it('appends each completed BGM task exactly once', () => {
    expect(appendBgmRecoveryTaskId(['task-a'], 'task-b')).toEqual(['task-a', 'task-b'])
    expect(appendBgmRecoveryTaskId(['task-a'], ' task-a ')).toEqual(['task-a'])
  })

  it('classifies only real terminal states as ready or failed', () => {
    expect(classifyAudioTaskStatus('running')).toBe('processing')
    expect(classifyAudioTaskStatus('completed')).toBe('ready')
    expect(classifyAudioTaskStatus('failed')).toBe('failed')
    expect(classifyAudioTaskStatus('future-state')).toBe('processing')
  })

  it('derives editable default names from source filenames', () => {
    expect(fileStem('warm-voice.wav')).toBe('warm-voice')
    expect(fileStem('background.track.mp3')).toBe('background.track')
  })

  it('uses a real supported extension for compact file metadata', () => {
    expect(audioFormatLabel('warm-voice.wav')).toBe('WAV')
    expect(audioFormatLabel('music.flac')).toBe('FLAC')
    expect(audioFormatLabel('phone.amr')).toBe('AMR')
    expect(audioFormatLabel('phone.3gp')).toBe('3GP')
    expect(audioFormatLabel('no-extension')).toBe('音频')
  })
})
