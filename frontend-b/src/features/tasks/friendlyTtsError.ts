const DEFAULT_TTS_ERROR = '生成配音时遇到问题，请稍后重新生成；如果仍然失败，请联系管理员。'

export function friendlyTtsTaskError(
  error?: unknown,
  errorCode?: string,
  fallbackMessage = DEFAULT_TTS_ERROR,
) {
  const raw = error instanceof Error ? error.message : String(error || '')
  const lower = raw.toLowerCase()
  const code = String(errorCode || '').trim().toUpperCase()

  if (code === 'GPU_MEMORY_ADMISSION_TIMEOUT') {
    return '显存资源持续未能释放，系统已自动重试。请等待 1–2 分钟后重新生成；若连续失败，请联系管理员清理异常 GPU 任务。'
  }
  if (code === 'GPU_SLOT_WAIT_TIMEOUT') {
    return 'GPU 任务排队时间过长。请先确认任务中心里的其他生成任务已结束再重试；若当前没有其他任务，请联系管理员检查 GPU Worker。'
  }
  if (raw.includes('显存资源持续未能释放')) {
    return '显存资源持续未能释放，系统已自动重试。请等待 1–2 分钟后重新生成；若连续失败，请联系管理员清理异常 GPU 任务。'
  }
  if (raw.includes('GPU 任务排队时间过长')) {
    return 'GPU 任务排队时间过长。请先确认任务中心里的其他生成任务已结束再重试；若当前没有其他任务，请联系管理员检查 GPU Worker。'
  }
  if (
    (lower.includes('emotion') || raw.includes('情感参考'))
    && (lower.includes('not found') || lower.includes('missing') || raw.includes('不存在'))
  ) {
    return '所选情感参考当前不可用，请重新选择后再试。'
  }
  if (
    code === 'GPU_OOM'
    || lower.includes('out of memory')
    || lower.includes('cuda')
    || raw.includes('显存')
    || raw.includes('内存不足')
  ) {
    return '生成资源暂时不足，系统已自动回收资源，请稍后重新生成。若仍失败，请重新处理所选音色。'
  }
  if (
    code === 'VOICE_REFERENCE_TOO_LONG'
    || (lower.includes('reference') && lower.includes('too long'))
    || raw.includes('参考音频过长')
    || (raw.includes('参考音频时长') && raw.includes('安全上限'))
  ) {
    return '所选音色的参考音频过长，请重新处理该音色，保留 3–10 秒清晰人声后再生成。'
  }
  if (
    code === 'VOICE_REFERENCE_TOO_SHORT'
    || (lower.includes('reference') && lower.includes('too short'))
    || raw.includes('参考音频过短')
    || raw.includes('至少需要 3 秒')
    || raw.includes('少于 3 秒')
  ) {
    return '参考音频不足 3 秒，请重新上传一段 3–10 秒的清晰单人人声。'
  }
  if (
    raw.includes('缺少与参考音频匹配的文案')
    || raw.includes('缺少匹配的参考文本')
    || raw.includes('参考文本识别')
  ) {
    return '所选音色缺少匹配的参考文案，请重新处理或重新添加该音色，并开启参考文本识别。'
  }
  if (
    raw.includes('未能识别参考音频')
    || raw.includes('未识别到有效人声')
    || raw.includes('清晰人声')
  ) {
    return '未能从所选音色中识别到清晰人声，请重新添加一段 3–10 秒的清晰单人人声。'
  }
  if (
    code === 'VOICE_NOT_FOUND'
    || ((lower.includes('voice') || raw.includes('音色'))
      && (lower.includes('not found') || lower.includes('missing') || raw.includes('不存在')))
  ) {
    return '所选音色当前不可用，请重新选择音色后再试。'
  }
  if (code === 'TASK_TIMEOUT' || lower.includes('timeout') || lower.includes('timed out') || raw.includes('超时')) {
    return '本次配音生成等待时间过长，请稍后重新生成。'
  }
  if (
    code === 'MODEL_IMPORT_ERROR'
    || (lower.includes('model') && (
      lower.includes('unavailable')
      || lower.includes('not found')
      || lower.includes('failed')
      || lower.includes('load')
      || lower.includes('import')
      || lower.includes('initializ')
    ))
    || lower.includes('onnx')
    || raw.includes('模型')
  ) {
    return '声音引擎暂时没有准备好，请稍后重试；如果仍然失败，请联系管理员。'
  }
  if ((lower.includes('text') && (lower.includes('empty') || lower.includes('invalid'))) || raw.includes('文案为空')) {
    return '配音文案无效，请检查文案内容后重新生成。'
  }
  if (
    lower.includes('network')
    || lower.includes('connection')
    || lower.includes('fetch')
    || raw.includes('网络')
    || raw.includes('连接')
  ) {
    return '网络连接暂时不稳定，请稍后重新生成。'
  }
  return fallbackMessage
}

export type AudioProcessingKind = 'voice' | 'emotion' | 'bgm'

export function friendlyAudioProcessingTaskError(
  error: unknown,
  errorCode?: string,
  kind: AudioProcessingKind = 'voice',
) {
  const fallback = kind === 'emotion'
    ? '情感参考音频处理失败，请重新选择后上传。'
    : kind === 'bgm'
      ? '背景音乐处理失败，请重新选择后上传。'
      : '参考音频处理失败，请重新选择后上传。'
  return friendlyTtsTaskError(error, errorCode, fallback)
}
