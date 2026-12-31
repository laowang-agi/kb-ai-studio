import { describe, expect, it } from 'vitest'

import {
  friendlyAudioProcessingTaskError,
  friendlyTtsTaskError,
} from './friendlyTtsError'

describe('friendlyTtsTaskError', () => {
  it('does not expose CUDA diagnostics to users', () => {
    const message = friendlyTtsTaskError('CUDA out of memory. Tried to allocate 2.70 GiB.')

    expect(message).toContain('系统已自动回收资源')
    expect(message).not.toContain('CUDA')
    expect(message).not.toContain('GiB')
  })

  it('sanitizes Error instances thrown while submitting a TTS task', () => {
    const message = friendlyTtsTaskError(
      new Error('CUDA out of memory at /app/models/private-checkpoint.bin'),
    )

    expect(message).toContain('系统已自动回收资源')
    expect(message).not.toContain('CUDA')
    expect(message).not.toContain('/app/models')
  })

  it('gives actionable GPU admission timeout guidance', () => {
    const memoryMessage = friendlyTtsTaskError(
      'GPU resource wait timed out; free_mb=8000',
      'GPU_MEMORY_ADMISSION_TIMEOUT',
    )
    const slotMessage = friendlyTtsTaskError(
      'GPU resource wait timed out; no compatible slot',
      'GPU_SLOT_WAIT_TIMEOUT',
    )

    expect(memoryMessage).toContain('等待 1–2 分钟后重新生成')
    expect(memoryMessage).toContain('联系管理员')
    expect(memoryMessage).not.toContain('free_mb')
    expect(slotMessage).toContain('任务中心')
    expect(slotMessage).toContain('GPU Worker')
    expect(slotMessage).not.toContain('compatible slot')
    expect(friendlyTtsTaskError('显存资源持续未能释放，系统已自动重试。请等待 1–2 分钟后重新生成。'))
      .toContain('等待 1–2 分钟后重新生成')
  })

  it('explains an overlong voice reference', () => {
    expect(friendlyTtsTaskError('reference audio is too long', 'VOICE_REFERENCE_TOO_LONG'))
      .toContain('参考音频过长')
    expect(friendlyTtsTaskError('参考音频时长为 67.4 秒，超过 10 秒安全上限'))
      .toContain('3–10 秒')
  })

  it('explains a voice reference shorter than three seconds', () => {
    expect(friendlyTtsTaskError('参考音频仅 2.4 秒，至少需要 3 秒'))
      .toBe('参考音频不足 3 秒，请重新上传一段 3–10 秒的清晰单人人声。')
    expect(friendlyTtsTaskError('reference audio is too short', 'VOICE_REFERENCE_TOO_SHORT'))
      .toContain('不足 3 秒')
  })

  it('explains how to repair a missing or unusable reference transcript', () => {
    expect(friendlyTtsTaskError('音色缺少与参考音频匹配的文案'))
      .toContain('开启参考文本识别')
    expect(friendlyTtsTaskError('安全片段未识别到有效人声，请上传清晰人声'))
      .toContain('清晰单人人声')
  })

  it('keeps unknown backend details private', () => {
    expect(friendlyTtsTaskError('internal checkpoint path /app/models/private.bin'))
      .toBe('生成配音时遇到问题，请稍后重新生成；如果仍然失败，请联系管理员。')
  })

  it('keeps the existing actionable categories', () => {
    expect(friendlyTtsTaskError('emotion reference not found')).toContain('情感参考')
    expect(friendlyTtsTaskError('model checkpoint unavailable')).toContain('声音引擎')
    expect(friendlyTtsTaskError('text is empty')).toContain('配音文案无效')
    expect(friendlyTtsTaskError('network connection failed')).toContain('网络连接')
  })

  it('keeps raw processing diagnostics private with context-specific fallbacks', () => {
    const raw = 'RuntimeError at /app/models/private-checkpoint.bin'

    expect(friendlyAudioProcessingTaskError(raw, undefined, 'voice'))
      .toBe('参考音频处理失败，请重新选择后上传。')
    expect(friendlyAudioProcessingTaskError(raw, undefined, 'emotion'))
      .toBe('情感参考音频处理失败，请重新选择后上传。')
    expect(friendlyAudioProcessingTaskError(raw, undefined, 'bgm'))
      .toBe('背景音乐处理失败，请重新选择后上传。')
  })
})
