import { describe, expect, it } from 'vitest'

import {
  REFERENCE_AUDIO_UPLOAD_ACCEPT,
  BGM_AUDIO_UPLOAD_ACCEPT,
  COPYWRITING_UPLOAD_ACCEPT,
  audioUploadFormatLabel,
  assertAudioUploadFile,
  classifyCopywritingUploadFile,
  isSupportedAudioUploadFile,
  localAudioPreviewMode,
  validateAudioUploadFile,
} from './audioUploadFormats'

const MAX_BYTES = 50 * 1024 * 1024

function audio(name: string, type = '', size = 1024) {
  return { name, type, size }
}

describe('audio upload formats', () => {
  it('accepts common phone recorder containers and codecs', () => {
    expect(isSupportedAudioUploadFile(audio('phone.amr'))).toBe(true)
    expect(isSupportedAudioUploadFile(audio('iphone.m4a'))).toBe(true)
    expect(isSupportedAudioUploadFile(audio('android.3gp', 'video/3gpp'))).toBe(true)
    expect(isSupportedAudioUploadFile(audio('voice.aac'))).toBe(true)
    expect(isSupportedAudioUploadFile(audio('voice.ogg'))).toBe(true)
    expect(REFERENCE_AUDIO_UPLOAD_ACCEPT).toContain('.amr')
    expect(REFERENCE_AUDIO_UPLOAD_ACCEPT).toContain('.3gp')
    expect(REFERENCE_AUDIO_UPLOAD_ACCEPT).toContain('video/3gpp')
  })

  it('keeps wav and mp3 support while rejecting unknown audio-like files', () => {
    expect(isSupportedAudioUploadFile(audio('voice.wav', 'audio/wav'))).toBe(true)
    expect(isSupportedAudioUploadFile(audio('voice.mp3', 'audio/mpeg'))).toBe(true)
    expect(isSupportedAudioUploadFile(audio('voice.bin', 'audio/x-custom'))).toBe(false)
    expect(isSupportedAudioUploadFile(audio('notes.txt', 'audio/wav'))).toBe(false)
    expect(validateAudioUploadFile(audio('notes.txt', 'text/plain'), MAX_BYTES)).toContain('不是支持的音频格式')
    expect(() => assertAudioUploadFile(audio('notes.txt', 'text/plain'), MAX_BYTES)).toThrow('不是支持的音频格式')
  })

  it('uses MIME as a fallback for recorder files without an extension', () => {
    expect(isSupportedAudioUploadFile(audio('recording', 'audio/amr'))).toBe(true)
    expect(isSupportedAudioUploadFile(audio('recording', 'audio/mp4; codecs=mp4a.40.2'))).toBe(true)
  })

  it('keeps phone recorder formats out of the BGM allowlist', () => {
    expect(isSupportedAudioUploadFile(audio('phone.amr', 'audio/amr'), 'bgm')).toBe(false)
    expect(isSupportedAudioUploadFile(audio('phone.3gp', 'video/3gpp'), 'bgm')).toBe(false)
    expect(isSupportedAudioUploadFile(audio('music.m4a', 'audio/mp4'), 'bgm')).toBe(true)
    expect(isSupportedAudioUploadFile(audio('recording', 'audio/amr'), 'bgm')).toBe(false)
    expect(BGM_AUDIO_UPLOAD_ACCEPT).not.toContain('audio/*')
    expect(BGM_AUDIO_UPLOAD_ACCEPT).not.toContain('.amr')
  })

  it('routes AMR and 3GP through server conversion instead of browser preview', () => {
    expect(localAudioPreviewMode(audio('phone.amr', 'audio/amr'))).toBe('server-conversion')
    expect(localAudioPreviewMode(audio('phone.3gp', 'video/3gpp'))).toBe('server-conversion')
    expect(localAudioPreviewMode(audio('voice.wav', 'audio/wav'))).toBe('browser')
  })

  it('labels formats and enforces the upload size limit', () => {
    expect(audioUploadFormatLabel('phone.amr')).toBe('AMR')
    expect(audioUploadFormatLabel('phone.3gpp')).toBe('3GP')
    expect(validateAudioUploadFile(audio('large.m4a', 'audio/mp4', MAX_BYTES + 1), MAX_BYTES)).toContain('超过 50MB')
  })

  it('routes phone recordings to audio extraction without misclassifying normal video', () => {
    expect(classifyCopywritingUploadFile(audio('phone.amr', 'audio/amr'))).toBe('audio')
    expect(classifyCopywritingUploadFile(audio('phone.3gp', 'video/3gpp'))).toBe('audio')
    expect(classifyCopywritingUploadFile(audio('speech.m4a', 'audio/mp4'))).toBe('audio')
    expect(classifyCopywritingUploadFile(audio('clip.mp4', 'video/mp4'))).toBe('video')
    expect(classifyCopywritingUploadFile(audio('clip.webm', 'video/webm'))).toBe('video')
    expect(classifyCopywritingUploadFile(audio('notes.txt', 'text/plain'))).toBeNull()
    expect(COPYWRITING_UPLOAD_ACCEPT).toContain('.amr')
    expect(COPYWRITING_UPLOAD_ACCEPT).toContain('video/*')
  })
})
