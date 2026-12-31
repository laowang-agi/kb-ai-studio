import { describe, expect, it, vi } from 'vitest'

import {
  bgmPrototypePresentation,
  invokeMobileRealUiAction,
  smartEditPrototypePresentation,
  subtitlePrototypePresentation,
} from './mobileCreationRealUiPresentation'

describe('mobile creation prototype presentation', () => {
  it('never presents smart edit as complete without a usable result', () => {
    const pending = smartEditPrototypePresentation({
      skip: false,
      sourceReady: true,
      dirty: false,
      taskRunning: false,
      error: false,
      generatedResult: false,
      resultStale: false,
    })
    expect(pending.statusTitle).toBe('等待生成剪辑结果')
    expect(pending.showResultBadge).toBe(false)
    expect(pending.primaryLabel).toBe('生成剪辑')

    const ready = smartEditPrototypePresentation({
      skip: false,
      sourceReady: true,
      dirty: false,
      taskRunning: false,
      error: false,
      generatedResult: true,
      resultStale: false,
    })
    expect(ready.statusTitle).toBe('智能剪辑完成')
    expect(ready.showResultBadge).toBe(true)
    expect(ready.primaryLabel).toBe('重新剪辑')
  })

  it('shows a new smart-edit preparation failure even when an older result remains usable', () => {
    const failedPreparation = smartEditPrototypePresentation({
      skip: false,
      sourceReady: true,
      dirty: false,
      taskRunning: false,
      error: true,
      generatedResult: true,
      resultStale: false,
    })

    expect(failedPreparation.statusTitle).toBe('智能剪辑失败')
    expect(failedPreparation.showResultBadge).toBe(true)
    expect(failedPreparation.primaryLabel).toBe('重新剪辑')
  })

  it('keeps subtitle recognition and rendered-result states separate', () => {
    const pending = subtitlePrototypePresentation({
      skip: false,
      sourceReady: true,
      recognitionStatus: 'idle',
      segmentCount: 0,
      resultAvailable: false,
      resultStale: false,
      busy: false,
      saveState: 'idle',
    })
    expect(pending.recognitionTitle).toBe('等待识别字幕')
    expect(pending.showResultBadge).toBe(false)
    expect(pending.primaryAction).toBe('recognize')

    const ready = subtitlePrototypePresentation({
      skip: false,
      sourceReady: true,
      recognitionStatus: 'success',
      segmentCount: 24,
      resultAvailable: true,
      resultStale: false,
      busy: false,
      saveState: 'saved',
    })
    expect(ready.recognitionDetail).toBe('共 24 条')
    expect(ready.showResultBadge).toBe(true)
    expect(ready.primaryAction).toBe('render')
  })

  it('does not label BGM as generated until a current result exists', () => {
    const pending = bgmPrototypePresentation({
      skip: false,
      sourceReady: true,
      resultAvailable: false,
      resultStale: false,
      busy: false,
    })
    expect(pending.sourceTitle).toBe('源视频已就绪')
    expect(pending.showResultBadge).toBe(false)
    expect(pending.primaryLabel).toBe('添加音乐')

    const ready = bgmPrototypePresentation({
      skip: false,
      sourceReady: true,
      resultAvailable: true,
      resultStale: false,
      busy: false,
    })
    expect(ready.showResultBadge).toBe(true)
    expect(ready.primaryLabel).toBe('重新添加')
  })

  it('dispatches only the resolved real handler', async () => {
    const generate = vi.fn()
    const saveSkip = vi.fn()
    const recognize = vi.fn()

    await invokeMobileRealUiAction('generate', {
      generate,
      'save-skip': saveSkip,
      recognize,
    })
    expect(generate).toHaveBeenCalledTimes(1)
    expect(saveSkip).not.toHaveBeenCalled()
    expect(recognize).not.toHaveBeenCalled()

    await invokeMobileRealUiAction('none', {
      generate,
      'save-skip': saveSkip,
      recognize,
    })
    expect(generate).toHaveBeenCalledTimes(1)
  })
})
