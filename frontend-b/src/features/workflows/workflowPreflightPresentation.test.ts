import { describe, expect, it } from 'vitest'
import { resolvePreflightIssueStep } from './workflowPreflightPresentation'

describe('resolvePreflightIssueStep', () => {
  it('maps backend step keys to friendly Chinese step labels and step numbers', () => {
    expect(resolvePreflightIssueStep({ step: 'step2_tts', field: 'voice_id' })).toEqual({
      stepNumber: 2,
      badgeLabel: '第 2 步 · 声音生成',
    })
    expect(resolvePreflightIssueStep({ step: 'step3_metahuman', field: 'digital_human_id' })).toEqual({
      stepNumber: 3,
      badgeLabel: '第 3 步 · 数字人口播',
    })
    expect(resolvePreflightIssueStep({ step: 'step7_cover', field: 'template_id' })).toEqual({
      stepNumber: 7,
      badgeLabel: '第 7 步 · 封面制作',
    })
  })

  it('falls back to field/code inference and returns null for global workflow issues', () => {
    expect(resolvePreflightIssueStep({ step: null, field: 'voice_id' }).stepNumber).toBe(2)
    expect(resolvePreflightIssueStep({ step: 'workflow', field: 'legal_agreement', code: 'legal_acceptance_required' })).toEqual({
      stepNumber: null,
      badgeLabel: null,
    })
  })
})
