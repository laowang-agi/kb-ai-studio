import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'

import {
  UploadProgressCard,
  createInitialUploadProgressFromSize,
  formatCompactUploadBytes,
  formatMobileRemainingTime,
  formatRemainingTime,
  toUploadProcessingProgress,
  type UploadProgressView,
} from './UploadProgress'

describe('upload progress presentation', () => {
  it('keeps the existing desktop time format and supplies compact Chinese mobile labels', () => {
    expect(formatRemainingTime(67_000)).toBe('1m 7s')
    expect(formatMobileRemainingTime(67_000)).toBe('1 分 7 秒')
    expect(formatMobileRemainingTime(null)).toBe('--')
    expect(formatCompactUploadBytes(442 * 1024 * 1024)).toBe('442 MB')
  })

  it('moves completed browser transfer into indeterminate server processing', () => {
    const upload = {
      ...createInitialUploadProgressFromSize(500),
      loaded: 340,
      percent: 0.68,
      speedBytesPerSecond: 10,
      remainingMs: 16_000,
    }

    expect(toUploadProcessingProgress(upload)).toEqual({
      phase: 'processing',
      loaded: 500,
      total: 500,
      percent: 1,
      speedBytesPerSecond: 0,
      remainingMs: null,
    })
  })

  it('exposes a real progressbar only during browser upload', () => {
    const uploading: UploadProgressView = {
      phase: 'uploading',
      loaded: 340,
      total: 500,
      percent: 0.68,
      speedBytesPerSecond: 10,
      remainingMs: 16_000,
    }
    const processing: UploadProgressView = {
      ...uploading,
      phase: 'processing',
      percent: 1,
      speedBytesPerSecond: 0,
      remainingMs: null,
    }

    const uploadMarkup = renderToStaticMarkup(createElement(UploadProgressCard, { progress: uploading }))
    const processingMarkup = renderToStaticMarkup(createElement(UploadProgressCard, { progress: processing }))

    expect(uploadMarkup).toContain('role="progressbar"')
    expect(uploadMarkup).toContain('aria-valuenow="68"')
    expect(processingMarkup).not.toContain('role="progressbar"')
    expect(processingMarkup).toContain('role="status"')
    expect(processingMarkup).toContain('正在处理，暂无百分比')
  })
})
