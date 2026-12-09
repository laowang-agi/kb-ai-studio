import { useCallback, useEffect, useRef, useState } from 'react'
import { ArrowDownToLine, Copy, Download, RefreshCw, Terminal, Trash2, X } from 'lucide-react'

import {
  clearUserBackendOutput,
  getTaskEvents,
  getTaskResult,
  getUserBackendOutput,
  type TaskEvent,
  type TaskResult,
} from '../../api/tasks'
import ConfirmDialogB from '../feedback/ConfirmDialogB'
import ModalPortal from '../feedback/ModalPortal'
import { useToast } from '../feedback/ToastContext'

type TaskLogMode = 'current' | 'recent'

type TaskLogDrawerProps = {
  onClose: () => void
  mode?: TaskLogMode
  taskId?: string | null
  awaitingTask?: boolean
}

type FriendlyTimelineEvent = {
  id: number
  event: string
  message: string
  level: string
  createdAt: string
}

type TaskPresentation = {
  featureLabel: string
  taskNoun: string
  operationLabel: string
  defaultStep: string
  defaultNext: string
}

const POLL_MS = 2000
const POLL_TIMEOUT_MS = 30000
const SLOW_SYNC_MS = 5000
const CURRENT_TIMELINE_LIMIT = 12
const EVENT_LOG_LAUNCH_DATE = Date.parse('2026-06-27T00:00:00+08:00')
const TASK_SEPARATOR = '━━━━━━━━━━━━━━━━━━━━'

export default function TaskLogDrawer({
  onClose,
  mode = 'recent',
  taskId = null,
  awaitingTask = false,
}: TaskLogDrawerProps) {
  const toast = useToast()
  const currentMode = mode === 'current'
  const [consoleLog, setConsoleLog] = useState('')
  const [currentTask, setCurrentTask] = useState<TaskResult<unknown> | null>(null)
  const [taskEvents, setTaskEvents] = useState<TaskEvent[]>([])
  const [loading, setLoading] = useState(true)
  const [syncingSlow, setSyncingSlow] = useState(false)
  const [syncError, setSyncError] = useState('')
  const [following, setFollowing] = useState(true)
  const [clearConfirmOpen, setClearConfirmOpen] = useState(false)
  const [now, setNow] = useState(() => Date.now())
  const logRef = useRef<HTMLPreElement | null>(null)
  const activeRequestRef = useRef<{ id: number; key: string; controller: AbortController } | null>(null)
  const requestSequenceRef = useRef(0)

  const taskStatus = normalizeStatus(currentTask?.status)
  const taskTerminal = taskStatus === 'completed' || taskStatus === 'failed'
  const timelineEvents = buildFriendlyTimeline(taskEvents, currentTask?.task_type)
  const currentTaskLog = buildCurrentTaskText({
    task: currentTask,
    events: timelineEvents,
    now,
    awaitingTask,
    hasTaskId: Boolean(taskId),
    syncError,
  })
  const displayLog = currentMode
    ? currentTaskLog
    : consoleLog.trim() || '正在获取任务进度...'

  const load = useCallback(async (silent = false, force = false) => {
    if (currentMode && !taskId) {
      setLoading(false)
      return
    }

    const requestKey = currentMode ? `current:${taskId}` : 'recent'
    const activeRequest = activeRequestRef.current
    if (activeRequest?.key === requestKey && !force) return
    if (activeRequest) {
      activeRequest.controller.abort()
      activeRequestRef.current = null
      requestSequenceRef.current += 1
    }

    const requestId = requestSequenceRef.current + 1
    const controller = new AbortController()
    requestSequenceRef.current = requestId
    activeRequestRef.current = { id: requestId, key: requestKey, controller }
    setSyncingSlow(false)
    if (!silent) setLoading(true)

    const canCommit = () => (
      requestSequenceRef.current === requestId
      && activeRequestRef.current?.id === requestId
    )

    const slowTimer = window.setTimeout(() => {
      if (canCommit()) setSyncingSlow(true)
    }, SLOW_SYNC_MS)

    try {
      if (currentMode) {
        const [taskResponse, eventResponse] = await Promise.allSettled([
          getTaskResult<unknown>(taskId as string, { timeoutMs: POLL_TIMEOUT_MS, signal: controller.signal }),
          getTaskEvents(taskId as string, { timeoutMs: POLL_TIMEOUT_MS, signal: controller.signal }),
        ])
        if (taskResponse.status === 'rejected') throw taskResponse.reason
        if (!canCommit()) return
        setCurrentTask(taskResponse.value)
        if (eventResponse.status === 'fulfilled') {
          setTaskEvents(eventResponse.value)
          setSyncError('')
        } else {
          setSyncError('时间线同步暂时中断，系统正在重试。')
        }
      } else {
        const response = await getUserBackendOutput(
          { friendly: true },
          { timeoutMs: POLL_TIMEOUT_MS, signal: controller.signal },
        )
        if (!canCommit()) return
        setConsoleLog(response.log || '')
        setSyncError('')
      }
    } catch (error) {
      if (isAbortError(error)) return
      if (!canCommit()) return
      setSyncError('任务进度同步暂时中断，系统正在重试。')
    } finally {
      window.clearTimeout(slowTimer)
      if (canCommit()) {
        activeRequestRef.current = null
        setSyncingSlow(false)
        if (!silent) setLoading(false)
      }
    }
  }, [currentMode, taskId])

  useEffect(() => {
    requestSequenceRef.current += 1
    activeRequestRef.current?.controller.abort()
    activeRequestRef.current = null
    setCurrentTask(null)
    setTaskEvents([])
    setSyncError('')
    load(false).catch(() => undefined)
    return () => {
      requestSequenceRef.current += 1
      activeRequestRef.current?.controller.abort()
      activeRequestRef.current = null
    }
  }, [load])

  useEffect(() => {
    if (currentMode && (!taskId || taskTerminal)) return
    const timer = window.setInterval(() => {
      if (document.hidden) return
      load(true).catch(() => undefined)
    }, POLL_MS)
    return () => window.clearInterval(timer)
  }, [currentMode, load, taskId, taskTerminal])

  useEffect(() => {
    if (!currentMode || !taskId || !taskTerminal) return
    const timer = window.setTimeout(() => {
      load(true).catch(() => undefined)
    }, 500)
    return () => window.clearTimeout(timer)
  }, [currentMode, load, taskId, taskTerminal])

  useEffect(() => {
    if (!currentMode || taskTerminal) return
    const timer = window.setInterval(() => setNow(Date.now()), 1000)
    return () => window.clearInterval(timer)
  }, [currentMode, taskTerminal])

  useEffect(() => {
    const handleVisibilityChange = () => {
      if (document.hidden) return
      load(true, true).catch(() => undefined)
    }
    document.addEventListener('visibilitychange', handleVisibilityChange)
    return () => document.removeEventListener('visibilitychange', handleVisibilityChange)
  }, [load])

  useEffect(() => {
    if (!following || !logRef.current) return
    logRef.current.scrollTop = logRef.current.scrollHeight
  }, [following, displayLog, loading])

  const copyLog = async () => {
    const copied = await copyTextToClipboard(displayLog)
    if (copied) toast.showSuccess('任务进度已复制')
    else toast.showInfo('复制失败，请手动选择内容复制')
  }

  const downloadLog = () => {
    downloadText(`task-progress-${new Date().toISOString().replace(/[:.]/g, '-')}.txt`, displayLog)
    toast.showSuccess('任务进度已下载')
  }

  const clearLog = async () => {
    await clearUserBackendOutput()
    setConsoleLog('')
    setClearConfirmOpen(false)
    toast.showSuccess('任务进度已清空')
  }

  const syncLabel = syncError
    ? '同步重试中'
    : syncingSlow
      ? '同步中…'
    : currentMode && !taskId
      ? awaitingTask ? '正在连接' : '未提交'
      : taskTerminal ? '已同步' : '实时同步'

  return (
    <ModalPortal>
      <div className="fixed inset-0 z-[10000] flex items-center justify-center bg-slate-950/45 px-4 py-6 backdrop-blur-sm" onClick={onClose}>
        <section
          className="flex h-[min(820px,calc(100vh-56px))] w-full max-w-[1280px] flex-col overflow-hidden rounded-2xl border border-slate-800 bg-[#050812] shadow-[0_28px_90px_rgba(2,6,23,0.45)]"
          role="dialog"
          aria-modal="true"
          aria-label="任务进度"
          onClick={(event) => event.stopPropagation()}
        >
          <header className="flex min-h-12 shrink-0 items-center justify-between gap-3 border-b border-slate-800 bg-slate-900 px-4 py-2">
            <div className="flex min-w-0 items-center gap-3">
              <div className="hidden items-center gap-1.5 sm:flex">
                <span className="h-3 w-3 rounded-full bg-red-400" />
                <span className="h-3 w-3 rounded-full bg-amber-300" />
                <span className="h-3 w-3 rounded-full bg-emerald-400" />
              </div>
              <div className="flex min-w-0 items-center gap-2 text-sm font-semibold text-slate-200">
                <Terminal size={16} className="shrink-0 text-emerald-300" />
                <span className="truncate">KB-AI 任务进度</span>
              </div>
              <span className={`hidden rounded-full px-2 py-0.5 text-[11px] font-semibold md:inline-flex ${
                syncError || (currentMode && !taskId && !awaitingTask)
                  ? 'bg-amber-400/10 text-amber-200'
                  : 'bg-emerald-400/10 text-emerald-300'
              }`}>
                {syncLabel}
              </span>
            </div>

            <div className="flex shrink-0 items-center gap-2">
              <button
                type="button"
                onClick={() => setFollowing((value) => !value)}
                className={toolbarButtonClass}
                aria-label={following ? '自动跟随已开启，点击暂停' : '自动跟随已暂停，点击开启'}
              >
                <ArrowDownToLine size={14} />
                <span className="hidden sm:inline">{following ? '自动滚动：开' : '自动滚动：关'}</span>
              </button>
              <button
                type="button"
                onClick={() => load(false, true).catch(() => undefined)}
                disabled={currentMode && !taskId}
                className={toolbarButtonClass}
                aria-label="刷新任务进度"
              >
                <RefreshCw size={14} className={loading ? 'animate-spin' : ''} />
                <span className="hidden sm:inline">刷新</span>
              </button>
              <button type="button" onClick={copyLog} className={toolbarButtonClass} aria-label="复制任务进度">
                <Copy size={14} />
                <span className="hidden sm:inline">复制</span>
              </button>
              <button type="button" onClick={downloadLog} className={toolbarButtonClass} aria-label="下载任务进度">
                <Download size={14} />
                <span className="hidden md:inline">下载</span>
              </button>
              {!currentMode ? (
                <button type="button" onClick={() => setClearConfirmOpen(true)} className={dangerToolbarButtonClass} aria-label="清空任务进度">
                  <Trash2 size={14} />
                  <span className="hidden md:inline">清空</span>
                </button>
              ) : null}
              <button type="button" onClick={onClose} className="inline-flex h-8 w-8 items-center justify-center rounded-lg border border-slate-700 bg-slate-800 text-slate-300 transition hover:border-red-400 hover:text-red-300" aria-label="关闭">
                <X size={16} />
              </button>
            </div>
          </header>

          <pre
            ref={logRef}
            className="custom-scrollbar min-h-0 flex-1 overflow-auto whitespace-pre-wrap break-words bg-[#050812] px-5 py-4 font-mono text-[13px] leading-6 text-emerald-200 selection:bg-emerald-300/30"
            aria-live="polite"
          >
            {displayLog}
          </pre>
        </section>
      </div>
      {!currentMode ? (
        <ConfirmDialogB
          open={clearConfirmOpen}
          title="清空任务进度"
          description="确定清空当前账号的任务进度记录吗？这只会清空这个窗口的历史内容，不会删除任务记录。"
          confirmLabel="确认清空"
          busyLabel="清空中..."
          tone="danger"
          zIndexClassName="z-[10020]"
          onCancel={() => setClearConfirmOpen(false)}
          onConfirm={clearLog}
        />
      ) : null}
    </ModalPortal>
  )
}

function buildCurrentTaskText({
  task,
  events,
  now,
  awaitingTask,
  hasTaskId,
  syncError,
}: {
  task: TaskResult<unknown> | null
  events: FriendlyTimelineEvent[]
  now: number
  awaitingTask: boolean
  hasTaskId: boolean
  syncError: string
}) {
  if (!task) {
    if (!hasTaskId && !awaitingTask) {
      return [
        '本次任务未提交成功',
        '没有获取到本次任务信息，请关闭日志后重新生成。',
      ].join('\n')
    }
    if (syncError) {
      return [
        '正在重新连接任务服务',
        syncError,
        '请稍候，连接恢复后会继续显示本次任务。',
      ].join('\n')
    }
    return awaitingTask
      ? '正在提交本次任务...\n任务编号返回后，这里会自动显示实时日志。'
      : '正在读取本次任务进度...'
  }

  const status = normalizeStatus(task.status)
  const presentation = taskPresentation(task.task_type)
  const active = status === 'pending' || status === 'running'
  const title = status === 'completed'
    ? '本次任务已完成'
    : status === 'failed'
      ? '本次任务处理失败'
      : status === 'pending'
        ? '本次任务等待处理'
        : '本次任务正在处理'
  const lines = [
    title,
    `这里只显示你刚刚提交的${presentation.taskNoun}，进度和步骤会实时更新。`,
    '',
    TASK_SEPARATOR,
    statusLabel(status),
    `功能：${presentation.featureLabel}`,
    `任务：${taskTypeLabel(task.task_type)}`,
    `开始时间：${formatDateTime(task.created_at)}`,
    `${active ? '已用时' : '处理用时'}：${formatElapsed(task.created_at, active ? now : task.updated_at || now)}`,
    `进度：${taskProgressText(task, status)}`,
  ]

  if (active) {
    lines.push(`当前步骤：${friendlyTaskMessage(task.message, status, presentation)}`)
    lines.push(`下一步：${friendlyNextMessage(task.next_message, presentation) || presentation.defaultNext}`)
    lines.push(`状态：${presentation.operationLabel}仍在后台处理，关闭日志不会中断任务。`)
  } else if (status === 'completed') {
    lines.push(`结果：${presentation.featureLabel}已完成，可以继续下一步。`)
  } else {
    lines.push(`结果：${presentation.featureLabel}失败，请根据提示重试。`)
    lines.push(`失败原因：${friendlyTaskError(task.error || task.message, task.task_type)}`)
  }

  if (syncError) lines.push(`提示：${syncError}`)
  lines.push('')

  if (events.length) {
    if (events.length > CURRENT_TIMELINE_LIMIT) {
      lines.push(`... 已省略较早 ${events.length - CURRENT_TIMELINE_LIMIT} 条进度`)
    }
    events.slice(-CURRENT_TIMELINE_LIMIT).forEach((event) => lines.push(`${formatEventTime(event.createdAt)} ${event.message}`))
  } else if (active) {
    lines.push('正在等待第一条处理记录...')
  } else if (parseDate(task.created_at) < EVENT_LOG_LAUNCH_DATE) {
    lines.push('该任务早于日志功能上线，无过程记录。')
  } else {
    lines.push('本次任务暂无过程记录。')
  }

  return lines.join('\n')
}

function buildFriendlyTimeline(events: TaskEvent[], taskType = ''): FriendlyTimelineEvent[] {
  const sorted = [...events]
    .filter((event) => !String(event.level || '').toLowerCase().startsWith('tech'))
    .sort((left, right) => parseDate(left.created_at) - parseDate(right.created_at))

  const result: FriendlyTimelineEvent[] = []
  for (const event of sorted) {
    const eventLabel = `${event.level} ${event.event}`
    const isFailure = /fail|error/i.test(eventLabel) || /失败|错误|异常/.test(eventLabel)
    const message = isFailure ? friendlyTaskError(event.message, taskType) : safeTimelineMessage(event, taskType)
    const previous = result[result.length - 1]
    if (previous?.message === message) {
      previous.id = event.id
      previous.event = event.event
      previous.level = event.level || ''
      previous.createdAt = event.created_at
      continue
    }
    result.push({
      id: event.id,
      event: event.event,
      message,
      level: event.level || '',
      createdAt: event.created_at,
    })
  }
  return result
}

function normalizeStatus(status?: string) {
  const value = String(status || '').toLowerCase()
  if (value === 'completed' || value === 'success') return 'completed'
  if (value === 'failed' || value === 'error' || value === 'cancelled') return 'failed'
  if (value === 'pending' || value === 'queued') return 'pending'
  return 'running'
}

function statusLabel(status: string) {
  if (status === 'completed') return '已完成'
  if (status === 'failed') return '处理失败'
  if (status === 'pending') return '等待处理'
  return '正在处理'
}

// Keep these task domains aligned with TaskManager._task_group_label. The
// presentation adds a narrower noun where a generic backend group would be
// confusing in the single-task view.
function taskPresentation(taskType: string): TaskPresentation {
  const value = String(taskType || '').toLowerCase()
  if (value.startsWith('tts')) {
    return {
      featureLabel: '配音生成',
      taskNoun: '配音任务',
      operationLabel: '配音',
      defaultStep: '正在生成配音',
      defaultNext: '完成配音生成',
    }
  }
  if (value.includes('voice_library') || value.includes('emotion_reference')) {
    return {
      featureLabel: '音色处理',
      taskNoun: '音色处理任务',
      operationLabel: '音色参考音频',
      defaultStep: '正在处理音色参考音频',
      defaultNext: '完成音色处理',
    }
  }
  if (value.includes('metahuman') || value.includes('digital_human') || value.includes('lip_sync')) {
    return {
      featureLabel: '数字人口播',
      taskNoun: '视频合成任务',
      operationLabel: '视频合成',
      defaultStep: '正在合成口播视频',
      defaultNext: '完成视频合成',
    }
  }
  if (value.includes('subtitle')) {
    return {
      featureLabel: '字幕生成',
      taskNoun: '字幕任务',
      operationLabel: '字幕',
      defaultStep: '正在处理字幕',
      defaultNext: '完成字幕生成',
    }
  }
  if (value.includes('bgm')) {
    return {
      featureLabel: '背景音乐',
      taskNoun: '背景音乐任务',
      operationLabel: '背景音乐',
      defaultStep: '正在处理背景音乐',
      defaultNext: '完成背景音乐处理',
    }
  }
  if (value.includes('cover')) {
    return {
      featureLabel: '封面生成',
      taskNoun: '封面任务',
      operationLabel: '封面',
      defaultStep: '正在生成封面',
      defaultNext: '完成封面生成',
    }
  }
  if (value === 'publish' || value === 'publish_video') {
    return {
      featureLabel: '视频发布',
      taskNoun: '发布任务',
      operationLabel: '视频发布',
      defaultStep: '正在发布视频',
      defaultNext: '完成视频发布',
    }
  }
  if (['rewrite', 'title', 'translate', 'extract', 'extract_audio', 'extract_video', 'extract_link', 'forbidden_word_check'].includes(value)) {
    return {
      featureLabel: '文案处理',
      taskNoun: '文案任务',
      operationLabel: '文案',
      defaultStep: '正在处理文案',
      defaultNext: '完成文案处理',
    }
  }
  if (value.includes('material') || value.includes('style_template') || value.includes('benchmark')) {
    return {
      featureLabel: '素材分析',
      taskNoun: '素材任务',
      operationLabel: '素材',
      defaultStep: '正在分析素材',
      defaultNext: '完成素材分析',
    }
  }
  if (value.startsWith('stress_')) {
    return {
      featureLabel: '系统测试',
      taskNoun: '系统测试任务',
      operationLabel: '系统测试',
      defaultStep: '正在进行系统测试',
      defaultNext: '完成系统测试',
    }
  }
  return {
    featureLabel: '任务处理',
    taskNoun: '任务',
    operationLabel: '任务',
    defaultStep: '任务正在处理中',
    defaultNext: '完成任务',
  }
}

function taskTypeLabel(taskType: string) {
  const labels: Record<string, string> = {
    rewrite: '文案生成',
    title: '标题生成',
    translate: '翻译',
    extract_audio: '音频文案提取',
    extract_video: '视频文案提取',
    extract_link: '链接文案提取',
    tts: '配音生成',
    tts_v2_library_clone: 'TTS 方案一配音',
    tts_v3_library_clone: 'TTS 方案二配音',
    metahuman_generate: '口播生成',
    metahuman_upload_generate: '数字人生成',
    digital_human_prepare: '数字人素材处理',
    lip_sync: '口型驱动',
    subtitle: '字幕生成',
    subtitle_generate: '字幕识别生成',
    subtitle_render: '字幕渲染',
    subtitle_template_save_from_workflow: '字幕模板保存',
    bgm: '背景音乐',
    bgm_generate: '背景音乐',
    bgm_library_process_audio: '背景音乐入库',
    cover: '封面生成',
    cover_apply: '封面生成',
    publish: '视频发布',
    publish_video: '视频发布',
    extract: '文案提取',
    forbidden_word_check: '违禁词检查',
    benchmark_account_videos: '目标主页获取',
    material_analyze: '画中画素材识别',
    style_template_analyze: 'AI 模板分析',
    smart_editing: '智能剪辑',
    smart_edit_manual_timeline: '自定义画中画时间线',
    voice_library_process_audio: '音色入库',
    emotion_reference_process_audio: '情绪参考入库',
    video_group_prepare: '视频组素材处理',
    stress_gpu: 'GPU 压测',
    stress_cpu: 'CPU 压测',
    stress_io: 'IO 压测',
  }
  return labels[taskType] || taskType || '任务处理'
}

function taskProgressText(task: TaskResult<unknown>, status: string) {
  if (status === 'completed') return '100%'
  if (status === 'failed') return '已停止'
  if (status === 'pending' && !task.progress_visible) return '等待开始'
  if (!task.progress_visible) return '处理中'
  const progress = toProgressPercent(task.progress)
  return progress === null ? '处理中' : `${progress}%`
}

function friendlyTaskMessage(message: string | undefined, status: string, presentation: TaskPresentation) {
  if (status === 'completed') return `${presentation.featureLabel}结果已保存`
  if (status === 'failed') return `${presentation.featureLabel}失败`
  if (status === 'pending') return safeUserFacingText(message || '等待系统开始处理', '等待系统开始处理')
  return safeUserFacingText(message || presentation.defaultStep, presentation.defaultStep)
}

function friendlyNextMessage(message: string | undefined, presentation: TaskPresentation) {
  const value = safeUserFacingText(message || '', '')
  if (!value) return ''
  if (value === '完成') return presentation.defaultNext
  return value
}

function makeFriendlyText(value: string) {
  return String(value || '')
    .replace('TTS 方案一开始生成配音，正在加载音色和情感参考', '正在准备音色和情感参考')
    .replace('音色和情感参考加载完成，开始模型推理', '音色和情感参考准备完成，开始生成配音')
    .replace('TTS 方案一推理完成，正在保存配音结果', '配音生成完成，正在保存结果')
    .replace('TTS 方案二开始生成配音，正在准备声音参考', '正在准备声音参考')
    .replace('音色参考加载完成，开始 OmniVoice 推理', '音色参考准备完成，开始生成配音')
    .replace('使用 OmniVoice 自动声音，开始模型推理', '声音准备完成，开始生成配音')
    .replace('TTS 方案二推理完成，正在保存配音结果', '配音生成完成，正在保存结果')
    .replace('等待后端开始处理', '等待系统开始处理')
    .replace('声学扩散推理中', '正在生成配音')
    .replace('语音特征推理中', '正在生成配音')
    .replace('准备声学推理', '正在准备生成配音')
    .replace('开始模型推理', '开始生成配音')
    .replace('模型推理中', '正在生成配音')
    .replace('同步配音结果', '正在保存配音结果')
    .replace('保存音频中', '正在保存配音结果')
    .replace('加载 OmniVoice', '准备声音引擎')
    .trim()
}

function safeTimelineMessage(event: TaskEvent, taskType = '') {
  const presentation = taskPresentation(taskType || event.task_type)
  const stage = `${event.event || ''} ${event.stage || ''}`.toLowerCase()
  if (!String(event.message || '').trim() && (stage.includes('启动') || stage.includes('开始') || stage.includes('start'))) {
    return '系统已开始处理'
  }

  const value = safeUserFacingText(event.message || '', '')
  if (value) return value

  if (stage.includes('提交') || stage.includes('入队') || stage.includes('queue')) return `已提交${presentation.taskNoun}，等待系统处理`
  if (stage.includes('启动') || stage.includes('开始') || stage.includes('start')) return '系统开始处理'
  if (stage.includes('准备') || stage.includes('加载') || stage.includes('load')) return `正在准备${presentation.operationLabel}`
  if (stage.includes('保存') || stage.includes('同步') || stage.includes('save')) return `正在保存${presentation.operationLabel}结果`
  if (stage.includes('完成') || stage.includes('success')) return `${presentation.featureLabel}结果已保存`
  if (stage.includes('生成') || stage.includes('推理') || stage.includes('infer')) return presentation.defaultStep
  return '处理状态已更新'
}

function safeUserFacingText(value: string, fallback: string) {
  const friendly = makeFriendlyText(value)
  return hasInternalDetail(friendly) ? fallback : friendly
}

function hasInternalDetail(value: string) {
  const text = String(value || '')
  const lower = text.toLowerCase()
  if (!text) return false
  return (
    /[a-z]:[\\/]/i.test(text)
    || /(?:^|\s)\\\\[^\s]+/.test(text)
    || /\/(?:api|app|data|home|mnt|opt|root|tmp|usr|users|var|workspace)\//i.test(text)
    || /https?:\/\//i.test(text)
    || /\.(?:bin|ckpt|dll|json|mp3|mp4|onnx|pt|pth|py|safetensors|so|wav|ya?ml)(?:\b|$)/i.test(text)
    || ['batch_size', 'bigvgan', 'checkpoint', 'cosyvoice', 'cuda', 'diffusion', 'engine=', 'exception', 'gpt', 'hyperframes', 'indextts', 'latent', 'model=', 'omnivoice', 'onnx', 'output=', 'provider', 'stack trace', 'traceback'].some((marker) => lower.includes(marker))
    || /\bhf\b/i.test(text)
    || text.includes('模型文件')
  )
}

function friendlyTaskError(value?: string, taskType = '') {
  const presentation = taskPresentation(taskType)
  const raw = String(value || '').trim()
  const lower = raw.toLowerCase()
  if ((lower.includes('emotion') || raw.includes('情感参考')) && (lower.includes('not found') || lower.includes('missing') || raw.includes('不存在'))) {
    return '所选情感参考当前不可用，请重新选择后再试。'
  }
  if ((lower.includes('voice') || raw.includes('音色')) && (lower.includes('not found') || lower.includes('missing') || raw.includes('不存在'))) {
    return '所选音色当前不可用，请重新选择音色后再试。'
  }
  if (lower.includes('out of memory') || lower.includes('cuda') || raw.includes('显存') || raw.includes('内存不足')) {
    return '生成资源暂时不足，请稍后重试，或缩短配音文案。'
  }
  if (lower.includes('timeout') || lower.includes('timed out') || raw.includes('超时')) {
    return '本次生成等待时间过长，请稍后重新生成。'
  }
  if (lower.includes('download') || lower.includes('model') || lower.includes('onnx') || lower.includes('checkpoint') || raw.includes('模型')) {
    return '声音引擎暂时没有准备好，请稍后重试；如果仍然失败，请联系管理员。'
  }
  if ((lower.includes('text') && (lower.includes('empty') || lower.includes('invalid'))) || raw.includes('文案为空')) {
    return '配音文案无效，请检查文案内容后重新生成。'
  }
  return `处理${presentation.operationLabel}时遇到问题，请稍后重试；如果仍然失败，请联系管理员。`
}

function toProgressPercent(progress?: number) {
  if (typeof progress !== 'number' || !Number.isFinite(progress)) return null
  const normalized = progress <= 1 ? progress * 100 : progress
  return Math.max(0, Math.min(100, Math.round(normalized)))
}

function formatDateTime(value: string) {
  const timestamp = parseDate(value)
  if (!timestamp) return '--'
  return new Date(timestamp).toLocaleString('zh-CN', {
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
    hour12: false,
  })
}

function formatEventTime(value: string) {
  const timestamp = parseDate(value)
  if (!timestamp) return '--:--:--'
  return new Date(timestamp).toLocaleTimeString('zh-CN', {
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
    hour12: false,
  })
}

function formatElapsed(startValue: string, endValue: string | number) {
  const start = parseDate(startValue)
  const end = typeof endValue === 'number' ? endValue : parseDate(endValue)
  if (!start || !end) return '--'
  const totalSeconds = Math.max(0, Math.round((end - start) / 1000))
  if (totalSeconds < 60) return `${totalSeconds} 秒`
  const minutes = Math.floor(totalSeconds / 60)
  const seconds = totalSeconds % 60
  if (minutes < 60) return seconds ? `${minutes} 分 ${seconds} 秒` : `${minutes} 分钟`
  const hours = Math.floor(minutes / 60)
  return `${hours} 小时 ${minutes % 60} 分`
}

function isAbortError(error: unknown) {
  return error instanceof DOMException && error.name === 'AbortError'
}

function parseDate(value?: string) {
  if (!value) return 0
  const timestamp = new Date(value).getTime()
  return Number.isFinite(timestamp) ? timestamp : 0
}

async function copyTextToClipboard(text: string) {
  if (!text) return false

  if (navigator.clipboard?.writeText && window.isSecureContext) {
    try {
      await navigator.clipboard.writeText(text)
      return true
    } catch {
      // Fall through to the legacy copy path for HTTP deployments.
    }
  }

  const textarea = document.createElement('textarea')
  textarea.value = text
  textarea.setAttribute('readonly', '')
  textarea.style.position = 'fixed'
  textarea.style.left = '-9999px'
  textarea.style.top = '0'
  textarea.style.opacity = '0'
  document.body.appendChild(textarea)
  textarea.focus()
  textarea.select()
  textarea.setSelectionRange(0, textarea.value.length)

  try {
    return document.execCommand('copy')
  } catch {
    return false
  } finally {
    document.body.removeChild(textarea)
  }
}

function downloadText(filename: string, content: string) {
  const blob = new Blob([content], { type: 'text/plain;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = filename
  document.body.appendChild(anchor)
  anchor.click()
  document.body.removeChild(anchor)
  URL.revokeObjectURL(url)
}

const toolbarButtonClass = 'inline-flex h-8 items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-800 px-2.5 text-xs font-semibold text-slate-200 transition hover:border-emerald-400/50 hover:text-emerald-200 disabled:cursor-not-allowed disabled:opacity-50'
const dangerToolbarButtonClass = 'inline-flex h-8 items-center gap-1.5 rounded-lg border border-rose-400/20 bg-rose-500/10 px-2.5 text-xs font-semibold text-rose-200 transition hover:border-rose-300/50 hover:bg-rose-500/15 disabled:cursor-not-allowed disabled:opacity-50'
