import {
  AudioLines,
  ChevronLeft,
  Check,
  ChevronDown,
  ChevronRight,
  Clapperboard,
  Film,
  FolderOpen,
  ImagePlus,
  Layers3,
  Loader2,
  MonitorUp,
  MoreHorizontal,
  Play,
  Plus,
  RotateCw,
  Save,
  Scissors,
  Sparkles,
  Upload,
  WandSparkles,
  Wind,
  X,
} from 'lucide-react'
import {
  useEffect,
  useMemo,
  useRef,
  useState,
  type ChangeEvent,
  type ReactNode,
} from 'react'
import {
  Link,
  useNavigate,
} from 'react-router-dom'

import { API_BASE_URL, ApiResponseError, getApiUserId } from '../../api/client'
import {
  getProject,
  updateProjectStep,
  type ProjectState,
} from '../../api/project'
import { resolveProjectVideoUrl } from '../../api/projectMedia'
import { getTaskResult } from '../../api/tasks'
import {
  listMaterialLibraries,
  listMaterials,
  resolveMaterialFileUrl,
  type MaterialItem,
} from '../../api/settings'
import {
  generateSmartEditingTask,
  generateSmartEditManualTimelineTask,
  reconcileStaleSmartEditTask,
  resolveSmartEditVideoUrl,
  uploadManualPipProjectMaterial,
  type ManualPipProjectMaterial,
  type SmartEditingTaskResult,
  type SmartEditManualTimelineTaskResult,
} from '../../api/videoEditing'
import { RangeSliderField } from '../../features/controls/RangeSliderField'
import BusyOverlay from '../../features/feedback/BusyOverlay'
import ModalPortal from '../../features/feedback/ModalPortal'
import { useToast } from '../../features/feedback/ToastContext'
import {
  UploadProgressModal,
  createInitialUploadProgressFromSize,
  toUploadProcessingProgress,
  toUploadProgressView,
  type UploadProgressView,
} from '../../features/feedback/UploadProgress'
import {
  clearFeature,
  read as readMobileRecovery,
  write as writeMobileRecovery,
} from '../../features/tasks/mobileRecoveryContext'
import {
  formatTaskPollErrorDetail,
  useTaskPolling,
} from '../../features/tasks/useTaskPolling'
import MobileCreationMoreMenu from '../components/MobileCreationMoreMenu'
import useMobileUnsavedNavigationGuard from '../components/MobileUnsavedNavigationGuard'
import MobileVideoPreview from '../components/MobileVideoPreview'
import MobileWorkflowSkipCard from '../components/MobileWorkflowSkipCard'
import {
  buildMobileManualTimelineSignature,
  buildMobileSmartEditTaskRequest,
  buildMobileSmartEditUpdates,
  changeMobileSmartEditLibrary,
  classifySmartEditTaskStatus,
  configuredManualSegmentCount,
  invalidateMobileSmartEditResult,
  mergeMobileManualSegments,
  parseMobileManualSegments,
  readMobileSmartEditState,
  smartEditDraftFingerprint,
  updateMobileManualSegment,
  validateMobileSmartEditGeneration,
  type MobileManualPipSegment,
  type MobilePipPosition,
  type MobileSmartEditDraft,
  type MobileSmartEditState,
} from './mobileCreationSmartEditModel'
import {
  invokeMobileRealUiAction,
  smartEditPrototypePresentation,
} from './mobileCreationRealUiPresentation'
import { resolveSmartEditRecovery } from './mobileCreationSmartEditRecovery'

const STEP_KEY = 'step4_smart_edit'
const POLL_INTERVAL_MS = 1500

type Props = {
  project: ProjectState
  onProjectUpdated: (project: ProjectState) => void
  onExit?: () => void
}

type TaskVisualState = {
  type: string
  message: string
  nextMessage: string
  progress: number | null
  progressVisible: boolean
}

type PipMaterialOption = {
  id: string
  title: string
  source: 'library' | 'project'
  path: string
  thumbnailUrl: string
  videoUrl: string
  status: string
}

const EMPTY_TASK_VISUAL: TaskVisualState = {
  type: '',
  message: '',
  nextMessage: '',
  progress: null,
  progressVisible: false,
}

export default function MobileCreationSmartEdit({
  project,
  onProjectUpdated,
  onExit,
}: Props) {
  const navigate = useNavigate()
  const [moreMenuOpen, setMoreMenuOpen] = useState(false)
  const toast = useToast()
  const userId = useMemo(() => getApiUserId(), [])
  const incomingState = useMemo(
    () => readMobileSmartEditState(project),
    [project],
  )
  const incomingKey = useMemo(
    () => `${project.project_name}\u0000${project.last_updated}\u0000${JSON.stringify(incomingState)}`,
    [incomingState, project.last_updated, project.project_name],
  )
  const [state, setState] = useState<MobileSmartEditState>(incomingState)
  const [baselineFingerprint, setBaselineFingerprint] = useState(
    smartEditDraftFingerprint(incomingState.draft),
  )
  const [acceptedIncomingKey, setAcceptedIncomingKey] = useState(incomingKey)
  const [loadedProjectName, setLoadedProjectName] = useState(project.project_name)
  const [libraries, setLibraries] = useState<string[]>([])
  const [librariesLoading, setLibrariesLoading] = useState(true)
  const [libraryPickerOpen, setLibraryPickerOpen] = useState(false)
  const [materials, setMaterials] = useState<MaterialItem[]>([])
  const [materialsLoading, setMaterialsLoading] = useState(false)
  const [selectedSegmentId, setSelectedSegmentId] = useState(
    incomingState.draft.manualSegments[0]?.id ?? '',
  )
  const [manualPanelOpen, setManualPanelOpen] = useState(
    incomingState.draft.pipMode === 'manual',
  )
  const [settingsPanelOpen, setSettingsPanelOpen] = useState(false)
  const [previewMode, setPreviewMode] = useState<'source' | 'result'>(
    incomingState.result.videoRaw || incomingState.result.projectVideoPath
      ? 'result'
      : 'source',
  )
  const [saving, setSaving] = useState(false)
  const [submittingTask, setSubmittingTask] = useState<'timeline' | 'smart_edit' | ''>('')
  const [uploadProgress, setUploadProgress] = useState<UploadProgressView | null>(null)
  const [uploadingMaterial, setUploadingMaterial] = useState(false)
  const recoveredContext = useMemo(
    () => userId ? readMobileRecovery(userId, 'creation') : null,
    [userId],
  )
  const recoveryResolution = resolveSmartEditRecovery({
    recovery: recoveredContext,
    projectName: project.project_name,
    stepKey: STEP_KEY,
    sourceReady: incomingState.source.hasVideo,
    sourceChanged: incomingState.source.changedSinceResult,
    smartEditTaskId: incomingState.taskId,
    manualTimelineTaskId: incomingState.draft.manualTimelineTaskId,
    manualTimelineSource: incomingState.draft.manualTimelineSource,
  })
  const [recoveredTaskId, setRecoveredTaskId] = useState(
    recoveryResolution.taskId,
  )
  const [taskVisual, setTaskVisual] = useState<TaskVisualState>(EMPTY_TASK_VISUAL)
  const processedTaskIdsRef = useRef(new Set<string>())
  const terminalLookupReconcileIdsRef = useRef(new Set<string>())
  const terminalReconcileNoticeIdsRef = useRef(new Set<string>())
  const submitInFlightRef = useRef(false)
  const fileInputRef = useRef<HTMLInputElement | null>(null)

  const currentFingerprint = smartEditDraftFingerprint(state.draft)
  const dirty = currentFingerprint !== baselineFingerprint
  const {
    dialog: unsavedNavigationDialog,
    navigateWithoutBlocking,
    requestNavigation,
  } = useMobileUnsavedNavigationGuard(dirty)
  const activeManualTimelineTaskId = (
    state.draft.manualTimelineSource === 'processing'
      ? state.draft.manualTimelineTaskId
      : ''
  )
  const activeTaskId = (
    state.taskId
    || activeManualTimelineTaskId
    || recoveredTaskId
  )
  const taskPollingActive = Boolean(activeTaskId)
  const taskRunning = taskPollingActive || Boolean(submittingTask)
  const configuredManualCount = configuredManualSegmentCount(
    state.draft.manualSegments,
  )
  const selectedSegment = (
    state.draft.manualSegments.find((segment) => segment.id === selectedSegmentId)
    ?? state.draft.manualSegments[0]
    ?? null
  )
  const materialOptions = useMemo(
    () => buildMaterialOptions(
      project.project_name,
      state.draft.libraryName,
      materials,
      state.draft.manualProjectMaterials,
    ),
    [
      materials,
      project.project_name,
      state.draft.libraryName,
      state.draft.manualProjectMaterials,
    ],
  )
  const selectedMaterial = selectedSegment
    ? materialOptions.find((item) => item.id === selectedSegment.materialId) ?? null
    : null
  const sourcePreviewUrl = resolveProjectVideoUrl(
    state.source.videoRaw || state.source.projectVideoPath,
    project.project_name,
  )
  const resultPreviewUrl = resolveSmartEditVideoUrl(
    state.result.videoRaw || state.result.projectVideoPath,
    project.project_name,
  )
  const generatedResultAvailable = Boolean(
    state.result.videoRaw || state.result.projectVideoPath,
  )
  const activePreviewUrl = state.draft.skip || previewMode === 'source'
    ? sourcePreviewUrl
    : resultPreviewUrl
  const hasResult = state.draft.skip
    ? state.source.hasVideo
    : generatedResultAvailable
  const resultStale = dirty && Boolean(
    state.result.videoRaw || state.result.projectVideoPath,
  )
  const generationBlocker = validateMobileSmartEditGeneration(state)
  const persistedManualTimelineError = readManualTimelineError(project)
  const visibleTaskError = state.errorMessage || (
    state.draft.manualTimelineSource === 'error'
      ? persistedManualTimelineError || '逐句时间线生成失败，请重新准备'
      : ''
  )
  const taskHasError = (
    state.status === 'error'
    || state.draft.manualTimelineSource === 'error'
  ) && !taskRunning
  const taskIsTimeline = taskVisual.type.includes('manual_timeline')
    || submittingTask === 'timeline'
    || (!state.taskId && Boolean(activeManualTimelineTaskId))
  const generatedResultReady = generatedResultAvailable && !resultStale
  const activePreviewIsResult = (
    !state.draft.skip
    && previewMode === 'result'
    && generatedResultAvailable
  )
  const prototypePresentation = smartEditPrototypePresentation({
    skip: state.draft.skip,
    sourceReady: state.source.hasVideo,
    dirty,
    taskRunning,
    error: taskHasError,
    generatedResult: generatedResultAvailable,
    resultStale,
  })

  useEffect(() => {
    if (!userId || !recoveryResolution.stale) return
    clearFeature(userId, 'creation')
    setRecoveredTaskId('')
  }, [recoveryResolution.stale, userId])

  useEffect(() => {
    const projectChanged = loadedProjectName !== project.project_name
    const sourceChanged = (
      incomingState.source.sourcePath !== state.source.sourcePath
      || incomingState.source.generatedAt !== state.source.generatedAt
    )
    if (acceptedIncomingKey === incomingKey) return
    if (!projectChanged && dirty && !sourceChanged) return

    if (sourceChanged && recoveredTaskId) {
      setRecoveredTaskId('')
      clearCreationRecovery()
    }
    setLoadedProjectName(project.project_name)
    setAcceptedIncomingKey(incomingKey)
    setState(incomingState)
    setBaselineFingerprint(smartEditDraftFingerprint(incomingState.draft))
    setSelectedSegmentId(incomingState.draft.manualSegments[0]?.id ?? '')
    setManualPanelOpen(incomingState.draft.pipMode === 'manual')
    setPreviewMode(
      incomingState.result.videoRaw || incomingState.result.projectVideoPath
        ? 'result'
        : 'source',
    )
    if (sourceChanged && dirty) {
      toast.showInfo('第 3 步口播视频已更新，已重新加载智能剪辑设置')
    }
  }, [
    acceptedIncomingKey,
    dirty,
    incomingKey,
    incomingState,
    loadedProjectName,
    project.project_name,
    recoveredTaskId,
    state.source.generatedAt,
    state.source.sourcePath,
    toast,
  ])

  useEffect(() => {
    let cancelled = false
    setLibrariesLoading(true)
    listMaterialLibraries()
      .then((items) => {
        if (cancelled) return
        setLibraries(items)
      })
      .catch((error) => {
        if (!cancelled) {
          toast.showError(errorMessage(error, '加载画中画素材库失败'))
        }
      })
      .finally(() => {
        if (!cancelled) setLibrariesLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [project.project_name]) // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    if (!state.draft.libraryName) {
      setMaterials([])
      return
    }
    let cancelled = false
    setMaterialsLoading(true)
    listMaterials(state.draft.libraryName)
      .then((items) => {
        if (!cancelled) setMaterials(items)
      })
      .catch((error) => {
        if (!cancelled) {
          setMaterials([])
          toast.showError(errorMessage(error, '加载画中画素材失败'))
        }
      })
      .finally(() => {
        if (!cancelled) setMaterialsLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [state.draft.libraryName, toast])

  useEffect(() => {
    if (
      selectedSegmentId
      && state.draft.manualSegments.some((segment) => segment.id === selectedSegmentId)
    ) return
    setSelectedSegmentId(state.draft.manualSegments[0]?.id ?? '')
  }, [selectedSegmentId, state.draft.manualSegments])

  useTaskPolling<SmartEditingTaskResult | SmartEditManualTimelineTaskResult>({
    taskId: activeTaskId,
    intervalMs: POLL_INTERVAL_MS,
    getTask: (taskId) => getTaskResult(taskId, { silentError: true }),
    onTask: async (task) => {
      const classified = classifySmartEditTaskStatus(task.status)
      const manualTimeline = task.task_type.includes('manual_timeline')
      setTaskVisual({
        type: task.task_type,
        message: task.message ?? '',
        nextMessage: task.next_message ?? '',
        progress: typeof task.progress === 'number' ? task.progress : null,
        progressVisible: Boolean(task.progress_visible),
      })

      if (classified === 'processing') return
      if (processedTaskIdsRef.current.has(task.task_id)) return

      if (classified === 'completed' && task.result) {
        processedTaskIdsRef.current.add(task.task_id)
        setRecoveredTaskId('')
        clearCreationRecovery()
        if (manualTimeline) {
          const result = task.result as SmartEditManualTimelineTaskResult
          const expectedSignature = currentManualTimelineSignature()
          const resultSignature = String(result.signature || '')
          if (resultSignature && resultSignature !== expectedSignature) {
            setState((current) => {
              const nextDraft: MobileSmartEditDraft = {
                ...current.draft,
                manualTimelineTaskId: '',
                manualTimelineSource: '',
                manualTimelineSignature: '',
                manualSegments: [],
              }
              setBaselineFingerprint(smartEditDraftFingerprint(nextDraft))
              return {
                ...current,
                status: current.result.videoRaw || current.result.projectVideoPath
                  ? 'success'
                  : 'idle',
                errorMessage: '',
                draft: nextDraft,
              }
            })
            toast.showInfo('口播来源已变化，请重新准备逐句配置')
            return
          }
          const incomingSegments = parseMobileManualSegments(result.segments)
          setState((current) => {
            const serverDraft: MobileSmartEditDraft = {
              ...current.draft,
              manualTimelineTaskId: '',
              manualTimelineSource: 'asr',
              manualTimelineSignature: expectedSignature,
              manualSegments: incomingSegments,
            }
            const mergedSegments = mergeMobileManualSegments(
              incomingSegments,
              current.draft.manualSegments,
            )
            setBaselineFingerprint(smartEditDraftFingerprint(serverDraft))
            setSelectedSegmentId(mergedSegments[0]?.id ?? '')
            setManualPanelOpen(true)
            return {
              ...current,
              status: current.result.videoRaw || current.result.projectVideoPath
                ? 'success'
                : 'idle',
              errorMessage: '',
              draft: {
                ...serverDraft,
                manualSegments: mergedSegments,
              },
            }
          })
          toast.showSuccess('逐句画中画配置已准备好')
        } else {
          const result = task.result as SmartEditingTaskResult
          const generatedAt = Date.now()
          setState((current) => {
            const next: MobileSmartEditState = {
              ...current,
              taskId: '',
              status: 'success',
              errorMessage: '',
              draft: current.draft.manualTimelineSource === 'error'
                ? {
                    ...current.draft,
                    manualTimelineTaskId: '',
                    manualTimelineSource: '',
                  }
                : current.draft,
              result: {
                videoRaw: result.video_url,
                projectVideoPath: result.project_video_path || '',
                duration: positiveNumber(result.final_duration),
                generatedAt,
                srtPath: result.srt_path || '',
                trimmedVideoPath: result.trimmed_video_path || '',
                pipVideoPath: result.pip_video_path || '',
                pipStatus: String(
                  result.pip_status
                  || (result.pip_applied ? 'success' : current.draft.enablePip ? 'skipped' : 'disabled'),
                ),
                pipErrorMessage: result.pip_error_message || '',
                pipMatchesCount: Math.max(
                  0,
                  Number(result.pip_matches_count ?? result.matches_count ?? 0),
                ),
                processingSteps: Array.isArray(result.processing_steps)
                  ? result.processing_steps
                  : [],
              },
            }
            setBaselineFingerprint(smartEditDraftFingerprint(next.draft))
            return next
          })
          setPreviewMode('result')
          toast.showSuccess('智能剪辑已完成')
        }
        await refreshProject(true)
        return
      }

      const expired = String(task.status || '').trim().toLowerCase() === 'expired'
      const message = task.error || (
        expired
          ? '任务记录已过期，请重新生成'
          : manualTimeline ? '生成逐句时间线失败' : '智能剪辑失败'
      )
      await reconcileTerminalTask(task.task_id, manualTimeline, message)
    },
    onPollError: (error) => {
      if (!isTerminalTaskLookupError(error) || !activeTaskId) return
      if (terminalLookupReconcileIdsRef.current.has(activeTaskId)) return
      const manualTimeline = (
        taskVisual.type.includes('manual_timeline')
        || activeTaskId === activeManualTimelineTaskId
      )
      const message = terminalTaskLookupMessage(manualTimeline)
      terminalLookupReconcileIdsRef.current.add(activeTaskId)
      void reconcileTerminalTask(
        activeTaskId,
        manualTimeline,
        message,
      ).finally(() => {
        terminalLookupReconcileIdsRef.current.delete(activeTaskId)
      })
    },
    onNoticeablePollError: (error) => {
      if (isTerminalTaskLookupError(error)) return
      toast.showError(
        `智能剪辑任务状态查询暂时失败，正在继续重试${formatTaskPollErrorDetail(error)}`,
      )
    },
  })

  function updateDraft(patch: Partial<MobileSmartEditDraft>) {
    setState((current) => ({
      ...current,
      draft: { ...current.draft, ...patch },
    }))
  }

  function currentManualTimelineSignature() {
    return buildMobileManualTimelineSignature({
      projectName: project.project_name,
      referenceText: state.source.referenceText,
      sourceVideoRaw: state.source.videoRaw,
      sourceProjectVideoPath: state.source.projectVideoPath,
      enableSilenceTrim: state.draft.enableSilenceTrim,
      silenceThreshold: state.draft.silenceThreshold,
      minSilenceDuration: state.draft.minSilenceDuration,
      keepSilence: state.draft.keepSilence,
    })
  }

  async function refreshProject(silent = false): Promise<ProjectState | null> {
    try {
      const latest = await getProject(project.project_name)
      onProjectUpdated(latest)
      return latest
    } catch (error) {
      if (!silent) {
        toast.showError(errorMessage(error, '刷新智能剪辑状态失败'))
      }
      return null
    }
  }

  function persistCreationRecovery(taskId: string) {
    if (!userId || !taskId) return
    writeMobileRecovery({
      version: 1,
      user_id: userId,
      feature: 'creation',
      phase: 'processing',
      task_id: taskId,
      project_name: project.project_name,
      step_key: STEP_KEY,
      updated_at: new Date().toISOString(),
    })
  }

  function clearCreationRecovery() {
    if (!userId) return
    const current = readMobileRecovery(userId, 'creation')
    if (
      current?.project_name === project.project_name
      && current.step_key === STEP_KEY
    ) {
      clearFeature(userId, 'creation')
    }
  }

  function finishTerminalTaskFailure(manualTimeline: boolean, message: string) {
    setRecoveredTaskId('')
    clearCreationRecovery()
    setTaskVisual(EMPTY_TASK_VISUAL)
    setState((current) => {
      const nextDraft = manualTimeline
        ? {
            ...current.draft,
            manualTimelineTaskId: '',
            manualTimelineSource: 'error',
          }
        : current.draft
      if (manualTimeline) {
        setBaselineFingerprint(smartEditDraftFingerprint(nextDraft))
      }
      return {
        ...current,
        taskId: manualTimeline ? current.taskId : '',
        status: 'error',
        errorMessage: message,
        draft: nextDraft,
      }
    })
  }

  function hydrateProjectSnapshot(
    latest: ProjectState,
    fallbackError = '',
    forceError = false,
  ) {
    const snapshot = readMobileSmartEditState(latest)
    const persistedError = snapshot.errorMessage || readManualTimelineError(latest)
    const snapshotHasError = (
      snapshot.status === 'error'
      || snapshot.draft.manualTimelineSource === 'error'
    )
    const nextState: MobileSmartEditState = forceError || snapshotHasError
      ? {
          ...snapshot,
          status: 'error',
          errorMessage: persistedError || fallbackError,
        }
      : snapshot
    setRecoveredTaskId('')
    clearCreationRecovery()
    setTaskVisual(EMPTY_TASK_VISUAL)
    setState(nextState)
    setBaselineFingerprint(smartEditDraftFingerprint(nextState.draft))
    setAcceptedIncomingKey(
      `${latest.project_name}\u0000${latest.last_updated}\u0000${JSON.stringify(snapshot)}`,
    )
    setLoadedProjectName(latest.project_name)
    setSelectedSegmentId(nextState.draft.manualSegments[0]?.id ?? '')
    setManualPanelOpen(nextState.draft.pipMode === 'manual')
    setPreviewMode(
      nextState.result.videoRaw || nextState.result.projectVideoPath
        ? 'result'
        : 'source',
    )
    onProjectUpdated(latest)
    return nextState
  }

  async function reconcileTerminalTask(
    taskId: string,
    manualTimeline: boolean,
    message: string,
  ) {
    let latest: ProjectState
    try {
      latest = await getProject(project.project_name, { silentError: true })
    } catch (error) {
      if (!terminalReconcileNoticeIdsRef.current.has(taskId)) {
        terminalReconcileNoticeIdsRef.current.add(taskId)
        toast.showError(
          errorMessage(error, '恢复智能剪辑任务状态失败，正在自动重试'),
        )
      }
      return
    }

    const snapshot = readMobileSmartEditState(latest)
    const serverManualTaskId = snapshot.draft.manualTimelineSource === 'processing'
      ? snapshot.draft.manualTimelineTaskId
      : ''
    const serverActiveTaskId = snapshot.taskId || serverManualTaskId

    if (serverActiveTaskId && serverActiveTaskId !== taskId) {
      processedTaskIdsRef.current.add(taskId)
      hydrateProjectSnapshot(latest)
      return
    }

    if (serverActiveTaskId === taskId) {
      try {
        const reconciliation = await reconcileStaleSmartEditTask(
          project.project_name,
          taskId,
          manualTimeline ? 'manual_timeline' : 'smart_editing',
          message,
        )
        const reconciledState = readMobileSmartEditState(reconciliation.project)
        const reconciledManualTaskId = (
          reconciledState.draft.manualTimelineSource === 'processing'
            ? reconciledState.draft.manualTimelineTaskId
            : ''
        )
        const reconciledActiveTaskId = (
          reconciledState.taskId || reconciledManualTaskId
        )
        if (
          reconciliation.reconciled
          || reconciledActiveTaskId !== taskId
        ) {
          processedTaskIdsRef.current.add(taskId)
        }
        const hydrated = hydrateProjectSnapshot(reconciliation.project)
        if (reconciliation.reconciled) {
          terminalReconcileNoticeIdsRef.current.delete(taskId)
          toast.showError(hydrated.errorMessage || message)
        }
        return
      } catch (error) {
        if (!terminalReconcileNoticeIdsRef.current.has(taskId)) {
          terminalReconcileNoticeIdsRef.current.add(taskId)
          toast.showError(
            errorMessage(error, '恢复智能剪辑任务状态失败，正在自动重试'),
          )
        }
        return
      }
    }

    processedTaskIdsRef.current.add(taskId)
    const settledOnServer = Boolean(
      snapshot.status === 'success'
      || snapshot.status === 'error'
      || snapshot.draft.manualTimelineSource === 'asr'
      || snapshot.draft.manualTimelineSource === 'error'
      || snapshot.result.videoRaw
      || snapshot.result.projectVideoPath,
    )
    const hydrated = hydrateProjectSnapshot(
      latest,
      message,
      !settledOnServer,
    )
    if (
      hydrated.status === 'error'
      || hydrated.draft.manualTimelineSource === 'error'
    ) {
      toast.showError(hydrated.errorMessage || message)
    }
  }

  async function saveDraft(showToast = true): Promise<ProjectState | null> {
    if (saving || taskPollingActive) return null
    setSaving(true)
    try {
      const updated = await updateProjectStep(project.project_name, {
        step_key: STEP_KEY,
        updates: buildMobileSmartEditUpdates(
          dirty && !state.draft.skip
            ? invalidateMobileSmartEditResult(state)
            : state,
        ),
      })
      const nextState = readMobileSmartEditState(updated)
      setState(nextState)
      setBaselineFingerprint(smartEditDraftFingerprint(nextState.draft))
      setAcceptedIncomingKey(
        `${updated.project_name}\u0000${updated.last_updated}\u0000${JSON.stringify(nextState)}`,
      )
      onProjectUpdated(updated)
      if (showToast) {
        toast.showSuccess(
          nextState.draft.skip
            ? '已跳过智能剪辑，将继续使用原口播视频'
            : '智能剪辑设置已保存',
        )
      }
      return updated
    } catch (error) {
      toast.showError(errorMessage(error, '保存智能剪辑设置失败'))
      return null
    } finally {
      setSaving(false)
    }
  }

  async function prepareManualTimeline() {
    if (taskRunning || saving || submitInFlightRef.current) return
    if (!state.source.hasVideo) {
      toast.showInfo('请先完成第 3 步生成口播视频')
      return
    }
    if (!state.source.copyMatches) {
      toast.showInfo('最终文案已变化，请先重新生成配音和口播视频')
      return
    }

    submitInFlightRef.current = true
    setSubmittingTask('timeline')
    setTaskVisual(EMPTY_TASK_VISUAL)
    const retryingAfterError = Boolean(
      state.status === 'error'
      || state.errorMessage
      || state.draft.manualTimelineSource === 'error'
      || persistedManualTimelineError,
    )
    try {
      const saved = dirty ? await saveDraft(false) : project
      if (!saved) return
      if (retryingAfterError) {
        const savedState = readMobileSmartEditState(saved)
        const cleared = await updateProjectStep(project.project_name, {
          step_key: STEP_KEY,
          updates: {
            status: savedState.result.videoRaw || savedState.result.projectVideoPath
              ? 'completed'
              : 'draft',
            error_message: '',
            manual_timeline_error: '',
          },
        })
        onProjectUpdated(cleared)
      }

      const signature = currentManualTimelineSignature()
      setState((current) => ({
        ...current,
        status: current.result.videoRaw || current.result.projectVideoPath
          ? 'success'
          : 'idle',
        errorMessage: '',
        draft: {
          ...current.draft,
          manualTimelineSource: 'processing',
          manualTimelineSignature: signature,
          manualTimelineTaskId: '',
        },
      }))
      const task = await generateSmartEditManualTimelineTask({
        project_name: project.project_name,
        signature,
        reference_text: state.source.referenceText || undefined,
        enable_silence_trim: state.draft.enableSilenceTrim,
        silence_threshold: state.draft.silenceThreshold,
        min_silence_duration: state.draft.minSilenceDuration,
        keep_silence: state.draft.keepSilence,
      })
      processedTaskIdsRef.current.delete(task.task_id)
      setState((current) => ({
        ...current,
        status: current.result.videoRaw || current.result.projectVideoPath
          ? 'success'
          : 'idle',
        errorMessage: '',
        draft: {
          ...current.draft,
          manualTimelineTaskId: task.task_id,
          manualTimelineSource: 'processing',
          manualTimelineSignature: signature,
        },
      }))
      setBaselineFingerprint(
        smartEditDraftFingerprint({
          ...state.draft,
          manualTimelineTaskId: task.task_id,
          manualTimelineSource: 'processing',
          manualTimelineSignature: signature,
        }),
      )
      persistCreationRecovery(task.task_id)
      toast.showInfo('已提交逐句时间线任务')
      await refreshProject(true)
    } catch (error) {
      const restored = await refreshProject(true)
      const restoredState = restored ? readMobileSmartEditState(restored) : null
      if (
        restoredState?.draft.manualTimelineTaskId
        && restoredState.draft.manualTimelineSource === 'processing'
      ) {
        setState(restoredState)
        setBaselineFingerprint(smartEditDraftFingerprint(restoredState.draft))
        persistCreationRecovery(restoredState.draft.manualTimelineTaskId)
        toast.showInfo('逐句时间线任务已在后台继续')
        return
      }
      const message = errorMessage(error, '提交逐句时间线任务失败')
      finishTerminalTaskFailure(true, message)
      toast.showError(message)
    } finally {
      submitInFlightRef.current = false
      setSubmittingTask('')
    }
  }

  async function generateSmartEdit() {
    if (taskRunning || saving || submitInFlightRef.current) return
    const blocker = validateMobileSmartEditGeneration(state)
    if (blocker) {
      toast.showInfo(blocker)
      return
    }

    submitInFlightRef.current = true
    setSubmittingTask('smart_edit')
    setTaskVisual(EMPTY_TASK_VISUAL)
    try {
      if (dirty) {
        const saved = await saveDraft(false)
        if (!saved) return
      }

      setState((current) => ({
        ...current,
        taskId: '',
        status: 'processing',
        errorMessage: '',
      }))
      const task = await generateSmartEditingTask(
        buildMobileSmartEditTaskRequest(project.project_name, state),
      )
      processedTaskIdsRef.current.delete(task.task_id)
      setState((current) => ({
        ...current,
        taskId: task.task_id,
        status: 'processing',
        errorMessage: '',
      }))
      setBaselineFingerprint(smartEditDraftFingerprint(state.draft))
      persistCreationRecovery(task.task_id)
      toast.showInfo('已提交智能剪辑任务')
      await refreshProject(true)
    } catch (error) {
      const restored = await refreshProject(true)
      const restoredState = restored ? readMobileSmartEditState(restored) : null
      if (restoredState?.taskId) {
        setState(restoredState)
        setBaselineFingerprint(smartEditDraftFingerprint(restoredState.draft))
        persistCreationRecovery(restoredState.taskId)
        toast.showInfo('智能剪辑任务已在后台继续')
        return
      }
      setState((current) => ({
        ...current,
        taskId: '',
        status: 'error',
        errorMessage: errorMessage(error, '智能剪辑任务创建失败'),
      }))
      toast.showError(errorMessage(error, '智能剪辑任务创建失败'))
    } finally {
      submitInFlightRef.current = false
      setSubmittingTask('')
    }
  }

  async function handleMaterialUpload(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0]
    event.target.value = ''
    if (!file || !selectedSegment || uploadingMaterial) return

    setUploadingMaterial(true)
    setUploadProgress(createInitialUploadProgressFromSize(file.size))
    if (userId) {
      writeMobileRecovery({
        version: 1,
        user_id: userId,
        feature: 'material',
        phase: 'processing',
        project_name: project.project_name,
        step_key: STEP_KEY,
        updated_at: new Date().toISOString(),
      })
    }
    try {
      const response = await uploadManualPipProjectMaterial(
        project.project_name,
        file,
        {
          onUploadProgress: (progress) => {
            const view = toUploadProgressView(progress)
            setUploadProgress(
              progress.total > 0 && progress.loaded >= progress.total
                ? toUploadProcessingProgress(view)
                : view,
            )
          },
        },
      )
      if (!response.material) {
        throw new Error('服务器没有返回已上传的画中画素材')
      }
      const uploaded = response.material
      const materialId = String(uploaded.id || uploaded.material_id || '')
      setState((current) => ({
        ...current,
        draft: {
          ...current.draft,
          manualProjectMaterials: [
            uploaded,
            ...current.draft.manualProjectMaterials.filter((item) => (
              String(item.id || item.material_id) !== materialId
            )),
          ],
          manualSegments: updateMobileManualSegment(
            current.draft.manualSegments,
            selectedSegment.id,
            {
              materialId,
              materialPath: uploaded.file_path || '',
              materialSource: 'project',
            },
          ),
        },
      }))
      if (userId) clearFeature(userId, 'material')
      toast.showSuccess(response.message || '画中画素材已上传并选中')
      await refreshProject(true)
    } catch (error) {
      if (userId && error instanceof ApiResponseError) {
        clearFeature(userId, 'material')
      }
      toast.showError(errorMessage(error, '上传画中画素材失败'))
    } finally {
      setUploadingMaterial(false)
      setUploadProgress(null)
    }
  }

  function selectMaterial(option: PipMaterialOption) {
    if (!selectedSegment) return
    setState((current) => ({
      ...current,
      draft: {
        ...current.draft,
        manualSegments: updateMobileManualSegment(
          current.draft.manualSegments,
          selectedSegment.id,
          {
            materialId: option.id,
            materialPath: option.source === 'project' ? option.path : '',
            materialSource: option.source,
          },
        ),
      },
    }))
  }

  function setSegmentPosition(position: MobilePipPosition) {
    if (!selectedSegment) return
    updateDraft({
      manualSegments: updateMobileManualSegment(
        state.draft.manualSegments,
        selectedSegment.id,
        { position },
      ),
    })
  }

  function clearSegmentMaterial() {
    if (!selectedSegment) return
    updateDraft({
      manualSegments: updateMobileManualSegment(
        state.draft.manualSegments,
        selectedSegment.id,
        {
          materialId: '',
          materialPath: '',
          materialSource: '',
        },
      ),
    })
  }

  function selectMaterialLibrary(libraryName: string) {
    const selection = changeMobileSmartEditLibrary(state.draft, libraryName)
    if (selection.draft === state.draft) {
      setLibraryPickerOpen(false)
      return
    }
    setMaterials([])
    updateDraft(selection.draft)
    setLibraryPickerOpen(false)
    if (selection.clearedLibraryMatches > 0) {
      toast.showInfo(
        `已切换素材库，${selection.clearedLibraryMatches} 处原素材选择已清空，请重新选择`,
      )
    }
  }

  function navigateBack() {
    requestNavigation(() => {
      if (onExit) {
        onExit()
        return
      }
      if (window.history.length > 1) navigate(-1)
      else navigate('/home', { replace: true })
    })
  }

  async function openNextStep() {
    if (saving || taskRunning) return
    const ready = state.draft.skip ? state.source.hasVideo : hasResult && !resultStale
    if (!ready) {
      toast.showInfo(state.draft.skip ? '请先完成第 3 步口播视频' : '请先生成当前剪辑结果')
      return
    }
    if (dirty && !await saveDraft(false)) return
    navigateWithoutBlocking(() => {
      navigate(
        `/creation?project=${encodeURIComponent(project.project_name)}&step=5&edit=5`,
      )
    })
  }

  return (
    <>
      <section className="relative mx-auto min-h-[calc(100dvh-65px)] w-full max-w-[430px] bg-slate-50 pb-[146px] text-slate-950">
        <header className="relative flex h-14 items-center justify-between border-b border-slate-100 bg-white px-2">
          <button type="button" onClick={navigateBack} className="flex h-11 w-11 translate-y-[6px] items-center justify-center text-slate-700" aria-label="返回全部步骤">
            <ChevronLeft size={24} strokeWidth={2.15} aria-hidden="true" />
          </button>
          <h2 className="absolute inset-x-14 translate-y-[3px] text-center text-[17px] font-semibold tracking-tight">新建口播</h2>
          <button type="button" onClick={() => setMoreMenuOpen(true)} className="flex h-11 w-11 translate-y-[6px] items-center justify-center text-slate-700" aria-label="更多操作">
            <MoreHorizontal size={22} aria-hidden="true" />
          </button>
        </header>
        <MobileCreationMoreMenu
          open={moreMenuOpen}
          onClose={() => setMoreMenuOpen(false)}
          onShowAllSteps={navigateBack}
          onOpenTasks={() => navigate('/tasks')}
        />

        <SmartEditPrototypeProgress onExit={navigateBack} />

        <main className="px-4 pt-[13px]">
          <h1 className="text-[19px] font-[550] leading-7 tracking-tight">优化节奏与画面</h1>

          <div className="mt-0.5 [&>div]:h-12 [&>div]:min-h-0 [&>div]:items-center [&>div]:overflow-visible [&>div]:rounded-lg [&>div]:px-3 [&>div]:py-1.5 [&>div]:gap-2 [&>div>div>h3]:text-[12px] [&>div>div>h3]:font-[550] [&>div>div>p]:mt-0.5 [&>div>div>p]:truncate [&>div>div>p]:text-[10.25px] [&>div>div>p]:leading-4 [&>div>button]:h-11 [&>div>button]:min-w-[86px] [&>div>button]:rounded-full">
            <MobileWorkflowSkipCard
              title="跳过智能剪辑"
              description="开启后将直接使用上一环节视频继续制作。"
              checked={state.draft.skip}
              disabled={taskRunning || saving}
              onChange={(skip) => updateDraft({ skip })}
            />
          </div>

          <div className="mt-2 grid h-[29px] grid-cols-2 overflow-visible rounded-lg border border-slate-300 bg-white text-[11px] font-semibold">
            <button
              type="button"
              onClick={() => setPreviewMode('source')}
              className={`relative after:absolute after:inset-x-0 after:top-1/2 after:h-11 after:-translate-y-1/2 after:content-[''] ${
                previewMode === 'source' ? 'z-10 -m-px rounded-md border border-violet-500 bg-white text-slate-950' : 'rounded-l-lg text-slate-400'
              }`}
            >
              原口播视频
            </button>
            <button
              type="button"
              onClick={() => setPreviewMode('result')}
              aria-disabled={!generatedResultAvailable}
              className={`relative after:absolute after:inset-x-0 after:top-1/2 after:h-11 after:-translate-y-1/2 after:content-[''] ${
                previewMode === 'result'
                ? 'z-10 -m-px rounded-md border border-violet-500 bg-white text-violet-700'
                : generatedResultAvailable
                  ? 'rounded-r-lg text-slate-400'
                  : 'rounded-r-lg text-slate-300'
              }`}
            >
              剪辑结果
            </button>
          </div>

          <MobileVideoPreview
            videoUrl={activePreviewUrl}
            mediaKey={`${project.project_name}:step4:${previewMode}:${activePreviewUrl}`}
            fallbackLabel={previewMode === 'result' ? '还没有剪辑结果' : '还没有口播视频'}
            statusLabel={activePreviewIsResult && generatedResultReady ? '已完成' : activePreviewUrl ? '原口播' : undefined}
            statusClassName={activePreviewIsResult && generatedResultReady
              ? 'bg-emerald-500 text-white'
              : 'bg-slate-800/85 text-white'}
            assetName={activePreviewIsResult ? '剪辑结果' : '原口播视频'}
            mediaLabel={activePreviewIsResult ? '剪辑结果视频' : '原口播视频'}
            fullscreenTitle={activePreviewIsResult ? '剪辑结果预览' : '原口播视频预览'}
            durationHint={activePreviewIsResult
              ? state.result.duration || state.source.duration || undefined
              : state.source.duration || undefined}
            canPlay={Boolean(activePreviewUrl) && !taskRunning && !saving}
            onFailed={() => toast.showError('当前视频暂时无法播放')}
          />

          <div className={`mt-2 flex min-h-[43px] items-center rounded-lg border px-3 ${
            taskRunning
              ? 'border-violet-100 bg-violet-50 text-violet-800'
              : taskHasError
                ? 'border-rose-100 bg-rose-50 text-rose-700'
                : generatedResultReady
                  ? 'border-emerald-100 bg-emerald-50 text-emerald-800'
                  : 'border-slate-200 bg-white text-slate-600'
          }`}>
            {taskRunning
              ? <Loader2 size={16} className="animate-spin" aria-hidden="true" />
              : taskHasError
                ? <X size={16} className="text-rose-600" strokeWidth={2.5} aria-hidden="true" />
                : generatedResultReady
                  ? <Check size={16} className="text-emerald-600" strokeWidth={2.5} aria-hidden="true" />
                  : <AudioLines size={16} className="text-slate-400" aria-hidden="true" />}
            <span className="ml-2 min-w-0 flex-1 py-2">
              <span className="block text-[14px] font-semibold">
                {prototypePresentation.statusTitle}
              </span>
              {taskHasError && visibleTaskError ? (
                <span role="alert" className="mt-0.5 block break-words text-[12px] font-medium leading-4">
                  {visibleTaskError}
                </span>
              ) : null}
            </span>
            {!taskHasError ? (
              <span className="ml-3 text-right text-[12px] font-medium">
                {generatedResultReady
                  ? `${state.draft.enableSilenceTrim ? '已优化停顿' : '未裁剪停顿'} · ${
                      state.draft.enablePip
                        ? `匹配 ${state.result.pipMatchesCount} 段素材`
                        : '未启用画中画'
                    }`
                  : taskRunning
                    ? taskVisual.message || '后台任务执行中'
                    : generationBlocker || ''}
              </span>
            ) : null}
          </div>

          <div className="mt-2 overflow-visible rounded-lg border border-slate-200 bg-white">
            <button type="button" onClick={() => setSettingsPanelOpen(true)} className="relative flex h-[43px] w-full items-center border-b border-slate-100 px-3 text-left after:absolute after:inset-x-0 after:top-1/2 after:h-11 after:-translate-y-1/2 after:content-['']">
              <AudioLines size={16} className="mr-2 text-violet-600" aria-hidden="true" />
              <span className="flex-1 text-[14px] font-semibold">气口裁剪</span>
              <span className={`text-[12px] font-medium ${state.draft.enableSilenceTrim ? 'text-emerald-600' : 'text-slate-400'}`}>
                {state.draft.enableSilenceTrim ? '已开启' : '未开启'}
              </span>
              <ChevronRight size={15} className="ml-2 text-slate-400" />
            </button>
            <button type="button" onClick={() => setSettingsPanelOpen(true)} className="relative flex h-[43px] w-full items-center border-b border-slate-100 px-3 text-left after:absolute after:inset-x-0 after:top-1/2 after:h-11 after:-translate-y-1/2 after:content-['']">
              <Layers3 size={16} className="mr-2 text-violet-600" aria-hidden="true" />
              <span className="flex-1 text-[14px] font-semibold">画中画素材</span>
              <span className="text-[12px] font-medium text-slate-400">
                {!state.draft.enablePip
                  ? '未开启'
                  : state.draft.pipMode === 'auto'
                    ? `自动匹配${state.result.pipMatchesCount ? ` · ${state.result.pipMatchesCount} 段` : ''}`
                    : `逐句选择 · ${configuredManualCount} 段`}
              </span>
              <ChevronRight size={15} className="ml-2 text-slate-400" />
            </button>
            <button type="button" onClick={() => setSettingsPanelOpen(true)} className="relative flex h-[43px] w-full items-center px-3 text-left after:absolute after:inset-x-0 after:top-1/2 after:h-11 after:-translate-y-1/2 after:content-['']">
              <Sparkles size={16} className="mr-2 text-violet-600" aria-hidden="true" />
              <span className="flex-1 text-[14px] font-semibold">高级设置</span>
              <span className="text-[12px] font-medium text-slate-400">
                {state.draft.deepMatch ? '深度匹配' : '节奏与素材精调'}
              </span>
              <ChevronRight size={15} className="ml-2 text-slate-400" />
            </button>
          </div>
        </main>

        <div className="fixed inset-x-0 bottom-[65px] z-30 mx-auto max-w-[430px] border-t border-slate-200 bg-white px-4 py-1">
          <div className="grid grid-cols-[0.88fr_1.12fr] gap-3">
            <button
              type="button"
              disabled={
                saving
                || taskRunning
                || (state.draft.skip ? !state.source.hasVideo || !dirty : Boolean(generationBlocker))
              }
              onClick={() => {
                void invokeMobileRealUiAction(prototypePresentation.primaryAction, {
                  'save-skip': () => saveDraft(),
                  generate: () => generateSmartEdit(),
                })
              }}
              className="h-11 rounded-lg border border-violet-200 bg-white text-[14px] font-semibold text-violet-700 disabled:opacity-60"
            >
              {saving ? '保存中…' : prototypePresentation.primaryLabel}
            </button>
            <button
              type="button"
              disabled={saving || taskRunning || !hasResult || resultStale}
              onClick={() => void openNextStep()}
              className="h-11 rounded-lg bg-violet-600 text-[14px] font-semibold text-white disabled:bg-violet-300"
            >
              下一步：添加字幕
            </button>
          </div>
        </div>

        {settingsPanelOpen ? (
          <div
            className="fixed inset-0 z-[110] flex items-end bg-slate-950/45"
            onClick={() => setSettingsPanelOpen(false)}
          >
            <section
              role="dialog"
              aria-modal="true"
              aria-labelledby="smart-edit-settings-title"
              className="mx-auto max-h-[78dvh] w-full max-w-[430px] overflow-y-auto rounded-t-3xl bg-white pb-[max(1rem,env(safe-area-inset-bottom))]"
              onClick={(event) => event.stopPropagation()}
            >
              <div className="sticky top-0 z-10 border-b border-slate-100 bg-white/95 px-4 pb-3 pt-3 backdrop-blur">
                <div className="mx-auto h-1 w-10 rounded-full bg-slate-200" />
                <div className="mt-3 flex min-h-11 items-center">
                  <div>
                    <h3 id="smart-edit-settings-title" className="text-base font-semibold text-slate-950">节奏与画面设置</h3>
                    <p className="mt-0.5 text-[11px] font-medium text-slate-500">这里的设置会真实用于下一次智能剪辑。</p>
                  </div>
                  <button
                    type="button"
                    onClick={() => setSettingsPanelOpen(false)}
                    className="ml-auto flex h-11 w-11 items-center justify-center rounded-full text-slate-500 active:bg-slate-100"
                    aria-label="关闭设置"
                  >
                    <X size={20} aria-hidden="true" />
                  </button>
                </div>
              </div>

              <div className="space-y-6 px-4 py-5">
                <section>
                  <ToggleHeading
                    icon={<Wind size={18} />}
                    title="气口裁剪"
                    description="自动移除多余停顿，让口播节奏更紧凑。"
                    checked={state.draft.enableSilenceTrim}
                    disabled={taskRunning || saving}
                    onChange={(checked) => updateDraft({ enableSilenceTrim: checked })}
                  />
                  {state.draft.enableSilenceTrim ? (
                    <div className="mt-4 space-y-5 border-t border-slate-100 pt-4 [&_button]:!h-11 [&_button]:!w-11">
                      <RangeSliderField
                        label="静音阈值"
                        value={state.draft.silenceThreshold}
                        min={-60}
                        max={-20}
                        step={1}
                        defaultValue={-40}
                        onChange={(value) => updateDraft({ silenceThreshold: value })}
                        formatValue={(value) => `${value.toFixed(0)} dB`}
                        helperText="数值越高，越容易把较轻声音识别为静音。"
                        showFilledTrack
                        trackFillColor="#8b5cf6"
                        disabled={taskRunning || saving}
                      />
                      <RangeSliderField
                        label="最小停顿"
                        value={state.draft.minSilenceDuration}
                        min={0.1}
                        max={2}
                        step={0.1}
                        defaultValue={0.5}
                        onChange={(value) => updateDraft({ minSilenceDuration: value })}
                        formatValue={(value) => `${value.toFixed(1)} 秒`}
                        helperText="短于这个时长的停顿会保留。"
                        showFilledTrack
                        trackFillColor="#8b5cf6"
                        disabled={taskRunning || saving}
                      />
                      <RangeSliderField
                        label="保留停顿"
                        value={state.draft.keepSilence}
                        min={0}
                        max={1}
                        step={0.1}
                        defaultValue={0.3}
                        onChange={(value) => updateDraft({ keepSilence: value })}
                        formatValue={(value) => `${value.toFixed(1)} 秒`}
                        helperText="裁剪后保留少量自然气口。"
                        showFilledTrack
                        trackFillColor="#8b5cf6"
                        disabled={taskRunning || saving}
                      />
                    </div>
                  ) : null}
                </section>

                <section className="border-t border-slate-200 pt-5">
                  <ToggleHeading
                    icon={<Layers3 size={18} />}
                    title="画中画素材"
                    description="为口播叠加素材画面，支持自动匹配或逐句选择。"
                    checked={state.draft.enablePip}
                    disabled={taskRunning || saving}
                    onChange={(checked) => updateDraft({ enablePip: checked })}
                  />

                  {state.draft.enablePip ? (
                    <div className="mt-4">
                      <div className="grid grid-cols-2 gap-2 rounded-xl bg-slate-100 p-1">
                        <ModeButton
                          active={state.draft.pipMode === 'auto'}
                          disabled={taskRunning || saving}
                          icon={<WandSparkles size={16} />}
                          label="自动匹配"
                          onClick={() => {
                            updateDraft({ pipMode: 'auto' })
                            setManualPanelOpen(false)
                          }}
                        />
                        <ModeButton
                          active={state.draft.pipMode === 'manual'}
                          disabled={taskRunning || saving}
                          icon={<Film size={16} />}
                          label="逐句选择"
                          onClick={() => {
                            updateDraft({ pipMode: 'manual' })
                            setManualPanelOpen(true)
                          }}
                        />
                      </div>

                      <button
                        type="button"
                        disabled={taskRunning || saving || librariesLoading}
                        onClick={() => setLibraryPickerOpen(true)}
                        className="mt-3 flex min-h-12 w-full items-center gap-3 rounded-xl border border-slate-200 px-3 text-left disabled:opacity-50"
                      >
                        <FolderOpen size={18} className="shrink-0 text-violet-600" aria-hidden="true" />
                        <span className="min-w-0 flex-1">
                          <span className="block text-[11px] font-medium text-slate-400">画中画素材库</span>
                          <span className="block truncate text-[12px] font-semibold text-slate-900">
                            {librariesLoading ? '正在加载…' : state.draft.libraryName || (libraries.length > 0 ? '请选择素材库' : '尚未创建素材库')}
                          </span>
                        </span>
                        <ChevronDown size={17} className="text-slate-400" aria-hidden="true" />
                      </button>

                      {state.draft.pipMode === 'auto' ? (
                        <div className="mt-4 space-y-3">
                          <ToggleHeading
                            compact
                            icon={<Sparkles size={17} />}
                            title="深度语义匹配"
                            description="匹配更贴合文案，但处理时间可能更长。"
                            checked={state.draft.deepMatch}
                            disabled={taskRunning || saving}
                            onChange={(checked) => updateDraft({ deepMatch: checked })}
                          />
                          <MaterialPreviewStrip
                            loading={materialsLoading}
                            materials={materialOptions.filter((item) => item.source === 'library')}
                          />
                        </div>
                      ) : (
                        <div className="mt-4">
                          <div className="flex items-start gap-3 rounded-xl bg-slate-50 px-3 py-3">
                            <MonitorUp size={18} className="mt-0.5 shrink-0 text-slate-400" aria-hidden="true" />
                            <div className="min-w-0 flex-1">
                              <p className="text-[12px] font-semibold text-slate-800">手机端按识别句子分配素材</p>
                              <p className="mt-1 text-[11px] leading-4 text-slate-500">帧级时间轴微调请使用电脑端。</p>
                            </div>
                            <Link to="/download" className="flex min-h-11 items-center px-1 text-[11px] font-semibold text-violet-700">电脑端</Link>
                          </div>
                          <button
                            type="button"
                            disabled={taskRunning || saving || !state.source.hasVideo}
                            onClick={() => void prepareManualTimeline()}
                            className="mt-3 flex min-h-11 w-full items-center justify-center gap-2 rounded-xl border border-violet-200 bg-violet-50 text-[12px] font-semibold text-violet-700 disabled:border-slate-200 disabled:bg-slate-50 disabled:text-slate-300"
                          >
                            {state.draft.manualSegments.length ? <RotateCw size={16} /> : <Scissors size={16} />}
                            {state.draft.manualSegments.length ? '重新准备逐句配置' : '准备逐句配置'}
                          </button>
                          {manualPanelOpen && state.draft.manualSegments.length > 0 ? (
                            <ManualMaterialEditor
                              segments={state.draft.manualSegments}
                              selectedSegment={selectedSegment}
                              selectedMaterial={selectedMaterial}
                              materials={materialOptions}
                              materialsLoading={materialsLoading}
                              configuredCount={configuredManualCount}
                              disabled={taskRunning || saving || uploadingMaterial}
                              onSelectSegment={setSelectedSegmentId}
                              onSelectMaterial={selectMaterial}
                              onPositionChange={setSegmentPosition}
                              onClearMaterial={clearSegmentMaterial}
                              onUpload={() => fileInputRef.current?.click()}
                            />
                          ) : null}
                        </div>
                      )}
                    </div>
                  ) : null}
                </section>
              </div>

              <div className="sticky bottom-0 border-t border-slate-100 bg-white px-4 py-3">
                <button
                  type="button"
                  onClick={() => setSettingsPanelOpen(false)}
                  className="h-11 w-full rounded-lg bg-violet-600 text-[13px] font-semibold text-white"
                >
                  完成设置
                </button>
              </div>
            </section>
          </div>
        ) : null}

        <input
          ref={fileInputRef}
          type="file"
          accept="video/*"
          className="hidden"
          onChange={(event) => void handleMaterialUpload(event)}
        />
        <LibraryPicker
          open={libraryPickerOpen}
          libraries={libraries}
          selected={state.draft.libraryName}
          onSelect={selectMaterialLibrary}
          onClose={() => setLibraryPickerOpen(false)}
        />
        <UploadProgressModal
          open={uploadingMaterial}
          progress={uploadProgress}
          title="正在上传画中画素材"
          description="浏览器正在传输视频，请保持页面打开。"
          processingTitle="上传完成，正在保存素材"
          processingDescription="服务器正在校验并保存视频，暂无处理百分比。"
        />
        {taskRunning ? (
          <BusyOverlay
            className="fixed inset-0 z-[150]"
            variant="bar"
            title={taskIsTimeline ? '正在准备逐句时间线' : '正在执行智能剪辑'}
            detail="任务在后台运行，离开页面不会取消。"
            message={taskVisual.message}
            nextMessage={taskVisual.nextMessage}
            progress={taskVisual.progress}
            progressVisible={taskVisual.progressVisible}
          />
        ) : null}
        {unsavedNavigationDialog}
      </section>

    </>
  )
}

function SmartEditPrototypeProgress({ onExit }: { onExit: () => void }) {
  return (
    <section className="mx-4 h-[68px] rounded-b-lg border-x border-b border-slate-200 bg-white px-3 pt-2.5">
      <div className="grid grid-cols-[1fr_auto_1fr] items-center text-[11px] font-medium">
        <span className="text-slate-500">第 4/8 步</span>
        <span className="text-[14px] font-semibold text-slate-900">智能剪辑</span>
        <span className="justify-self-end text-slate-400">下一步：添加字幕</span>
      </div>
      <div className="mt-3 flex items-center gap-3">
        <div className="h-1 flex-1 overflow-hidden rounded-full bg-slate-100"><div className="h-full w-1/2 rounded-full bg-violet-600" /></div>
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

function ToggleHeading({
  icon,
  title,
  description,
  checked,
  disabled,
  onChange,
  compact = false,
}: {
  icon: ReactNode
  title: string
  description: string
  checked: boolean
  disabled?: boolean
  onChange: (checked: boolean) => void
  compact?: boolean
}) {
  return (
    <div className={`flex items-start gap-3 ${compact ? 'rounded-2xl bg-slate-50 px-4 py-3' : ''}`}>
      <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-violet-50 text-violet-600">
        {icon}
      </span>
      <div className="min-w-0 flex-1">
        <h3 className="text-sm font-semibold text-slate-900">{title}</h3>
        <p className="mt-0.5 text-xs font-medium leading-5 text-slate-500">
          {description}
        </p>
      </div>
      <button
        type="button"
        role="switch"
        aria-checked={checked}
        aria-label={title}
        disabled={disabled}
        onClick={() => onChange(!checked)}
        className={`flex h-11 w-[62px] shrink-0 items-center rounded-full p-1 transition disabled:cursor-not-allowed disabled:opacity-60 ${
          checked ? 'justify-end bg-violet-600' : 'justify-start bg-slate-300'
        } focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-violet-200`}
      >
        <span className="h-9 w-9 rounded-full bg-white shadow-sm" />
      </button>
    </div>
  )
}

function ModeButton({
  active,
  disabled,
  icon,
  label,
  onClick,
}: {
  active: boolean
  disabled?: boolean
  icon: ReactNode
  label: string
  onClick: () => void
}) {
  return (
    <button
      type="button"
      disabled={disabled}
      onClick={onClick}
      className={`flex min-h-11 items-center justify-center gap-2 rounded-xl px-3 text-sm font-semibold transition disabled:cursor-not-allowed disabled:opacity-60 ${
        active
          ? 'bg-white text-violet-700 shadow-sm'
          : 'text-slate-500 active:bg-white/60'
      }`}
    >
      {icon}
      {label}
    </button>
  )
}

function ManualMaterialEditor({
  segments,
  selectedSegment,
  selectedMaterial,
  materials,
  materialsLoading,
  configuredCount,
  disabled,
  onSelectSegment,
  onSelectMaterial,
  onPositionChange,
  onClearMaterial,
  onUpload,
}: {
  segments: MobileManualPipSegment[]
  selectedSegment: MobileManualPipSegment | null
  selectedMaterial: PipMaterialOption | null
  materials: PipMaterialOption[]
  materialsLoading: boolean
  configuredCount: number
  disabled: boolean
  onSelectSegment: (segmentId: string) => void
  onSelectMaterial: (material: PipMaterialOption) => void
  onPositionChange: (position: MobilePipPosition) => void
  onClearMaterial: () => void
  onUpload: () => void
}) {
  return (
    <div className="mt-4 border-t border-slate-200 pt-4">
      <div className="flex items-center gap-2">
        <h4 className="text-sm font-semibold text-slate-900">选择口播句子</h4>
        <span className="ml-auto text-xs font-semibold text-violet-700">
          已配 {configuredCount}/{segments.length}
        </span>
      </div>
      <div className="-mx-4 mt-3 flex snap-x gap-2 overflow-x-auto px-4 pb-2">
        {segments.map((segment, index) => {
          const active = segment.id === selectedSegment?.id
          return (
            <button
              key={segment.id}
              type="button"
              disabled={disabled}
              onClick={() => onSelectSegment(segment.id)}
              className={`min-h-16 w-32 shrink-0 snap-start rounded-2xl border px-3 py-2 text-left transition disabled:cursor-not-allowed disabled:opacity-60 ${
                active
                  ? 'border-violet-400 bg-violet-50'
                  : 'border-slate-200 bg-white'
              }`}
            >
              <span className={`text-[11px] font-semibold ${
                active ? 'text-violet-700' : 'text-slate-400'
              }`}>
                第 {index + 1} 句 · {formatSegmentRange(segment)}
              </span>
              <span className="mt-1 line-clamp-2 block text-xs font-normal leading-5 text-slate-700">
                {segment.text}
              </span>
              {segment.materialId && (
                <span className="mt-1 inline-flex text-[11px] font-semibold text-emerald-600">
                  已选择素材
                </span>
              )}
            </button>
          )
        })}
      </div>

      {selectedSegment && (
        <>
          <div className="mt-3 rounded-2xl bg-slate-50 px-4 py-3">
            <p className="text-xs font-semibold text-violet-700">
              {formatSegmentRange(selectedSegment)}
            </p>
            <p className="mt-1 text-sm font-normal leading-6 text-slate-800">
              {selectedSegment.text}
            </p>
          </div>

          <div className="mt-4 flex items-center gap-2">
            <h4 className="text-sm font-semibold text-slate-900">选择素材</h4>
            {selectedMaterial && (
              <button
                type="button"
                disabled={disabled}
                onClick={onClearMaterial}
                className="ml-auto min-h-11 rounded-xl px-3 text-xs font-semibold text-rose-600 transition active:bg-rose-50 disabled:opacity-60"
              >
                清除选择
              </button>
            )}
          </div>
          <div className="mt-2 grid grid-cols-2 gap-2">
            <button
              type="button"
              disabled={disabled}
              onClick={onUpload}
              className="flex min-h-28 flex-col items-center justify-center rounded-2xl border-2 border-dashed border-violet-200 bg-violet-50 text-violet-700 transition active:bg-violet-100 disabled:cursor-not-allowed disabled:opacity-60"
            >
              <ImagePlus size={22} aria-hidden="true" />
              <span className="mt-2 text-xs font-semibold">上传本项目素材</span>
              <span className="mt-1 text-[11px] font-semibold text-violet-500">单个不超过 200MB</span>
            </button>
            {materialsLoading ? (
              <div className="flex min-h-28 items-center justify-center rounded-2xl bg-slate-100 text-xs font-semibold text-slate-400">
                <Loader2 size={16} className="mr-2 animate-spin" />
                加载素材
              </div>
            ) : materials.map((material) => (
              <MaterialButton
                key={`${material.source}-${material.id}`}
                material={material}
                active={selectedSegment.materialId === material.id}
                disabled={disabled}
                onClick={() => onSelectMaterial(material)}
              />
            ))}
          </div>

          <div className="mt-4">
            <p className="text-xs font-semibold text-slate-500">画面位置</p>
            <div className="mt-2 grid grid-cols-3 gap-2">
              {([
                ['top', '顶部'],
                ['center', '居中'],
                ['bottom', '底部'],
              ] as const).map(([value, label]) => (
                <button
                  key={value}
                  type="button"
                  disabled={disabled || !selectedSegment.materialId}
                  onClick={() => onPositionChange(value)}
                  className={`min-h-11 rounded-xl border text-xs font-semibold transition disabled:cursor-not-allowed disabled:opacity-40 ${
                    selectedSegment.position === value
                      ? 'border-violet-400 bg-violet-50 text-violet-700'
                      : 'border-slate-200 bg-white text-slate-500'
                  }`}
                >
                  {label}
                </button>
              ))}
            </div>
          </div>
        </>
      )}
    </div>
  )
}

function MaterialButton({
  material,
  active,
  disabled,
  onClick,
}: {
  material: PipMaterialOption
  active: boolean
  disabled: boolean
  onClick: () => void
}) {
  return (
    <button
      type="button"
      disabled={disabled}
      onClick={onClick}
      className={`relative min-h-28 overflow-hidden rounded-2xl border bg-slate-900 text-left transition disabled:cursor-not-allowed disabled:opacity-60 ${
        active ? 'border-violet-500 ring-2 ring-violet-200' : 'border-slate-200'
      }`}
    >
      {material.thumbnailUrl ? (
        <img
          src={material.thumbnailUrl}
          alt=""
          loading="lazy"
          className="absolute inset-0 h-full w-full object-cover opacity-80"
        />
      ) : (
        <span className="absolute inset-0 flex items-center justify-center text-slate-500">
          <Film size={25} aria-hidden="true" />
        </span>
      )}
      <span className="absolute inset-x-0 bottom-0 bg-gradient-to-t from-black/85 to-transparent px-3 pb-2 pt-7">
        <span className="block truncate text-xs font-semibold text-white">
          {material.title}
        </span>
        <span className="mt-0.5 block text-[10px] font-medium text-white/70">
          {material.source === 'project' ? '本项目上传' : material.status || '素材库'}
        </span>
      </span>
      {active && (
        <span className="absolute right-2 top-2 flex h-7 w-7 items-center justify-center rounded-full bg-violet-600 text-white">
          <Check size={15} strokeWidth={3} aria-hidden="true" />
        </span>
      )}
    </button>
  )
}

function MaterialPreviewStrip({
  loading,
  materials,
}: {
  loading: boolean
  materials: PipMaterialOption[]
}) {
  if (loading) {
    return (
      <div className="flex min-h-20 items-center justify-center rounded-2xl bg-slate-50 text-xs font-semibold text-slate-400">
        <Loader2 size={16} className="mr-2 animate-spin" />
        加载素材库
      </div>
    )
  }
  if (!materials.length) {
    return (
      <div className="rounded-2xl border border-dashed border-slate-300 px-4 py-4 text-center">
        <p className="text-xs font-semibold text-slate-500">素材库暂无视频</p>
        <p className="mt-1 text-[11px] font-medium text-slate-400">
          自动匹配需要已有且解析完成的素材。
        </p>
      </div>
    )
  }
  return (
    <div className="-mx-4 flex gap-2 overflow-x-auto px-4 pb-1">
      {materials.slice(0, 8).map((material) => (
        <div
          key={material.id}
          className="relative h-20 w-32 shrink-0 overflow-hidden rounded-xl bg-slate-900"
        >
          {material.thumbnailUrl ? (
            <img
              src={material.thumbnailUrl}
              alt=""
              loading="lazy"
              className="h-full w-full object-cover opacity-80"
            />
          ) : (
            <span className="flex h-full items-center justify-center text-slate-500">
              <Film size={20} aria-hidden="true" />
            </span>
          )}
          <span className="absolute inset-x-0 bottom-0 truncate bg-black/60 px-2 py-1 text-[10px] font-semibold text-white">
            {material.title}
          </span>
        </div>
      ))}
    </div>
  )
}

function LibraryPicker({
  open,
  libraries,
  selected,
  onSelect,
  onClose,
}: {
  open: boolean
  libraries: string[]
  selected: string
  onSelect: (library: string) => void
  onClose: () => void
}) {
  if (!open) return null
  return (
    <ModalPortal>
      <div
        className="fixed inset-0 z-[130] flex items-end bg-slate-950/40 px-4 pb-[max(1rem,env(safe-area-inset-bottom))] pt-20 backdrop-blur-sm"
        onClick={onClose}
      >
        <div
          role="dialog"
          aria-modal="true"
          aria-labelledby="mobile-smart-edit-library-title"
          className="mx-auto max-h-[72dvh] w-full max-w-lg overflow-hidden rounded-[28px] bg-white shadow-2xl"
          onClick={(event) => event.stopPropagation()}
        >
          <div className="flex items-center gap-3 border-b border-slate-100 px-5 py-4">
            <FolderOpen size={20} className="text-violet-600" aria-hidden="true" />
            <h3 id="mobile-smart-edit-library-title" className="text-lg font-semibold text-slate-900">
              选择画中画素材库
            </h3>
            <button
              type="button"
              onClick={onClose}
              aria-label="关闭素材库选择"
              className="ml-auto flex h-11 w-11 items-center justify-center rounded-full text-slate-400 active:bg-slate-100"
            >
              <X size={20} aria-hidden="true" />
            </button>
          </div>
          <div className="max-h-[52dvh] overflow-y-auto px-4 py-3">
            {libraries.length ? libraries.map((library) => (
              <button
                key={library}
                type="button"
                onClick={() => onSelect(library)}
                className={`mb-2 flex min-h-12 w-full items-center gap-3 rounded-2xl px-4 text-left text-sm font-semibold transition ${
                  selected === library
                    ? 'bg-violet-50 text-violet-700'
                    : 'bg-slate-50 text-slate-700 active:bg-slate-100'
                }`}
              >
                <FolderOpen size={17} aria-hidden="true" />
                <span className="min-w-0 flex-1 truncate">{library}</span>
                {selected === library && <Check size={17} aria-hidden="true" />}
              </button>
            )) : (
              <div className="px-4 py-8 text-center">
                <p className="text-sm font-semibold text-slate-700">暂无素材库</p>
                <p className="mt-2 text-xs font-medium leading-5 text-slate-500">
                  素材库创建和批量解析请在电脑端完成。
                </p>
                <Link
                  to="/download"
                  className="mt-4 inline-flex min-h-11 items-center rounded-xl bg-violet-600 px-4 text-sm font-semibold text-white"
                >
                  下载电脑客户端
                </Link>
              </div>
            )}
          </div>
        </div>
      </div>
    </ModalPortal>
  )
}

function Notice({
  tone,
  children,
}: {
  tone: 'amber' | 'rose'
  children: ReactNode
}) {
  return (
    <div className={`mt-3 rounded-2xl border px-4 py-3 text-xs font-semibold leading-5 ${
      tone === 'rose'
        ? 'border-rose-200 bg-rose-50 text-rose-700'
        : 'border-amber-200 bg-amber-50 text-amber-800'
    }`}>
      {children}
    </div>
  )
}

function ResultMetric({
  label,
  value,
}: {
  label: string
  value: string
}) {
  return (
    <div className="rounded-2xl bg-slate-50 px-4 py-3">
      <p className="font-medium text-slate-400">{label}</p>
      <p className="mt-1 font-semibold text-slate-800">{value}</p>
    </div>
  )
}

function StatusPill({
  label,
  tone,
}: {
  label: string
  tone: 'violet' | 'amber' | 'emerald' | 'slate'
}) {
  const className = tone === 'violet'
    ? 'bg-violet-50 text-violet-700'
    : tone === 'amber'
      ? 'bg-amber-50 text-amber-700'
      : tone === 'emerald'
        ? 'bg-emerald-50 text-emerald-700'
        : 'bg-slate-100 text-slate-500'
  return (
    <span className={`rounded-full px-2 py-1 text-[11px] font-semibold ${className}`}>
      {label}
    </span>
  )
}

function buildMaterialOptions(
  projectName: string,
  libraryName: string,
  materials: MaterialItem[],
  projectMaterials: ManualPipProjectMaterial[],
): PipMaterialOption[] {
  const projectOptions = projectMaterials.flatMap((material) => {
    const id = String(material.id || material.material_id || '').trim()
    if (!id) return []
    return [{
      id,
      title: String(
        material.title
        || material.file_name
        || material.filename
        || '本项目素材',
      ),
      source: 'project' as const,
      path: material.file_path || '',
      thumbnailUrl: resolveApiUrl(
        material.thumbnail_url
        || `/api/video-editing/manual-pip-material/${encodeURIComponent(projectName)}/${encodeURIComponent(id)}/thumbnail`,
      ),
      videoUrl: resolveApiUrl(
        material.video_url
        || `/api/video-editing/manual-pip-material/${encodeURIComponent(projectName)}/${encodeURIComponent(id)}/file`,
      ),
      status: '本项目上传',
    }]
  })
  const libraryOptions = materials.flatMap((material) => {
    const id = String(material.id || material.material_id || '').trim()
    if (!id) return []
    return [{
      id,
      title: String(
        material.title
        || material.file_name
        || material.filename
        || '素材',
      ),
      source: 'library' as const,
      path: '',
      thumbnailUrl: libraryName
        ? `${API_BASE_URL}/materials/${encodeURIComponent(libraryName)}/${encodeURIComponent(id)}/thumbnail`
        : '',
      videoUrl: resolveMaterialFileUrl(libraryName, id),
      status: String(material.analysis_status || material.status || ''),
    }]
  })
  return [...projectOptions, ...libraryOptions]
}

function resolveApiUrl(value: string | undefined) {
  if (!value) return ''
  if (/^https?:\/\//i.test(value)) return value
  return `${API_BASE_URL}${value.startsWith('/') ? value : `/${value}`}`
}

function appendCacheKey(url: string, cacheKey: number | null) {
  if (!url || !cacheKey) return url
  return `${url}${url.includes('?') ? '&' : '?'}t=${cacheKey}`
}

function formatSegmentRange(segment: MobileManualPipSegment) {
  return `${formatClock(segment.start)}–${formatClock(segment.end)}`
}

function formatClock(value: number) {
  const seconds = Math.max(0, Math.round(value))
  return `${String(Math.floor(seconds / 60)).padStart(2, '0')}:${String(seconds % 60).padStart(2, '0')}`
}

function positiveNumber(value: unknown): number | null {
  const parsed = Number(value)
  return Number.isFinite(parsed) && parsed > 0 ? parsed : null
}

function readManualTimelineError(project: ProjectState) {
  const step = project.steps?.step4_smart_edit
  if (!step || typeof step !== 'object' || Array.isArray(step)) return ''
  const value = (step as Record<string, unknown>).manual_timeline_error
  return typeof value === 'string' ? value.trim() : ''
}

function isTerminalTaskLookupError(error: unknown) {
  return error instanceof ApiResponseError
    && (error.status === 404 || error.status === 410)
}

function terminalTaskLookupMessage(manualTimeline: boolean) {
  return manualTimeline
    ? '逐句时间线任务已过期，请重新准备'
    : '智能剪辑任务已过期，请重新生成'
}

function errorMessage(error: unknown, fallback: string) {
  return error instanceof Error && error.message.trim()
    ? error.message
    : fallback
}
