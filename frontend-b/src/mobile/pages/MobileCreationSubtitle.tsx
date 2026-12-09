import {
  AlertCircle,
  ChevronLeft,
  Captions,
  Check,
  ChevronRight,
  FileText,
  Loader2,
  MonitorUp,
  MoreHorizontal,
  Play,
  RefreshCw,
  Sparkles,
  X,
} from 'lucide-react'
import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from 'react'
import { Link, useNavigate } from 'react-router-dom'

import { getProject, updateProjectStep, type ProjectState } from '../../api/project'
import {
  extractKeywords,
  generateSubtitleTask,
  getSubtitleSegments,
  renderSubtitleTask,
  resolveSubtitleVideoUrl,
  type SubtitleGenerateTaskResult,
  type SubtitleRenderTaskResult,
  type SubtitleSegment,
} from '../../api/subtitle'
import {
  listSubtitleFonts,
  listSubtitleTemplates,
  type FontInfo,
  type SubtitleTemplate,
  type SubtitleTemplateStyle,
} from '../../api/subtitleTemplate'
import { RangeSliderField } from '../../features/controls/RangeSliderField'
import BusyOverlay from '../../features/feedback/BusyOverlay'
import { useToast } from '../../features/feedback/ToastContext'
import {
  clearFeature,
  MOBILE_RECOVERY_CONTEXT_VERSION,
  read,
  write,
} from '../../features/tasks/mobileRecoveryContext'
import {
  formatTaskPollErrorDetail,
  useTaskPolling,
} from '../../features/tasks/useTaskPolling'
import { applyMainSubtitleHighlightConstraints } from '../../features/subtitle/subtitleStyleRuntime'
import SubtitleTemplatePreviewCard from '../../features/subtitle/SubtitleTemplatePreviewCard'
import { mergeSubtitleStyle } from '../../features/subtitle/subtitleShared'
import MobileCreationMoreMenu from '../components/MobileCreationMoreMenu'
import useMobileAsyncNavigationGuard from '../components/MobileAsyncNavigationGuard'
import MobileWorkflowSkipCard from '../components/MobileWorkflowSkipCard'
import MobileVideoPreview from '../components/MobileVideoPreview'
import {
  MOBILE_SUBTITLE_STEP_KEY,
  applyMobileSubtitleTemplate,
  buildMobileSubtitleRenderSignature,
  buildMobileSubtitleStepUpdates,
  isMobileSubtitleResultStale,
  mobileSubtitleFontSizeControlMax,
  normalizeMobileSubtitleKeywords,
  restoreMobileSubtitleDraft,
  shouldExtractMobileSubtitleKeywords,
  sortMobileSubtitleTemplates,
  validateMobileSubtitleRender,
  validateMobileSubtitleSource,
  type MobileSubtitleDraft,
} from './mobileCreationSubtitleModel'
import {
  invokeMobileRealUiAction,
  subtitlePrototypePresentation,
} from './mobileCreationRealUiPresentation'

export type MobileCreationSubtitleProps = {
  project: ProjectState
  onProjectUpdated: (project: ProjectState) => void
  onExit?: () => void
}

type SaveState = 'idle' | 'saving' | 'saved' | 'error'
type SubmittingStage = '' | 'source' | 'render'
type PreviewMode = 'source' | 'result'
type SubtitleEditorPanel = 'template' | 'style' | 'position' | ''
type SubtitleRenderResult = SubtitleRenderTaskResult & {
  keywords?: string[]
}

function errorMessage(error: unknown, fallback: string) {
  return error instanceof Error && error.message.trim()
    ? error.message
    : fallback
}

function initialDraft(project: ProjectState) {
  const userId = String(project.user_id || '').trim()
  return restoreMobileSubtitleDraft(
    project,
    userId ? read(userId, 'creation') : null,
  )
}

function serializeDraft(
  draft: MobileSubtitleDraft,
  fontList: readonly FontInfo[] = [],
) {
  return JSON.stringify(buildMobileSubtitleStepUpdates(draft, {}, fontList))
}

function appendCacheBuster(url: string, value: number | null) {
  if (!url || !value) return url
  return `${url}${url.includes('?') ? '&' : '?'}t=${value}`
}

export default function MobileCreationSubtitle({
  project,
  onProjectUpdated,
  onExit,
}: MobileCreationSubtitleProps) {
  const navigate = useNavigate()
  const [moreMenuOpen, setMoreMenuOpen] = useState(false)
  const { showError, showInfo, showSuccess } = useToast()
  const [draft, setDraft] = useState<MobileSubtitleDraft>(() => initialDraft(project))
  const [templates, setTemplates] = useState<SubtitleTemplate[]>([])
  const [templatesLoading, setTemplatesLoading] = useState(true)
  const [templatesError, setTemplatesError] = useState('')
  const [subtitleFonts, setSubtitleFonts] = useState<FontInfo[]>([])
  const [segments, setSegments] = useState<SubtitleSegment[]>([])
  const [segmentsLoading, setSegmentsLoading] = useState(false)
  const [segmentsError, setSegmentsError] = useState('')
  const [segmentsLoadVersion, setSegmentsLoadVersion] = useState(0)
  const [keywordsExtracting, setKeywordsExtracting] = useState(false)
  const [previewMode, setPreviewMode] = useState<PreviewMode>(() => (
    initialDraft(project).generatedVideoUrl ? 'result' : 'source'
  ))
  const [editorPanel, setEditorPanel] = useState<SubtitleEditorPanel>('')
  const [submittingStage, setSubmittingStage] = useState<SubmittingStage>('')
  const [taskMessage, setTaskMessage] = useState(
    draft.sourceSrtTaskId
      ? '正在恢复字幕文本识别'
      : draft.renderTaskId
        ? '正在恢复字幕渲染'
        : '',
  )
  const [taskNextMessage, setTaskNextMessage] = useState('')
  const [taskProgress, setTaskProgress] = useState<number | null>(null)
  const [taskProgressVisible, setTaskProgressVisible] = useState(false)
  const [saveState, setSaveState] = useState<SaveState>('idle')

  const projectNameRef = useRef(project.project_name)
  const baselineRef = useRef(
    draft.needsNormalization ? '' : serializeDraft(draft),
  )
  const templateRequestRef = useRef(0)
  const fontRequestRef = useRef(0)
  const keywordRequestVersionRef = useRef(0)
  const keywordRequestRef = useRef<{
    key: string
    promise: Promise<string[]>
  } | null>(null)
  const keywordLastAutoAttemptRef = useRef('')
  const autosaveTimerRef = useRef<number | null>(null)
  const pendingSaveRef = useRef<Promise<ProjectState> | null>(null)

  const loadTemplates = useCallback(async () => {
    const requestVersion = ++templateRequestRef.current
    setTemplatesLoading(true)
    setTemplatesError('')
    try {
      const result = await listSubtitleTemplates()
      if (requestVersion === templateRequestRef.current) setTemplates(result)
    } catch (error) {
      if (requestVersion === templateRequestRef.current) {
        setTemplatesError(errorMessage(error, '字幕模板加载失败，请稍后重试。'))
      }
    } finally {
      if (requestVersion === templateRequestRef.current) {
        setTemplatesLoading(false)
      }
    }
  }, [])

  useEffect(() => {
    void loadTemplates()
    return () => {
      templateRequestRef.current += 1
    }
  }, [loadTemplates])

  useEffect(() => {
    const requestVersion = ++fontRequestRef.current
    void listSubtitleFonts()
      .then((fonts) => {
        if (requestVersion === fontRequestRef.current) setSubtitleFonts(fonts)
      })
      .catch(() => {
        // Font metadata improves semantic signature comparison. If it is
        // temporarily unavailable, the model deliberately avoids font-only
        // false-stale decisions.
      })
    return () => {
      fontRequestRef.current += 1
    }
  }, [])

  useEffect(() => {
    if (projectNameRef.current === project.project_name) return
    projectNameRef.current = project.project_name
    const next = initialDraft(project)
    setDraft(next)
    baselineRef.current = next.needsNormalization
      ? ''
      : serializeDraft(next, subtitleFonts)
    setSegments([])
    setSegmentsError('')
    keywordRequestVersionRef.current += 1
    keywordRequestRef.current = null
    keywordLastAutoAttemptRef.current = ''
    setKeywordsExtracting(false)
    setSubmittingStage('')
    setTaskMessage(
      next.sourceSrtTaskId
        ? '正在恢复字幕文本识别'
        : next.renderTaskId
          ? '正在恢复字幕渲染'
          : '',
    )
    setTaskNextMessage('')
    setTaskProgress(null)
    setTaskProgressVisible(false)
    setSaveState('idle')
    setPreviewMode(next.generatedVideoUrl ? 'result' : 'source')
    setEditorPanel('')
  }, [project])

  const sortedTemplates = useMemo(
    () => sortMobileSubtitleTemplates(templates),
    [templates],
  )
  const selectedTemplate = templates.find(
    (template) => template.id === draft.templateId,
  ) ?? null
  const sourcePreviewUrl = draft.sourceVideoPath
    ? appendCacheBuster(
      resolveSubtitleVideoUrl(draft.sourceVideoPath, project.project_name),
      draft.sourceGeneratedAt,
    )
    : ''
  const resultPreviewUrl = draft.generatedVideoUrl
    ? appendCacheBuster(
      resolveSubtitleVideoUrl(draft.generatedVideoUrl, project.project_name),
      draft.generatedAt,
    )
    : ''
  const resultStale = isMobileSubtitleResultStale(draft, subtitleFonts)
  const generatedResultReady = Boolean(resultPreviewUrl && !resultStale)
  const activePreviewUrl = previewMode === 'result'
    ? resultPreviewUrl
    : sourcePreviewUrl
  const recognitionReady = Boolean(
    draft.sourceSrtPath && draft.sourceSrtStatus === 'success',
  )
  const sourceTaskActive = Boolean(draft.sourceSrtTaskId)
  const renderTaskActive = Boolean(draft.renderTaskId)
  const taskActive = sourceTaskActive || renderTaskActive
  const controlsDisabled = taskActive || Boolean(submittingStage)
  const serializedDraft = useMemo(
    () => serializeDraft(draft, subtitleFonts),
    [draft, subtitleFonts],
  )

  const persistDraft = useCallback(async (
    nextDraft: MobileSubtitleDraft,
    overrides: Record<string, unknown> = {},
  ) => {
    if (autosaveTimerRef.current !== null) {
      window.clearTimeout(autosaveTimerRef.current)
      autosaveTimerRef.current = null
    }
    const updates = buildMobileSubtitleStepUpdates(
      nextDraft,
      overrides,
      subtitleFonts,
    )
    const serialized = serializeDraft(nextDraft, subtitleFonts)
    setSaveState('saving')
    const previousSave = pendingSaveRef.current
    const operation = (async () => {
      if (previousSave) {
        try {
          await previousSave
        } catch {
          // A newer editor snapshot can recover from a failed autosave.
        }
      }
      try {
        const updated = await updateProjectStep(project.project_name, {
          step_key: MOBILE_SUBTITLE_STEP_KEY,
          updates,
        })
        baselineRef.current = serialized
        setSaveState('saved')
        onProjectUpdated(updated)
        return updated
      } catch (error) {
        setSaveState('error')
        throw error
      }
    })()
    pendingSaveRef.current = operation
    operation.then(
      () => {
        if (pendingSaveRef.current === operation) pendingSaveRef.current = null
      },
      () => {
        if (pendingSaveRef.current === operation) pendingSaveRef.current = null
      },
    )
    return operation
  }, [onProjectUpdated, project.project_name, subtitleFonts])

  const shouldFlushBeforeNavigation = (
    pendingSaveRef.current !== null
    || (
      !taskActive
      && !submittingStage
      && baselineRef.current !== serializedDraft
    )
  )
  const {
    navigationPending: exiting,
    navigateAfterFlush,
  } = useMobileAsyncNavigationGuard({
    shouldFlush: shouldFlushBeforeNavigation,
    flush: async () => {
      const pendingSave = pendingSaveRef.current
      if (pendingSave) await pendingSave
      if (
        !taskActive
        && !submittingStage
        && baselineRef.current !== serializeDraft(draft, subtitleFonts)
      ) {
        await persistDraft(draft)
      }
    },
    onFlushError: (error) => {
      showError(errorMessage(error, '离开前保存字幕设置失败，请重试。'))
    },
  })

  const refreshFromServer = useCallback(async () => {
    try {
      const refreshed = await getProject(project.project_name)
      const next = initialDraft(refreshed)
      setDraft(next)
      baselineRef.current = serializeDraft(next, subtitleFonts)
      onProjectUpdated(refreshed)
      return next
    } catch {
      return null
    }
  }, [onProjectUpdated, project.project_name, subtitleFonts])

  const flushDraftBeforeTaskSubmission = useCallback(async () => {
    if (autosaveTimerRef.current !== null) {
      window.clearTimeout(autosaveTimerRef.current)
      autosaveTimerRef.current = null
    }
    const pendingSave = pendingSaveRef.current
    if (pendingSave) {
      try {
        await pendingSave
      } catch {
        // Retry below with the current editor snapshot.
      }
    }
    if (baselineRef.current !== serializeDraft(draft, subtitleFonts)) {
      await persistDraft(draft)
    }
  }, [draft, persistDraft, subtitleFonts])

  useEffect(() => {
    if (
      taskActive
      || submittingStage
      || baselineRef.current === serializedDraft
    ) return
    setSaveState('saving')
    const timer = window.setTimeout(() => {
      if (autosaveTimerRef.current === timer) autosaveTimerRef.current = null
      void persistDraft(draft).catch((error) => {
        showError(errorMessage(error, '保存字幕设置失败，请稍后重试。'))
      })
    }, 900)
    autosaveTimerRef.current = timer
    return () => {
      window.clearTimeout(timer)
      if (autosaveTimerRef.current === timer) autosaveTimerRef.current = null
    }
  }, [
    draft,
    persistDraft,
    serializedDraft,
    showError,
    submittingStage,
    taskActive,
  ])

  useEffect(() => {
    if (!draft.sourceSrtPath || draft.sourceSrtStatus !== 'success') {
      setSegments([])
      setSegmentsError('')
      return
    }
    let cancelled = false
    setSegmentsLoading(true)
    setSegmentsError('')
    void getSubtitleSegments({ srt_path: draft.sourceSrtPath })
      .then((result) => {
        if (!cancelled) {
          setSegments(Array.isArray(result.segments) ? result.segments : [])
        }
      })
      .catch((error) => {
        if (!cancelled) {
          setSegments([])
          setSegmentsError(errorMessage(error, '字幕文本加载失败，请重试。'))
        }
      })
      .finally(() => {
        if (!cancelled) setSegmentsLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [
    draft.sourceSrtPath,
    draft.sourceSrtStatus,
    segmentsLoadVersion,
  ])

  const requestKeywordExtraction = useCallback((srtPath?: string) => {
    const resolvedSrtPath = String(srtPath || '').trim()
    if (!resolvedSrtPath) return Promise.resolve<string[]>([])
    const requestKey = `${project.project_name}|${resolvedSrtPath}`
    const existing = keywordRequestRef.current
    if (existing?.key === requestKey) return existing.promise

    const requestVersion = ++keywordRequestVersionRef.current
    setKeywordsExtracting(true)
    const promise = extractKeywords({
      project_name: project.project_name,
      srt_path: resolvedSrtPath,
    })
      .then((result) => {
        if (requestVersion !== keywordRequestVersionRef.current) return []
        const keywords = normalizeMobileSubtitleKeywords(result?.keywords)
        if (keywords.length) {
          setDraft((current) => {
            if (
              current.sourceSrtPath.trim() !== resolvedSrtPath
              || !current.style.keyword_enable
              || normalizeMobileSubtitleKeywords(current.style.keywords).length > 0
            ) {
              return current
            }
            return {
              ...current,
              style: mergeSubtitleStyle({
                ...current.style,
                keywords,
              }),
            }
          })
        }
        return keywords
      })
      .catch((error) => {
        if (requestVersion === keywordRequestVersionRef.current) {
          console.warn('[MobileSubtitle] AI keyword extraction failed:', error)
        }
        return []
      })

    keywordRequestRef.current = { key: requestKey, promise }
    void promise.finally(() => {
      if (
        requestVersion === keywordRequestVersionRef.current
        && keywordRequestRef.current?.promise === promise
      ) {
        keywordRequestRef.current = null
        setKeywordsExtracting(false)
      }
    })
    return promise
  }, [project.project_name])

  useEffect(() => {
    const keywords = normalizeMobileSubtitleKeywords(draft.style.keywords)
    if (!shouldExtractMobileSubtitleKeywords({
      enabled: draft.style.keyword_enable,
      keywords,
      sourceSrtPath: draft.sourceSrtPath,
      sourceSrtStatus: draft.sourceSrtStatus,
      segmentCount: segments.length,
      segmentsLoading,
      extracting: keywordsExtracting,
    })) {
      return
    }

    const attemptKey = [
      project.project_name,
      draft.sourceSrtPath,
      segments.length,
      segments[0]?.text || '',
    ].join('|')
    if (keywordLastAutoAttemptRef.current === attemptKey) return
    keywordLastAutoAttemptRef.current = attemptKey
    void requestKeywordExtraction(draft.sourceSrtPath)
  }, [
    draft.sourceSrtPath,
    draft.sourceSrtStatus,
    draft.style.keyword_enable,
    draft.style.keywords,
    keywordsExtracting,
    project.project_name,
    requestKeywordExtraction,
    segments,
    segmentsLoading,
  ])

  const writeRecovery = useCallback((taskId: string) => {
    const userId = String(project.user_id || '').trim()
    if (!userId || !taskId) return
    write({
      version: MOBILE_RECOVERY_CONTEXT_VERSION,
      user_id: userId,
      feature: 'creation',
      phase: 'processing',
      task_id: taskId,
      draft_id: project.project_name,
      project_name: project.project_name,
      step_key: MOBILE_SUBTITLE_STEP_KEY,
      updated_at: new Date().toISOString(),
    })
  }, [project.project_name, project.user_id])

  const clearOwnRecovery = useCallback((taskId: string) => {
    const userId = String(project.user_id || '').trim()
    if (!userId) return
    const context = read(userId, 'creation')
    if (
      context?.project_name === project.project_name
      && context.step_key === MOBILE_SUBTITLE_STEP_KEY
      && context.task_id === taskId
    ) {
      clearFeature(userId, 'creation')
    }
  }, [project.project_name, project.user_id])

  useEffect(() => {
    const taskId = draft.renderTaskId || draft.sourceSrtTaskId
    if (taskId) writeRecovery(taskId)
  }, [draft.renderTaskId, draft.sourceSrtTaskId, writeRecovery])

  const resetTaskPresentation = () => {
    setTaskMessage('')
    setTaskNextMessage('')
    setTaskProgress(null)
    setTaskProgressVisible(false)
  }

  const syncTaskPresentation = (
    task: {
      status: string
      message?: string
      next_message?: string
      progress?: number
      progress_visible?: boolean
      queue_ahead?: number
    },
    fallback: string,
  ) => {
    const queueAhead = Math.max(0, Number(task.queue_ahead || 0))
    const message = task.status === 'pending' && queueAhead > 0
      ? `正在排队，前方还有 ${queueAhead} 个任务`
      : String(task.message || fallback)
    const progress = typeof task.progress === 'number' ? task.progress : null
    setTaskMessage(message)
    setTaskNextMessage(String(task.next_message || ''))
    setTaskProgress(progress)
    setTaskProgressVisible(Boolean(task.progress_visible) && progress != null)
  }

  useTaskPolling<SubtitleGenerateTaskResult>({
    taskId: draft.sourceSrtTaskId,
    intervalMs: 1500,
    onTask: async (task) => {
      if (task.status === 'pending' || task.status === 'running') {
        syncTaskPresentation(task, '正在识别字幕文本')
        return
      }

      const terminalTaskId = draft.sourceSrtTaskId
      clearOwnRecovery(terminalTaskId)
      resetTaskPresentation()

      if (task.status === 'completed' && task.result?.srt_path) {
        const nextDraft: MobileSubtitleDraft = {
          ...draft,
          sourceVideoPath: task.result.source_video_path || draft.sourceVideoPath,
          sourceGeneratedAt: typeof task.result.source_generated_at === 'number'
            ? task.result.source_generated_at
            : draft.sourceGeneratedAt,
          sourceVideoLabel: task.result.source_video_label || draft.sourceVideoLabel,
          sourceSrtPath: task.result.srt_path,
          sourceSrtTaskId: '',
          sourceSrtStatus: 'success',
          sourceSrtError: '',
          persistedStatus: 'ready',
          errorMessage: '',
          needsNormalization: false,
        }
        const refreshed = await refreshFromServer()
        if (refreshed) {
          if (
            refreshed.sourceSrtStatus === 'success'
            && refreshed.sourceSrtPath
          ) {
            showSuccess('字幕文本已识别，可以选择模板并渲染。')
          } else {
            showInfo('已同步服务器上的最新字幕任务状态。')
          }
        } else {
          setDraft(nextDraft)
          showInfo('字幕文本已识别；服务器结果将在刷新后自动恢复。')
        }
        return
      }

      const message = task.error || '字幕文本识别失败，请稍后重试。'
      const nextDraft: MobileSubtitleDraft = {
        ...draft,
        sourceSrtTaskId: '',
        sourceSrtStatus: 'error',
        sourceSrtError: message,
        persistedStatus: 'error',
        errorMessage: '',
      }
      const refreshed = await refreshFromServer()
      if (!refreshed) {
        setDraft(nextDraft)
        showError(message)
      } else if (
        refreshed.sourceSrtStatus === 'error'
        && !refreshed.sourceSrtTaskId
      ) {
        showError(refreshed.sourceSrtError || message)
      } else {
        showInfo('旧字幕任务已结束，页面已同步服务器上的最新任务状态。')
      }
    },
    onNoticeablePollError: (error) => {
      showError(`字幕识别状态查询暂时失败，系统仍会继续重试${formatTaskPollErrorDetail(error)}`)
    },
  })

  useTaskPolling<SubtitleRenderResult>({
    taskId: draft.renderTaskId,
    intervalMs: 1500,
    onTask: async (task) => {
      if (task.status === 'pending' || task.status === 'running') {
        syncTaskPresentation(task, '正在渲染字幕视频')
        return
      }

      const terminalTaskId = draft.renderTaskId
      clearOwnRecovery(terminalTaskId)
      resetTaskPresentation()

      if (
        task.status === 'completed'
        && task.result?.video_url
        && task.result.render_engine === 'hyperframes'
      ) {
        const generatedAt = Date.now()
        const nextStyle = Array.isArray(task.result.keywords)
          && task.result.keywords.length > 0
          ? mergeSubtitleStyle({
            ...draft.style,
            keywords: task.result.keywords,
          })
          : draft.style
        const nextDraft: MobileSubtitleDraft = {
          ...draft,
          style: nextStyle,
          renderTaskId: '',
          persistedStatus: 'completed',
          generatedVideoUrl: task.result.video_url,
          projectVideoPath: task.result.project_video_path || '',
          generatedAt,
          renderEngine: 'hyperframes',
          generatedSignature: '',
          sourceVideoPath: task.result.source_video_path || draft.sourceVideoPath,
          sourceGeneratedAt: typeof task.result.source_generated_at === 'number'
            ? task.result.source_generated_at
            : draft.sourceGeneratedAt,
          sourceVideoLabel: task.result.source_video_label || draft.sourceVideoLabel,
          sourceSrtPath: task.result.srt_path || draft.sourceSrtPath,
          sourceSrtStatus: 'success',
          sourceSrtError: '',
          errorMessage: '',
          needsNormalization: false,
        }
        nextDraft.generatedSignature = buildMobileSubtitleRenderSignature(
          nextDraft,
          subtitleFonts,
        )
        const refreshed = await refreshFromServer()
        if (refreshed) {
          if (
            refreshed.generatedVideoUrl
            && !isMobileSubtitleResultStale(refreshed, subtitleFonts)
          ) {
            showSuccess('字幕视频渲染完成，可以直接预览。')
          } else {
            showInfo('已同步服务器上的最新字幕任务状态。')
          }
        } else {
          setDraft(nextDraft)
          showInfo('字幕视频已完成；服务器结果将在刷新后自动恢复。')
        }
        return
      }

      const message = task.status === 'completed'
        ? '字幕任务没有返回可用的 Hyperframes 成片，请重新渲染。'
        : task.error || '字幕视频渲染失败，请稍后重试。'
      const nextDraft: MobileSubtitleDraft = {
        ...draft,
        renderTaskId: '',
        persistedStatus: 'error',
        generatedVideoUrl: '',
        projectVideoPath: '',
        generatedAt: null,
        renderEngine: '',
        generatedSignature: '',
        errorMessage: message,
      }
      const refreshed = await refreshFromServer()
      if (!refreshed) {
        setDraft(nextDraft)
        showError(message)
      } else if (
        refreshed.persistedStatus === 'error'
        && !refreshed.renderTaskId
      ) {
        showError(refreshed.errorMessage || message)
      } else {
        showInfo('旧渲染任务已结束，页面已同步服务器上的最新任务状态。')
      }
    },
    onNoticeablePollError: (error) => {
      showError(`字幕渲染状态查询暂时失败，系统仍会继续重试${formatTaskPollErrorDetail(error)}`)
    },
  })

  const startSourceGeneration = async () => {
    if (controlsDisabled || draft.skip) return
    const validation = validateMobileSubtitleSource(draft)
    if (validation) {
      showInfo(validation.message)
      return
    }

    setSubmittingStage('source')
    setTaskMessage('正在提交字幕识别任务')
    setTaskNextMessage('等待后端接收视频')
    setTaskProgress(null)
    setTaskProgressVisible(false)
    try {
      setTaskMessage('正在保存当前字幕设置')
      setTaskNextMessage('保存后自动提交字幕识别')
      await flushDraftBeforeTaskSubmission()
      setTaskMessage('正在提交字幕识别任务')
      setTaskNextMessage('等待后端接收视频')
      const task = await generateSubtitleTask({
        project_name: project.project_name,
        step_key: MOBILE_SUBTITLE_STEP_KEY,
        video_path: draft.sourceVideoPath,
        source_generated_at: draft.sourceGeneratedAt,
        language: 'zh',
      })
      keywordRequestVersionRef.current += 1
      keywordRequestRef.current = null
      keywordLastAutoAttemptRef.current = ''
      setKeywordsExtracting(false)
      const nextDraft: MobileSubtitleDraft = {
        ...draft,
        style: mergeSubtitleStyle({
          ...draft.style,
          keywords: [],
        }),
        sourceSrtPath: '',
        sourceSrtTaskId: task.task_id,
        sourceSrtStatus: 'processing',
        sourceSrtError: '',
        renderTaskId: '',
        persistedStatus: 'processing',
        generatedVideoUrl: '',
        projectVideoPath: '',
        generatedAt: null,
        renderEngine: '',
        generatedSignature: '',
        errorMessage: '',
        needsNormalization: false,
      }
      setDraft(nextDraft)
      baselineRef.current = serializeDraft(nextDraft, subtitleFonts)
      writeRecovery(task.task_id)
      showInfo('字幕识别已在后台开始，离开页面不会取消。')
    } catch (error) {
      resetTaskPresentation()
      showError(errorMessage(error, '字幕设置保存或识别任务提交失败，请稍后重试。'))
    } finally {
      setSubmittingStage('')
    }
  }

  const startRender = async () => {
    if (controlsDisabled || draft.skip) return
    const validation = validateMobileSubtitleRender(draft)
    if (validation) {
      showInfo(validation.message)
      return
    }

    setSubmittingStage('render')
    setTaskMessage('正在提交字幕渲染任务')
    setTaskNextMessage('等待进入字幕渲染队列')
    setTaskProgress(null)
    setTaskProgressVisible(false)
    try {
      setTaskMessage('正在保存当前字幕设置')
      setTaskNextMessage('保存后自动提交字幕渲染')
      await flushDraftBeforeTaskSubmission()
      let preparedStyle = mergeSubtitleStyle(draft.style)
      if (
        preparedStyle.keyword_enable
        && normalizeMobileSubtitleKeywords(preparedStyle.keywords).length === 0
      ) {
        setTaskMessage('正在提取字幕关键词')
        setTaskNextMessage('提取完成后自动提交字幕渲染')
        const keywords = await requestKeywordExtraction(draft.sourceSrtPath)
        if (keywords.length) {
          preparedStyle = mergeSubtitleStyle({
            ...preparedStyle,
            keywords,
          })
        } else {
          showInfo('暂未提取到可用关键词，本次将按普通字幕效果继续生成。')
        }
      }
      setTaskMessage('正在提交字幕渲染任务')
      setTaskNextMessage('等待进入字幕渲染队列')
      const runtimeStyle = applyMainSubtitleHighlightConstraints(preparedStyle)
      const task = await renderSubtitleTask({
        project_name: project.project_name,
        step_key: MOBILE_SUBTITLE_STEP_KEY,
        video_path: draft.sourceVideoPath,
        source_generated_at: draft.sourceGeneratedAt,
        srt_path: draft.sourceSrtPath,
        template_id: draft.templateId || undefined,
        title_text: draft.titleText || undefined,
        style: runtimeStyle,
        caption_overrides: draft.captionOverrides,
      })
      const nextDraft: MobileSubtitleDraft = {
        ...draft,
        style: runtimeStyle,
        renderTaskId: task.task_id,
        persistedStatus: 'processing',
        generatedVideoUrl: '',
        projectVideoPath: '',
        generatedAt: null,
        renderEngine: '',
        generatedSignature: '',
        errorMessage: '',
        needsNormalization: false,
      }
      setDraft(nextDraft)
      baselineRef.current = serializeDraft(nextDraft, subtitleFonts)
      writeRecovery(task.task_id)
      showInfo('字幕渲染已在后台开始，离开页面不会取消。')
    } catch (error) {
      resetTaskPresentation()
      showError(errorMessage(error, '字幕设置保存或渲染任务提交失败，请稍后重试。'))
    } finally {
      setSubmittingStage('')
    }
  }

  const handleSkipChange = (checked: boolean) => {
    if (controlsDisabled) return
    const nextDraft: MobileSubtitleDraft = {
      ...draft,
      skip: checked,
      renderTaskId: '',
      persistedStatus: checked ? 'completed' : draft.persistedStatus,
      generatedVideoUrl: checked ? '' : draft.generatedVideoUrl,
      projectVideoPath: checked ? '' : draft.projectVideoPath,
      generatedAt: checked ? null : draft.generatedAt,
      renderEngine: checked ? '' : draft.renderEngine,
      generatedSignature: checked ? '' : draft.generatedSignature,
      errorMessage: '',
      needsNormalization: false,
    }
    setDraft(nextDraft)
    void persistDraft(nextDraft).then(() => {
      showSuccess(checked
        ? '已跳过字幕，将直接使用上一环节的视频。'
        : '已恢复字幕制作。')
    }).catch((error) => {
      showError(errorMessage(error, '保存跳过设置失败。'))
    })
  }

  const selectTemplate = (template: SubtitleTemplate) => {
    if (controlsDisabled || draft.skip) return
    const nextDraft = applyMobileSubtitleTemplate(draft, template)
    setDraft(nextDraft)
    showSuccess(`已选择字幕模板“${template.name}”`)
  }

  const updateSubtitleStyle = (patch: Partial<SubtitleTemplateStyle>) => {
    if (controlsDisabled || draft.skip) return
    setDraft((current) => ({
      ...current,
      style: mergeSubtitleStyle({
        ...current.style,
        ...patch,
      }),
    }))
  }

  const handleExit = () => {
    if (exiting) return
    void navigateAfterFlush(() => {
      if (onExit) onExit()
      else navigate(-1)
    })
  }

  const retrySegments = () => {
    setSegmentsLoadVersion((version) => version + 1)
  }

  const primaryLabel = draft.skip
    ? '保存并返回项目步骤'
    : draft.sourceSrtStatus === 'error'
      ? '重新识别字幕文本'
      : !draft.sourceSrtPath
        ? '识别字幕文本'
        : resultPreviewUrl
          ? '重新渲染字幕视频'
          : '渲染字幕视频'
  const busyTitle = submittingStage === 'source' || sourceTaskActive
    ? '正在识别字幕文本'
    : '正在渲染字幕视频'
  const resultReady = draft.skip
    ? Boolean(draft.sourceVideoPath)
    : Boolean(resultPreviewUrl && !resultStale && !taskActive)
  const prototypePresentation = subtitlePrototypePresentation({
    skip: draft.skip,
    sourceReady: Boolean(draft.sourceVideoPath),
    recognitionStatus: draft.sourceSrtStatus,
    segmentCount: segments.length,
    resultAvailable: Boolean(resultPreviewUrl),
    resultStale,
    busy: controlsDisabled,
    saveState,
  })

  const openNextStep = () => {
    if (!resultReady || exiting || controlsDisabled) return
    void navigateAfterFlush(() => {
      navigate(
        `/creation?project=${encodeURIComponent(project.project_name)}&step=6&edit=6`,
      )
    })
  }

  return (
    <>
      <div className="relative mx-auto min-h-[calc(100dvh-65px)] w-full max-w-[430px] bg-slate-50 pb-[146px] text-slate-950">
        <header className="relative flex h-14 items-center justify-between border-b border-slate-100 bg-white px-2">
          <button type="button" onClick={() => void handleExit()} className="flex h-11 w-11 translate-y-[6px] items-center justify-center text-slate-700" aria-label="返回全部步骤">
            <ChevronLeft size={24} strokeWidth={2.15} aria-hidden="true" />
          </button>
          <h2 className="absolute inset-x-14 translate-y-0.5 text-center text-[17px] font-semibold tracking-tight">新建口播</h2>
          <button type="button" onClick={() => setMoreMenuOpen(true)} className="flex h-11 w-11 translate-y-[6px] items-center justify-center text-slate-700" aria-label="更多操作">
            <MoreHorizontal size={22} aria-hidden="true" />
          </button>
        </header>
        <MobileCreationMoreMenu
          open={moreMenuOpen}
          onClose={() => setMoreMenuOpen(false)}
          onShowAllSteps={() => void handleExit()}
          onOpenTasks={() => navigate('/tasks')}
        />

        <SubtitlePrototypeProgress onExit={() => void handleExit()} />

        <main className="px-4 pt-[13px]">
          <h1 className="text-[17.5px] font-[550] leading-7 tracking-tight">生成并调整字幕</h1>

          <div className="mt-0.5 [&>div]:h-12 [&>div]:min-h-0 [&>div]:items-center [&>div]:overflow-visible [&>div]:rounded-lg [&>div]:px-3 [&>div]:py-1.5 [&>div]:gap-2 [&>div>div>h3]:text-[12px] [&>div>div>h3]:font-[550] [&>div>div>p]:mt-0.5 [&>div>div>p]:truncate [&>div>div>p]:text-[10.25px] [&>div>div>p]:leading-4 [&>div>button]:h-11 [&>div>button]:min-w-[86px] [&>div>button]:rounded-full">
            <MobileWorkflowSkipCard
              title="跳过字幕"
              description="开启后将直接使用上一环节视频继续制作。"
              checked={draft.skip}
              disabled={controlsDisabled}
              onChange={handleSkipChange}
            />
          </div>

          <section className={`mt-2 flex h-[34px] items-center rounded-lg border bg-white px-3 ${
            draft.sourceSrtStatus === 'error' || segmentsError
              ? 'border-rose-100'
              : recognitionReady
                ? 'border-emerald-100'
                : 'border-slate-200'
          }`}>
            <span className={`flex h-7 w-7 items-center justify-center rounded-full ${
              draft.sourceSrtStatus === 'processing'
                ? 'bg-violet-50 text-violet-600'
                : segmentsError
                  ? 'bg-rose-50 text-rose-600'
                : recognitionReady
                  ? 'bg-emerald-50 text-emerald-600'
                  : draft.sourceSrtStatus === 'error'
                    ? 'bg-rose-50 text-rose-600'
                    : 'bg-slate-100 text-slate-400'
            }`}>
              {draft.sourceSrtStatus === 'processing'
                ? <Loader2 size={14} className="animate-spin" aria-hidden="true" />
                : <FileText size={14} aria-hidden="true" />}
            </span>
            <span className="ml-2 flex-1 text-[14px] font-semibold">
              {prototypePresentation.recognitionTitle}
            </span>
            <span className="text-[12px] font-medium text-slate-400">
              {recognitionReady
                ? segmentsLoading
                  ? '读取字幕中'
                  : segmentsError
                    ? '读取失败'
                    : keywordsExtracting
                      ? '提取关键词中'
                      : prototypePresentation.recognitionDetail
                : draft.sourceSrtStatus === 'processing'
                  ? taskMessage || '后台处理中'
                  : ''}
            </span>
            {recognitionReady ? <Check size={15} className="ml-2 text-emerald-600" strokeWidth={2.5} aria-hidden="true" /> : null}
          </section>
          {segmentsError ? (
            <div className="mt-2">
              <InlineError
                message={segmentsError}
                actionLabel="重新读取字幕"
                onAction={retrySegments}
              />
            </div>
          ) : null}

          <div className="mt-2 grid h-[29px] grid-cols-2 overflow-visible rounded-lg border border-slate-300 bg-white text-[11px] font-semibold">
            <button
              type="button"
              onClick={() => setPreviewMode('source')}
              className={`relative after:absolute after:inset-x-0 after:top-1/2 after:h-11 after:-translate-y-1/2 after:content-[''] ${
                previewMode === 'source' ? 'z-10 -m-px rounded-md border border-violet-500 bg-white text-slate-900' : 'rounded-l-lg text-slate-400'
              }`}
            >
              视频预览
            </button>
            <button
              type="button"
              onClick={() => setPreviewMode('result')}
              disabled={!resultPreviewUrl}
              aria-disabled={!resultPreviewUrl}
              className={`relative disabled:cursor-not-allowed after:absolute after:inset-x-0 after:top-1/2 after:h-11 after:-translate-y-1/2 after:content-[''] ${
                previewMode === 'result'
                ? 'z-10 -m-px rounded-md border border-violet-500 bg-white text-violet-700'
                : resultPreviewUrl
                  ? 'rounded-r-lg text-slate-400'
                  : 'rounded-r-lg text-slate-300'
              }`}
            >
              字幕结果
            </button>
          </div>

          <MobileVideoPreview
            videoUrl={activePreviewUrl}
            mediaKey={`${project.project_name}:step5:${previewMode}:${activePreviewUrl}`}
            fallbackLabel={previewMode === 'result' ? '还没有字幕成片' : '还没有可预览的视频'}
            statusLabel={previewMode === 'result'
              ? generatedResultReady
                ? '已生成'
                : resultStale && activePreviewUrl
                  ? '待重新生成'
                  : undefined
              : activePreviewUrl
                ? '源视频'
                : undefined}
            statusClassName={previewMode === 'result'
              ? generatedResultReady
                ? 'bg-emerald-500 text-white'
                : 'bg-amber-500 text-white'
              : 'bg-slate-800/85 text-white'}
            assetName={previewMode === 'result' ? '字幕成片' : '源视频'}
            mediaLabel={previewMode === 'result' ? '字幕成片' : '源视频'}
            fullscreenTitle={previewMode === 'result' ? '字幕成片预览' : '源视频预览'}
            canPlay={Boolean(activePreviewUrl) && !controlsDisabled}
            onFailed={() => showError('当前视频暂时无法播放')}
          />

          <div className="mt-1.5 overflow-visible rounded-lg border border-slate-200 bg-white">
            <button type="button" onClick={() => setEditorPanel('template')} className="relative flex h-[33px] w-full items-center border-b border-slate-100 px-2 text-left after:absolute after:inset-x-0 after:top-1/2 after:h-11 after:-translate-y-1/2 after:content-['']">
              <span aria-hidden="true" className="mr-2 flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-violet-50 text-[10px] font-semibold text-violet-600">A</span>
              <span className="flex-1 text-[11px] font-[550]">字幕模板</span>
              <span className="max-w-[160px] truncate text-[11px] font-medium text-slate-400">{selectedTemplate?.name || '项目基础样式'}</span>
              <span className="ml-2 flex h-9 items-center text-[11px] font-semibold text-violet-700">
                更换
                <ChevronRight size={14} />
              </span>
            </button>
            <button type="button" onClick={() => setEditorPanel('style')} className="relative flex h-[33px] w-full items-center border-b border-slate-100 px-2 text-left after:absolute after:inset-x-0 after:top-1/2 after:h-11 after:-translate-y-1/2 after:content-['']">
              <span aria-hidden="true" className="mr-2 flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-violet-50 text-[10px] font-semibold text-violet-600">T</span>
              <span className="flex-1 text-[11px] font-[550]">字幕样式</span>
              <span className="text-[11px] font-medium text-slate-400">{subtitleStyleSummary(draft.style)}</span>
              <ChevronRight size={15} className="ml-2 text-slate-400" />
            </button>
            <button type="button" onClick={() => setEditorPanel('position')} className="relative flex h-[33px] w-full items-center px-2 text-left after:absolute after:inset-x-0 after:top-1/2 after:h-11 after:-translate-y-1/2 after:content-['']">
              <span aria-hidden="true" className="mr-2 flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-violet-50 text-violet-600">
                <FileText size={11} strokeWidth={2} aria-hidden="true" />
              </span>
              <span className="flex-1 text-[11px] font-[550]">位置与字号</span>
              <span className="text-[11px] font-medium text-slate-400">{subtitlePositionSummary(draft.style)}</span>
              <ChevronRight size={15} className="ml-2 text-slate-400" />
            </button>
          </div>

          <div className={`mt-2 flex h-[28px] items-center rounded-lg px-3 ${
            generatedResultReady
              ? 'bg-emerald-50 text-emerald-800'
              : resultStale
                ? 'bg-amber-50 text-amber-800'
                : 'bg-slate-100 text-slate-500'
          }`}>
            {generatedResultReady
              ? <Check size={15} strokeWidth={2.5} aria-hidden="true" />
              : controlsDisabled
                ? <Loader2 size={15} className="animate-spin" aria-hidden="true" />
                : <FileText size={15} aria-hidden="true" />}
            <span className="ml-2 text-[11px] font-semibold">
              {generatedResultReady
                ? '字幕成片已保存到当前项目'
                : resultStale
                  ? '当前成片是修改前版本，请重新生成'
                  : controlsDisabled
                    ? busyTitle
                    : recognitionReady
                      ? '字幕文本已就绪，等待生成成片'
                      : '尚未生成字幕成片'}
            </span>
          </div>
        </main>

        <div className="fixed inset-x-0 bottom-[65px] z-30 mx-auto max-w-[430px] border-t border-slate-200 bg-white px-4 py-1">
          <div className="grid grid-cols-[0.88fr_1.12fr] gap-3">
            <button
              type="button"
              onClick={() => {
                void invokeMobileRealUiAction(prototypePresentation.primaryAction, {
                  'retry-save': () => persistDraft(draft).catch((error) => {
                    showError(errorMessage(error, '保存跳过设置失败。'))
                  }),
                  recognize: () => startSourceGeneration(),
                  render: () => startRender(),
                })
              }}
              disabled={
                controlsDisabled
                || !draft.sourceVideoPath
                || (draft.skip && saveState !== 'error')
              }
              className="h-11 rounded-lg border border-violet-200 bg-white text-[14px] font-semibold text-violet-700 disabled:opacity-60"
            >
              {controlsDisabled
                ? '后台处理中'
                : draft.skip
                  ? saveState === 'saving'
                    ? '保存跳过中…'
                    : saveState === 'error'
                      ? '重试保存跳过'
                      : '已保存跳过'
                  : resultPreviewUrl ? '重新生成字幕' : primaryLabel}
            </button>
            <button
              type="button"
              onClick={openNextStep}
              disabled={!resultReady || exiting || controlsDisabled}
              className="h-11 rounded-lg bg-violet-600 text-[14px] font-semibold text-white disabled:bg-violet-300"
            >
              下一步：背景音乐
            </button>
          </div>
        </div>

        {editorPanel ? (
          <div
            className="fixed inset-0 z-[110] flex items-end bg-slate-950/45"
            onClick={() => setEditorPanel('')}
          >
            <section
              role="dialog"
              aria-modal="true"
              aria-labelledby="subtitle-editor-title"
              className="mx-auto max-h-[74dvh] w-full max-w-[430px] overflow-y-auto rounded-t-3xl bg-white pb-[max(1rem,env(safe-area-inset-bottom))]"
              onClick={(event) => event.stopPropagation()}
            >
              <div className="sticky top-0 z-10 border-b border-slate-100 bg-white/95 px-4 pb-3 pt-3 backdrop-blur">
                <div className="mx-auto h-1 w-10 rounded-full bg-slate-200" />
                <div className="mt-3 flex min-h-11 items-center">
                  <div>
                    <h3 id="subtitle-editor-title" className="text-base font-semibold text-slate-950">
                      {editorPanel === 'template'
                        ? '更换字幕模板'
                        : editorPanel === 'style'
                          ? '字幕样式'
                          : '位置与字号'}
                    </h3>
                    <p className="mt-0.5 text-[11px] font-medium text-slate-500">修改后会自动保存，重新生成后应用到成片。</p>
                  </div>
                  <button
                    type="button"
                    onClick={() => setEditorPanel('')}
                    className="ml-auto flex h-11 w-11 items-center justify-center rounded-full text-slate-500 active:bg-slate-100"
                    aria-label="关闭字幕设置"
                  >
                    <X size={20} aria-hidden="true" />
                  </button>
                </div>
              </div>

              <div className="px-4 py-5">
                {editorPanel === 'template' ? (
                  templatesLoading ? (
                    <div className="flex min-h-36 items-center justify-center text-sm font-semibold text-slate-500">
                      <Loader2 size={18} className="mr-2 animate-spin text-violet-600" />
                      正在加载字幕模板
                    </div>
                  ) : templatesError ? (
                    <InlineError
                      message={templatesError}
                      actionLabel="重新加载"
                      onAction={() => void loadTemplates()}
                    />
                  ) : sortedTemplates.length ? (
                    <div className="space-y-2">
                      {sortedTemplates.map((template) => {
                        const selected = template.id === draft.templateId
                        return (
                          <button
                            key={template.id}
                            type="button"
                            onClick={() => {
                              selectTemplate(template)
                              setEditorPanel('')
                            }}
                            className={`flex min-h-[58px] w-full items-center rounded-xl border px-3 text-left ${
                              selected
                                ? 'border-violet-400 bg-violet-50'
                                : 'border-slate-200 bg-white'
                            }`}
                          >
                            <span
                              className="mr-3 flex h-9 w-9 items-center justify-center rounded-lg font-semibold"
                              style={{
                                color: template.style.font_color,
                                backgroundColor: template.style.stroke_color,
                              }}
                            >
                              A
                            </span>
                            <span className="min-w-0 flex-1">
                              <span className="block truncate text-[13px] font-semibold text-slate-900">{template.name}</span>
                              <span className="mt-0.5 block truncate text-[11px] text-slate-500">{template.description || '字幕模板'}</span>
                            </span>
                            {selected ? <Check size={17} className="text-violet-600" aria-hidden="true" /> : null}
                          </button>
                        )
                      })}
                    </div>
                  ) : (
                    <p className="py-10 text-center text-sm font-normal text-slate-500">暂时没有可用模板，将继续使用项目基础样式。</p>
                  )
                ) : null}

                {editorPanel === 'style' ? (
                  <div className="space-y-6">
                    <fieldset>
                      <legend className="text-[12px] font-semibold text-slate-800">文字颜色</legend>
                      <div className="mt-3 grid grid-cols-4 gap-2">
                        {[
                          ['白色', '#FFFFFF'],
                          ['黄色', '#FACC15'],
                          ['紫色', '#7C3AED'],
                          ['黑色', '#111827'],
                        ].map(([label, color]) => (
                          <button
                            key={color}
                            type="button"
                            aria-pressed={draft.style.font_color.toUpperCase() === color}
                            onClick={() => updateSubtitleStyle({ font_color: color })}
                            className={`flex min-h-11 items-center justify-center gap-1.5 rounded-lg border text-[11px] font-semibold ${
                              draft.style.font_color.toUpperCase() === color
                                ? 'border-violet-500 bg-violet-50 text-violet-700'
                                : 'border-slate-200 text-slate-600'
                            }`}
                          >
                            <span className="h-4 w-4 rounded-full border border-slate-300" style={{ backgroundColor: color }} />
                            {label}
                          </button>
                        ))}
                      </div>
                    </fieldset>

                    <fieldset>
                      <legend className="text-[12px] font-semibold text-slate-800">描边颜色</legend>
                      <div className="mt-3 grid grid-cols-3 gap-2">
                        {[
                          ['黑色', '#000000'],
                          ['紫色', '#6D28D9'],
                          ['白色', '#FFFFFF'],
                        ].map(([label, color]) => (
                          <button
                            key={color}
                            type="button"
                            aria-pressed={draft.style.stroke_color.toUpperCase() === color}
                            onClick={() => updateSubtitleStyle({ stroke_color: color })}
                            className={`flex min-h-11 items-center justify-center gap-1.5 rounded-lg border text-[11px] font-semibold ${
                              draft.style.stroke_color.toUpperCase() === color
                                ? 'border-violet-500 bg-violet-50 text-violet-700'
                                : 'border-slate-200 text-slate-600'
                            }`}
                          >
                            <span className="h-4 w-4 rounded-full border border-slate-300" style={{ backgroundColor: color }} />
                            {label}
                          </button>
                        ))}
                      </div>
                    </fieldset>

                    <RangeSliderField
                      label="描边宽度"
                      value={draft.style.stroke_width}
                      min={0}
                      max={10}
                      step={1}
                      defaultValue={2}
                      disabled={controlsDisabled}
                      onChange={(value) => updateSubtitleStyle({ stroke_width: value })}
                      formatValue={(value) => `${Math.round(value)}px`}
                      showFilledTrack
                      trackFillColor="#7c3aed"
                    />

                    <button
                      type="button"
                      role="switch"
                      aria-checked={draft.style.bold}
                      onClick={() => updateSubtitleStyle({ bold: !draft.style.bold })}
                      className="flex min-h-12 w-full items-center rounded-xl border border-slate-200 px-3 text-left"
                    >
                      <span className="flex-1 text-[12px] font-semibold text-slate-800">字幕加粗</span>
                      <span className={`relative h-7 w-12 rounded-full ${draft.style.bold ? 'bg-violet-600' : 'bg-slate-300'}`}>
                        <span className={`absolute top-1 h-5 w-5 rounded-full bg-white shadow transition-transform ${draft.style.bold ? 'translate-x-6' : 'translate-x-1'}`} />
                      </span>
                    </button>
                  </div>
                ) : null}

                {editorPanel === 'position' ? (
                  <div className="space-y-6">
                    <fieldset>
                      <legend className="text-[12px] font-semibold text-slate-800">垂直位置</legend>
                      <div className="mt-3 grid grid-cols-3 gap-2">
                        {[
                          ['顶部', 'top-center', -860],
                          ['居中', 'middle-center', 0],
                          ['底部', 'bottom-center', 860],
                        ].map(([label, align, positionY]) => (
                          <button
                            key={String(align)}
                            type="button"
                            onClick={() => updateSubtitleStyle({
                              align: String(align),
                              position_x: 0,
                              position_y: Number(positionY),
                            })}
                            className={`min-h-11 rounded-lg border text-[12px] font-semibold ${
                              String(draft.style.align || '').includes(String(align).split('-')[0])
                                ? 'border-violet-500 bg-violet-50 text-violet-700'
                                : 'border-slate-200 text-slate-600'
                            }`}
                          >
                            {String(label)}
                          </button>
                        ))}
                      </div>
                    </fieldset>

                    <RangeSliderField
                      label="字幕字号"
                      value={draft.style.font_size}
                      min={20}
                      max={mobileSubtitleFontSizeControlMax(draft.style.font_size)}
                      step={1}
                      defaultValue={60}
                      disabled={controlsDisabled}
                      onChange={(value) => updateSubtitleStyle({ font_size: value })}
                      formatValue={(value) => `${Math.round(value)}px`}
                      helperText="手机端调整会保留到项目字幕样式。"
                      showNumberInput
                      showFilledTrack
                      trackFillColor="#7c3aed"
                    />
                    <RangeSliderField
                      label="上下微调"
                      value={draft.style.position_y ?? 0}
                      min={-1000}
                      max={1000}
                      step={10}
                      defaultValue={860}
                      disabled={controlsDisabled}
                      onChange={(value) => updateSubtitleStyle({ position_y: value })}
                      formatValue={(value) => `${Math.round(value)}`}
                      showFilledTrack
                      trackFillColor="#7c3aed"
                    />
                  </div>
                ) : null}
              </div>

              <div className="sticky bottom-0 border-t border-slate-100 bg-white px-4 py-3">
                <button
                  type="button"
                  onClick={() => setEditorPanel('')}
                  className="h-11 w-full rounded-lg bg-violet-600 text-[13px] font-semibold text-white"
                >
                  完成设置
                </button>
              </div>
            </section>
          </div>
        ) : null}
      </div>


     {(taskActive || Boolean(submittingStage)) && (
        <BusyOverlay
          variant="bar"
          title={busyTitle}
          detail="任务由后台继续执行，刷新或离开页面不会取消。"
          message={taskMessage}
          nextMessage={taskNextMessage}
          progress={taskProgress}
          progressVisible={taskProgressVisible}
          className="fixed inset-0 z-[110]"
          action={onExit ? (
            <button
              type="button"
              onClick={() => void handleExit()}
              className="min-h-11 rounded-xl px-4 text-sm font-semibold text-violet-700"
            >
              返回项目步骤
            </button>
          ) : (
            <Link
              to="/tasks"
              className="flex min-h-11 items-center rounded-xl px-4 text-sm font-semibold text-violet-700"
            >
              到任务页查看
            </Link>
          )}
        />
      )}
    </>
  )
}

export function subtitleStyleSummary(style: SubtitleTemplateStyle) {
  const color = colorLabel(style.font_color)
  const stroke = style.stroke_width > 0
    ? `${colorLabel(style.stroke_color)}描边`
    : '无描边'
  return `${color}${style.bold ? '粗体' : '字'} · ${stroke}`
}

export function subtitlePositionSummary(style: SubtitleTemplateStyle) {
  const align = String(style.align || '').toLowerCase()
  const vertical = align.includes('top')
    ? '顶部'
    : align.includes('middle')
      ? '居中'
      : '底部'
  return `${vertical} · ${Math.round(style.font_size)}px`
}

function colorLabel(value: string) {
  const color = String(value || '').toUpperCase()
  if (['#FFFFFF', '#FFF'].includes(color)) return '白'
  if (['#000000', '#000', '#111827'].includes(color)) return '黑'
  if (['#FACC15', '#FFFF00', '#FFD700'].includes(color)) return '黄'
  if (['#7C3AED', '#6D28D9', '#8B5CF6'].includes(color)) return '紫色'
  return '自定义'
}

function SubtitlePrototypeProgress({ onExit }: { onExit: () => void }) {
  return (
    <section className="mx-4 h-[68px] rounded-b-lg border-x border-b border-slate-200 bg-white px-3 pt-2.5">
      <div className="grid grid-cols-[1fr_auto_1fr] items-center text-[11px] font-medium">
        <span className="text-slate-500">第 5/8 步</span>
        <span className="text-[14px] font-semibold text-slate-900">添加字幕</span>
        <span className="justify-self-end text-slate-400">下一步：背景音乐</span>
      </div>
      <div className="mt-3 flex items-center gap-3">
        <div className="h-1 flex-1 overflow-hidden rounded-full bg-slate-100"><div className="h-full w-[62.5%] rounded-full bg-violet-600" /></div>
        <button
          type="button"
          onClick={onExit}
          className="relative flex items-center text-[12px] font-semibold text-violet-700 after:absolute after:inset-x-0 after:top-1/2 after:h-11 after:-translate-y-1/2 after:content-['']"
        >
          全部步骤
          <ChevronRight size={13} />
        </button>
      </div>
    </section>
  )
}

function Section({
  title,
  description,
  action,
  icon,
  children,
}: {
  title: string
  description: string
  action?: ReactNode
  icon?: ReactNode
  children: ReactNode
}) {
  return (
    <section className="mt-7 border-t border-slate-200 pt-5">
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <h3 className="flex items-center gap-2 text-base font-semibold text-slate-950">
            {icon && <span className="text-violet-600" aria-hidden="true">{icon}</span>}
            {title}
          </h3>
          <p className="mt-1 text-xs font-medium leading-5 text-slate-500">{description}</p>
        </div>
        {action}
      </div>
      <div className="mt-4">{children}</div>
    </section>
  )
}

function StatusRow({
  tone,
  title,
  description,
}: {
  tone: 'idle' | 'working' | 'success'
  title: string
  description: string
}) {
  const className = tone === 'success'
    ? 'bg-emerald-50 text-emerald-800'
    : tone === 'working'
      ? 'bg-violet-50 text-violet-800'
      : 'bg-slate-100 text-slate-700'
  return (
    <div className={`flex min-h-20 items-start gap-3 rounded-2xl px-4 py-4 ${className}`}>
      <span className="mt-0.5 flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-white/80">
        {tone === 'working'
          ? <Loader2 size={15} className="animate-spin" aria-hidden="true" />
          : tone === 'success'
            ? <Check size={15} aria-hidden="true" />
            : <FileText size={15} aria-hidden="true" />}
      </span>
      <div>
        <p className="text-sm font-semibold">{title}</p>
        <p className="mt-1 text-xs font-medium leading-5 opacity-80">{description}</p>
      </div>
    </div>
  )
}

function InlineError({
  message,
  actionLabel,
  onAction,
}: {
  message: string
  actionLabel: string
  onAction: () => void
}) {
  return (
    <div role="alert" className="rounded-2xl bg-rose-50 px-4 py-4">
      <div className="flex items-start gap-2 text-sm font-semibold leading-6 text-rose-700">
        <AlertCircle size={17} className="mt-1 shrink-0" aria-hidden="true" />
        <span>{message}</span>
      </div>
      <button
        type="button"
        onClick={onAction}
        className="mt-2 flex min-h-11 items-center gap-2 rounded-xl px-3 text-xs font-semibold text-rose-700"
      >
        <RefreshCw size={15} aria-hidden="true" />
        {actionLabel}
      </button>
    </div>
  )
}

function SaveBadge({ state }: { state: SaveState }) {
  const label = state === 'saving'
    ? '保存中'
    : state === 'saved'
      ? '已保存'
      : state === 'error'
        ? '保存失败'
        : '项目草稿'
  const className = state === 'error'
    ? 'bg-rose-50 text-rose-700'
    : state === 'saving'
      ? 'bg-amber-50 text-amber-700'
      : 'bg-slate-100 text-slate-500'
  return (
    <span className={`mt-1 shrink-0 rounded-full px-2.5 py-1 text-[11px] font-semibold ${className}`}>
      {label}
    </span>
  )
}
