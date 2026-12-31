import { describe, expect, it } from 'vitest'

import {
  buildMaterialRecoveryDraftId,
  getUploadedMaterialId,
  parseMaterialRecoveryDraftId,
  presentMobileMaterialAnalysis,
  visibleTaskProgressPercent,
} from './mobileMaterialAnalysis'

describe('mobileMaterialAnalysis', () => {
  it('presents an unparsed material as an honest no-result state', () => {
    expect(presentMobileMaterialAnalysis({ status: 'unknown' })).toEqual({
      state: 'no_result',
      displayStatus: 'pending',
      statusLabel: '待解析',
      actionLabel: '开始解析',
      actionDisabled: false,
    })
  })

  it('locks the action while a real task or server analysis is processing', () => {
    expect(presentMobileMaterialAnalysis({
      status: 'pending',
      taskActive: true,
    })).toMatchObject({
      state: 'processing',
      displayStatus: 'analyzing',
      statusLabel: '识别中',
      actionDisabled: true,
    })
    expect(presentMobileMaterialAnalysis({
      status: 'analyzing',
    }).state).toBe('processing')
  })

  it('distinguishes completed and failed results with a real retry action', () => {
    expect(presentMobileMaterialAnalysis({
      status: 'ready',
    })).toMatchObject({
      state: 'completed',
      statusLabel: '已就绪',
      actionLabel: '重新解析',
    })
    expect(presentMobileMaterialAnalysis({
      status: 'failed',
    })).toMatchObject({
      state: 'failed',
      statusLabel: '解析失败',
      actionLabel: '重新解析',
    })
  })

  it('round-trips recovery targets and accepts the legacy draft format', () => {
    const draftId = buildMaterialRecoveryDraftId('产品::展示', 'asset/1')
    expect(parseMaterialRecoveryDraftId(draftId)).toEqual({
      libraryName: '产品::展示',
      materialId: 'asset/1',
    })
    expect(parseMaterialRecoveryDraftId('旧素材库::asset-2')).toEqual({
      libraryName: '旧素材库',
      materialId: 'asset-2',
    })
  })

  it('extracts upload IDs and never invents a task percentage', () => {
    expect(getUploadedMaterialId({ material_id: 'new-id' })).toBe('new-id')
    expect(getUploadedMaterialId({ id: 'legacy-id' })).toBe('legacy-id')
    expect(getUploadedMaterialId(null)).toBe('')
    expect(visibleTaskProgressPercent(0.42, true)).toBe(42)
    expect(visibleTaskProgressPercent(0.42, false)).toBeNull()
    expect(visibleTaskProgressPercent(undefined, true)).toBeNull()
  })
})
