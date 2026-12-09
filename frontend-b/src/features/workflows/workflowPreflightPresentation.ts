import type { WorkflowPreflightIssue } from '../../api/workflows'

export type PreflightStepResolution = {
  stepNumber: number | null
  badgeLabel: string | null
}

const STEP_KEY_MAP: Record<string, { stepNumber: number; badgeLabel: string }> = {
  step1_copywriting: { stepNumber: 1, badgeLabel: '第 1 步 · 口播文案' },
  step2_tts: { stepNumber: 2, badgeLabel: '第 2 步 · 声音生成' },
  step3_metahuman: { stepNumber: 3, badgeLabel: '第 3 步 · 数字人口播' },
  step4_smart_edit: { stepNumber: 4, badgeLabel: '第 4 步 · 智能剪辑' },
  step5_subtitle: { stepNumber: 5, badgeLabel: '第 5 步 · 字幕生成' },
  step6_bgm: { stepNumber: 6, badgeLabel: '第 6 步 · 背景音乐' },
  step7_cover: { stepNumber: 7, badgeLabel: '第 7 步 · 封面制作' },
}

export function resolvePreflightIssueStep(
  issue: Pick<WorkflowPreflightIssue, 'step' | 'field' | 'code'>,
): PreflightStepResolution {
  const rawStep = String(issue.step || '').trim().toLowerCase()
  if (rawStep && STEP_KEY_MAP[rawStep]) {
    return STEP_KEY_MAP[rawStep]
  }

  const rawField = String(issue.field || '').trim().toLowerCase()
  const rawCode = String(issue.code || '').trim().toLowerCase()
  const combined = `${rawStep} ${rawField} ${rawCode}`

  if (combined.includes('copy') || combined.includes('step1')) {
    return STEP_KEY_MAP.step1_copywriting
  }
  if (combined.includes('voice') || combined.includes('tts') || combined.includes('emotion') || combined.includes('step2')) {
    return STEP_KEY_MAP.step2_tts
  }
  if (combined.includes('digital_human') || combined.includes('video_group') || combined.includes('metahuman') || combined.includes('step3')) {
    return STEP_KEY_MAP.step3_metahuman
  }
  if (combined.includes('pip') || combined.includes('material') || combined.includes('smart_edit') || combined.includes('step4')) {
    return STEP_KEY_MAP.step4_smart_edit
  }
  if (combined.includes('subtitle') || combined.includes('step5')) {
    return STEP_KEY_MAP.step5_subtitle
  }
  if (combined.includes('bgm') || combined.includes('step6')) {
    return STEP_KEY_MAP.step6_bgm
  }
  if (combined.includes('cover') || combined.includes('step7')) {
    return STEP_KEY_MAP.step7_cover
  }

  return { stepNumber: null, badgeLabel: null }
}
