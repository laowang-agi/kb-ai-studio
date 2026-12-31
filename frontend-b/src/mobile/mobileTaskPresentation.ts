import type { TaskEvent, TaskResult } from '../api/tasks'
import { friendlyTtsTaskError } from '../features/tasks/friendlyTtsError'

export type MobileTaskBucket = 'active' | 'failed' | 'completed' | 'cancelled'

export type MobileTaskGroup = {
  key: string
  projectName: string | null
  tasks: TaskResult<unknown>[]
  representative: TaskResult<unknown>
  bucket: MobileTaskBucket
  updatedAt: number
}

const TASK_TYPE_LABELS: Record<string, string> = {
  rewrite: '文案生成',
  title: '标题生成',
  translate: '翻译',
  extract: '文案提取',
  extract_audio: '音频文案提取',
  extract_video: '视频文案提取',
  extract_link: '链接文案提取',
  forbidden_word_check: '违禁词检查',
  tts: '配音生成',
  tts_v2_library_clone: 'TTS 方案一配音',
  tts_v3_library_clone: 'TTS 方案二配音',
  metahuman_generate: '数字人口播生成',
  metahuman_upload_generate: '数字人口播生成',
  digital_human_prepare: '数字人素材处理',
  lip_sync: '口型驱动',
  smart_editing: '智能剪辑',
  smart_edit_manual_timeline: '自定义画中画',
  subtitle: '字幕生成',
  subtitle_generate: '字幕识别生成',
  subtitle_render: '字幕渲染',
  bgm: '背景音乐',
  bgm_generate: '背景音乐',
  bgm_library_process_audio: '背景音乐入库',
  cover: '封面生成',
  cover_apply: '封面生成',
  publish: '视频发布',
  publish_video: '视频发布',
  voice_library_process_audio: '音色入库',
  emotion_reference_process_audio: '情绪参考入库',
  video_group_prepare: '视频组素材处理',
  benchmark_account_videos: '目标主页获取',
  material_analyze: '素材识别',
  style_template_analyze: 'AI 模板分析',
}

const STEP_LABELS: Record<string, string> = {
  step1: '创意文案',
  step1_copywriting: '创意文案',
  step2: 'TTS 配音',
  step2_tts: 'TTS 配音',
  step3: '生成口播',
  step3_metahuman: '生成口播',
  step4: '智能剪辑',
  step4_smart_edit: '智能剪辑',
  step5: '添加字幕',
  step5_subtitle: '添加字幕',
  step6: '背景音乐',
  step6_bgm: '背景音乐',
  step7: '封面',
  step7_cover: '封面',
  step8: '发布',
  step8_publish: '发布',
}

function normalizedStatus(status: string | undefined) {
  return String(status || '').trim().toLowerCase()
}

function friendlyMobileTtsFailure(
  task: Pick<TaskResult<unknown>, 'status' | 'task_type' | 'error' | 'error_code' | 'message'>,
) {
  const taskType = String(task.task_type || '').trim().toLowerCase()
  const isTtsTask = taskType === 'tts' || taskType.startsWith('tts_')
  if (!isTtsTask || mobileTaskBucket(task) !== 'failed') return null
  return friendlyTtsTaskError(task.error || task.message, task.error_code)
}

export function taskEventContextLabel(
  event: Pick<TaskEvent, 'stage' | 'event'>,
) {
  const labels = [event.stage, event.event]
    .map((value) => String(value || '').trim())
    .filter(Boolean)

  return [...new Set(labels)].join(' · ')
}

export function mobileTaskBucket(task: Pick<TaskResult<unknown>, 'status'>): MobileTaskBucket {
  const status = normalizedStatus(task.status)
  if (status === 'failed' || status === 'error') return 'failed'
  if (status === 'completed' || status === 'success' || status === 'succeeded') return 'completed'
  if (status === 'cancelled' || status === 'canceled') return 'cancelled'
  return 'active'
}

export function isMobileTaskActive(task: Pick<TaskResult<unknown>, 'status'>) {
  return mobileTaskBucket(task) === 'active'
}

export function taskTimestamp(task: Pick<TaskResult<unknown>, 'created_at' | 'updated_at'>) {
  const value = task.updated_at || task.created_at
  const parsed = Date.parse(String(value || ''))
  return Number.isFinite(parsed) ? parsed : 0
}

export function sortTasksNewestFirst(tasks: TaskResult<unknown>[]) {
  return [...tasks].sort((left, right) => {
    const timestampDelta = taskTimestamp(right) - taskTimestamp(left)
    return timestampDelta || right.task_id.localeCompare(left.task_id)
  })
}

export function selectHomeActiveTask(tasks: TaskResult<unknown>[]) {
  return sortTasksNewestFirst(tasks).find(isMobileTaskActive) ?? null
}

export function groupMobileTasks(tasks: TaskResult<unknown>[]): MobileTaskGroup[] {
  const buckets = new Map<string, { projectName: string | null; tasks: TaskResult<unknown>[] }>()

  for (const task of sortTasksNewestFirst(tasks)) {
    const projectName = String(task.project_name || '').trim() || null
    const key = projectName ? `project:${projectName}` : `task:${task.task_id}`
    const current = buckets.get(key)
    if (current) {
      current.tasks.push(task)
    } else {
      buckets.set(key, { projectName, tasks: [task] })
    }
  }

  return [...buckets.entries()]
    .map(([key, group]) => {
      const representative = group.tasks.find(isMobileTaskActive) ?? group.tasks[0]
      return {
        key,
        projectName: group.projectName,
        tasks: group.tasks,
        representative,
        bucket: mobileTaskBucket(representative),
        updatedAt: Math.max(...group.tasks.map(taskTimestamp)),
      }
    })
    .sort((left, right) => {
      const leftActive = left.bucket === 'active' ? 0 : 1
      const rightActive = right.bucket === 'active' ? 0 : 1
      return leftActive - rightActive || right.updatedAt - left.updatedAt || left.key.localeCompare(right.key)
    })
}

export function taskProgressPercent(
  task: Pick<TaskResult<unknown>, 'status' | 'progress' | 'progress_visible'>,
): number | null {
  const status = normalizedStatus(task.status)
  if (['failed', 'error', 'cancelled', 'canceled', 'expired'].includes(status)) {
    return null
  }
  if (task.progress_visible !== true) return null
  const value = Number(task.progress)
  if (!Number.isFinite(value)) return null
  const percentage = value <= 1 ? value * 100 : value
  return Math.round(Math.max(0, Math.min(100, percentage)))
}

function queueNameLabel(queueName: string | undefined) {
  const value = String(queueName || '').trim().toLowerCase()
  if (value === 'gpu') return 'GPU 队列'
  if (value === 'cpu') return 'CPU 队列'
  if (value === 'io') return 'IO 队列'
  if (value === 'subtitle') return '字幕队列'
  if (value === 'content_safety') return '内容安全队列'
  if (!value || value === 'default') return '任务队列'
  return `${String(queueName).trim()} 队列`
}

export function taskQueueText(
  task: Pick<TaskResult<unknown>, 'status' | 'queue_name' | 'queue_position'>,
) {
  const status = normalizedStatus(task.status)
  const position = Number(task.queue_position)
  if (!['pending', 'queued'].includes(status) || !Number.isFinite(position) || position <= 0) return ''
  return `${queueNameLabel(task.queue_name)} · 预计第 ${Math.trunc(position)} 位`
}

export function taskStatusLabel(task: Pick<TaskResult<unknown>, 'status'>) {
  const status = normalizedStatus(task.status)
  if (status === 'pending' || status === 'queued') return '排队中'
  if (status === 'paused') return '已暂停'
  if (status === 'running' || status === 'processing') return '处理中'
  if (status === 'completed' || status === 'success' || status === 'succeeded') return '已完成'
  if (status === 'failed' || status === 'error') return '失败'
  if (status === 'cancelled' || status === 'canceled') return '已取消'
  return status || '状态未知'
}

export function taskTypeLabel(taskType: string | undefined) {
  const value = String(taskType || '').trim()
  return TASK_TYPE_LABELS[value] || value.replaceAll('_', ' ') || '后台任务'
}

export function taskStepLabel(stepKey: string | undefined) {
  const value = String(stepKey || '').trim()
  return STEP_LABELS[value] || value.replaceAll('_', ' ') || ''
}

export function taskPrimaryMessage(task: TaskResult<unknown>) {
  const queue = taskQueueText(task)
  if (queue) return queue
  const friendlyTtsFailure = friendlyMobileTtsFailure(task)
  if (friendlyTtsFailure) return friendlyTtsFailure
  if (task.message?.trim()) return task.message.trim()
  if (normalizedStatus(task.status) === 'paused') return '任务已暂停'
  const bucket = mobileTaskBucket(task)
  if (bucket === 'completed') return '任务结果已保存'
  if (bucket === 'failed') return '任务处理失败'
  if (bucket === 'cancelled') return '任务已取消'
  return normalizedStatus(task.status) === 'pending' ? '等待系统开始处理' : '任务正在后台处理'
}

export function taskFailureDetail(task: TaskResult<unknown>) {
  return friendlyMobileTtsFailure(task)
    || task.error
    || task.message
    || '后台未返回具体错误信息。'
}

export function taskFailureDescription(task: TaskResult<unknown>) {
  return friendlyMobileTtsFailure(task)
    || (task.message && task.message !== task.error
      ? task.message
      : `${taskStepLabel(task.step_key) || taskTypeLabel(task.task_type)}时遇到问题，请稍后重试。`)
}

export function taskFailureSummary(task: TaskResult<unknown>) {
  const friendlyTtsFailure = friendlyMobileTtsFailure(task)
  if (friendlyTtsFailure) return friendlyTtsFailure
  const raw = String(task.error || task.message || '后台任务执行失败，请检查输入后重试。').trim()
  if (/Unsupported instruct items/i.test(raw)) {
    return '当前声音参数不受支持，请返回配音页调整方言或音色设置后重试。'
  }
  if (/Traceback \(most recent call last\)|\n\s*at\s+\S+/i.test(raw)) {
    return '任务执行失败，完整诊断信息请在详情页查看。'
  }
  if (raw.length <= 120) return raw
  return `${raw.slice(0, 96).trimEnd()}…（完整信息请查看详情）`
}

export function taskTimingLabel(
  task: TaskResult<unknown>,
  now = Date.now(),
) {
  const bucket = mobileTaskBucket(task)
  if (bucket === 'completed') return '已完成'
  if (bucket === 'failed') return '已失败'
  if (bucket === 'cancelled') return '已取消'

  const createdAt = Date.parse(String(task.created_at || ''))
  if (!Number.isFinite(createdAt)) return ''
  const minutes = Math.max(0, Math.round((now - createdAt) / 60_000))
  if (minutes < 1) return '刚刚开始'
  if (minutes < 60) return `已运行 ${minutes} 分钟`
  return `已运行 ${Math.floor(minutes / 60)} 小时`
}

export function groupMatchesQuery(group: MobileTaskGroup, rawQuery: string) {
  const query = rawQuery.trim().toLocaleLowerCase()
  if (!query) return true
  const haystack = [
    group.projectName,
    ...group.tasks.flatMap((task) => [
      task.task_id,
      task.task_type,
      task.step_key,
      task.message,
      task.error,
      task.result && typeof task.result === 'object' && !Array.isArray(task.result)
        ? Object.values(task.result as Record<string, unknown>)
          .filter((value) => typeof value === 'string')
          .join(' ')
        : '',
    ]),
  ]
    .filter(Boolean)
    .join(' ')
    .toLocaleLowerCase()
  return haystack.includes(query)
}
