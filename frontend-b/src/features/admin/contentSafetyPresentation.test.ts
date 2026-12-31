import { describe, expect, it } from 'vitest'

import type { ContentSafetyScanDetails } from '../../api/contentSafety'
import { dualStagePresentation, isDualContentSafetyRecord } from './contentSafetyPresentation'

const confirmation = {
  model_name: 'Falconsai/nsfw_image_detection',
  threshold: 0.5,
  score: 0.1,
  reviewed_frames: 2,
  candidate_frames: [0, 1],
  confirmed_frames: [],
}

describe('content-safety dual-stage presentation', () => {
  it('keeps legacy records on the single-stage path', () => {
    expect(isDualContentSafetyRecord({})).toBe(false)
  })

  it('labels a screening-only pass as a trigger threshold, not a block threshold', () => {
    const details: ContentSafetyScanDetails = {
      decision_policy: 'dual_confirm_v1',
      decision_reason: 'screening_below_threshold',
      score_stage: 'screening',
      confirmation: null,
    }
    const result = dualStagePresentation(details, 'passed', 0, 0)
    expect(result.stageLabel).toBe('初筛阶段')
    expect(result.thresholdRole).toBe('初筛触发阈值')
    expect(result.badgeTone).toBe('emerald')
    expect(result.confirmationFooter).toContain('未触发复核')
  })

  it('labels an automatic confirmation pass without implying manual review', () => {
    const details: ContentSafetyScanDetails = {
      decision_policy: 'dual_confirm_v1',
      decision_reason: 'confirmation_passed',
      score_stage: 'confirmation',
      confirmation,
    }
    const result = dualStagePresentation(details, 'passed', 2, 0)
    expect(result.thresholdRole).toBe('复核拦截阈值')
    expect(result.badgeLabel).toBe('自动复核通过')
    expect(result.confirmationFooter).toContain('2 帧，全部通过')
  })

  it('shows a same-frame dual hit as blocked', () => {
    const details: ContentSafetyScanDetails = {
      decision_policy: 'dual_confirm_v1',
      decision_reason: 'confirmed_unsafe',
      score_stage: 'confirmation',
      confirmation: { ...confirmation, score: 0.9, confirmed_frames: [1] },
    }
    const result = dualStagePresentation(details, 'blocked', 2, 1)
    expect(result.badgeTone).toBe('rose')
    expect(result.confirmationTone).toBe('rose')
    expect(result.confirmationFooter).toContain('1 帧同帧双重命中')
  })

  it('never presents confirmation errors or incomplete records as passed', () => {
    const errorDetails: ContentSafetyScanDetails = {
      decision_policy: 'dual_confirm_v1',
      decision_reason: 'confirmation_error',
      score_stage: 'screening',
      failed_stage: 'confirmation',
      confirmation: null,
    }
    const error = dualStagePresentation(errorDetails, 'error', 1, 0)
    expect(error.badgeTone).toBe('amber')
    expect(error.badgeLabel).toContain('检测异常')
    expect(error.confirmationFooter).toContain('未产生放行判定')

    const incomplete = dualStagePresentation(
      { ...errorDetails, decision_reason: 'confirmation_passed' },
      'passed',
      1,
      0,
    )
    expect(incomplete.badgeTone).toBe('amber')
    expect(incomplete.badgeLabel).toBe('复核记录不完整')
  })
})
