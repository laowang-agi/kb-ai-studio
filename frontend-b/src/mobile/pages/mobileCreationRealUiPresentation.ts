export type MobileRealUiAction =
  | 'none'
  | 'save-skip'
  | 'retry-save'
  | 'generate'
  | 'recognize'
  | 'render'

export type MobileRealUiHandlers = Partial<
  Record<Exclude<MobileRealUiAction, 'none'>, () => unknown | Promise<unknown>>
>

export function invokeMobileRealUiAction(
  action: MobileRealUiAction,
  handlers: MobileRealUiHandlers,
) {
  if (action === 'none') return undefined
  return handlers[action]?.()
}

export function smartEditPrototypePresentation(input: {
  skip: boolean
  sourceReady: boolean
  dirty: boolean
  taskRunning: boolean
  error: boolean
  generatedResult: boolean
  resultStale: boolean
}) {
  const resultReady = input.generatedResult && !input.resultStale
  const primaryAction: MobileRealUiAction = input.skip
    ? input.dirty && input.sourceReady ? 'save-skip' : 'none'
    : input.taskRunning ? 'none' : 'generate'
  return {
    resultReady,
    showResultBadge: resultReady,
    statusTitle: input.taskRunning
      ? '智能剪辑处理中'
      : input.skip
        ? input.sourceReady ? '已跳过智能剪辑' : '等待口播视频'
        : input.error
          ? '智能剪辑失败'
          : resultReady
            ? '智能剪辑完成'
            : '等待生成剪辑结果',
    primaryAction,
    primaryLabel: input.skip
      ? input.dirty ? '保存跳过' : '已保存跳过'
      : input.taskRunning
        ? '处理中…'
        : input.generatedResult ? '重新剪辑' : '生成剪辑',
  }
}

export function subtitlePrototypePresentation(input: {
  skip: boolean
  sourceReady: boolean
  recognitionStatus: string
  segmentCount: number
  resultAvailable: boolean
  resultStale: boolean
  busy: boolean
  saveState: 'idle' | 'saving' | 'saved' | 'error'
}) {
  const recognitionReady = input.recognitionStatus === 'success'
  const resultReady = input.resultAvailable && !input.resultStale && !input.busy
  const primaryAction: MobileRealUiAction = input.busy || !input.sourceReady
    ? 'none'
    : input.skip
      ? input.saveState === 'error' ? 'retry-save' : 'none'
      : recognitionReady ? 'render' : 'recognize'
  return {
    recognitionReady,
    resultReady,
    showResultBadge: resultReady,
    recognitionTitle: input.recognitionStatus === 'processing'
      ? '正在识别字幕'
      : recognitionReady
        ? '字幕识别完成'
        : input.recognitionStatus === 'error'
          ? '字幕识别失败'
          : '等待识别字幕',
    recognitionDetail: recognitionReady ? `共 ${input.segmentCount} 条` : '',
    primaryAction,
  }
}

export function bgmPrototypePresentation(input: {
  skip: boolean
  sourceReady: boolean
  resultAvailable: boolean
  resultStale: boolean
  busy: boolean
}) {
  const resultReady = (
    input.resultAvailable
    && !input.resultStale
    && !input.busy
    && !input.skip
  )
  return {
    sourceTitle: input.sourceReady ? '源视频已就绪' : '等待源视频',
    resultReady,
    showResultBadge: resultReady,
    primaryAction: input.skip || input.busy ? 'none' as const : 'generate' as const,
    primaryLabel: input.busy
      ? '处理中…'
      : input.skip
        ? '已保存跳过'
        : input.resultAvailable ? '重新添加' : '添加音乐',
  }
}
