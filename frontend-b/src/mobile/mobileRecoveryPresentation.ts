import type { ProjectState, ProjectStepState } from '../api/project'
import type { TaskResult } from '../api/tasks'
import type {
  MobileRecoveryContext,
  MobileRecoveryFeature,
} from '../features/tasks/mobileRecoveryContext'

export type MobileRecoveryViewKind =
  | 'processing'
  | 'ready'
  | 'interrupted'
  | 'failed'
  | 'expired'
  | 'unknown'

export type MobileRecoveryView = {
  kind: MobileRecoveryViewKind
  title: string
  description: string
  statusLabel: string
}

export type MobileRecoveryAction = {
  id: 'task' | 'flow' | 'retry' | 'dismiss' | 'clear'
  label: string
  href?: string
  tone: 'primary' | 'secondary' | 'quiet'
}

const ACTIVE_TASK_STATUSES = new Set([
  'pending',
  'queued',
  'running',
  'processing',
  'paused',
  'generating',
])
const COMPLETED_TASK_STATUSES = new Set([
  'completed',
  'success',
  'succeeded',
])
const FAILED_TASK_STATUSES = new Set([
  'failed',
  'error',
  'cancelled',
  'canceled',
])
const EXPIRED_TASK_STATUSES = new Set([
  'expired',
  'not_found',
  'purged',
])
const FAILED_STEP_STATUSES = new Set([
  'failed',
  'error',
  'cancelled',
  'canceled',
])
const READY_STEP_STATUSES = new Set([
  'completed',
  'success',
  'succeeded',
  'ready',
  'ready_to_confirm',
])
const REVIEW_FEATURES = new Set<MobileRecoveryFeature>([
  'avatar_single',
  'avatar_multi',
  'voice',
  'emotion',
  'bgm',
  'benchmark_template',
  'style_template',
])

const CREATION_STEP_LABELS: Record<number, string> = {
  1: '创意文案',
  2: '声音生成',
  3: '数字人口播',
  4: '智能剪辑',
  5: '字幕',
  6: '背景音乐',
  7: '封面',
  8: '发布',
}

export function resolveMobileRecoveryView(
  context: MobileRecoveryContext,
  task?: TaskResult<unknown> | null,
  taskNotFound = false,
  projectStep?: ProjectStepState | null,
): MobileRecoveryView {
  const feature = featureLabel(context.feature)
  const taskStatus = normalizedStatus(task?.status)

  // A live task is the newest source of truth. It must win over an older
  // ready-to-confirm pointer or an already completed upstream project step.
  if (task && ACTIVE_TASK_STATUSES.has(taskStatus)) {
    return {
      kind: 'processing',
      title: `已恢复${feature}`,
      description: '任务仍在服务器后台运行，刷新或离开本页都不会取消。',
      statusLabel: '处理中',
    }
  }
  if (task && FAILED_TASK_STATUSES.has(taskStatus)) {
    return {
      kind: 'failed',
      title: `${feature}处理未完成`,
      description: meaningfulError(task?.error)
        || '后台任务执行失败，请查看失败原因后重新开始。',
      statusLabel: taskStatus === 'cancelled' || taskStatus === 'canceled'
        ? '已取消'
        : '失败',
    }
  }
  if (task && COMPLETED_TASK_STATUSES.has(taskStatus)) {
    if (
      REVIEW_FEATURES.has(context.feature)
      && !context.draft_id
      && !hasRecoverableTaskResult(task.result)
    ) {
      return {
        kind: 'failed',
        title: `${feature}结果无法恢复`,
        description: '后台任务已结束，但没有返回可确认的临时草稿，请查看任务详情后重新上传。',
        statusLabel: '结果缺失',
      }
    }
    return {
      kind: 'ready',
      title: `${feature}后台处理已完成`,
      description: context.feature === 'creation'
        ? '结果已同步到对应项目步骤，可以返回项目继续检查。'
        : context.feature === 'material'
          ? '素材分析结果已保存，可以返回素材页查看。'
          : context.feature === 'benchmark_template'
            || context.feature === 'style_template'
            ? '解析结果仍保存在任务中，返回模板页可自动回填并保存。'
            : '已恢复等待确认的临时草稿；确认保存前不会写入素材库。',
      statusLabel: context.feature === 'material'
        ? '已完成'
        : context.feature === 'benchmark_template'
          || context.feature === 'style_template'
          ? '待保存'
          : '待确认',
    }
  }
  if (task && EXPIRED_TASK_STATUSES.has(taskStatus)) {
    return {
      kind: 'expired',
      title: `${feature}临时状态已过期`,
      description: '服务器已清理这条临时任务，不能继续恢复，请重新上传或重新开始。',
      statusLabel: '已过期',
    }
  }

  const stepStatus = normalizedStatus(projectStep?.status)
  if (projectStep && FAILED_STEP_STATUSES.has(stepStatus)) {
    return {
      kind: 'failed',
      title: `${feature}处理未完成`,
      description: projectStepError(projectStep)
        || '项目步骤记录为失败，请查看任务详情后重新处理。',
      statusLabel: '失败',
    }
  }
  if (projectStep && (
    projectStep.completed === true
    || READY_STEP_STATUSES.has(stepStatus)
  )) {
    return {
      kind: 'ready',
      title: `${feature}结果已恢复`,
      description: '项目已保存该步骤的最新结果，可以返回对应步骤继续。',
      statusLabel: '可继续',
    }
  }

  if (taskNotFound) {
    return {
      kind: 'expired',
      title: `${feature}临时状态已过期`,
      description: '服务器已找不到这条临时任务，不能继续恢复，请重新上传或重新开始。',
      statusLabel: '已过期',
    }
  }

  if (!context.task_id && context.phase === 'processing') {
    return {
      kind: 'interrupted',
      title: `${feature}上传已中断`,
      description: '文件未完整传输到服务器，需要从 0 重新上传；当前不支持断点续传。',
      statusLabel: '上传中断',
    }
  }
  if (context.phase === 'ready_to_confirm') {
    if (context.draft_id) {
      return {
        kind: 'ready',
        title: `${feature}后台处理已完成`,
        description: '已恢复等待确认的临时草稿；确认保存前不会写入素材库。',
        statusLabel: '待确认',
      }
    }
    return {
      kind: 'expired',
      title: `${feature}临时草稿已过期`,
      description: '没有找到可确认的临时草稿，请重新上传。',
      statusLabel: '已过期',
    }
  }
  if (context.phase === 'committing') {
    return {
      kind: 'unknown',
      title: `${feature}保存状态待核验`,
      description: '请先核验服务器任务记录，不要重复提交同一份素材。',
      statusLabel: '待核验',
    }
  }
  if (context.task_id) {
    return {
      kind: 'unknown',
      title: `正在核验${feature}`,
      description: '正在向服务器查询原任务状态，请稍候。',
      statusLabel: '核验中',
    }
  }
  return {
    kind: 'expired',
    title: `${feature}恢复信息不完整`,
    description: '没有可继续的服务器任务或临时草稿，请重新开始。',
    statusLabel: '不可恢复',
  }
}

export function resolveMobileRecoveryProjectStep(
  context: MobileRecoveryContext,
  task?: TaskResult<unknown> | null,
  project?: ProjectState | null,
): ProjectStepState | null {
  if (!project || context.feature !== 'creation') return null
  const stepKey = text(task?.step_key) || text(context.step_key)
  if (!stepKey) return null
  const step = project.steps?.[stepKey]
  return step && typeof step === 'object' ? step : null
}

export function visibleMobileRecoveryProgress(
  task?: TaskResult<unknown> | null,
): number | null {
  if (task?.progress_visible !== true) return null
  const value = Number(task.progress)
  if (!Number.isFinite(value)) return null
  return Math.max(0, Math.min(100, value))
}

export function resolveMobileRecoveryFlowHref(
  context: MobileRecoveryContext,
  task?: TaskResult<unknown> | null,
) {
  if (context.feature === 'creation') {
    const query = new URLSearchParams()
    const projectName = text(task?.project_name)
      || text(context.project_name)
    const stepIndex = creationStepIndex(
      text(task?.step_key) || text(context.step_key),
    )
    if (projectName) query.set('project', projectName)
    if (stepIndex !== null) {
      query.set('step', String(stepIndex))
      query.set('edit', String(stepIndex))
    }
    const suffix = query.toString()
    return suffix ? `/creation?${suffix}` : '/creation'
  }
  if (context.feature === 'avatar_single') return '/avatars/new?mode=single'
  if (context.feature === 'avatar_multi') return '/avatars/new?mode=multi'
  if (context.feature === 'voice') return '/voices/new?type=voice'
  if (context.feature === 'emotion') return '/voices/new?type=emotion'
  if (context.feature === 'bgm') return '/voices/new?type=bgm'
  if (context.feature === 'benchmark_template') {
    const suffix = context.draft_id
      ? `/${encodeURIComponent(context.draft_id)}`
      : ''
    return `/settings/templates/benchmark${suffix}`
  }
  if (context.feature === 'style_template') {
    const suffix = context.draft_id
      ? `/${encodeURIComponent(context.draft_id)}`
      : ''
    return `/settings/templates/style${suffix}`
  }
  return '/settings/materials'
}

export function resolveMobileRecoveryTaskHref(
  context: MobileRecoveryContext,
  task?: TaskResult<unknown> | null,
) {
  const taskId = text(task?.task_id) || text(context.task_id)
  return taskId ? `/tasks/${encodeURIComponent(taskId)}` : ''
}

export function resolveMobileRecoveryActions(
  context: MobileRecoveryContext,
  view: MobileRecoveryView,
  task?: TaskResult<unknown> | null,
): MobileRecoveryAction[] {
  const taskHref = resolveMobileRecoveryTaskHref(context, task)
  const flowHref = resolveMobileRecoveryFlowHref(context, task)

  if (view.kind === 'processing') {
    return [
      ...(taskHref ? [{
        id: 'task',
        label: '查看任务详情',
        href: taskHref,
        tone: 'primary',
      } satisfies MobileRecoveryAction] : []),
      {
        id: 'flow',
        label: context.feature === 'creation' ? '进入对应项目' : '返回处理页',
        href: flowHref,
        tone: taskHref ? 'secondary' : 'primary',
      },
    ]
  }
  if (view.kind === 'ready') {
    return [
      {
        id: 'flow',
        label: context.feature === 'creation'
          ? '返回对应步骤'
          : context.feature === 'material'
            ? '查看结果'
            : '继续确认',
        href: flowHref,
        tone: 'primary',
      },
      {
        id: 'dismiss',
        label: '稍后处理',
        tone: 'secondary',
      },
    ]
  }
  if (view.kind === 'failed') {
    return [
      ...(taskHref ? [{
        id: 'task',
        label: '查看失败原因',
        href: taskHref,
        tone: 'primary',
      } satisfies MobileRecoveryAction] : []),
      {
        id: 'flow',
        label: restartLabel(context.feature),
        href: flowHref,
        tone: taskHref ? 'secondary' : 'primary',
      },
    ]
  }
  if (view.kind === 'expired' || view.kind === 'interrupted') {
    return [
      {
        id: 'flow',
        label: restartLabel(context.feature),
        href: flowHref,
        tone: 'primary',
      },
      {
        id: 'clear',
        label: view.kind === 'interrupted' ? '取消' : '清除过期记录',
        tone: 'secondary',
      },
    ]
  }
  return [
    {
      id: 'retry',
      label: '重新核验',
      tone: 'primary',
    },
    ...(taskHref ? [{
      id: 'task',
      label: '查看任务详情',
      href: taskHref,
      tone: 'secondary',
    } satisfies MobileRecoveryAction] : []),
  ]
}

export function mobileRecoveryContextLabel(
  context: MobileRecoveryContext,
  task?: TaskResult<unknown> | null,
) {
  const projectName = text(task?.project_name)
    || text(context.project_name)
  if (projectName) return `项目：${projectName}`
  if (context.feature !== 'creation') return featureLabel(context.feature)
  const stepIndex = creationStepIndex(
    text(task?.step_key) || text(context.step_key),
  )
  return stepIndex === null
    ? '创作项目'
    : `第 ${stepIndex} 步 · ${CREATION_STEP_LABELS[stepIndex] || '创作'}`
}

export function featureLabel(feature: MobileRecoveryFeature) {
  const labels: Record<MobileRecoveryFeature, string> = {
    creation: '创作任务',
    avatar_single: '单镜头数字分身',
    avatar_multi: '多机位数字分身',
    voice: '音色素材',
    emotion: '情感参考',
    bgm: '背景音乐',
    material: '画中画素材',
    benchmark_template: '选题对标解析',
    style_template: '文案风格解析',
  }
  return labels[feature]
}

function creationStepIndex(stepKey: string): number | null {
  const match = /^step([1-8])(?:_|$)/i.exec(stepKey)
  if (!match) return null
  const value = Number(match[1])
  return Number.isInteger(value) ? value : null
}

function restartLabel(feature: MobileRecoveryFeature) {
  if (
    feature === 'avatar_single'
    || feature === 'avatar_multi'
    || feature === 'voice'
    || feature === 'emotion'
    || feature === 'bgm'
  ) return '重新上传'
  if (feature === 'material') return '返回素材页'
  if (feature === 'benchmark_template' || feature === 'style_template') {
    return '返回模板页'
  }
  return '返回对应步骤'
}

function projectStepError(step: ProjectStepState) {
  return meaningfulError(step.error_message) || meaningfulError(step.error)
}

function meaningfulError(value: unknown) {
  return typeof value === 'string' && value.trim() ? value.trim() : ''
}

function hasRecoverableTaskResult(value: unknown) {
  if (typeof value === 'string') return Boolean(value.trim())
  if (Array.isArray(value)) return value.length > 0
  if (value && typeof value === 'object') return Object.keys(value).length > 0
  return value !== null && value !== undefined
}

function text(value: unknown) {
  return typeof value === 'string' ? value.trim() : ''
}

function normalizedStatus(value: unknown) {
  return text(value).toLowerCase()
}
