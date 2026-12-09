import type { ProjectState, ProjectStepState } from '../../api/project'
import type { PublishAccount } from '../../api/settings'
import { mobilePublishPolicy } from '../clientSurface'

export const MOBILE_PUBLISH_STEP_KEY = 'step8_publish'

export const MOBILE_PUBLISH_ACCESS = Object.freeze({
  canReadAccountStatus: mobilePublishPolicy.readAccountStatus,
  canAuthorizeAccount: mobilePublishPolicy.authorizeAccount,
  canVerifyAccount: mobilePublishPolicy.verifyAccount,
  canReadPlatformWorks: mobilePublishPolicy.readPlatformWorks,
  canAutoPublish: mobilePublishPolicy.autoPublish,
  canEditAccountCredentials: mobilePublishPolicy.editAccountCredentials,
  canPrepareDesktopHandoff: false,
  canPersistPublishDraft: false,
})

export type MobilePublishAsset = {
  available: boolean
  videoPath: string
  previewPath: string
  label: string
  generatedAt: number | null
  isCustomVideo: boolean
  customVideoName: string
  coverPath: string
  coverGeneratedAt: number | null
  hasCover: boolean
}

export type MobilePublishSummary = {
  asset: MobilePublishAsset
  title: string
  tags: string[]
  selectedAccountIds: string[]
  selectedPlatforms: string[]
  publishMode: 'now' | 'scheduled'
  publishAt: string
  declarationType: string
  skipPublish: boolean
  persistedStatus: string
  pendingTaskId: string
  resultCount: number
}

export type MobilePublishAccountPresentation = {
  account: PublishAccount
  platformLabel: string
  active: boolean
  selected: boolean
}

export function buildMobileDeferredPublishUpdates(
  project: ProjectState,
  skipPublish: boolean,
): Record<string, unknown> {
  const summary = resolveMobilePublishSummary(project)
  const completed = skipPublish && summary.asset.available
  return {
    completed,
    status: completed ? 'completed' : 'draft',
    skip_publish: skipPublish,
    publish_selected_video_path: summary.asset.videoPath,
    publish_selected_video_label: summary.asset.label,
  }
}

export function resolveMobilePublishSummary(
  project: ProjectState,
): MobilePublishSummary {
  const steps = project.steps ?? {}
  const step1 = record(steps.step1_copywriting)
  const step8 = record(steps[MOBILE_PUBLISH_STEP_KEY])
  const workflowAsset = resolveWorkflowPublishAsset(project)
  const useCustomVideo = hasOwn(step8, 'use_custom_video')
    ? Boolean(step8?.use_custom_video)
    : hasOwn(step8, 'publish_use_custom_video')
      ? Boolean(step8?.publish_use_custom_video)
      : false
  const customVideoPath = text(step8?.custom_video_path)
    || text(step8?.publish_custom_video_path)
  const customVideoName = text(step8?.custom_video_name)
    || text(step8?.publish_custom_video_name)
  const asset = useCustomVideo && customVideoPath
    ? {
        ...workflowAsset,
        available: true,
        videoPath: customVideoPath,
        previewPath: customVideoPath,
        label: customVideoName ? `自定义视频 · ${customVideoName}` : '自定义发布视频',
        generatedAt: null,
        isCustomVideo: true,
        customVideoName,
      }
    : workflowAsset
  const generatedTopics = stringArray(step1?.generated_topics)
  const fallbackTopics = generatedTopics.length
    ? generatedTopics
    : stringArray(step1?.topics)
  const savedTags = stringArray(step8?.tags)
  const legacyTags = stringArray(step8?.publish_tags)
  const tags = savedTags.length
    ? savedTags
    : legacyTags.length
      ? legacyTags
      : fallbackTopics
  const selectedAccountIds = uniqueStrings([
    ...stringArray(step8?.account_ids),
    ...selectedAccountValues(step8?.selected_accounts),
  ])
  const selectedPlatforms = uniqueStrings([
    ...stringArray(step8?.selected_platforms),
    ...stringArray(step8?.platforms),
  ])
  const results = record(step8?.results) || record(step8?.publish_results)
  const scheduled = text(step8?.publish_mode) === 'scheduled'
    || step8?.publish_schedule_enabled === true

  return {
    asset,
    title: text(step8?.title)
      || text(step8?.publish_title)
      || text(step1?.generated_title)
      || text(step1?.title),
    tags: uniqueStrings(tags),
    selectedAccountIds,
    selectedPlatforms,
    publishMode: scheduled ? 'scheduled' : 'now',
    publishAt: text(step8?.publish_scheduled_time)
      || text(step8?.publish_at),
    declarationType: text(step8?.declaration_type),
    skipPublish: Boolean(step8?.skip_publish),
    persistedStatus: text(step8?.status)
      || text(step8?.publish_status)
      || 'draft',
    pendingTaskId: text(step8?.task_id)
      || text(step8?.publish_task_id),
    resultCount: results ? Object.keys(results).length : 0,
  }
}

export function resolveWorkflowPublishAsset(
  project: ProjectState,
): MobilePublishAsset {
  const step3 = record(project.steps?.step3_metahuman)
  const step4 = record(project.steps?.step4_smart_edit)
  const step5 = record(project.steps?.step5_subtitle)
  const step6 = record(project.steps?.step6_bgm)
  const step7 = record(project.steps?.step7_cover)

  const metahumanPath = resultPath(step3)
  const smartEditPath = resultPath(step4)
  const subtitlePath = resultPath(step5)
  const bgmPath = resultPath(step6)
  const coverVideoPath = resultPath(step7)
  const metahumanGeneratedAt = timestamp(step3?.generated_at)
  const smartEditGeneratedAt = timestamp(step4?.generated_at)
  const subtitleGeneratedAt = timestamp(step5?.generated_at)
  const bgmGeneratedAt = timestamp(step6?.generated_at)
  const coverGeneratedAt = timestamp(step7?.generated_at)

  const smartEditUsable = !Boolean(step4?.skip_smart_edit)
    && Boolean(smartEditPath)
    && videoPathMatchesSource(text(step4?.source_video_path), metahumanPath)
    && sourceVersionMatches(step4, metahumanGeneratedAt)
  const subtitleExpectedPath = smartEditUsable
    ? smartEditPath
    : metahumanPath
  const subtitleExpectedAt = smartEditUsable
    ? smartEditGeneratedAt
    : metahumanGeneratedAt
  const subtitleUsable = !Boolean(step5?.skip_subtitle)
    && Boolean(subtitlePath)
    && videoPathMatchesSource(text(step5?.source_video_path), subtitleExpectedPath)
    && sourceVersionMatches(step5, subtitleExpectedAt)
  const bgmExpectedPath = subtitleUsable
    ? subtitlePath
    : smartEditUsable
      ? smartEditPath
      : metahumanPath
  const bgmExpectedAt = subtitleUsable
    ? subtitleGeneratedAt
    : smartEditUsable
      ? smartEditGeneratedAt
      : metahumanGeneratedAt
  const bgmUsable = !Boolean(step6?.skip_bgm)
    && Boolean(bgmPath)
    && videoPathMatchesSource(text(step6?.source_video_path), bgmExpectedPath)
    && sourceVersionMatches(step6, bgmExpectedAt)
  const coverExpectedPath = bgmUsable
    ? bgmPath
    : subtitleUsable
      ? subtitlePath
      : smartEditUsable
        ? smartEditPath
        : metahumanPath
  const coverExpectedAt = bgmUsable
    ? bgmGeneratedAt
    : subtitleUsable
      ? subtitleGeneratedAt
      : smartEditUsable
        ? smartEditGeneratedAt
        : metahumanGeneratedAt
  const coverUsable = step7?.cover_enabled !== false
    && Boolean(coverVideoPath)
    && videoPathMatchesSource(text(step7?.source_video_path), coverExpectedPath)
    && sourceVersionMatches(step7, coverExpectedAt)
    && (
      coverExpectedAt === null
      || coverGeneratedAt === null
      || coverGeneratedAt >= coverExpectedAt
    )

  let source: {
    path: string
    previewPath: string
    label: string
    generatedAt: number | null
  } = {
    path: '',
    previewPath: '',
    label: '',
    generatedAt: null,
  }
  if (coverUsable) {
    source = {
      path: coverVideoPath,
      previewPath: previewPath(step7),
      label: '带封面成片',
      generatedAt: coverGeneratedAt,
    }
  } else if (bgmUsable) {
    source = {
      path: bgmPath,
      previewPath: previewPath(step6),
      label: '背景音乐成片',
      generatedAt: bgmGeneratedAt,
    }
  } else if (subtitleUsable) {
    source = {
      path: subtitlePath,
      previewPath: previewPath(step5),
      label: '字幕成片',
      generatedAt: subtitleGeneratedAt,
    }
  } else if (smartEditUsable) {
    source = {
      path: smartEditPath,
      previewPath: previewPath(step4),
      label: '智能剪辑成片',
      generatedAt: smartEditGeneratedAt,
    }
  } else if (metahumanPath) {
    source = {
      path: metahumanPath,
      previewPath: previewPath(step3),
      label: '口播视频',
      generatedAt: metahumanGeneratedAt,
    }
  }

  const coverPath = coverUsable ? text(step7?.cover_image_path) : ''
  return {
    available: Boolean(source.path),
    videoPath: source.path,
    previewPath: source.previewPath || source.path,
    label: source.label,
    generatedAt: source.generatedAt,
    isCustomVideo: false,
    customVideoName: '',
    coverPath,
    coverGeneratedAt: coverUsable ? coverGeneratedAt : null,
    hasCover: Boolean(coverPath),
  }
}

export function presentMobilePublishAccounts(
  accounts: readonly PublishAccount[],
  selectedAccountIds: readonly string[],
): MobilePublishAccountPresentation[] {
  const selected = new Set(selectedAccountIds.map((id) => id.trim()).filter(Boolean))
  return accounts
    .map((account) => ({
      account,
      platformLabel: mobilePublishPlatformLabel(account.platform),
      active: isMobilePublishAccountActive(account.status),
      selected: selected.has(account.id),
    }))
    .sort((left, right) => (
      Number(right.selected) - Number(left.selected)
      || Number(right.active) - Number(left.active)
      || left.platformLabel.localeCompare(right.platformLabel, 'zh-CN')
      || left.account.account_name.localeCompare(right.account.account_name, 'zh-CN')
    ))
}

export function isMobilePublishAccountActive(status: unknown) {
  const normalized = text(status).toLowerCase()
  return [
    'active',
    'valid',
    'authorized',
    'success',
    '正常',
    '已授权',
  ].includes(normalized)
}

export function mobilePublishPlatformLabel(value: unknown) {
  const normalized = text(value).toLowerCase()
  if (normalized === 'douyin') return '抖音'
  if (normalized === 'xiaohongshu' || normalized === 'xhs') return '小红书'
  if (normalized === 'kuaishou') return '快手'
  if (
    normalized === 'shipinhao'
    || normalized === 'wechat_channels'
    || normalized === 'tencent'
  ) return '视频号'
  return text(value) || '发布平台'
}

function resultPath(step: Record<string, unknown> | null) {
  return text(step?.project_video_path) || text(step?.generated_video_url)
}

function previewPath(step: Record<string, unknown> | null) {
  return text(step?.generated_video_url) || text(step?.project_video_path)
}

function sourceVersionMatches(
  step: Record<string, unknown> | null,
  expectedGeneratedAt: number | null,
) {
  if (expectedGeneratedAt === null) return true
  const sourceGeneratedAt = timestamp(step?.source_generated_at)
  if (sourceGeneratedAt !== null) return sourceGeneratedAt === expectedGeneratedAt
  const generatedAt = timestamp(step?.generated_at)
  return generatedAt !== null && generatedAt >= expectedGeneratedAt
}

function videoPathMatchesSource(sourcePath: string, expectedPath: string) {
  if (!sourcePath) return true
  if (!expectedPath) return false
  const source = normalizePath(sourcePath)
  const expected = normalizePath(expectedPath)
  if (source === expected) return true
  const sourceName = source.split('/').filter(Boolean).pop()
  const expectedName = expected.split('/').filter(Boolean).pop()
  return Boolean(sourceName && expectedName && sourceName === expectedName)
}

function selectedAccountValues(value: unknown) {
  const data = record(value)
  if (!data) return []
  return Object.values(data).flatMap((ids) => stringArray(ids))
}

function uniqueStrings(values: string[]) {
  return [...new Set(values.map((value) => value.trim()).filter(Boolean))]
}

function stringArray(value: unknown) {
  return Array.isArray(value)
    ? value.map((item) => text(item)).filter(Boolean)
    : []
}

function normalizePath(value: string) {
  return value
    .replace(/\\/g, '/')
    .replace(/^https?:\/\/[^/]+/i, '')
    .replace(/[?#].*$/, '')
    .trim()
    .toLowerCase()
}

function timestamp(value: unknown): number | null {
  if (value == null || (typeof value === 'string' && !value.trim())) return null
  const parsed = Number(value)
  return Number.isFinite(parsed) && parsed > 0 ? parsed : null
}

function hasOwn(recordValue: Record<string, unknown> | null, key: string) {
  return Boolean(recordValue && Object.prototype.hasOwnProperty.call(recordValue, key))
}

function record(
  value: ProjectStepState | unknown,
): Record<string, unknown> | null {
  return value && typeof value === 'object' && !Array.isArray(value)
    ? value as Record<string, unknown>
    : null
}

function text(value: unknown) {
  return typeof value === 'string' ? value.trim() : ''
}
