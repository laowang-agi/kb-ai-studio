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
  MoreHorizontal,
  Pause,
  Play,
  Plus,
  RefreshCw,
  Search,
  UsersRound,
  Video,
} from 'lucide-react'
import { Link, useLocation, useNavigate } from 'react-router-dom'

import { getMe } from '../../api/auth'
import { ApiResponseError } from '../../api/client'
import {
  listDigitalHumans,
  resolveDigitalHumanThumbnailUrl,
  type DigitalHumanItem,
} from '../../api/digitalHuman'
import {
  getProject,
  updateProjectStep,
  type ProjectState,
} from '../../api/project'
import { resolveAudioUrl } from '../../api/tts'
import { getProjectActiveTask, type TaskResult } from '../../api/tasks'
import {
  generateMetahumanVideoTask,
  resolveGeneratedVideoUrl,
  type MetahumanCutTempo,
} from '../../api/videoGeneration'
import {
  listVideoGroups,
  resolveVideoGroupThumbnailUrl,
  type VideoGroupItem,
} from '../../api/videoGroup'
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
import MobileCreationMoreMenu from '../components/MobileCreationMoreMenu'
import useMobileAsyncNavigationGuard from '../components/MobileAsyncNavigationGuard'
import {
  applyMobileAvatarDraftPatch,
  buildMobileAvatarOnboardingHref,
  buildMobileAvatarGenerateRequest,
  buildMobileAvatarVideoStepPayload,
  findSelectedDigitalHuman,
  findSelectedVideoGroup,
  getMobileAvatarAssetAvailabilityLabel,
  getMobileAvatarAudioSource,
  isActiveMobileStep3Task,
  parseMobileAvatarDuration,
  reconcileMobileAvatarVideoSource,
  resolveMobileAvatarRecoveryTaskId,
  restoreMobileAvatarVideoState,
  type MobileAvatarPasteMethod,
  type MobileAvatarVideoMode,
  type MobileAvatarVideoState,
} from '../mobileCreationAvatarVideoModel'
import {
  getMobileMediaResultPresentation,
} from './mobileCreationMediaPresentation'
import MobileVideoPreview from '../components/MobileVideoPreview'

const STEP_KEY = 'step3_metahuman'
const SAVE_DEBOUNCE_MS = 800
const ACTIVE_TASK_STATUSES = new Set(['pending', 'queued', 'running', 'processing', 'paused'])

const CUT_TEMPOS: Array<{
  value: MetahumanCutTempo
  label: string
  detail: string
}> = [
  { value: 'fast_sales', label: '快切', detail: '1.2–4 秒' },
  { value: 'knowledge', label: '均衡', detail: '1.5–6 秒' },
  { value: 'story', label: '叙事', detail: '2–8 秒' },
  { value: 'news', label: '稳重', detail: '2.5–10 秒' },
]

const BATCH_SIZE_OPTIONS = [4, 8, 12, 16, 24, 32]

const PASTE_METHODS: Array<{
  value: MobileAvatarPasteMethod
  label: string
}> = [
  { value: 'direct', label: '直接贴回' },
  { value: 'seamless', label: '无缝融合' },
  { value: 'mask', label: '遮罩贴回' },
  { value: 'mask_nose', label: '鼻部遮罩' },
]

type MetahumanTaskResult = {
  video_url: string
  duration?: number | string | null
  asset_name?: string | null
  mode?: MobileAvatarVideoMode | null
  project_video_path?: string | null
}

export type MobileCreationAvatarVideoProps = {
  project: ProjectState
  onProjectUpdated: (project: ProjectState) => void
  onExit?: () => void
}

type SaveState = 'idle' | 'saving' | 'saved' | 'error'

function errorMessage(error: unknown, fallback: string) {
  return error instanceof Error && error.message.trim() ? error.message : fallback
}

function isSensitiveConsentError(error: unknown) {
  return error instanceof ApiResponseError
    && error.status === 428
    && error.code === 'sensitive_consent_required'
}

function isMetahumanWriteConflict(error: unknown) {
  return error instanceof ApiResponseError
    && error.status === 409
    && ['metahuman_task_active', 'metahuman_generation_conflict'].includes(error.code)
}

export default function MobileCreationAvatarVideo({
  project,
  onProjectUpdated,
  onExit,
}: MobileCreationAvatarVideoProps) {
  const navigate = useNavigate()
  const location = useLocation()
  const [moreMenuOpen, setMoreMenuOpen] = useState(false)
  const { showError, showInfo, showSuccess } = useToast()
  const [draft, setDraft] = useState<MobileAvatarVideoState>(() => restoreMobileAvatarVideoState(project))
  const [singleItems, setSingleItems] = useState<DigitalHumanItem[]>([])
  const [groupItems, setGroupItems] = useState<VideoGroupItem[]>([])
  const [assetsLoading, setAssetsLoading] = useState(true)
  const [assetsError, setAssetsError] = useState('')
  const [query, setQuery] = useState('')
  const [basicOpen, setBasicOpen] = useState(false)
  const [advancedOpen, setAdvancedOpen] = useState(false)
  const [assetPickerOpen, setAssetPickerOpen] = useState(false)
  const [submitting, setSubmitting] = useState(false)
  const [taskMessage, setTaskMessage] = useState('')
  const [taskNextMessage, setTaskNextMessage] = useState('')
  const [taskProgress, setTaskProgress] = useState<number | null>(null)
  const [taskProgressVisible, setTaskProgressVisible] = useState(false)
  const [saveState, setSaveState] = useState<SaveState>('idle')
  const [userId, setUserId] = useState(project.user_id?.trim() || '')
  const [videoFailed, setVideoFailed] = useState(false)
  const [videoCacheKey, setVideoCacheKey] = useState(0)
  const [audioPlaying, setAudioPlaying] = useState(false)
  const audioPreviewRef = useRef<HTMLAudioElement | null>(null)
  const baselineRef = useRef('')
  const restoredProjectRef = useRef('')
  const autosaveTimerRef = useRef<number | null>(null)
  const pendingSaveRef = useRef<Promise<ProjectState> | null>(null)
  const generationTaskIdRef = useRef(String(project.steps?.[STEP_KEY]?.task_id || '').trim())
  const missingTaskRecoveryInFlightRef = useRef(false)

  const source = useMemo(() => getMobileAvatarAudioSource(project), [project])
  const serializedDraft = useMemo(
    () => JSON.stringify(buildMobileAvatarVideoStepPayload(draft)),
    [draft],
  )

  const applyProjectSnapshot = useCallback((nextProject: ProjectState) => {
    const restored = restoreMobileAvatarVideoState(nextProject)
    generationTaskIdRef.current = String(nextProject.steps?.[STEP_KEY]?.task_id || '').trim()
    setDraft(restored)
    baselineRef.current = restored.needsNormalization
      ? '__normalize__'
      : JSON.stringify(buildMobileAvatarVideoStepPayload(restored))
    restoredProjectRef.current = nextProject.project_name
    setSaveState(restored.needsNormalization ? 'saving' : 'saved')
    setVideoFailed(false)
    onProjectUpdated(nextProject)
  }, [onProjectUpdated])

  useEffect(() => {
    const restored = restoreMobileAvatarVideoState(project)
    generationTaskIdRef.current = String(project.steps?.[STEP_KEY]?.task_id || '').trim()
    setDraft(restored)
    baselineRef.current = restored.needsNormalization
      ? '__normalize__'
      : JSON.stringify(buildMobileAvatarVideoStepPayload(restored))
    restoredProjectRef.current = project.project_name
    setTaskMessage(restored.taskId ? '正在恢复后台口播任务' : '')
    setTaskNextMessage(restored.taskId ? '查询服务器任务状态' : '')
    setTaskProgress(null)
    setTaskProgressVisible(false)
    setSaveState(restored.needsNormalization ? 'saving' : 'idle')
    setVideoFailed(false)
    setAudioPlaying(false)
    setBasicOpen(false)
    setAdvancedOpen(false)
    setQuery('')
  }, [project.project_name]) // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    if (restoredProjectRef.current !== project.project_name) return
    setDraft((current) => reconcileMobileAvatarVideoSource(current, source))
  }, [project.project_name, source.backendPath, source.generatedAt]) // eslint-disable-line react-hooks/exhaustive-deps

  const loadAssets = useCallback(async () => {
    setAssetsLoading(true)
    setAssetsError('')
    const [singlesResult, groupsResult] = await Promise.allSettled([
      listDigitalHumans(),
      listVideoGroups(),
    ])
    const nextSingles = singlesResult.status === 'fulfilled' ? singlesResult.value : []
    const nextGroups = groupsResult.status === 'fulfilled' ? groupsResult.value : []
    setSingleItems(nextSingles)
    setGroupItems(nextGroups)
    const failures = [
      singlesResult.status === 'rejected'
        ? errorMessage(singlesResult.reason, '单镜头数字分身加载失败')
        : '',
      groupsResult.status === 'rejected'
        ? errorMessage(groupsResult.reason, '多机位分身加载失败')
        : '',
    ].filter(Boolean)
    setAssetsError(failures.join('；'))
    setAssetsLoading(false)
  }, [])

  useEffect(() => {
    void loadAssets()
  }, [loadAssets])

  useEffect(() => {
    if (!singleItems.length || !draft.selectedSingleId) return
    const selected = singleItems.find((item) => item.id === draft.selectedSingleId)
    if (selected && selected.name !== draft.selectedSingleName) {
      setDraft((current) => ({ ...current, selectedSingleName: selected.name }))
    }
  }, [draft.selectedSingleId, draft.selectedSingleName, singleItems])

  useEffect(() => {
    if (!groupItems.length || draft.selectedGroupId || !draft.selectedGroupName) return
    const selected = groupItems.find((item) => item.name === draft.selectedGroupName)
    if (selected) {
      setDraft((current) => ({ ...current, selectedGroupId: selected.id }))
    }
  }, [draft.selectedGroupId, draft.selectedGroupName, groupItems])

  useEffect(() => {
    let cancelled = false
    void getMe()
      .then((response) => {
        if (cancelled || !response.authenticated || !response.user) return
        setUserId(response.user.user_id || response.user.id)
      })
      .catch(() => {
        // Recovery persistence is best effort; the protected page can continue.
      })
    return () => {
      cancelled = true
    }
  }, [])

  useEffect(() => {
    if (!userId) return
    const recovery = read(userId, 'creation')
    const restored = restoreMobileAvatarVideoState(project)
    const recoveredTaskId = resolveMobileAvatarRecoveryTaskId(project, restored, recovery)
    if (recoveredTaskId && !draft.taskId) {
      generationTaskIdRef.current = recoveredTaskId
      setDraft((current) => ({ ...current, taskId: recoveredTaskId, errorMessage: '' }))
      setTaskMessage('正在恢复后台口播任务')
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

  const persistPayload = useCallback((
    payload: Record<string, unknown>,
    options?: { toastOnSuccess?: boolean },
  ): Promise<ProjectState> => {
    if (autosaveTimerRef.current !== null) {
      window.clearTimeout(autosaveTimerRef.current)
      autosaveTimerRef.current = null
    }
    setSaveState('saving')
    const previousSave = pendingSaveRef.current
    const operation = (async () => {
      if (previousSave) {
        try {
          await previousSave
        } catch {
          // A newer snapshot should still be allowed to replace a failed save.
        }
      }
      let updated: ProjectState
      try {
        updated = await updateProjectStep(project.project_name, {
          step_key: STEP_KEY,
          updates: {
            ...payload,
            expected_task_id: generationTaskIdRef.current,
          },
        }, { silentError: true })
      } catch (error) {
        if (!isMetahumanWriteConflict(error)) throw error
        const refreshed = await getProject(project.project_name)
        applyProjectSnapshot(refreshed)
        return refreshed
      }
      baselineRef.current = JSON.stringify(payload)
      setSaveState('saved')
      onProjectUpdated(updated)
      if (options?.toastOnSuccess) showSuccess('口播设置已保存')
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
  }, [onProjectUpdated, project.project_name, showSuccess])

  const shouldFlushBeforeNavigation = (
    pendingSaveRef.current !== null
    || (
      !submitting
      && !draft.taskId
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
        !submitting
        && !draft.taskId
        && baselineRef.current !== JSON.stringify(
          buildMobileAvatarVideoStepPayload(draft),
        )
      ) {
        await persistPayload(buildMobileAvatarVideoStepPayload(draft))
      }
    },
    onFlushError: (error) => {
      setSaveState('error')
      showError(errorMessage(error, '保存口播设置失败，请重试后再返回'))
    },
  })

  useEffect(() => {
    if (
      restoredProjectRef.current !== project.project_name
      || submitting
      || draft.taskId
    ) return
    if (!baselineRef.current) {
      baselineRef.current = serializedDraft
      return
    }
    if (baselineRef.current === serializedDraft) return

    setSaveState('saving')
    const payload = buildMobileAvatarVideoStepPayload(draft)
    const timer = window.setTimeout(() => {
      if (autosaveTimerRef.current === timer) autosaveTimerRef.current = null
      void persistPayload(payload).catch(() => {
        setSaveState('error')
      })
    }, SAVE_DEBOUNCE_MS)
    autosaveTimerRef.current = timer
    return () => {
      window.clearTimeout(timer)
      if (autosaveTimerRef.current === timer) autosaveTimerRef.current = null
    }
  }, [
    draft,
    draft.taskId,
    persistPayload,
    project.project_name,
    serializedDraft,
    submitting,
  ])

  const selectedSingle = useMemo(
    () => findSelectedDigitalHuman(singleItems, draft),
    [draft, singleItems],
  )
  const selectedGroup = useMemo(
    () => findSelectedVideoGroup(groupItems, draft),
    [draft, groupItems],
  )
  const selectedAsset = draft.mode === 'single' ? selectedSingle : selectedGroup
  const selectedAssetThumbnail = draft.mode === 'single' && selectedSingle
    ? resolveDigitalHumanThumbnailUrl(selectedSingle.id)
    : selectedGroup
      ? resolveVideoGroupThumbnailUrl(selectedGroup.videos[0]?.thumbnail_url || null)
      : ''
  const normalizedQuery = query.trim().toLocaleLowerCase()
  const visibleSingles = useMemo(
    () => singleItems.filter((item) => (
      !normalizedQuery
      || [item.name, item.description, item.original_filename]
        .filter((value): value is string => typeof value === 'string')
        .some((value) => value.toLocaleLowerCase().includes(normalizedQuery))
    )),
    [normalizedQuery, singleItems],
  )
  const visibleGroups = useMemo(
    () => groupItems.filter((item) => (
      !normalizedQuery || item.name.toLocaleLowerCase().includes(normalizedQuery)
    )),
    [groupItems, normalizedQuery],
  )

  const recoverMissingTask = useCallback(async (missingTaskId: string) => {
    if (missingTaskRecoveryInFlightRef.current) return
    missingTaskRecoveryInFlightRef.current = true
    try {
      let activeTask: TaskResult<unknown> | null = null
      try {
        activeTask = await getProjectActiveTask(project.project_name, { silentError: true })
      } catch (error) {
        if (!(error instanceof ApiResponseError && error.status === 404)) return
      }
      if (
        isActiveMobileStep3Task(activeTask)
        && String(activeTask.task_id || '') !== missingTaskId
      ) {
        generationTaskIdRef.current = activeTask.task_id
        setDraft((current) => ({ ...current, taskId: activeTask.task_id, errorMessage: '' }))
        setTaskMessage(activeTask.message || '正在恢复新的口播生成任务')
        setTaskNextMessage(activeTask.next_message || '查询服务器任务状态')
        setTaskProgress(typeof activeTask.progress === 'number' ? activeTask.progress : null)
        setTaskProgressVisible(Boolean(activeTask.progress_visible))
        await writeRecovery(activeTask.task_id)
        return
      }

      let refreshed = await getProject(project.project_name)
      const refreshedStep = refreshed.steps?.[STEP_KEY] ?? { completed: false }
      if (
        String(refreshedStep.status || '').trim().toLowerCase() === 'processing'
        && String(refreshedStep.task_id || '').trim() === missingTaskId
      ) {
        refreshed = await updateProjectStep(project.project_name, {
          step_key: STEP_KEY,
          updates: {
            completed: false,
            status: 'error',
            task_id: missingTaskId,
            expected_task_id: missingTaskId,
            error_message: '口播任务记录已结束，可重新生成。',
          },
        }, { silentError: true })
      }
      clearOwnRecovery()
      applyProjectSnapshot(refreshed)
    } catch {
      // A transient project lookup failure must not be mistaken for task loss;
      // normal polling will retry until the server is reachable again.
    } finally {
      missingTaskRecoveryInFlightRef.current = false
    }
  }, [applyProjectSnapshot, clearOwnRecovery, project.project_name, writeRecovery])

  useTaskPolling<MetahumanTaskResult>({
    taskId: draft.taskId,
    intervalMs: 1800,
    onTask: async (task) => {
      if (ACTIVE_TASK_STATUSES.has(task.status)) {
        setTaskMessage(task.message || '后台正在生成口播视频')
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

      if (task.status === 'completed') {
        generationTaskIdRef.current = task.task_id
        let refreshed: ProjectState | null = null
        try {
          refreshed = await getProject(project.project_name)
        } catch {
          refreshed = null
        }
        if (refreshed) {
          applyProjectSnapshot(refreshed)
        } else if (task.result?.video_url) {
          setDraft((current) => ({
            ...current,
            taskId: '',
            generatedVideoUrl: task.result?.video_url || '',
            projectVideoPath: task.result?.project_video_path || '',
            generatedDuration: parseMobileAvatarDuration(task.result?.duration),
            generatedAt: Date.now(),
            generatedAssetName: task.result?.asset_name || selectedAsset?.name || '',
            generatedStale: false,
            errorMessage: '',
            needsNormalization: false,
          }))
          setSaveState('saved')
        } else {
          setDraft((current) => ({ ...current, taskId: '', errorMessage: '任务完成但未返回可用视频' }))
          setSaveState('error')
          showError('口播任务完成，但没有返回可用视频')
          return
        }
        showSuccess('口播视频生成完成')
        return
      }

      const failureMessage = task.error || '口播视频生成失败'
      generationTaskIdRef.current = task.task_id
      let refreshed: ProjectState | null = null
      try {
        refreshed = await getProject(project.project_name)
      } catch {
        refreshed = null
      }
      if (refreshed) {
        applyProjectSnapshot(refreshed)
      } else {
        setDraft((current) => ({
          ...current,
          taskId: '',
          errorMessage: failureMessage,
        }))
        setSaveState('error')
      }
      showError(failureMessage)
    },
    onPollError: (pollError) => {
      if (pollError instanceof ApiResponseError && pollError.status === 404 && draft.taskId) {
        void recoverMissingTask(draft.taskId)
      }
    },
    onNoticeablePollError: (pollError) => {
      showError(`口播任务状态查询暂时失败，系统仍会继续重试${formatTaskPollErrorDetail(pollError)}`)
    },
  })

  const updateDraft = (patch: Partial<MobileAvatarVideoState>) => {
    setDraft((current) => applyMobileAvatarDraftPatch(current, patch))
  }

  const handleGenerate = async () => {
    if (submitting || draft.taskId) return
    if (!source.available) {
      showInfo('请先在第二步生成 TTS 配音')
      return
    }
    const request = buildMobileAvatarGenerateRequest(
      project.project_name,
      draft,
      selectedSingle,
      selectedGroup,
    )
    if (!request) {
      showError(draft.mode === 'single' ? '请选择可用的单镜头数字分身' : '请选择可用的多机位分身组')
      return
    }

    const selectedName = draft.mode === 'single'
      ? selectedSingle?.name || ''
      : selectedGroup?.name || ''
    const readyDraft: MobileAvatarVideoState = {
      ...draft,
      selectedSingleName: draft.mode === 'single' ? selectedName : draft.selectedSingleName,
      selectedGroupId: draft.mode === 'multi' ? selectedGroup?.id || '' : draft.selectedGroupId,
      selectedGroupName: draft.mode === 'multi' ? selectedName : draft.selectedGroupName,
      errorMessage: '',
      sourceAudioPath: source.backendPath,
      sourceGeneratedAt: source.generatedAt,
      generatedVideoUrl: '',
      projectVideoPath: '',
      generatedDuration: null,
      generatedAt: null,
      generatedAssetName: '',
      generatedStale: false,
      needsNormalization: false,
    }
    setSubmitting(true)
    setTaskMessage('正在提交口播生成任务')
    setTaskNextMessage('等待服务器接收')
    setTaskProgress(null)
    setTaskProgressVisible(false)

    try {
      await persistPayload(buildMobileAvatarVideoStepPayload(readyDraft))
      const task = await generateMetahumanVideoTask(request)
      generationTaskIdRef.current = task.task_id
      const processingDraft: MobileAvatarVideoState = {
        ...readyDraft,
        taskId: task.task_id,
        generatedVideoUrl: '',
        projectVideoPath: '',
        generatedDuration: null,
        generatedAt: null,
        generatedAssetName: '',
        generatedStale: false,
      }
      setDraft(processingDraft)
      baselineRef.current = JSON.stringify(buildMobileAvatarVideoStepPayload(processingDraft))
      setTaskMessage('任务已提交')
      setTaskNextMessage('等待后端开始处理')
      await writeRecovery(task.task_id)
      try {
        const processingProject = await getProject(project.project_name)
        onProjectUpdated(processingProject)
      } catch {
        // The task and server-side project state are already durable.
      }
      showInfo('口播生成已开始，离开或刷新页面不会取消任务。')
    } catch (error) {
      let recoveredProject: ProjectState | null = null
      if (!isSensitiveConsentError(error)) {
        try {
          const candidate = await getProject(project.project_name)
          const candidateState = restoreMobileAvatarVideoState(candidate)
          if (candidateState.taskId) recoveredProject = candidate
        } catch {
          recoveredProject = null
        }
      }
      if (recoveredProject) {
        applyProjectSnapshot(recoveredProject)
        const recoveredTaskId = restoreMobileAvatarVideoState(recoveredProject).taskId
        if (recoveredTaskId) await writeRecovery(recoveredTaskId)
        showInfo('已恢复服务器接收的口播任务')
      } else if (!isSensitiveConsentError(error)) {
        setTaskMessage('')
        setTaskNextMessage('')
        setSaveState('error')
        showError(errorMessage(error, '创建口播生成任务失败'))
      }
    } finally {
      setSubmitting(false)
    }
  }

  const handleExit = useCallback(() => {
    if (!onExit || exiting) return
    void navigateAfterFlush(onExit)
  }, [
    exiting,
    navigateAfterFlush,
    onExit,
  ])

  const busy = submitting || Boolean(draft.taskId)
  const audioPreviewUrl = source.previewPath
    ? appendCacheKey(resolveAudioUrl(source.previewPath), source.generatedAt)
    : ''
  const generatedPreviewUrl = draft.generatedVideoUrl
    ? appendCacheKey(resolveGeneratedVideoUrl(draft.generatedVideoUrl), videoCacheKey || draft.generatedAt)
    : ''
  const canGenerate = source.available && Boolean(selectedAsset) && !busy
  const resultPresentation = getMobileMediaResultPresentation({
    hasResult: Boolean(generatedPreviewUrl),
    stale: draft.generatedStale,
    busy,
    failed: videoFailed || Boolean(draft.errorMessage && !generatedPreviewUrl),
  })
  const resultReady = resultPresentation.canContinue
  const resultToneClass = {
    neutral: 'bg-slate-700/80 text-white',
    success: 'bg-emerald-500/95 text-white',
    warning: 'bg-amber-500/95 text-white',
    danger: 'bg-rose-500/95 text-white',
    progress: 'bg-violet-600/95 text-white',
  }[resultPresentation.tone]
  const selectedAssetDetail = draft.mode === 'single' && selectedSingle
    ? [
      selectedSingle.resolution || '',
      selectedSingle.duration ? formatDuration(selectedSingle.duration) : '',
    ].filter(Boolean).join(' · ')
    : selectedGroup
      ? [
        `${selectedGroup.video_count} 个机位`,
        selectedGroup.total_duration ? formatDuration(selectedGroup.total_duration) : '',
      ].filter(Boolean).join(' · ')
      : (draft.mode === 'single' ? draft.selectedSingleName : draft.selectedGroupName)
        ? getMobileAvatarAssetAvailabilityLabel({
          loading: assetsLoading,
          hasError: Boolean(assetsError),
        })
        : '尚未选择'
  const selectedAssetDisplayName = selectedAsset?.name
    || (draft.mode === 'single' ? draft.selectedSingleName : draft.selectedGroupName)
  const sourceDetail = [
    source.voiceName,
    source.duration ? formatDuration(source.duration) : '',
  ].filter(Boolean).join(' · ')

  useEffect(() => {
    setAudioPlaying(false)
    const audio = audioPreviewRef.current
    if (audio) {
      audio.pause()
      audio.currentTime = 0
    }
  }, [audioPreviewUrl])

  useEffect(() => {
    setVideoFailed(false)
  }, [generatedPreviewUrl])

  const toggleAudioPreview = async () => {
    const audio = audioPreviewRef.current
    if (!audio || !audioPreviewUrl) return
    if (!audio.paused) {
      audio.pause()
      return
    }
    if (audio.ended || (audio.duration > 0 && audio.currentTime >= audio.duration)) {
      audio.currentTime = 0
    }
    await audio.play().catch(() => setAudioPlaying(false))
  }

  const handleGeneratedVideoDuration = useCallback((duration: number) => {
    setDraft((current) => (
      current.generatedDuration == null
        ? { ...current, generatedDuration: duration }
        : current
    ))
  }, [])

  const openNextStep = () => {
    if (!resultReady || exiting) return
    void navigateAfterFlush(() => {
      navigate(
        `/creation?project=${encodeURIComponent(project.project_name)}&step=4&edit=4`,
      )
    })
  }

  return (
    <>
      <audio
        ref={audioPreviewRef}
        src={audioPreviewUrl || undefined}
        preload="metadata"
        onPlay={() => setAudioPlaying(true)}
        onPause={() => setAudioPlaying(false)}
        onEnded={() => setAudioPlaying(false)}
      />
      <div className="relative mx-auto min-h-[calc(100dvh-65px)] w-full max-w-[430px] bg-slate-50 pb-[146px] text-slate-950">
        <header className="relative flex h-14 items-center justify-between border-b border-slate-100 bg-white px-2">
          <button
            type="button"
            onClick={() => void handleExit()}
            className="flex h-11 w-11 translate-y-[6px] items-center justify-center text-slate-700"
            aria-label="返回全部步骤"
          >
            <ChevronLeft size={24} strokeWidth={2.15} aria-hidden="true" />
          </button>
          <h2 className="absolute inset-x-14 translate-y-[3px] text-center text-[17px] font-semibold tracking-tight">新建口播</h2>
          <button
            type="button"
            onClick={() => setMoreMenuOpen(true)}
            className="flex h-11 w-11 translate-y-[6px] items-center justify-center text-slate-700"
            aria-label="更多操作"
          >
            <MoreHorizontal size={22} aria-hidden="true" />
          </button>
        </header>
        <MobileCreationMoreMenu
          open={moreMenuOpen}
          onClose={() => setMoreMenuOpen(false)}
          onShowAllSteps={() => void handleExit()}
          onOpenTasks={() => navigate('/tasks')}
        />

        <AvatarPrototypeProgress onExit={() => void handleExit()} saveState={saveState} />

        <main className="px-4 pt-[13px]">
          <h1 className="text-[19.5px] font-[550] leading-7 tracking-tight">选择数字人生成口播</h1>

          <section className="mt-1.5 flex h-[44px] items-center gap-3 rounded-lg border border-slate-200 bg-white px-3">
            <span className={`flex h-8 w-8 items-center justify-center rounded-full ${
              source.available ? 'bg-violet-50 text-violet-600' : 'bg-amber-50 text-amber-700'
            }`}>
              {source.available
                ? <Check size={17} strokeWidth={2.5} aria-hidden="true" />
                : <AlertCircle size={17} aria-hidden="true" />}
            </span>
            <div className="min-w-0 flex-1">
              <p className="text-[13px] font-semibold">{source.available ? '配音已就绪' : '需要先生成配音'}</p>
              <p className="mt-0.5 truncate text-[11px] font-medium text-slate-400">
                {source.available ? sourceDetail || '服务器配音结果' : '第二步暂无可用结果'}
              </p>
            </div>
            {source.available ? (
              <button
                type="button"
                disabled={!audioPreviewUrl}
                className="flex h-9 w-9 items-center justify-center rounded-full border border-violet-100 text-violet-600 disabled:border-slate-100 disabled:text-slate-300"
                aria-label={audioPlaying ? '暂停驱动配音' : '试听驱动配音'}
                onClick={() => void toggleAudioPreview()}
              >
                {audioPlaying ? <Pause size={15} aria-hidden="true" /> : <Play size={15} fill="currentColor" aria-hidden="true" />}
              </button>
            ) : (
              <Link
                to={`/creation?project=${encodeURIComponent(project.project_name)}&step=2&edit=2`}
                className="flex h-9 items-center px-1 text-[11px] font-semibold text-amber-700"
              >
                去配音
              </Link>
            )}
          </section>

          <p className="mt-1.5 text-[13px] font-semibold">出镜方式</p>
          <div className="mt-1 grid h-8 grid-cols-2 gap-2 text-[12px] font-semibold">
            <button
              type="button"
              disabled={busy}
              aria-label="单镜头"
              aria-pressed={draft.mode === 'single'}
              onClick={() => updateDraft({ mode: 'single' })}
              className={`relative border after:absolute after:inset-x-0 after:top-1/2 after:h-11 after:-translate-y-1/2 after:content-[''] ${draft.mode === 'single' ? 'rounded-md border-violet-400 bg-violet-50 text-violet-700' : 'rounded-md border-slate-300 bg-white text-slate-500'} disabled:opacity-40`}
            >
              单镜头
              {draft.mode === 'single' ? (
                <span className="absolute right-2 top-1/2 flex h-3.5 w-3.5 -translate-y-1/2 items-center justify-center rounded-full bg-violet-600 text-white">
                  <Check size={9} strokeWidth={3} aria-hidden="true" />
                </span>
              ) : null}
            </button>
            <button
              type="button"
              disabled={busy}
              aria-label="多机位"
              aria-pressed={draft.mode === 'multi'}
              onClick={() => updateDraft({ mode: 'multi' })}
              className={`relative border after:absolute after:inset-x-0 after:top-1/2 after:h-11 after:-translate-y-1/2 after:content-[''] ${draft.mode === 'multi' ? 'rounded-md border-violet-400 bg-violet-50 text-violet-700' : 'rounded-md border-slate-300 bg-white text-slate-500'} disabled:opacity-40`}
            >
              多机位
              {draft.mode === 'multi' ? (
                <span className="absolute right-2 top-1/2 flex h-3.5 w-3.5 -translate-y-1/2 items-center justify-center rounded-full bg-violet-600 text-white">
                  <Check size={9} strokeWidth={3} aria-hidden="true" />
                </span>
              ) : null}
            </button>
          </div>

          <p className="mt-2.5 text-[13px] font-semibold">选择出镜数字人</p>
          <button
            type="button"
            disabled={busy}
            onClick={() => setAssetPickerOpen(true)}
            className="mt-1.5 flex h-[60px] w-full items-center gap-3 rounded-lg border border-violet-300 bg-white px-2.5 text-left disabled:opacity-60"
          >
            {selectedAssetThumbnail ? (
              <img src={selectedAssetThumbnail} alt="" className="h-[48px] w-[48px] rounded-md object-cover" />
            ) : (
              <span className="flex h-[48px] w-[48px] items-center justify-center rounded-md bg-gradient-to-b from-violet-100 to-slate-100 text-violet-500">
                <Video size={20} aria-hidden="true" />
              </span>
            )}
            <span className="min-w-0 flex-1">
              <span className="block truncate text-[13px] font-semibold">
                {selectedAssetDisplayName || (assetsLoading ? '正在加载数字人' : '请选择数字人')}
              </span>
              <span className="mt-1 block truncate text-[11px] font-medium text-slate-400">{selectedAssetDetail}</span>
            </span>
            <span className="flex items-center text-[12px] font-semibold text-violet-700">
              更换
              <ChevronRight size={15} aria-hidden="true" />
            </span>
          </button>

          <MobileVideoPreview
            videoUrl={generatedPreviewUrl}
            mediaKey={`${project.project_name}:step3:${draft.generatedAt || generatedPreviewUrl}`}
            posterUrl={selectedAssetThumbnail}
            fallbackLabel={selectedAsset ? '数字人素材预览' : '等待选择数字人'}
            statusLabel={resultPresentation.label}
            statusClassName={resultToneClass}
            canPlay={resultPresentation.canPlay}
            failed={videoFailed}
            assetName={draft.generatedAssetName || selectedAssetDisplayName}
            mediaLabel="口播视频"
            fullscreenTitle="口播视频预览"
            durationHint={draft.generatedDuration || 0}
            onDurationResolved={handleGeneratedVideoDuration}
            onFailed={() => setVideoFailed(true)}
            onRetry={() => {
              setVideoFailed(false)
              setVideoCacheKey(Date.now())
            }}
          />

          <div className="mt-3 overflow-visible rounded-lg border border-slate-200 bg-white">
            <button
              type="button"
              disabled={busy}
              onClick={() => setBasicOpen((value) => !value)}
              aria-expanded={basicOpen}
              className="relative flex h-[38px] w-full items-center border-b border-slate-100 px-3 text-left after:absolute after:inset-x-0 after:top-1/2 after:h-11 after:-translate-y-1/2 after:content-[''] disabled:opacity-50"
            >
              <span className="flex-1 text-[13px] font-semibold">基础设置</span>
              <span className="text-[11px] font-medium text-slate-400">人脸修复 · {draft.enableGfpgan ? '已开启' : '未开启'}</span>
              <ChevronRight size={16} className={`ml-2 text-slate-400 transition ${basicOpen ? 'rotate-90' : ''}`} aria-hidden="true" />
            </button>
            {basicOpen ? (
              <div className="border-b border-slate-100 px-3 pb-3">
                <ToggleRow
                  label="人脸清晰修复"
                  detail="使用 GFPGAN 改善人脸细节"
                  checked={draft.enableGfpgan}
                  disabled={busy}
                  onChange={(checked) => updateDraft({ enableGfpgan: checked })}
                />
                {draft.mode === 'multi' ? (
                  <div className="mt-3">
                    <p className="text-[12px] font-semibold text-slate-800">切镜节奏</p>
                    <div className="mt-2 grid grid-cols-2 gap-2">
                      {CUT_TEMPOS.map((option) => (
                        <ChoiceButton
                          key={option.value}
                          active={draft.cutTempo === option.value}
                          label={option.label}
                          detail={option.detail}
                          disabled={busy}
                          onClick={() => updateDraft({ cutTempo: option.value })}
                        />
                      ))}
                    </div>
                  </div>
                ) : null}
              </div>
            ) : null}
            <button
              type="button"
              disabled={busy}
              onClick={() => setAdvancedOpen((value) => !value)}
              aria-expanded={advancedOpen}
              className="relative flex h-[38px] w-full items-center px-3 text-left after:absolute after:inset-x-0 after:top-1/2 after:h-11 after:-translate-y-1/2 after:content-[''] disabled:opacity-50"
            >
              <span className="flex-1 text-[13px] font-semibold">高级设置</span>
              <span className="text-[11px] font-medium text-slate-400">
                批次 {draft.batchSize} · {PASTE_METHODS.find((option) => option.value === draft.pasteMethod)?.label}
              </span>
              <ChevronRight size={16} className={`ml-2 text-slate-400 transition ${advancedOpen ? 'rotate-90' : ''}`} aria-hidden="true" />
            </button>
            {advancedOpen ? (
              <div className="border-t border-slate-100 px-3 pb-3">
                <ToggleRow label="动作泛化" detail="增强非口部动作表现" checked={draft.enableMotion} disabled={busy} onChange={(checked) => updateDraft({ enableMotion: checked })} />
                <ToggleRow label="随机起始帧" detail="每次从不同位置截取驱动素材" checked={draft.randomTrim} disabled={busy} onChange={(checked) => updateDraft({ randomTrim: checked })} />
                <ToggleRow label="乒乓循环" detail="往返循环素材，减少首尾跳变" checked={draft.pingpongLoop} disabled={busy} onChange={(checked) => updateDraft({ pingpongLoop: checked })} />
                <div className="mt-3">
                  <p className="text-[12px] font-semibold text-slate-800">推理批次</p>
                  <div className="mt-2 grid grid-cols-3 gap-2">
                    {uniqueBatchOptions(draft.batchSize).map((value) => (
                      <button
                        key={value}
                        type="button"
                        disabled={busy}
                        onClick={() => updateDraft({ batchSize: value })}
                        className={`h-10 rounded-lg border text-[12px] font-semibold disabled:opacity-40 ${
                          draft.batchSize === value
                            ? 'border-violet-500 bg-violet-50 text-violet-700'
                            : 'border-slate-200 text-slate-600'
                        }`}
                      >
                        {value}
                      </button>
                    ))}
                  </div>
                </div>
                <div className="mt-3">
                  <p className="text-[12px] font-semibold text-slate-800">贴回方式</p>
                  <div className="mt-2 grid grid-cols-2 gap-2">
                    {PASTE_METHODS.map((option) => (
                      <ChoiceButton
                        key={option.value}
                        active={draft.pasteMethod === option.value}
                        label={option.label}
                        disabled={busy}
                        onClick={() => updateDraft({ pasteMethod: option.value })}
                      />
                    ))}
                  </div>
                </div>
              </div>
            ) : null}
          </div>

          {draft.generatedStale ? (
            <div className="mt-2 flex items-start gap-2 rounded-lg bg-amber-50 px-3 py-2 text-[11px] font-semibold leading-5 text-amber-800">
              <AlertCircle size={15} className="mt-0.5 shrink-0" aria-hidden="true" />
              <span>配音、数字人或参数已变化，请重新生成后再继续。</span>
            </div>
          ) : null}
          {draft.errorMessage && !busy ? (
            <div className="mt-2 flex items-start gap-2 rounded-lg bg-rose-50 px-3 py-2 text-[11px] font-semibold leading-5 text-rose-700" role="alert">
              <AlertCircle size={15} className="mt-0.5 shrink-0" aria-hidden="true" />
              <span>{draft.errorMessage}</span>
            </div>
          ) : null}
        </main>

        <div className="fixed inset-x-0 bottom-[65px] z-30 mx-auto max-w-[430px] border-t border-slate-200 bg-white px-4 py-1">
          <div className="grid grid-cols-[0.88fr_1.12fr] gap-3">
            <button
              type="button"
              onClick={() => void handleGenerate()}
              disabled={!canGenerate}
              className="h-11 rounded-lg border border-violet-200 bg-white text-[14px] font-semibold text-violet-700 disabled:opacity-60"
            >
              {busy ? '生成中' : draft.generatedVideoUrl ? '重新生成' : '生成口播'}
            </button>
            <button
              type="button"
              onClick={openNextStep}
              disabled={!resultReady}
              className="h-11 rounded-lg bg-violet-600 text-[14px] font-semibold text-white disabled:bg-violet-300"
            >
              下一步：智能剪辑
            </button>
          </div>
        </div>

        {assetPickerOpen ? (
          <div className="fixed inset-0 z-[120] flex items-end bg-slate-950/40" role="dialog" aria-modal="true" aria-label="更换数字人" onClick={() => setAssetPickerOpen(false)}>
            <section
              className="mx-auto max-h-[72dvh] w-full max-w-[430px] overflow-y-auto rounded-t-3xl bg-white px-4 pb-[max(1.25rem,env(safe-area-inset-bottom))] pt-3"
              onClick={(event) => event.stopPropagation()}
            >
              <div className="mx-auto h-1 w-10 rounded-full bg-slate-200" />
              <div className="mt-4 flex items-center justify-between">
                <h3 className="text-base font-semibold">更换数字人</h3>
                <button type="button" onClick={() => setAssetPickerOpen(false)} className="h-11 px-2 text-sm font-semibold text-violet-700">完成</button>
              </div>
              <label className="relative mt-1 block">
                <span className="sr-only">搜索数字人</span>
                <Search size={16} className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-slate-400" aria-hidden="true" />
                <input
                  type="search"
                  value={query}
                  onChange={(event) => setQuery(event.target.value)}
                  placeholder={draft.mode === 'single' ? '搜索单镜头数字人' : '搜索多机位组'}
                  className="h-11 w-full rounded-xl border border-slate-300 pl-10 pr-3 text-sm outline-none focus:border-violet-500 focus:ring-2 focus:ring-violet-500/20"
                />
              </label>
              <div className="mt-3 space-y-2">
                {assetsLoading ? (
                  <AssetListSkeleton />
                ) : assetsError && !(draft.mode === 'single' ? singleItems.length : groupItems.length) ? (
                  <AssetLoadError message={assetsError} onRetry={() => void loadAssets()} />
                ) : draft.mode === 'single'
                  ? visibleSingles.length ? visibleSingles.map((item) => (
                    <button
                      key={item.id}
                      type="button"
                      onClick={() => {
                        updateDraft({ selectedSingleId: item.id, selectedSingleName: item.name })
                        setAssetPickerOpen(false)
                      }}
                      className={`flex min-h-[64px] w-full items-center gap-3 rounded-xl border p-2 text-left ${
                        selectedSingle?.id === item.id ? 'border-violet-500 bg-violet-50' : 'border-slate-200'
                      }`}
                    >
                      <img src={resolveDigitalHumanThumbnailUrl(item.id)} alt="" className="h-12 w-11 rounded-lg object-cover" />
                      <span className="flex-1 text-sm font-semibold">{item.name}</span>
                      {selectedSingle?.id === item.id ? <Check size={17} className="text-violet-600" /> : null}
                    </button>
                  )) : (
                    <EmptyAssets
                      mode="single"
                      hasQuery={Boolean(normalizedQuery)}
                      returnTo={`${location.pathname}${location.search}${location.hash}`}
                    />
                  )
                  : visibleGroups.length ? visibleGroups.map((item) => (
                    <button
                      key={item.id}
                      type="button"
                      onClick={() => {
                        updateDraft({ selectedGroupId: item.id, selectedGroupName: item.name })
                        setAssetPickerOpen(false)
                      }}
                      className={`flex min-h-[64px] w-full items-center gap-3 rounded-xl border p-2 text-left ${
                        selectedGroup?.id === item.id ? 'border-violet-500 bg-violet-50' : 'border-slate-200'
                      }`}
                    >
                      <img src={resolveVideoGroupThumbnailUrl(item.videos[0]?.thumbnail_url || null)} alt="" className="h-12 w-11 rounded-lg object-cover" />
                      <span className="flex-1 text-sm font-semibold">{item.name}</span>
                      {selectedGroup?.id === item.id ? <Check size={17} className="text-violet-600" /> : null}
                    </button>
                  )) : (
                    <EmptyAssets
                      mode="multi"
                      hasQuery={Boolean(normalizedQuery)}
                      returnTo={`${location.pathname}${location.search}${location.hash}`}
                    />
                  )}
                {assetsError && (singleItems.length || groupItems.length) ? (
                  <div className="flex items-center gap-2 rounded-lg bg-amber-50 px-3 py-2 text-[11px] font-semibold text-amber-800">
                    <span className="min-w-0 flex-1">{assetsError}</span>
                    <button type="button" onClick={() => void loadAssets()} className="h-9 px-2 text-violet-700">重试</button>
                  </div>
                ) : null}
              </div>
            </section>
          </div>
        ) : null}
      </div>

      {busy ? (
        <BusyOverlay
          title={submitting ? '正在提交口播任务' : '正在生成口播视频'}
          detail="系统正在使用第二步配音驱动数字分身，离开页面不会取消任务。"
          message={taskMessage}
          nextMessage={taskNextMessage}
          progress={taskProgress}
          progressVisible={!submitting && taskProgressVisible}
          variant="bar"
          className="fixed inset-0 z-[105]"
          action={draft.taskId ? (
            <Link
              to={`/tasks/${encodeURIComponent(draft.taskId)}`}
              className="relative inline-flex h-11 items-center justify-center rounded-lg px-4 text-xs font-semibold text-violet-600 before:absolute before:inset-x-0 before:inset-y-[6px] before:rounded-md before:bg-violet-50"
            >
              <span className="relative">查看任务详情</span>
            </Link>
          ) : undefined}
        />
      ) : null}
    </>
  )
}

function AvatarPrototypeProgress({
  onExit,
  saveState,
}: {
  onExit: () => void
  saveState: SaveState
}) {
  const saveLabel = saveState === 'saving'
    ? '保存中'
    : saveState === 'saved'
      ? '已保存'
      : saveState === 'error'
        ? '保存失败'
        : '自动保存'
  const saveTone = saveState === 'error'
    ? 'bg-rose-500'
    : saveState === 'saving'
      ? 'bg-amber-400'
      : saveState === 'saved'
        ? 'bg-emerald-500'
        : 'bg-slate-300'
  return (
    <section className="mx-4 h-[68px] rounded-b-lg border-x border-b border-slate-200 bg-white px-3 pt-2.5">
      <div className="grid grid-cols-[1fr_auto_1fr] items-center text-[11px] font-medium">
        <span className="text-slate-500">第 3/8 步</span>
        <span className="inline-flex items-center gap-1.5 text-[14px] font-semibold text-slate-900">
          生成口播
          <span className={`h-1.5 w-1.5 rounded-full ${saveTone}`} aria-label={saveLabel} title={saveLabel} />
        </span>
        <span className="justify-self-end text-slate-400">下一步：智能剪辑</span>
      </div>
      <div className="mt-3 flex items-center gap-3">
        <div className="h-1 flex-1 overflow-hidden rounded-full bg-slate-100">
          <div className="h-full w-[37.5%] rounded-full bg-violet-600" />
        </div>
        <button
          type="button"
          onClick={onExit}
          className="relative flex items-center text-[12px] font-semibold text-violet-700 after:absolute after:inset-x-0 after:top-1/2 after:h-11 after:-translate-y-1/2 after:content-['']"
        >
          全部步骤
          <ChevronRight size={13} aria-hidden="true" />
        </button>
      </div>
    </section>
  )
}

function ChoiceButton({
  active,
  label,
  detail,
  disabled = false,
  onClick,
}: {
  active: boolean
  label: string
  detail?: string
  disabled?: boolean
  onClick: () => void
}) {
  return (
    <button
      type="button"
      disabled={disabled}
      onClick={onClick}
      className={`min-h-12 rounded-xl border px-3 py-2 text-left transition active:scale-[0.98] disabled:opacity-40 focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-violet-100 ${
        active
          ? 'border-violet-500 bg-violet-50 text-violet-700'
          : 'border-slate-200 bg-white text-slate-700'
      }`}
    >
      <span className="block text-sm font-semibold">{label}</span>
      {detail ? <span className="mt-0.5 block text-[11px] font-semibold opacity-70">{detail}</span> : null}
    </button>
  )
}

function ToggleRow({
  label,
  detail,
  checked,
  disabled = false,
  onChange,
}: {
  label: string
  detail: string
  checked: boolean
  disabled?: boolean
  onChange: (checked: boolean) => void
}) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={checked}
      disabled={disabled}
      onClick={() => onChange(!checked)}
      className="mt-3 flex min-h-[60px] w-full items-center gap-3 border-b border-slate-100 py-2 text-left transition active:bg-slate-50 disabled:opacity-40 focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-inset focus-visible:ring-violet-100"
    >
      <span className="min-w-0 flex-1">
        <span className="block text-sm font-semibold text-slate-800">{label}</span>
        <span className="mt-0.5 block text-xs font-medium leading-5 text-slate-500">{detail}</span>
      </span>
      <span className={`relative h-7 w-12 shrink-0 rounded-full transition-colors ${checked ? 'bg-violet-600' : 'bg-slate-300'}`}>
        <span className={`absolute top-1 h-5 w-5 rounded-full bg-white shadow-sm transition-transform ${checked ? 'translate-x-6' : 'translate-x-1'}`} />
      </span>
    </button>
  )
}

function AssetListSkeleton() {
  return (
    <div className="border-y border-slate-200" role="status" aria-label="正在加载数字分身">
      {[0, 1, 2].map((item) => (
        <div key={item} className="flex min-h-[88px] items-center gap-3 border-b border-slate-100 px-2 py-3 last:border-b-0">
          <div className="h-16 w-14 animate-pulse rounded-xl bg-slate-200" />
          <div className="flex-1 space-y-2">
            <div className="h-4 w-2/5 animate-pulse rounded bg-slate-200" />
            <div className="h-3 w-3/4 animate-pulse rounded bg-slate-100" />
          </div>
        </div>
      ))}
    </div>
  )
}

function AssetLoadError({ message, onRetry }: { message: string; onRetry: () => void }) {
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

function EmptyAssets({
  mode,
  hasQuery,
  returnTo,
}: {
  mode: MobileAvatarVideoMode
  hasQuery: boolean
  returnTo: string
}) {
  return (
    <div className="border-y border-dashed border-slate-300 py-8 text-center">
      <UsersRound size={25} className="mx-auto text-slate-300" aria-hidden="true" />
      <p className="mt-3 text-sm font-semibold text-slate-800">{hasQuery ? '没有匹配的分身' : '还没有可用分身'}</p>
      <p className="mx-auto mt-1 max-w-sm text-xs font-medium leading-5 text-slate-500">
        {hasQuery ? '换一个关键词继续搜索。' : mode === 'single' ? '请先添加单镜头数字分身素材。' : '请先添加多机位数字分身组。'}
      </p>
      {!hasQuery ? (
        <Link
          to={buildMobileAvatarOnboardingHref(mode, returnTo)}
          className="mt-3 inline-flex min-h-11 items-center justify-center gap-1 rounded-xl px-4 text-sm font-semibold text-violet-700 transition active:bg-violet-50 focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-violet-100"
        >
          <Plus size={16} aria-hidden="true" />
          添加分身
        </Link>
      ) : null}
    </div>
  )
}

function uniqueBatchOptions(current: number) {
  return Array.from(new Set([...BATCH_SIZE_OPTIONS, current])).sort((left, right) => left - right)
}

function appendCacheKey(url: string, value: number | null) {
  if (!url || !value) return url
  return `${url}${url.includes('?') ? '&' : '?'}t=${encodeURIComponent(String(value))}`
}

function formatDuration(value: number) {
  const total = Math.max(1, Math.round(value))
  const minutes = Math.floor(total / 60)
  return `${minutes}:${String(total % 60).padStart(2, '0')}`
}
