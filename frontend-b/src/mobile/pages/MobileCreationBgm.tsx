import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
} from 'react'
import {
  AlertCircle,
  ChevronLeft,
  Check,
  ChevronRight,
  Loader2,
  MonitorUp,
  MoreHorizontal,
  Music,
  Pause,
  Play,
  Plus,
  RefreshCw,
  Search,
  Shuffle,
  SlidersHorizontal,
  Sparkles,
  Volume2,
} from 'lucide-react'
import { Link, useNavigate } from 'react-router-dom'

import { getMe } from '../../api/auth'
import {
  generateBgmTask,
  listBgmLibraryItems,
  resolveBgmLibraryAudioUrl,
  resolveBgmVideoUrl,
  type BgmLibraryItem,
  type GenerateBgmTaskResult,
} from '../../api/bgmLibrary'
import {
  getProject,
  updateProjectStep,
  type ProjectState,
} from '../../api/project'
import MobileCreationMoreMenu from '../components/MobileCreationMoreMenu'
import MobileWorkflowSkipCard from '../components/MobileWorkflowSkipCard'
import MobileVideoPreview, {
  type MobileVideoPreviewHandle,
} from '../components/MobileVideoPreview'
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
import useMobileAsyncNavigationGuard from '../components/MobileAsyncNavigationGuard'
import {
  buildMobileBgmTaskRequest,
  buildMobileBgmUpdates,
  classifyMobileBgmTaskStatus,
  findMobileBgmSelection,
  prepareMobileBgmTaskState,
  readMobileBgmState,
  reconcileMobileBgmSource,
  resolveMobileBgmRecoveryTaskId,
  resolveMobileBgmSource,
  updateMobileBgmDraft,
  validateMobileBgmGeneration,
  type MobileBgmState,
} from '../mobileCreationBgmModel'
import {
  bgmPrototypePresentation,
  invokeMobileRealUiAction,
} from './mobileCreationRealUiPresentation'

const STEP_KEY = 'step6_bgm'
const SAVE_DEBOUNCE_MS = 900

export type MobileCreationBgmProps = {
  project: ProjectState
  onProjectUpdated: (project: ProjectState) => void
  onExit?: () => void
}

type SaveState = 'idle' | 'saving' | 'saved' | 'error'
type PreviewMode = 'source' | 'result'

function errorText(error: unknown, fallback: string) {
  return error instanceof Error && error.message.trim() ? error.message : fallback
}

export default function MobileCreationBgm({
  project,
  onProjectUpdated,
  onExit,
}: MobileCreationBgmProps) {
  const navigate = useNavigate()
  const [moreMenuOpen, setMoreMenuOpen] = useState(false)
  const toast = useToast()
  const [state, setState] = useState<MobileBgmState>(() => readMobileBgmState(project))
  const [items, setItems] = useState<BgmLibraryItem[]>([])
  const [libraryLoading, setLibraryLoading] = useState(true)
  const [libraryError, setLibraryError] = useState('')
  const [query, setQuery] = useState('')
  const bgmOnboardingUrl = useMemo(() => {
    const returnTo = `/creation?project=${encodeURIComponent(project.project_name)}&step=6&edit=6`
    const params = new URLSearchParams({ type: 'bgm', returnTo })
    return `/voices/new?${params.toString()}`
  }, [project.project_name])
  const [musicPickerOpen, setMusicPickerOpen] = useState(false)
  const [playingId, setPlayingId] = useState<string | null>(null)
  const [previewMode, setPreviewMode] = useState<PreviewMode>(() => (
    readMobileBgmState(project).result.videoUrl ? 'result' : 'source'
  ))
  const [previewCacheKey, setPreviewCacheKey] = useState(0)
  const [submitting, setSubmitting] = useState(false)
  const [saveState, setSaveState] = useState<SaveState>('idle')
  const [taskMessage, setTaskMessage] = useState('')
  const [taskNextMessage, setTaskNextMessage] = useState('')
  const [taskProgress, setTaskProgress] = useState<number | null>(null)
  const [taskProgressVisible, setTaskProgressVisible] = useState(false)
  const [userId, setUserId] = useState(project.user_id?.trim() || '')
  const audioRef = useRef<HTMLAudioElement | null>(null)
  const videoPreviewRef = useRef<MobileVideoPreviewHandle | null>(null)
  const autosaveTimerRef = useRef<number | null>(null)
  const baselineRef = useRef('')
  const restoredProjectRef = useRef('')
  const pendingSaveRef = useRef<Promise<ProjectState> | null>(null)

  const currentSource = useMemo(() => resolveMobileBgmSource(project), [project])
  const serializedState = useMemo(
    () => JSON.stringify(buildMobileBgmUpdates(state)),
    [state],
  )
  const selectedItem = useMemo(
    () => findMobileBgmSelection(items, state),
    [items, state],
  )
  const normalizedQuery = query.trim().toLocaleLowerCase()
  const visibleItems = useMemo(
    () => items.filter((item) => (
      !normalizedQuery
      || [item.name, item.description, item.sourceAudioFilename]
        .some((value) => value.toLocaleLowerCase().includes(normalizedQuery))
    )),
    [items, normalizedQuery],
  )

  const applyProjectSnapshot = useCallback((nextProject: ProjectState) => {
    const restored = readMobileBgmState(nextProject)
    setState(restored)
    baselineRef.current = restored.needsNormalization
      ? '__normalize__'
      : JSON.stringify(buildMobileBgmUpdates(restored))
    restoredProjectRef.current = nextProject.project_name
    setPreviewMode(restored.result.videoUrl ? 'result' : 'source')
    setPreviewCacheKey(0)
    setSaveState(restored.needsNormalization ? 'saving' : 'saved')
    onProjectUpdated(nextProject)
  }, [onProjectUpdated])

  useEffect(() => {
    const restored = readMobileBgmState(project)
    setState(restored)
    baselineRef.current = restored.needsNormalization
      ? '__normalize__'
      : JSON.stringify(buildMobileBgmUpdates(restored))
    restoredProjectRef.current = project.project_name
    setPreviewMode(restored.result.videoUrl ? 'result' : 'source')
    setPreviewCacheKey(0)
    setQuery('')
    setTaskMessage(restored.taskId ? '正在恢复背景音乐任务' : '')
    setTaskNextMessage(restored.taskId ? '查询服务器任务状态' : '')
    setTaskProgress(null)
    setTaskProgressVisible(false)
    setSaveState(restored.needsNormalization ? 'saving' : 'idle')
  }, [project.project_name]) // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    if (restoredProjectRef.current !== project.project_name) return
    setState((current) => reconcileMobileBgmSource(current, currentSource))
  }, [
    currentSource.generatedAt,
    currentSource.path,
    project.project_name,
  ])

  const loadLibrary = useCallback(async () => {
    setLibraryLoading(true)
    setLibraryError('')
    try {
      setItems(await listBgmLibraryItems())
    } catch (error) {
      setItems([])
      setLibraryError(errorText(error, '背景音乐库加载失败'))
    } finally {
      setLibraryLoading(false)
    }
  }, [])

  useEffect(() => {
    void loadLibrary()
  }, [loadLibrary])

  useEffect(() => {
    if (!selectedItem) return
    if (
      selectedItem.name !== state.draft.selectedName
      || selectedItem.audioUrl !== state.draft.selectedAudioPath
    ) {
      setState((current) => ({
        ...current,
        draft: {
          ...current.draft,
          selectedName: selectedItem.name,
          selectedAudioPath: selectedItem.audioUrl,
        },
      }))
    }
  }, [
    selectedItem,
    state.draft.selectedAudioPath,
    state.draft.selectedName,
  ])

  useEffect(() => {
    let cancelled = false
    void getMe()
      .then((response) => {
        if (cancelled || !response.authenticated || !response.user) return
        setUserId(response.user.user_id || response.user.id)
      })
      .catch(() => {
        // Task recovery storage remains best effort.
      })
    return () => {
      cancelled = true
    }
  }, [])

  useEffect(() => {
    if (!userId) return
    const recovery = read(userId, 'creation')
    const restored = readMobileBgmState(project)
    const recoveredTaskId = resolveMobileBgmRecoveryTaskId(project, restored, recovery)
    if (recoveredTaskId && !state.taskId) {
      setState((current) => ({
        ...current,
        taskId: recoveredTaskId,
        status: 'processing',
        errorMessage: '',
      }))
      setTaskMessage('正在恢复背景音乐任务')
      setTaskNextMessage('查询服务器任务状态')
      return
    }
    if (
      recovery?.project_name === project.project_name
      && recovery.step_key === STEP_KEY
      && !recoveredTaskId
    ) {
      clearFeature(userId, 'creation')
    }
  }, [project.project_name, userId]) // eslint-disable-line react-hooks/exhaustive-deps

  const ensureUserId = useCallback(async () => {
    if (userId) return userId
    try {
      const response = await getMe()
      const resolved = response.user?.user_id || response.user?.id || ''
      if (resolved) setUserId(resolved)
      return resolved
    } catch {
      return ''
    }
  }, [userId])

  const writeRecovery = useCallback(async (taskId: string) => {
    const resolvedUserId = await ensureUserId()
    if (!resolvedUserId) return
    write({
      version: MOBILE_RECOVERY_CONTEXT_VERSION,
      user_id: resolvedUserId,
      feature: 'creation',
      phase: 'processing',
      task_id: taskId,
      project_name: project.project_name,
      step_key: STEP_KEY,
      updated_at: new Date().toISOString(),
    })
  }, [ensureUserId, project.project_name])

  const clearOwnRecovery = useCallback((resolvedUserId = userId) => {
    if (!resolvedUserId) return
    const recovery = read(resolvedUserId, 'creation')
    if (
      recovery?.project_name === project.project_name
      && recovery.step_key === STEP_KEY
    ) {
      clearFeature(resolvedUserId, 'creation')
    }
  }, [project.project_name, userId])

  const persistState = useCallback(async (
    nextState: MobileBgmState,
    successMessage?: string,
  ) => {
    if (autosaveTimerRef.current !== null) {
      window.clearTimeout(autosaveTimerRef.current)
      autosaveTimerRef.current = null
    }
    const payload = buildMobileBgmUpdates(nextState)
    setSaveState('saving')
    const previousSave = pendingSaveRef.current
    const operation = (async () => {
      if (previousSave) {
        try {
          await previousSave
        } catch {
          // Let the latest snapshot repair a failed autosave.
        }
      }
      const updated = await updateProjectStep(project.project_name, {
        step_key: STEP_KEY,
        updates: payload,
      })
      baselineRef.current = JSON.stringify(payload)
      setSaveState('saved')
      onProjectUpdated(updated)
      if (successMessage) toast.showSuccess(successMessage)
      return updated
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
  }, [onProjectUpdated, project.project_name, toast])

  const shouldFlushBeforeNavigation = (
    pendingSaveRef.current !== null
    || (
      !submitting
      && !state.taskId
      && baselineRef.current !== serializedState
    )
  )
  const {
    navigationPending: exitSaving,
    navigateAfterFlush,
  } = useMobileAsyncNavigationGuard({
    shouldFlush: shouldFlushBeforeNavigation,
    flush: async () => {
      const pendingSave = pendingSaveRef.current
      if (pendingSave) await pendingSave
      if (
        !submitting
        && !state.taskId
        && baselineRef.current !== JSON.stringify(buildMobileBgmUpdates(state))
      ) {
        await persistState(state)
      }
    },
    onFlushError: (error) => {
      setSaveState('error')
      toast.showError(errorText(error, '保存背景音乐设置失败，请重试后再返回'))
    },
  })

  useEffect(() => {
    if (
      restoredProjectRef.current !== project.project_name
      || submitting
      || exitSaving
      || state.taskId
    ) return
    if (!baselineRef.current) {
      baselineRef.current = serializedState
      return
    }
    if (baselineRef.current === serializedState) return

    setSaveState('saving')
    const snapshot = state
    autosaveTimerRef.current = window.setTimeout(() => {
      autosaveTimerRef.current = null
      void persistState(snapshot).catch(() => setSaveState('error'))
    }, SAVE_DEBOUNCE_MS)
    return () => {
      if (autosaveTimerRef.current !== null) {
        window.clearTimeout(autosaveTimerRef.current)
        autosaveTimerRef.current = null
      }
    }
  }, [
    exitSaving,
    persistState,
    project.project_name,
    serializedState,
    state,
    state.taskId,
    submitting,
  ])

  useTaskPolling<GenerateBgmTaskResult>({
    taskId: state.taskId,
    intervalMs: 1500,
    onTask: async (task) => {
      const classification = classifyMobileBgmTaskStatus(task.status)
      if (classification === 'processing') {
        setTaskMessage(task.message || '服务器正在合成背景音乐')
        setTaskNextMessage(task.next_message || '')
        setTaskProgress(typeof task.progress === 'number' ? task.progress : null)
        setTaskProgressVisible(Boolean(task.progress_visible))
        return
      }

      setTaskMessage('')
      setTaskNextMessage('')
      setTaskProgress(null)
      setTaskProgressVisible(false)
      clearOwnRecovery(task.user_id || userId)

      if (classification === 'completed' && task.result?.video_url) {
        try {
          applyProjectSnapshot(await getProject(project.project_name))
        } catch {
          const generatedAt = Date.now()
          setState((current) => ({
            ...current,
            source: task.result?.source_video_path
              ? {
                  ...current.source,
                  path: task.result.source_video_path,
                  label: task.result.source_video_label || current.source.label,
                }
              : current.source,
            result: {
              videoUrl: task.result?.video_url || '',
              projectVideoPath: task.result?.project_video_path || '',
              generatedAt,
              bgmEntryId: task.result?.bgm_library_entry_id || '',
              bgmName: task.result?.bgm_name || '',
              bgmAudioPath: task.result?.bgm_audio_path || '',
            },
            resultStale: false,
            taskId: '',
            status: 'success',
            errorMessage: '',
            needsNormalization: false,
          }))
          baselineRef.current = '__terminal_fallback__'
          setPreviewMode('result')
          setSaveState('saving')
        }
        toast.showSuccess('背景音乐混音完成')
        return
      }

      const message = task.error || '背景音乐混音失败'
      try {
        applyProjectSnapshot(await getProject(project.project_name))
      } catch {
        setState((current) => ({
          ...current,
          taskId: '',
          status: 'error',
          errorMessage: message,
        }))
        baselineRef.current = '__terminal_failure__'
        setSaveState('error')
      }
      toast.showError(message)
    },
    onNoticeablePollError: (error) => {
      toast.showError(`背景音乐任务状态查询暂时失败，系统仍会继续重试${formatTaskPollErrorDetail(error)}`)
    },
  })

  useEffect(() => {
    if (!state.draft.skip) return
    const audio = audioRef.current
    audio?.pause()
    if (audio) audio.currentTime = 0
    setPlayingId(null)
    setPreviewMode('source')
  }, [state.draft.skip])

  useEffect(() => () => {
    audioRef.current?.pause()
  }, [])

  useEffect(() => {
    setPreviewCacheKey(0)
  }, [previewMode, state.result.videoUrl, state.source.previewPath])

  const updateDraft = (patch: Partial<MobileBgmState['draft']>) => {
    setState((current) => updateMobileBgmDraft(current, patch))
  }

  const toggleAudioPreview = async (item: BgmLibraryItem) => {
    const audio = audioRef.current
    if (!audio || state.draft.skip || submitting || state.taskId) return
    if (playingId === item.id) {
      audio.pause()
      audio.currentTime = 0
      setPlayingId(null)
      return
    }
    videoPreviewRef.current?.pause()
    audio.pause()
    audio.src = resolveBgmLibraryAudioUrl(item.audioUrl)
    audio.currentTime = 0
    setPlayingId(item.id)
    try {
      await audio.play()
    } catch {
      setPlayingId(null)
      toast.showError('这首背景音乐暂时无法播放')
    }
  }

  const handleVideoPlayingChange = useCallback((playing: boolean) => {
    if (!playing) return
    const audio = audioRef.current
    audio?.pause()
    if (audio) audio.currentTime = 0
    setPlayingId(null)
  }, [])

  const closeMusicPicker = () => {
    const audio = audioRef.current
    audio?.pause()
    if (audio) audio.currentTime = 0
    setPlayingId(null)
    setMusicPickerOpen(false)
  }

  const selectMusic = (item: BgmLibraryItem) => {
    updateDraft({
      useRandom: false,
      selectedId: item.id,
      selectedName: item.name,
      selectedAudioPath: item.audioUrl,
    })
  }

  const handleGenerate = async () => {
    if (submitting || state.taskId) return
    const validation = validateMobileBgmGeneration(state, selectedItem, items.length)
    if (validation) {
      toast.showInfo(validation)
      return
    }

    let readyState = prepareMobileBgmTaskState(state)
    if (!readyState.draft.useRandom && selectedItem) {
      readyState = {
        ...readyState,
        draft: {
          ...readyState.draft,
          selectedId: selectedItem.id,
          selectedName: selectedItem.name,
          selectedAudioPath: selectedItem.audioUrl,
        },
      }
    }
    const request = buildMobileBgmTaskRequest(
      project.project_name,
      readyState,
      selectedItem,
      items.length,
    )
    if (!request) {
      toast.showError('当前背景音乐设置无法提交，请重新检查')
      return
    }

    setSubmitting(true)
    setState(readyState)
    setPreviewMode('source')
    setTaskMessage('正在提交背景音乐任务')
    setTaskNextMessage('等待服务器接收')
    setTaskProgress(null)
    setTaskProgressVisible(false)

    try {
      await persistState(readyState)
      const task = await generateBgmTask(request)
      const processingState: MobileBgmState = {
        ...readyState,
        taskId: task.task_id,
        status: 'processing',
      }
      setState(processingState)
      baselineRef.current = JSON.stringify(buildMobileBgmUpdates(processingState))
      setTaskMessage('任务已提交')
      setTaskNextMessage('等待后端开始混音')
      await writeRecovery(task.task_id)
      try {
        onProjectUpdated(await getProject(project.project_name))
      } catch {
        // The task and its project state are already durable on the server.
      }
      toast.showInfo('背景音乐混音已开始，刷新页面不会取消任务。')
    } catch (error) {
      let recoveredProject: ProjectState | null = null
      try {
        const candidate = await getProject(project.project_name)
        if (readMobileBgmState(candidate).taskId) recoveredProject = candidate
      } catch {
        recoveredProject = null
      }
      if (recoveredProject) {
        applyProjectSnapshot(recoveredProject)
        const recoveredTaskId = readMobileBgmState(recoveredProject).taskId
        if (recoveredTaskId) await writeRecovery(recoveredTaskId)
        toast.showInfo('已恢复服务器接收的背景音乐任务')
      } else {
        const message = errorText(error, '创建背景音乐任务失败')
        setState((current) => ({
          ...current,
          taskId: '',
          status: 'error',
          errorMessage: message,
        }))
        baselineRef.current = '__submit_failure__'
        setTaskMessage('')
        setTaskNextMessage('')
        setSaveState('error')
        toast.showError(message)
      }
    } finally {
      setSubmitting(false)
    }
  }

  const handleExit = () => {
    if (!onExit || submitting || state.taskId || exitSaving) {
      return Promise.resolve(false)
    }
    return navigateAfterFlush(onExit)
  }

  const busy = submitting || Boolean(state.taskId)
  const resultAvailable = Boolean(state.result.videoUrl || state.result.projectVideoPath)
  const sourcePreviewUrl = state.source.previewPath
    ? resolveBgmVideoUrl(state.source.previewPath, project.project_name)
    : ''
  const resultPreviewUrl = resultAvailable
    ? resolveBgmVideoUrl(
        state.result.videoUrl || state.result.projectVideoPath,
        project.project_name,
      )
    : ''
  const activePreviewMode = previewMode
  const activePreviewUrl = activePreviewMode === 'result'
    ? appendCacheKey(
        resultPreviewUrl,
        previewCacheKey || state.result.generatedAt,
      )
    : appendCacheKey(
        sourcePreviewUrl,
        previewCacheKey || state.source.generatedAt,
      )
  const canGenerate = !busy
    && !state.draft.skip
    && state.source.hasVideo
    && items.length > 0
    && (state.draft.useRandom || Boolean(selectedItem))
  const resultReady = state.draft.skip
    ? state.source.hasVideo
    : resultAvailable && !state.resultStale && !busy
  const generatedResultReady = (
    resultAvailable
    && !state.resultStale
    && !busy
    && !state.draft.skip
  )
  const prototypePresentation = bgmPrototypePresentation({
    skip: state.draft.skip,
    sourceReady: state.source.hasVideo,
    resultAvailable,
    resultStale: state.resultStale,
    busy,
  })

  const openNextStep = () => {
    if (!resultReady || exitSaving || busy) return
    void navigateAfterFlush(() => {
      audioRef.current?.pause()
      navigate(
        `/creation?project=${encodeURIComponent(project.project_name)}&step=7&edit=7`,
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
          <h2 className="absolute inset-x-14 translate-y-px text-center text-[17px] font-semibold tracking-tight">新建口播</h2>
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

        <BgmPrototypeProgress onExit={() => void handleExit()} />

        <main className="px-4 pt-[13px]">
          <h1 className="text-[18px] font-[550] leading-7 tracking-tight">为视频添加背景音乐</h1>

          <div className="mt-0.5 [&>div]:h-12 [&>div]:min-h-0 [&>div]:items-center [&>div]:overflow-visible [&>div]:rounded-lg [&>div]:px-3 [&>div]:py-1.5 [&>div]:gap-2 [&>div>div>h3]:text-[12px] [&>div>div>h3]:font-[550] [&>div>div>p]:mt-0.5 [&>div>div>p]:truncate [&>div>div>p]:text-[10.25px] [&>div>div>p]:leading-4 [&>div>button]:h-11 [&>div>button]:min-w-[86px] [&>div>button]:rounded-full">
            <MobileWorkflowSkipCard
              title="跳过背景音乐"
              description="开启后将直接使用上一环节视频继续制作。"
              checked={state.draft.skip}
              disabled={busy}
              onChange={(checked) => updateDraft({ skip: checked })}
            />
          </div>

          <section className={`mt-1.5 flex h-[34px] items-center rounded-lg border bg-white px-3 ${
            state.source.hasVideo ? 'border-emerald-100' : 'border-slate-200'
          }`}>
            <span className={`flex h-7 w-7 items-center justify-center rounded-full ${
              state.source.hasVideo ? 'bg-emerald-50 text-emerald-600' : 'bg-slate-100 text-slate-400'
            }`}>
              <Play size={13} fill="currentColor" aria-hidden="true" />
            </span>
            <span className="ml-2 flex-1 text-[14px] font-semibold">
              {prototypePresentation.sourceTitle}
            </span>
            <span className="text-[12px] font-medium text-slate-400">{state.source.label || '请先完成上一环节'}</span>
            {state.source.hasVideo ? <Check size={15} className="ml-2 text-emerald-600" strokeWidth={2.5} aria-hidden="true" /> : null}
          </section>

          <div className="mt-2 grid h-[29px] grid-cols-2 overflow-visible rounded-lg border border-slate-300 bg-white text-[11px] font-semibold">
            <button
              type="button"
              onClick={() => setPreviewMode('source')}
              className={`relative after:absolute after:inset-x-0 after:top-1/2 after:h-11 after:-translate-y-1/2 after:content-[''] ${
                activePreviewMode === 'source' ? 'z-10 -m-px rounded-md border border-violet-500 bg-white text-slate-900' : 'rounded-l-lg text-slate-400'
              }`}
            >
              原视频
            </button>
            <button
              type="button"
              onClick={() => setPreviewMode('result')}
              aria-disabled={!resultAvailable}
              className={`relative after:absolute after:inset-x-0 after:top-1/2 after:h-11 after:-translate-y-1/2 after:content-[''] ${
                activePreviewMode === 'result'
                ? 'z-10 -m-px rounded-md border border-violet-500 bg-white text-violet-700'
                : resultAvailable ? 'rounded-r-lg text-slate-400' : 'rounded-r-lg text-slate-300'
              }`}
            >
              BGM 成片
            </button>
          </div>

          <MobileVideoPreview
            ref={videoPreviewRef}
            videoUrl={activePreviewUrl}
            mediaKey={`${project.project_name}:step6:${activePreviewMode}:${activePreviewUrl}`}
            fallbackLabel={activePreviewMode === 'result' ? '还没有 BGM 成片' : '还没有可预览的视频'}
            statusLabel={activePreviewMode === 'result' && generatedResultReady
              ? '已生成'
              : activePreviewUrl ? '源视频' : undefined}
            statusClassName={activePreviewMode === 'result' && generatedResultReady
              ? 'bg-emerald-500 text-white'
              : 'bg-slate-800/85 text-white'}
            assetName={activePreviewMode === 'result' ? 'BGM 成片' : '原视频'}
            mediaLabel={activePreviewMode === 'result' ? 'BGM 成片' : '原视频'}
            fullscreenTitle={activePreviewMode === 'result' ? 'BGM 成片预览' : '原视频预览'}
            durationHint={state.source.duration || undefined}
            canPlay={Boolean(activePreviewUrl) && !busy}
            onPlayingChange={handleVideoPlayingChange}
            onFailed={() => toast.showError('当前视频暂时无法播放')}
          />

          <button
            type="button"
            onClick={() => setMusicPickerOpen(true)}
            disabled={busy || state.draft.skip}
            className="mt-1.5 flex h-[62px] w-full items-center rounded-lg border border-violet-200 bg-white px-3 text-left disabled:border-slate-200 disabled:opacity-60"
          >
            <span className="flex h-8 w-8 items-center justify-center rounded-full bg-violet-50 text-violet-600">
              <Music size={15} aria-hidden="true" />
            </span>
            <span className="ml-2 min-w-0 flex-1">
              <span className="block text-[12px] font-medium text-slate-400">
                {state.draft.useRandom ? '背景音乐' : selectedItem || state.draft.selectedName ? '已选背景音乐' : '背景音乐'}
              </span>
              <span className="mt-0.5 block truncate text-[14px] font-semibold">
                {state.draft.useRandom
                  ? '随机选择一首'
                  : selectedItem?.name || state.draft.selectedName || '请选择背景音乐'}
              </span>
            </span>
            <span className="text-[12px] font-semibold text-violet-700">更换</span>
            <ChevronRight size={14} className="ml-1 text-violet-600" />
          </button>

          <section className="mt-1.5 h-[61px] rounded-lg border border-slate-200 bg-white px-3 pt-2.5">
            <div className="[&_label]:mb-1 [&_label]:text-[12px] [&_label]:font-medium">
              <RangeSliderField
                label="音乐音量"
                value={state.draft.volume}
                min={0}
                max={5}
                step={0.1}
                defaultValue={0.3}
                disabled={busy}
                onChange={(value) => updateDraft({ volume: value })}
                formatValue={(value) => `${Math.round(value * 100)}%`}
                showReset={false}
                showFilledTrack
                trackFillColor="#7c3aed"
                inputClassName="!h-11 -my-[19px]"
              />
            </div>
          </section>

          <div className={`mt-1.5 flex h-[25px] items-center rounded-lg px-3 ${
            generatedResultReady
              ? 'bg-emerald-50 text-emerald-800'
              : state.draft.skip && state.source.hasVideo
                ? 'bg-violet-50 text-violet-800'
              : state.resultStale
                ? 'bg-amber-50 text-amber-800'
                : 'bg-slate-100 text-slate-500'
          }`}>
            {generatedResultReady
              ? <Check size={15} strokeWidth={2.5} aria-hidden="true" />
              : state.draft.skip && state.source.hasVideo
                ? <Check size={15} strokeWidth={2.5} aria-hidden="true" />
              : busy
                ? <Loader2 size={15} className="animate-spin" aria-hidden="true" />
                : <Music size={15} aria-hidden="true" />}
            <span className="ml-2 text-[11px] font-semibold">
              {generatedResultReady
                ? `背景音乐已添加 · ${state.result.bgmName || selectedItem?.name || state.draft.selectedName || '随机音乐'} · 音量 ${Math.round(state.draft.volume * 100)}%`
                : state.draft.skip && state.source.hasVideo
                  ? '已跳过背景音乐，将继续使用源视频'
                : state.resultStale
                  ? '音乐设置已变化，需要重新生成'
                  : busy
                    ? '背景音乐正在后台处理中'
                    : '尚未生成 BGM 成片'}
            </span>
          </div>
        </main>

        <div className="fixed inset-x-0 bottom-[65px] z-30 mx-auto max-w-[430px] border-t border-slate-200 bg-white px-4 py-1">
          <div className="grid grid-cols-[0.88fr_1.12fr] gap-3">
            <button
              type="button"
              onClick={() => {
                void invokeMobileRealUiAction(prototypePresentation.primaryAction, {
                  generate: () => handleGenerate(),
                })
              }}
              disabled={state.draft.skip || !canGenerate}
              className="h-11 rounded-lg border border-violet-200 bg-white text-[14px] font-semibold text-violet-700 disabled:opacity-60"
            >
              {state.draft.skip && saveState === 'saving'
                ? '保存跳过中…'
                : prototypePresentation.primaryLabel}
            </button>
            <button
              type="button"
              onClick={openNextStep}
              disabled={!resultReady || exitSaving || busy}
              className="h-11 rounded-lg bg-violet-600 text-[14px] font-semibold text-white disabled:bg-violet-300"
            >
              下一步：封面设置
            </button>
          </div>
        </div>

        {musicPickerOpen ? (
          <div className="fixed inset-0 z-[120] flex items-end bg-slate-950/40" onClick={closeMusicPicker}>
            <section className="mx-auto max-h-[76dvh] w-full max-w-[430px] overflow-y-auto rounded-t-3xl bg-white px-4 pb-5 pt-3" onClick={(event) => event.stopPropagation()}>
              <div className="mx-auto h-1 w-10 rounded-full bg-slate-200" />
              <div className="mt-4 flex items-center justify-between">
                <h3 className="text-base font-semibold">选择背景音乐</h3>
                <button type="button" onClick={closeMusicPicker} className="h-11 px-2 text-sm font-semibold text-violet-700">完成</button>
              </div>

              <button
                type="button"
                role="switch"
                aria-checked={state.draft.useRandom}
                onClick={() => updateDraft({ useRandom: !state.draft.useRandom })}
                className={`flex min-h-[58px] w-full items-center rounded-xl border px-3 text-left ${
                  state.draft.useRandom
                    ? 'border-violet-300 bg-violet-50'
                    : 'border-slate-200 bg-white'
                }`}
              >
                <Shuffle size={17} className="mr-3 text-violet-600" aria-hidden="true" />
                <span className="flex-1 text-[12px] font-semibold text-slate-800">随机选择一首</span>
                <span className={`relative h-7 w-12 rounded-full ${state.draft.useRandom ? 'bg-violet-600' : 'bg-slate-300'}`}>
                  <span className={`absolute top-1 h-5 w-5 rounded-full bg-white shadow transition-transform ${state.draft.useRandom ? 'translate-x-6' : 'translate-x-1'}`} />
                </span>
              </button>

              <label className="relative mt-3 block">
                <span className="sr-only">搜索背景音乐</span>
                <Search size={17} className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-slate-400" aria-hidden="true" />
                <input
                  type="search"
                  value={query}
                  onChange={(event) => setQuery(event.target.value)}
                  placeholder="搜索音乐名称或描述"
                  className="h-11 w-full rounded-lg border border-slate-200 bg-white pl-10 pr-3 text-[13px] font-medium outline-none focus:border-violet-500 focus:ring-2 focus:ring-violet-500/20"
                />
              </label>

              <div className="mt-3">
                {libraryLoading ? (
                  <LibrarySkeleton />
                ) : libraryError ? (
                  <LibraryError message={libraryError} onRetry={() => void loadLibrary()} />
                ) : visibleItems.length ? (
                  <div className="overflow-hidden rounded-xl border border-slate-200">
                    {visibleItems.map((item) => (
                      <MusicRow
                        key={item.id}
                        item={item}
                        selected={!state.draft.useRandom && selectedItem?.id === item.id}
                        playing={playingId === item.id}
                        onPlay={() => void toggleAudioPreview(item)}
                        onSelect={() => selectMusic(item)}
                      />
                    ))}
                  </div>
                ) : (
                  <div className="rounded-xl border border-dashed border-slate-300 px-4 py-8 text-center">
                    <Music size={24} className="mx-auto text-slate-300" aria-hidden="true" />
                    <p className="mt-2 text-[12px] font-semibold text-slate-700">
                      {normalizedQuery ? '没有匹配的背景音乐' : '还没有背景音乐'}
                    </p>
                    <Link
                      to={bgmOnboardingUrl}
                      className="mt-3 inline-flex min-h-11 items-center justify-center rounded-xl bg-violet-600 px-5 text-[13px] font-semibold text-white active:bg-violet-700"
                    >
                      添加背景音乐
                    </Link>
                  </div>
                )}
              </div>
            </section>
          </div>
        ) : null}

        <audio
          ref={audioRef}
          className="hidden"
          preload="none"
          onEnded={() => setPlayingId(null)}
          onError={() => setPlayingId(null)}
        />
        {busy ? (
          <BusyOverlay
            title={submitting ? '正在提交背景音乐任务' : '正在合成背景音乐'}
            detail="任务在后台运行，关闭或刷新页面不会取消。"
            message={taskMessage}
            nextMessage={taskNextMessage}
            progress={taskProgress}
            progressVisible={!submitting && taskProgressVisible}
            variant="bar"
            className="fixed inset-0 z-[105]"
          />
        ) : null}
      </div>

    </>
  )
}

function BgmPrototypeProgress({ onExit }: { onExit: () => void }) {
  return (
    <section className="mx-4 h-[68px] rounded-b-lg border-x border-b border-slate-200 bg-white px-3 pt-2.5">
      <div className="grid grid-cols-[1fr_auto_1fr] items-center text-[11px] font-medium">
        <span className="text-slate-500">第 6/8 步</span>
        <span className="text-[14px] font-semibold text-slate-900">背景音乐</span>
        <span className="justify-self-end text-slate-400">下一步：封面设置</span>
      </div>
      <div className="mt-3 flex items-center gap-3">
        <div className="h-1 flex-1 overflow-hidden rounded-full bg-slate-100"><div className="h-full w-3/4 rounded-full bg-violet-600" /></div>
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

function SaveStatus({
  state,
  onRetry,
}: {
  state: SaveState
  onRetry: () => void
}) {
  if (state === 'saving') {
    return (
      <span className="inline-flex min-h-11 items-center gap-1.5 text-xs font-semibold text-slate-400" role="status">
        <Loader2 size={14} className="animate-spin motion-reduce:animate-none" aria-hidden="true" />
        保存中
      </span>
    )
  }
  if (state === 'saved') {
    return <span className="inline-flex min-h-11 items-center text-xs font-semibold text-emerald-700">已保存</span>
  }
  if (state === 'error') {
    return (
      <button
        type="button"
        onClick={onRetry}
        className="inline-flex min-h-11 items-center gap-1 rounded-xl px-2 text-xs font-semibold text-rose-600 transition active:bg-rose-50 focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-rose-100"
      >
        <RefreshCw size={14} aria-hidden="true" />
        重试保存
      </button>
    )
  }
  return <span className="inline-flex min-h-11 items-center text-xs font-semibold text-slate-400">自动保存</span>
}

function PreviewTab({
  active,
  label,
  onClick,
}: {
  active: boolean
  label: string
  onClick: () => void
}) {
  return (
    <button
      type="button"
      role="tab"
      aria-selected={active}
      onClick={onClick}
      className={`min-h-11 rounded-lg px-3 text-sm font-semibold transition focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-violet-500 focus-visible:ring-offset-2 ${
        active ? 'bg-white text-violet-700 shadow-sm' : 'text-slate-500'
      }`}
    >
      {label}
    </button>
  )
}

function MusicRow({
  item,
  selected,
  playing,
  onPlay,
  onSelect,
}: {
  item: BgmLibraryItem
  selected: boolean
  playing: boolean
  onPlay: () => void
  onSelect: () => void
}) {
  return (
    <div className={`flex min-h-[82px] items-center gap-2 border-b border-slate-100 px-2 py-3 last:border-b-0 ${
      selected ? 'bg-violet-50/70' : ''
    }`}>
      <button
        type="button"
        onClick={onPlay}
        className={`flex h-11 w-11 shrink-0 items-center justify-center rounded-full transition active:scale-95 focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-violet-100 ${
          playing
            ? 'bg-violet-600 text-white'
            : selected
              ? 'bg-violet-100 text-violet-700'
              : 'bg-slate-100 text-slate-600'
        }`}
        aria-label={playing ? `暂停试听${item.name}` : `试听${item.name}`}
      >
        {playing ? <Pause size={17} aria-hidden="true" /> : <Play size={17} className="translate-x-px" aria-hidden="true" />}
      </button>
      <button
        type="button"
        onClick={onSelect}
        aria-pressed={selected}
        className="flex min-h-11 min-w-0 flex-1 items-center gap-3 rounded-xl px-2 text-left transition active:bg-slate-100 focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-violet-100"
      >
        <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-slate-100 text-slate-400">
          <Volume2 size={18} aria-hidden="true" />
        </span>
        <span className="min-w-0 flex-1">
          <span className="block truncate text-sm font-semibold text-slate-900">{item.name}</span>
          <span className="mt-0.5 block truncate text-xs font-medium text-slate-500">
            {item.description || item.sourceAudioFilename || '背景音乐'}
          </span>
        </span>
        <span className={`flex h-7 w-7 shrink-0 items-center justify-center rounded-full border-2 ${
          selected ? 'border-violet-600 bg-violet-600 text-white' : 'border-slate-300 text-transparent'
        }`}>
          <Check size={14} aria-hidden="true" />
        </span>
      </button>
    </div>
  )
}

function LibrarySkeleton() {
  return (
    <div className="border-y border-slate-200" role="status" aria-label="正在加载背景音乐">
      {[0, 1, 2].map((index) => (
        <div key={index} className="flex min-h-[82px] items-center gap-3 border-b border-slate-100 px-2 py-3 last:border-b-0">
          <div className="h-11 w-11 animate-pulse rounded-full bg-slate-200" />
          <div className="h-10 w-10 animate-pulse rounded-xl bg-slate-100" />
          <div className="flex-1 space-y-2">
            <div className="h-4 w-2/5 animate-pulse rounded bg-slate-200" />
            <div className="h-3 w-3/4 animate-pulse rounded bg-slate-100" />
          </div>
        </div>
      ))}
    </div>
  )
}

function LibraryError({
  message,
  onRetry,
}: {
  message: string
  onRetry: () => void
}) {
  return (
    <div className="border-y border-rose-100 bg-rose-50/60 py-7 text-center" role="alert">
      <AlertCircle size={24} className="mx-auto text-rose-500" aria-hidden="true" />
      <p className="mx-auto mt-2 max-w-sm px-4 text-xs font-semibold leading-5 text-rose-700">{message}</p>
      <button
        type="button"
        onClick={onRetry}
        className="mt-3 inline-flex min-h-11 items-center gap-2 rounded-xl border border-rose-200 bg-white px-4 text-sm font-semibold text-rose-700 transition active:bg-rose-50 focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-rose-100"
      >
        <RefreshCw size={16} aria-hidden="true" />
        重新加载
      </button>
    </div>
  )
}

function appendCacheKey(url: string, value: number | null) {
  if (!url || !value) return url
  return `${url}${url.includes('?') ? '&' : '?'}t=${encodeURIComponent(String(value))}`
}
