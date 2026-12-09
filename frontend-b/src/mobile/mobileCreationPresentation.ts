import type { ProjectState, ProjectStepState } from '../api/project'

export const MOBILE_CREATION_STEPS = [
  { index: 1, key: 'step1_copywriting', name: '创意文案', description: '提取、改写并确认口播文案' },
  { index: 2, key: 'step2_tts', name: 'TTS 配音', description: '选择音色并生成配音音频' },
  { index: 3, key: 'step3_metahuman', name: '生成口播', description: '使用数字分身合成口播视频' },
  { index: 4, key: 'step4_smart_edit', name: '智能剪辑', description: '处理停顿并配置画中画素材' },
  { index: 5, key: 'step5_subtitle', name: '添加字幕', description: '选择样式并渲染字幕' },
  { index: 6, key: 'step6_bgm', name: '背景音乐', description: '选择音乐并完成混音' },
  { index: 7, key: 'step7_cover', name: '封面设置', description: '配置封面图片与标题' },
  { index: 8, key: 'step8_publish', name: '视频发布', description: '确认成片并选择发布目标' },
] as const

export type MobileCreationStep = (typeof MOBILE_CREATION_STEPS)[number]
export type MobileCreationStepKey = MobileCreationStep['key']
export type MobileCreationStepStatus = 'completed' | 'processing' | 'error' | 'draft' | 'pending'

const COMPLETE_STATUSES = new Set(['completed', 'complete', 'success', 'succeeded'])
const PROCESSING_STATUSES = new Set(['processing', 'running', 'queued', 'generating'])
const ERROR_STATUSES = new Set(['error', 'failed', 'failure'])
const DRAFT_STATUSES = new Set(['draft', 'stale', 'paused'])
const ACTIVE_BATCH_STATUSES = new Set(['queued', 'pending', 'running', 'processing', 'paused', 'cancelling'])

export function parseMobileCreationStep(value: unknown): number | null {
  const parsed = Number.parseInt(String(value ?? ''), 10)
  return Number.isFinite(parsed) && parsed >= 1 && parsed <= MOBILE_CREATION_STEPS.length
    ? parsed
    : null
}

export function getMobileCreationStepData(
  project: ProjectState | null | undefined,
  step: number,
): ProjectStepState {
  const definition = MOBILE_CREATION_STEPS[step - 1]
  return definition && project?.steps?.[definition.key]
    ? project.steps[definition.key]
    : { completed: false, status: 'pending' }
}

export function getMobileCreationStepStatus(
  stepData: ProjectStepState | null | undefined,
): MobileCreationStepStatus {
  const status = text(stepData?.status).toLowerCase()
  if (Boolean(stepData?.completed) || COMPLETE_STATUSES.has(status)) return 'completed'
  if (ERROR_STATUSES.has(status) || text(stepData?.error_message)) return 'error'
  if (PROCESSING_STATUSES.has(status)) return 'processing'
  if (DRAFT_STATUSES.has(status)) return 'draft'
  return 'pending'
}

export function mobileCreationStepStatusLabel(status: MobileCreationStepStatus): string {
  if (status === 'completed') return '已完成'
  if (status === 'processing') return '处理中'
  if (status === 'error') return '需要处理'
  if (status === 'draft') return '已保存草稿'
  return '未开始'
}

export function getMobileProjectCurrentStep(project: ProjectState): number {
  const batchStatus = text(project.batch_context?.item?.status).toLowerCase()
  const batchStep = parseMobileCreationStep(project.batch_context?.item?.current_step)
  if (
    batchStep
    && (project.batch_running || project.project_status === 'batch_running' || ACTIVE_BATCH_STATUSES.has(batchStatus))
  ) {
    return batchStep
  }

  const firstIncomplete = MOBILE_CREATION_STEPS.find((definition) => (
    getMobileCreationStepStatus(project.steps?.[definition.key]) !== 'completed'
  ))
  return firstIncomplete?.index ?? MOBILE_CREATION_STEPS.length
}

export function getMobileProjectCompletedCount(project: ProjectState): number {
  return MOBILE_CREATION_STEPS.filter((definition) => (
    getMobileCreationStepStatus(project.steps?.[definition.key]) === 'completed'
  )).length
}

export function sortMobileCreationProjects(projects: readonly ProjectState[]): ProjectState[] {
  return [...projects].sort((left, right) => (
    timestamp(right.last_updated) - timestamp(left.last_updated)
    || timestamp(right.created_at) - timestamp(left.created_at)
    || left.project_name.localeCompare(right.project_name)
  ))
}

export function resolveMobileCreationSelection(
  projects: readonly ProjectState[],
  requestedProjectName: string | null | undefined,
  requestedStep: unknown,
): { projectName: string | null; step: number } {
  const sortedProjects = sortMobileCreationProjects(projects)
  const requestedName = text(requestedProjectName)
  const requestedProject = sortedProjects.find((item) => item.project_name === requestedName) ?? null
  const project = requestedProject ?? sortedProjects[0] ?? null
  const parsedStep = requestedProject ? parseMobileCreationStep(requestedStep) : null
  return {
    projectName: project?.project_name ?? null,
    step: parsedStep ?? (project ? getMobileProjectCurrentStep(project) : 1),
  }
}

export function getMobileCreationStepSummary(
  definition: MobileCreationStep,
  stepData: ProjectStepState | null | undefined,
): string[] {
  const data = stepData ?? { completed: false }
  const summaries = definition.key === 'step1_copywriting'
    ? step1Summary(data)
    : definition.key === 'step2_tts'
      ? step2Summary(data)
      : definition.key === 'step3_metahuman'
        ? step3Summary(data)
        : definition.key === 'step4_smart_edit'
          ? step4Summary(data)
          : definition.key === 'step5_subtitle'
            ? step5Summary(data)
            : definition.key === 'step6_bgm'
              ? step6Summary(data)
              : definition.key === 'step7_cover'
                ? step7Summary(data)
                : step8Summary(data)

  return summaries.length ? summaries.slice(0, 3) : ['尚未保存本步骤设置']
}

function step1Summary(data: ProjectStepState) {
  const result: string[] = []
  const title = text(data.generated_title)
  const copy = text(data.final_copy_text) || text(data.rewrite_text) || text(data.original_text) || text(data.custom_text)
  const method = text(data.method)
  const methodLabels: Record<string, string> = {
    link: '链接提取',
    video: '视频提取',
    audio: '音频提取',
    custom: '手动输入',
    topic: '主题创作',
  }
  if (title) result.push(`标题：${shortText(title)}`)
  if (copy) result.push(`已保存 ${Array.from(copy).length} 字文案`)
  if (methodLabels[method]) result.push(`文案来源：${methodLabels[method]}`)
  return result
}

function step2Summary(data: ProjectStepState) {
  const result: string[] = []
  const voiceName = text(data.voice_name)
  const sourceText = text(data.source_text)
  if (voiceName) result.push(`音色：${shortText(voiceName)}`)
  else if (text(data.voice_id)) result.push('已选择音色')
  if (sourceText) result.push(`配音文案 ${Array.from(sourceText).length} 字`)
  if (text(data.generated_audio_url) || text(data.project_audio_path)) {
    const duration = finiteNumber(data.generated_duration)
    result.push(duration != null ? `配音已生成，时长 ${formatDuration(duration)}` : '配音音频已生成')
  }
  return result
}

function step3Summary(data: ProjectStepState) {
  const result: string[] = []
  const digitalHuman = text(data.digital_human_name)
  const videoGroup = text(data.video_group_name)
  if (digitalHuman) result.push(`数字分身：${shortText(digitalHuman)}`)
  else if (videoGroup) result.push(`多镜头分身：${shortText(videoGroup)}`)
  else if (text(data.digital_human_id)) result.push('已选择数字分身')
  const mode = text(data.mode)
  if (mode === 'multi') result.push('生成模式：多镜头')
  else if (mode === 'single') result.push('生成模式：单镜头')
  if (text(data.generated_video_url) || text(data.project_video_path)) {
    const duration = finiteNumber(data.generated_duration)
    result.push(duration != null ? `口播视频已生成，时长 ${formatDuration(duration)}` : '口播视频已生成')
  }
  return result
}

function step4Summary(data: ProjectStepState) {
  if (Boolean(data.skip_smart_edit)) return ['已选择跳过智能剪辑']
  const result: string[] = []
  if (Boolean(data.enable_pip)) {
    const libraryName = text(data.library_name)
    result.push(libraryName ? `画中画素材库：${shortText(libraryName)}` : '已开启画中画')
  }
  if (Boolean(data.enable_silence_trim)) result.push('已开启停顿处理')
  if (text(data.generated_video_url) || text(data.project_video_path)) result.push('剪辑视频已生成')
  return result
}

function step5Summary(data: ProjectStepState) {
  if (Boolean(data.skip_subtitle)) return ['已选择跳过字幕']
  const result: string[] = []
  if (text(data.template_id)) result.push('已选择字幕模板')
  const title = text(data.title_text)
  if (title) result.push(`标题：${shortText(title)}`)
  if (text(data.generated_video_url) || text(data.project_video_path)) result.push('字幕视频已生成')
  else if (text(data.source_srt_status).toLowerCase() === 'success') result.push('字幕文本已生成')
  return result
}

function step6Summary(data: ProjectStepState) {
  if (Boolean(data.skip_bgm)) return ['已选择跳过背景音乐']
  const result: string[] = []
  if (Boolean(data.use_random_bgm)) result.push('音乐方式：随机选择')
  else if (text(data.bgm_name)) result.push(`背景音乐：${shortText(text(data.bgm_name))}`)
  else if (text(data.bgm_library_entry_id)) result.push('已选择背景音乐')
  const volume = finiteNumber(data.bgm_volume)
  if (volume != null) result.push(`音乐音量：${Math.round(volume)}%`)
  if (text(data.generated_video_url) || text(data.project_video_path)) result.push('混音视频已生成')
  return result
}

function step7Summary(data: ProjectStepState) {
  if (data.cover_enabled === false) return ['已选择跳过封面']
  const result: string[] = []
  if (text(data.custom_cover_path)) result.push('已选择自定义封面图片')
  else if (text(data.template_id)) result.push('已选择封面模板')
  const title = text(data.title_text) || text(data.manual_title_text)
  if (title) result.push(`封面标题：${shortText(title)}`)
  if (text(data.generated_video_url) || text(data.project_video_path)) result.push('封面视频已生成')
  return result
}

function step8Summary(data: ProjectStepState) {
  if (Boolean(data.skip_publish)) return ['已选择暂不发布']
  const result: string[] = []
  const title = text(data.title) || text(data.publish_title)
  if (title) result.push(`发布标题：${shortText(title)}`)
  const platforms = stringArray(data.selected_platforms)
  if (platforms.length) result.push(`发布平台：${shortText(platforms.join('、'))}`)
  const mode = text(data.publish_mode)
  if (mode === 'scheduled') result.push('发布方式：定时发布')
  else if (mode === 'immediate') result.push('发布方式：立即发布')
  const results = record(data.results) ?? record(data.publish_results)
  if (results && Object.keys(results).length && result.length < 3) {
    result.push(`已记录 ${Object.keys(results).length} 个发布结果`)
  }
  return result
}

function text(value: unknown): string {
  return typeof value === 'string' ? value.trim() : ''
}

function stringArray(value: unknown): string[] {
  return Array.isArray(value)
    ? value.map(text).filter(Boolean)
    : []
}

function record(value: unknown): Record<string, unknown> | null {
  return value && typeof value === 'object' && !Array.isArray(value)
    ? value as Record<string, unknown>
    : null
}

function finiteNumber(value: unknown): number | null {
  if (value == null || (typeof value === 'string' && !value.trim())) return null
  const parsed = Number(value)
  return Number.isFinite(parsed) && parsed >= 0 ? parsed : null
}

function timestamp(value: unknown): number {
  const parsed = Date.parse(text(value))
  return Number.isFinite(parsed) ? parsed : 0
}

function shortText(value: string, maximum = 34): string {
  const characters = Array.from(value)
  return characters.length > maximum
    ? `${characters.slice(0, maximum).join('')}…`
    : value
}

function formatDuration(seconds: number): string {
  const total = Math.max(0, Math.round(seconds))
  const minutes = Math.floor(total / 60)
  const remainder = total % 60
  return `${minutes}:${String(remainder).padStart(2, '0')}`
}
