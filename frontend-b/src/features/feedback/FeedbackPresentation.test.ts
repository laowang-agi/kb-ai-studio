import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'

import BusyOverlay from './BusyOverlay'

describe('shared mobile feedback presentation', () => {
  it('renders server-reported task progress as a determinate progressbar', () => {
    const markup = renderToStaticMarkup(createElement(BusyOverlay, {
      variant: 'bar',
      title: '正在生成口播',
      detail: '服务器正在处理',
      message: '开始口型推理',
      nextMessage: '保存视频',
      progress: 0.42,
      progressVisible: true,
    }))

    expect(markup).toContain('role="alertdialog"')
    expect(markup).toContain('正在生成口播视频')
    expect(markup).toContain('aria-valuenow="42"')
    expect(markup).toContain('正在为您生成画面...')
    expect(markup).toContain('下一步：')
  })

  it('uses an indeterminate bar when the server has no reliable percentage', () => {
    const markup = renderToStaticMarkup(createElement(BusyOverlay, {
      variant: 'bar',
      title: '正在解析视频',
      detail: '服务器正在提取缩略图与元数据',
      progress: null,
      progressVisible: false,
    }))

    expect(markup).not.toContain('role="progressbar"')
    expect(markup).toContain('mobile-session-progress')
    expect(markup).toContain('离开本页不会中断')
  })
})
