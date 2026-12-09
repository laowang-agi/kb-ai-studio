import type { ContentSafetyScanDetails } from '../../api/contentSafety'

export type ContentSafetyDecisionTone = 'emerald' | 'rose' | 'amber'

export function isDualContentSafetyRecord(details: ContentSafetyScanDetails | null | undefined) {
  return details?.decision_policy === 'dual_confirm_v1'
}

export function dualStagePresentation(
  details: ContentSafetyScanDetails,
  status: string,
  candidateCount: number,
  confirmedCount: number,
) {
  const confirmation = details.confirmation
  const hasConfirmationResult = details.score_stage === 'confirmation' || !!confirmation
  const isScreeningOnlyResult = details.score_stage === 'screening'
    || details.decision_reason === 'screening_below_threshold'
  const confirmationWasExpected = details.decision_reason !== 'screening_below_threshold'
  const confirmationRecordMissing = confirmationWasExpected && !confirmation

  let badgeLabel = '判定状态未知'
  let badgeTone: ContentSafetyDecisionTone = 'amber'
  if (status === 'error') {
    badgeLabel = '检测异常 · 未作放行判定'
  } else if (status === 'blocked') {
    badgeLabel = details.decision_reason === 'confirmed_unsafe'
      ? '同帧双重命中 · 已拦截'
      : '双重确认后拦截'
    badgeTone = 'rose'
  } else if (confirmationRecordMissing) {
    badgeLabel = '复核记录不完整'
  } else if (details.decision_reason === 'screening_below_threshold') {
    badgeLabel = '初筛通过 · 未触发复核'
    badgeTone = 'emerald'
  } else if (details.decision_reason === 'confirmation_passed' || status === 'passed') {
    badgeLabel = '自动复核通过'
    badgeTone = 'emerald'
  } else if (status === 'skipped') {
    badgeLabel = '检测已跳过'
  }

  let confirmationFooter = '复核记录不完整，请检查检测异常'
  let confirmationTone: ContentSafetyDecisionTone = 'amber'
  if (status === 'error') {
    confirmationFooter = '检测异常，未产生放行判定'
  } else if (confirmation && confirmedCount > 0) {
    confirmationFooter = `${confirmedCount} 帧同帧双重命中`
    confirmationTone = 'rose'
  } else if (confirmation) {
    confirmationFooter = `已自动复核 ${confirmation.reviewed_frames ?? candidateCount} 帧，全部通过`
    confirmationTone = 'emerald'
  } else if (!confirmationRecordMissing) {
    confirmationFooter = '初筛未命中，未触发复核模型'
    confirmationTone = 'emerald'
  }

  return {
    hasConfirmationResult,
    isScreeningOnlyResult,
    stageLabel: hasConfirmationResult ? '复核阶段' : isScreeningOnlyResult ? '初筛阶段' : '记录阶段',
    thresholdRole: hasConfirmationResult
      ? '复核拦截阈值'
      : isScreeningOnlyResult
        ? '初筛触发阈值'
        : '记录阈值',
    confirmationRecordMissing,
    badgeLabel,
    badgeTone,
    confirmationFooter,
    confirmationTone,
  }
}
