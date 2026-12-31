import {
  AlertCircle,
  ChevronLeft,
  Check,
  ChevronRight,
  Image as ImageIcon,
  LayoutTemplate,
  Loader2,
  MonitorUp,
  MoreHorizontal,
  PenLine,
  Play,
  RefreshCw,
  Upload,
  X,
} from 'lucide-react'
import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
} from 'react'
import { Link, useNavigate } from 'react-router-dom'

import {
  applyProjectCoverTask,
  buildProjectCoverPreviewComposition,
  copyProjectCoverTemplateImage,
  resolveCoverVideoUrl,
  uploadProjectCustomCover,
  type ProjectCoverApplyTaskResult,
  type ProjectCoverCompositionResponse,
} from '../../api/cover'
import {
  listCoverTemplates,
  resolveCoverTemplateImageUrl,
  type CoverTemplate,
} from '../../api/coverTemplate'
import {
  getProject,
  updateProjectStep,
  type ProjectState,
} from '../../api/project'
import { HyperframesCoverPreview } from '../../features/cover/HyperframesCoverPreview'
import {
  composeCoverLayerStyle,
  MAX_COVER_TEXT_LAYER_LENGTH,
  resolvePrimaryCoverLayer,
} from '../../features/cover/coverTextLayout'
import { resolveTemplatePreviewCoverUrl } from '../../features/cover/coverShared'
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
  MOBILE_RECOVERY_CONTEXT_VERSION,
  read,
  write,
} from '../../features/tasks/mobileRecoveryContext'
import {
  formatTaskPollErrorDetail,
  useTaskPolling,
} from '../../features/tasks/useTaskPolling'
import MobileCoverTemplatePreview from '../components/MobileCoverTemplatePreview'
import MobileCreationMoreMenu from '../components/MobileCreationMoreMenu'
import MobileWorkflowSkipCard from '../components/MobileWorkflowSkipCard'
import MobileVideoPreview from '../components/MobileVideoPreview'
import {
  MOBILE_COVER_STEP_KEY,
  applyMobileCoverTemplate,
  buildMobileCoverApplyRequest,
  buildMobileCoverRenderSignature,
  buildMobileCoverStepUpdates,
  buildMobileCoverPreviewRequest,
  createMobileCoverRenderSettings,
  hasMobileCoverPersistedConfiguration,
  isMobileCoverDraftEligibleForDefaultTemplate,
  isMobileCoverTemplateSelectionInvalid,
  isMobileCoverTerminalTaskSuperseded,
  isMobileCoverResultStale,
  reconcileMobileCoverTerminalRefresh,
  requiresMobileCoverTemplateCatalog,
  resolveMobileCoverDefaultTemplate,
  resolveMobileCoverDisplayTitle,
  resolveMobileCoverMissingTemplateFallback,
  resolveMobileCoverPreviewMode,
  resolveMobileCoverSource,
  restoreMobileCoverDraft,
  sortMobileCoverTemplates,
  updateMobileCoverDraft,
  validateMobileCoverApply,
  type MobileCoverDraft,
  type MobileCoverMissingTemplateFallback,
} from './mobileCreationCoverModel'

export type MobileCreationCoverProps = {
  project: ProjectState
  onProjectUpdated: (project: ProjectState) => void
  onExit?: () => void
}

type SaveState = 'idle' | 'saving' | 'saved' | 'error'
type PreviewMode = 'preview' | 'result'
type CoverEditorSheet = 'templates' | 'title' | 'layout' | null

function errorMessage(error: unknown, fallback: string) {
  return error instanceof Error && error.message.trim()
    ? error.message
    : fallback
}

function initialDraft(project: ProjectState) {
  const userId = String(project.user_id || '').trim()
  return restoreMobileCoverDraft(
    project,
    userId ? read(userId, 'creation') : null,
  )
}

function serializeDraft(draft: MobileCoverDraft) {
  return JSON.stringify(buildMobileCoverStepUpdates(draft))
}

function appendCacheBuster(
  url: string,
  value: string | number | null | undefined,
) {
  if (!url || value === null || value === undefined || value === '') return url
  return `${url}${url.includes('?') ? '&' : '?'}t=${encodeURIComponent(String(value))}`
}

function templatePreviewSource(template: CoverTemplate) {
  return template.coverImagePath
    ? resolveCoverTemplateImageUrl(
      template.id,
      `${template.coverImagePath}:${template.updatedAt || ''}`,
    )
    : resolveTemplatePreviewCoverUrl(template.previewClassName)
}

export default function MobileCreationCover({
  project,
  onProjectUpdated,
  onExit,
}: MobileCreationCoverProps) {
  const navigate = useNavigate()
  const [moreMenuOpen, setMoreMenuOpen] = useState(false)
  const { showError, showInfo, showSuccess } = useToast()
  const [draft, setDraft] = useState<MobileCoverDraft>(() => initialDraft(project))
  const [templates, setTemplates] = useState<CoverTemplate[]>([])
  const [templatesLoading, setTemplatesLoading] = useState(true)
  const [templatesResolved, setTemplatesResolved] = useState(false)
  const [templatesError, setTemplatesError] = useState('')
  const [templateApplyingId, setTemplateApplyingId] = useState('')
  const [composition, setComposition] = useState<ProjectCoverCompositionResponse | null>(null)
  const [compositionLoading, setCompositionLoading] = useState(false)
  const [compositionReady, setCompositionReady] = useState(false)
  const [compositionError, setCompositionError] = useState('')
  const [compositionVersion, setCompositionVersion] = useState(0)
  const [previewMode, setPreviewMode] = useState<PreviewMode>(
    resolveMobileCoverPreviewMode(draft),
  )
  const [uploadProgress, setUploadProgress] = useState<UploadProgressView | null>(null)
  const [customCoverName, setCustomCoverName] = useState('')
  const [submitting, setSubmitting] = useState(false)
  const [taskMessage, setTaskMessage] = useState(
    draft.taskId ? '正在恢复封面合成任务' : '',
  )
  const [taskNextMessage, setTaskNextMessage] = useState('')
  const [taskProgress, setTaskProgress] = useState<number | null>(null)
  const [taskProgressVisible, setTaskProgressVisible] = useState(false)
  const [saveState, setSaveState] = useState<SaveState>('idle')
  const [exiting, setExiting] = useState(false)
  const [editorSheet, setEditorSheet] = useState<CoverEditorSheet>(null)

  const fileInputRef = useRef<HTMLInputElement | null>(null)
  const sourceVideoRef = useRef<HTMLVideoElement | null>(null)
  const draftRef = useRef(draft)
  const projectNameRef = useRef(project.project_name)
  const baselineRef = useRef(
    draft.needsNormalization ? '' : serializeDraft(draft),
  )
  const templateRequestRef = useRef(0)
  const defaultTemplateAttemptRef = useRef('')
  const initialCoverConfigurationRef = useRef({
    projectName: project.project_name,
    hasPersistedConfiguration: hasMobileCoverPersistedConfiguration(
      project.steps?.[MOBILE_COVER_STEP_KEY],
    ),
  })
  if (initialCoverConfigurationRef.current.projectName !== project.project_name) {
    initialCoverConfigurationRef.current = {
      projectName: project.project_name,
      hasPersistedConfiguration: hasMobileCoverPersistedConfiguration(
        project.steps?.[MOBILE_COVER_STEP_KEY],
      ),
    }
  }
  draftRef.current = draft

  const loadTemplates = useCallback(async () => {
    const requestVersion = ++templateRequestRef.current
    setTemplatesLoading(true)
    setTemplatesError('')
    try {
      const response = await listCoverTemplates()
      if (templateRequestRef.current === requestVersion) {
        setTemplates(response)
        setTemplatesResolved(true)
      }
    } catch (error) {
      if (templateRequestRef.current === requestVersion) {
        setTemplatesResolved(true)
        setTemplatesError(errorMessage(
          error,
          '封面模板加载失败，请稍后重试。',
        ))
      }
    } finally {
      if (templateRequestRef.current === requestVersion) {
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

  const sortedTemplates = useMemo(
    () => sortMobileCoverTemplates(templates),
    [templates],
  )
  const selectedTemplate = templates.find(
    (template) => template.id === draft.templateId,
  ) ?? null
  const templateSelectionInvalid = !templatesLoading
    && !templatesError
    && isMobileCoverTemplateSelectionInvalid(draft, templates)
  const missingTemplateFallback = templateSelectionInvalid
    ? resolveMobileCoverMissingTemplateFallback(draft, templates)
    : null
  const templateSelectionBlocking = (
    templateSelectionInvalid
    && !missingTemplateFallback
  )
  const templateCatalogRequired = requiresMobileCoverTemplateCatalog(draft)
  const templateCatalogPending = Boolean(
    templateCatalogRequired
    && !templatesError
    && (templatesLoading || !templatesResolved),
  )
  const templateCatalogBlocking = Boolean(
    templateCatalogRequired
    && templatesError,
  )
  const initialCoverHadPersistedConfiguration = (
    initialCoverConfigurationRef.current.hasPersistedConfiguration
  )
  const defaultTemplateCandidate = resolveMobileCoverDefaultTemplate(
    draft,
    templates,
    initialCoverHadPersistedConfiguration,
  )
  const waitingForInitialDefaultTemplate = (
    isMobileCoverDraftEligibleForDefaultTemplate(
      draft,
      initialCoverHadPersistedConfiguration,
    )
    && (!templatesResolved || Boolean(defaultTemplateCandidate))
  )
  const displayTitle = resolveMobileCoverDisplayTitle(draft)
  const primaryLayer = resolvePrimaryCoverLayer(draft.textLayout)
  const previewStyle = composeCoverLayerStyle(
    primaryLayer?.style,
    draft.textLayout.canvas.image_blur_strength,
  )
  const sourcePreviewUrl = draft.sourceVideoPath
    ? appendCacheBuster(
      resolveCoverVideoUrl(draft.sourceVideoPath, project.project_name),
      draft.sourceGeneratedAt,
    )
    : ''
  const resultPreviewUrl = draft.generatedVideoUrl
    ? appendCacheBuster(
      resolveCoverVideoUrl(draft.generatedVideoUrl, project.project_name),
      draft.generatedAt,
    )
    : ''
  const resultStale = isMobileCoverResultStale(draft)
  const taskActive = Boolean(draft.taskId)
  const uploadActive = Boolean(uploadProgress)
  const templateApplying = Boolean(templateApplyingId)
  const controlsDisabled = taskActive
    || submitting
    || uploadActive
    || templateApplying
  const serializedDraft = useMemo(() => serializeDraft(draft), [draft])
  const previewRequest = useMemo(
    () => buildMobileCoverPreviewRequest(draft),
    [draft],
  )
  const previewRequestKey = useMemo(() => JSON.stringify({
    project: project.project_name,
    source: draft.sourceVideoPath,
    sourceGeneratedAt: draft.sourceGeneratedAt,
    request: previewRequest,
    compositionVersion,
  }), [
    compositionVersion,
    draft.sourceGeneratedAt,
    draft.sourceVideoPath,
    previewRequest,
    project.project_name,
  ])
  const canBuildPreview = draft.coverEnabled
    && Boolean(draft.sourceVideoPath || draft.customCoverPath)
  const activePreviewMode: PreviewMode = (
    previewMode === 'result' && resultPreviewUrl
  )
    ? 'result'
    : 'preview'

  const persistDraft = useCallback(async (
    nextDraft: MobileCoverDraft,
    overrides: Record<string, unknown> = {},
  ) => {
    setSaveState('saving')
    try {
      const updated = await updateProjectStep(project.project_name, {
        step_key: MOBILE_COVER_STEP_KEY,
        updates: buildMobileCoverStepUpdates(nextDraft, overrides),
      })
      baselineRef.current = serializeDraft(nextDraft)
      setSaveState('saved')
      onProjectUpdated(updated)
      return updated
    } catch (error) {
      setSaveState('error')
      throw error
    }
  }, [onProjectUpdated, project.project_name])

  const refreshFromServer = useCallback(async (
    terminalTaskId = '',
  ) => {
    try {
      const refreshed = await getProject(project.project_name)
      const restored = initialDraft(refreshed)
      const serverStep = refreshed.steps?.[MOBILE_COVER_STEP_KEY]
      const serverTaskId = String(serverStep?.task_id || '').trim()
      const serverStatus = String(serverStep?.status || '').trim().toLowerCase()
      const next = terminalTaskId
        ? reconcileMobileCoverTerminalRefresh(
            restored,
            terminalTaskId,
            serverTaskId,
            serverStatus,
          )
        : restored
      setDraft(next)
      baselineRef.current = serializeDraft(next)
      setPreviewMode(resolveMobileCoverPreviewMode(next))
      onProjectUpdated(refreshed)
      return {
        draft: next,
        taskId: serverTaskId,
        status: serverStatus,
      }
    } catch {
      return null
    }
  }, [onProjectUpdated, project.project_name])

  useEffect(() => {
    if (
      templatesLoading
      || templatesError
      || taskActive
      || submitting
      || uploadActive
      || templateApplyingId
      || !draft.coverEnabled
      || draft.templateId
    ) return
    const defaultTemplate = defaultTemplateCandidate
    if (!defaultTemplate) return
    const attemptKey = `${project.project_name}:${defaultTemplate.id}`
    if (defaultTemplateAttemptRef.current === attemptKey) return
    defaultTemplateAttemptRef.current = attemptKey
    setTemplateApplyingId(defaultTemplate.id)

    void (async () => {
      try {
        const asset = defaultTemplate.coverImagePath
          ? await copyProjectCoverTemplateImage(
            project.project_name,
            defaultTemplate.id,
          )
          : null
        if (
          projectNameRef.current !== project.project_name
          || draftRef.current.templateId
        ) return
        const next = applyMobileCoverTemplate(
          draftRef.current,
          defaultTemplate,
          asset,
        )
        setDraft(next)
        setCustomCoverName(asset ? defaultTemplate.name : '')
        setPreviewMode('preview')
        await persistDraft(next)
        showSuccess(`已自动应用默认封面模板“${defaultTemplate.name}”并保存。`)
      } catch (error) {
        showError(errorMessage(
          error,
          '默认封面模板应用失败，请在模板列表中重新选择。',
        ))
      } finally {
        setTemplateApplyingId((current) => (
          current === defaultTemplate.id ? '' : current
        ))
      }
    })()
  }, [
    draft,
    defaultTemplateCandidate,
    persistDraft,
    project.project_name,
    showError,
    showSuccess,
    submitting,
    taskActive,
    templateApplyingId,
    templates,
    templatesError,
    templatesLoading,
    uploadActive,
  ])

  useEffect(() => {
    if (projectNameRef.current !== project.project_name) {
      projectNameRef.current = project.project_name
      const next = initialDraft(project)
      setDraft(next)
      baselineRef.current = next.needsNormalization ? '' : serializeDraft(next)
      setPreviewMode(resolveMobileCoverPreviewMode(next))
      setComposition(null)
      setCompositionError('')
      setTaskMessage(next.taskId ? '正在恢复封面合成任务' : '')
      setTaskNextMessage('')
      setTaskProgress(null)
      setTaskProgressVisible(false)
      setSaveState('idle')
      return
    }
    if (controlsDisabled) return
    const source = resolveMobileCoverSource(project)
    const sourceChanged = source.videoPath !== draft.sourceVideoPath
      || source.generatedAt !== draft.sourceGeneratedAt
      || source.label !== draft.sourceVideoLabel
    if (!sourceChanged) return
    const next = initialDraft(project)
    setDraft(next)
    baselineRef.current = next.needsNormalization ? '' : serializeDraft(next)
    setPreviewMode(resolveMobileCoverPreviewMode(next))
  }, [
    controlsDisabled,
    draft.sourceGeneratedAt,
    draft.sourceVideoLabel,
    draft.sourceVideoPath,
    project,
  ])

  useEffect(() => {
    if (
      controlsDisabled
      || waitingForInitialDefaultTemplate
      || baselineRef.current === serializedDraft
    ) return
    setSaveState('saving')
    const timer = window.setTimeout(() => {
      void persistDraft(draft).catch((error) => {
        showError(errorMessage(
          error,
          '保存封面设置失败，请稍后重试。',
        ))
      })
    }, 900)
    return () => window.clearTimeout(timer)
  }, [
    controlsDisabled,
    draft,
    persistDraft,
    serializedDraft,
    showError,
    waitingForInitialDefaultTemplate,
  ])

  useEffect(() => {
    if (!canBuildPreview || taskActive) {
      setComposition(null)
      setCompositionLoading(false)
      setCompositionReady(false)
      setCompositionError('')
      return
    }
    let cancelled = false
    setCompositionLoading(true)
    setCompositionReady(false)
    setCompositionError('')
    const timer = window.setTimeout(() => {
      void buildProjectCoverPreviewComposition(
        project.project_name,
        previewRequest,
      ).then((response) => {
        if (!cancelled) setComposition(response)
      }).catch((error) => {
        if (!cancelled) {
          setComposition(null)
          setCompositionError(errorMessage(
            error,
            '封面预览生成失败，请重试。',
          ))
        }
      }).finally(() => {
        if (!cancelled) setCompositionLoading(false)
      })
    }, 350)
    return () => {
      cancelled = true
      window.clearTimeout(timer)
    }
  }, [
    canBuildPreview,
    previewRequest,
    previewRequestKey,
    project.project_name,
    taskActive,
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
      step_key: MOBILE_COVER_STEP_KEY,
      updated_at: new Date().toISOString(),
    })
  }, [project.project_name, project.user_id])

  const clearOwnRecovery = useCallback((taskId: string) => {
    const userId = String(project.user_id || '').trim()
    if (!userId) return
    const context = read(userId, 'creation')
    if (
      context?.project_name === project.project_name
      && context.step_key === MOBILE_COVER_STEP_KEY
      && context.task_id === taskId
    ) {
      clearFeature(userId, 'creation')
    }
  }, [project.project_name, project.user_id])

  useEffect(() => {
    if (draft.taskId) writeRecovery(draft.taskId)
  }, [draft.taskId, writeRecovery])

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
  ) => {
    const queueAhead = Math.max(0, Number(task.queue_ahead || 0))
    const message = task.status === 'pending' && queueAhead > 0
      ? `正在排队，前方还有 ${queueAhead} 个任务`
      : String(task.message || '正在生成并插入封面')
    const progress = typeof task.progress === 'number' ? task.progress : null
    setTaskMessage(message)
    setTaskNextMessage(String(task.next_message || ''))
    setTaskProgress(progress)
    setTaskProgressVisible(Boolean(task.progress_visible) && progress !== null)
  }

  useTaskPolling<ProjectCoverApplyTaskResult>({
    taskId: draft.taskId,
    intervalMs: 1500,
    onTask: async (task) => {
      if (task.status === 'pending' || task.status === 'running') {
        syncTaskPresentation(task)
        return
      }

      const terminalTaskId = draft.taskId
      const refreshed = await refreshFromServer(terminalTaskId)
      if (
        refreshed?.taskId === terminalTaskId
        && ['pending', 'queued', 'processing', 'running', 'generating']
          .includes(refreshed.status)
      ) {
        setTaskMessage('任务已结束，正在同步服务器保存的结果')
        setTaskNextMessage('服务器完成写入后会自动更新本页')
        setTaskProgress(null)
        setTaskProgressVisible(false)
        return
      }
      clearOwnRecovery(terminalTaskId)
      resetTaskPresentation()

      if (refreshed) {
        if (
          isMobileCoverTerminalTaskSuperseded(
            terminalTaskId,
            refreshed.taskId,
          )
        ) {
          showInfo('旧封面任务已结束，页面已切换到服务器上的最新任务。')
          return
        }
        if (
          task.status === 'completed'
          && refreshed.draft.generatedVideoUrl
          && refreshed.draft.renderEngine === 'hyperframes'
          && !isMobileCoverResultStale(refreshed.draft)
        ) {
          showSuccess('封面成片已生成，可以直接预览。')
          return
        }
        if (task.status === 'completed') {
          showInfo('封面任务已结束，页面已同步服务器上的最新结果。')
          return
        }
        if (refreshed.status === 'error') {
          showError(
            refreshed.draft.errorMessage
            || task.error
            || '封面合成失败，请稍后重试。',
          )
        } else {
          showInfo('旧封面任务已结束，页面已同步服务器上的最新状态。')
        }
        return
      }

      if (
        task.status === 'completed'
        && task.result?.video_url
        && task.result.render_engine === 'hyperframes'
      ) {
        const generatedAt = typeof task.result.generated_at === 'number'
          ? task.result.generated_at
          : Date.now()
        const nextDraft: MobileCoverDraft = {
          ...draft,
          taskId: '',
          persistedStatus: 'completed',
          generatedVideoUrl: task.result.video_url,
          projectVideoPath: task.result.project_video_path || '',
          coverImagePath: task.result.cover_image_path || '',
          generatedAt,
          renderEngine: 'hyperframes',
          renderTitleText: resolveMobileCoverDisplayTitle(draft),
          renderTextLayout: draft.textLayout,
          renderSettings: createMobileCoverRenderSettings(draft),
          generatedSignature: '',
          resultStale: false,
          errorMessage: '',
          needsNormalization: false,
          sourceVideoPath: task.result.source_video_path
            || draft.sourceVideoPath,
          sourceVideoLabel: task.result.source_video_label
            || draft.sourceVideoLabel,
        }
        nextDraft.generatedSignature = buildMobileCoverRenderSignature(nextDraft)
        setDraft(nextDraft)
        baselineRef.current = serializeDraft(nextDraft)
        setPreviewMode('result')
        showInfo('封面已生成；网络恢复后会自动同步服务器保存的结果。')
        return
      }

      const message = task.status === 'completed'
        ? '封面任务没有返回可用的 Hyperframes 成片，请重新生成。'
        : task.error || '封面合成失败，请稍后重试。'
      const nextDraft: MobileCoverDraft = {
        ...draft,
        taskId: '',
        persistedStatus: 'error',
        errorMessage: message,
      }
      setDraft(nextDraft)
      baselineRef.current = serializeDraft(nextDraft)
      showError(message)
    },
    onNoticeablePollError: (error) => {
      showError(
        `封面任务状态查询暂时失败，系统仍会继续重试${formatTaskPollErrorDetail(error)}`,
      )
    },
  })

  const handleSkipChange = (checked: boolean) => {
    if (controlsDisabled) return
    const next = updateMobileCoverDraft(draft, {
      coverEnabled: !checked,
      taskId: '',
      persistedStatus: checked ? 'completed' : 'draft',
      resultStale: false,
      errorMessage: '',
    })
    setDraft(next)
    setPreviewMode('preview')
    void persistDraft(next).then(() => {
      showSuccess(checked
        ? '已跳过封面，将直接使用上一环节视频继续制作。'
        : '已恢复封面制作。')
    }).catch((error) => {
      showError(errorMessage(error, '保存跳过设置失败。'))
    })
  }

  const handleTitleChange = (value: string) => {
    setDraft((current) => updateMobileCoverDraft(current, {
      titleText: value,
    }))
    setPreviewMode('preview')
  }

  const handleTemplateSelect = async (template: CoverTemplate) => {
    if (controlsDisabled || !draft.coverEnabled) return
    setTemplateApplyingId(template.id)
    sourceVideoRef.current?.pause()
    try {
      const asset = template.coverImagePath
        ? await copyProjectCoverTemplateImage(project.project_name, template.id)
        : null
      const next = applyMobileCoverTemplate(draft, template, asset)
      setDraft(next)
      setCustomCoverName(asset ? template.name : '')
      setPreviewMode('preview')
      setEditorSheet(null)
      showSuccess(`已应用封面模板“${template.name}”。`)
    } catch (error) {
      showError(errorMessage(error, '应用封面模板失败，请重试。'))
    } finally {
      setTemplateApplyingId('')
    }
  }

  const handleUpload = async (file: File) => {
    if (controlsDisabled || !draft.coverEnabled) return
    setUploadProgress(createInitialUploadProgressFromSize(file.size))
    try {
      const response = await uploadProjectCustomCover(
        project.project_name,
        file,
        {
          onUploadProgress: (progress) => {
            const next = toUploadProgressView(progress)
            setUploadProgress(progress.percent >= 1
              ? toUploadProcessingProgress(next)
              : next)
          },
        },
      )
      const next = updateMobileCoverDraft(draft, {
        customCoverPath: response.path,
        customCoverAssetVersion: response.asset_version,
        customCoverMode: 'image_only',
      })
      setDraft(next)
      setCustomCoverName(file.name)
      setPreviewMode('preview')
      showSuccess('自定义封面图片已上传。')
    } catch (error) {
      showError(errorMessage(error, '封面图片上传失败，请重试。'))
    } finally {
      setUploadProgress(null)
      if (fileInputRef.current) fileInputRef.current.value = ''
    }
  }

  const clearCustomCover = () => {
    if (controlsDisabled) return
    const next = updateMobileCoverDraft(draft, {
      customCoverPath: '',
      customCoverAssetVersion: '',
      customCoverMode: 'image_only',
    })
    setDraft(next)
    setCustomCoverName('')
    setPreviewMode('preview')
  }

  const setCustomCoverMode = (mode: 'image_only' | 'overlay_text') => {
    if (controlsDisabled || !draft.customCoverPath) return
    setDraft((current) => updateMobileCoverDraft(current, {
      customCoverMode: mode,
    }))
    setPreviewMode('preview')
  }

  const startApply = async () => {
    if (controlsDisabled) return
    const issue = validateMobileCoverApply(
      draft,
      !templatesLoading && !templatesError ? templates : undefined,
      {
        templateCatalogPending,
        templateCatalogUnavailable: Boolean(templatesError),
      },
    )
    if (issue) {
      showInfo(issue.message)
      return
    }

    sourceVideoRef.current?.pause()
    const startingDraft: MobileCoverDraft = {
      ...draft,
      taskId: '',
      persistedStatus: 'draft',
      errorMessage: '',
      needsNormalization: false,
    }
    setDraft(startingDraft)
    setPreviewMode('preview')
    setSubmitting(true)
    setTaskMessage('正在提交封面合成任务')
    setTaskNextMessage('')
    setTaskProgress(null)
    setTaskProgressVisible(false)

    try {
      // Drain any older autosave and persist the exact inputs that are about
      // to be submitted. This guarantees an older queued write cannot land
      // after the backend has claimed the task token.
      await persistDraft(startingDraft)
      const created = await applyProjectCoverTask(
        project.project_name,
        buildMobileCoverApplyRequest(startingDraft),
      )
      const nextDraft: MobileCoverDraft = {
        ...startingDraft,
        taskId: created.task_id,
        persistedStatus: 'processing',
      }
      setDraft(nextDraft)
      // The endpoint persists this task token before returning. A second
      // frontend write here could race a very fast completion and overwrite
      // the completed result back to "processing".
      baselineRef.current = serializeDraft(nextDraft)
      setSaveState('saved')
      writeRecovery(created.task_id)
    } catch (error) {
      const refreshed = await getProject(project.project_name).catch(() => null)
      if (refreshed) {
        const recovered = initialDraft(refreshed)
        if (recovered.taskId) {
          setDraft(recovered)
          baselineRef.current = serializeDraft(recovered)
          writeRecovery(recovered.taskId)
          onProjectUpdated(refreshed)
          showInfo('已恢复服务器刚刚创建的封面任务。')
          return
        }
      }
      const message = errorMessage(error, '封面合成任务启动失败，请重试。')
      const failedDraft: MobileCoverDraft = {
        ...startingDraft,
        persistedStatus: 'error',
        errorMessage: message,
      }
      setDraft(failedDraft)
      showError(message)
    } finally {
      setSubmitting(false)
    }
  }

  const handleExit = async () => {
    if (exiting) return
    setExiting(true)
    if (
      !taskActive
      && !uploadActive
      && !templateApplying
      && !submitting
      && baselineRef.current !== serializeDraft(draft)
    ) {
      try {
        await persistDraft(draft)
      } catch (error) {
        showError(errorMessage(
          error,
          '离开前保存封面设置失败，请重试。',
        ))
        setExiting(false)
        return
      }
    }
    sourceVideoRef.current?.pause()
    if (onExit) onExit()
    else navigate(-1)
    setExiting(false)
  }

  const handleManageTemplates = async () => {
    if (exiting || controlsDisabled) return
    setExiting(true)
    try {
      if (baselineRef.current !== serializeDraft(draft)) {
        await persistDraft(draft)
      }
      sourceVideoRef.current?.pause()
      setEditorSheet(null)
      navigate('/settings/covers')
    } catch (error) {
      showError(errorMessage(
        error,
        '打开模板管理前保存封面设置失败，请重试。',
      ))
      setExiting(false)
    }
  }

  const busyTitle = templateApplying
    ? '正在应用封面模板'
    : '正在生成封面成片'
  const busyDetail = templateApplying
    ? '模板图片正在复制到当前项目，请稍候。'
    : '任务由后台继续执行，刷新或离开页面不会取消。'
  const resultReady = draft.coverEnabled
    ? Boolean(resultPreviewUrl && !resultStale && !taskActive)
    : Boolean(draft.sourceVideoPath)
  const coverStatus = taskActive || submitting
    ? { tone: 'processing' as const, label: '封面合成正在后台处理' }
    : templateSelectionInvalid
      ? {
          tone: 'stale' as const,
          label: missingTemplateFallback === 'project_cover'
            ? '原模板已删除，当前使用项目自有封面'
            : missingTemplateFallback === 'project_snapshot'
              ? '原模板已删除，当前使用项目快照'
              : '原模板已删除且没有可用快照，请重新选择模板',
        }
      : draft.errorMessage
      ? {
          tone: 'error' as const,
          label: resultPreviewUrl
            ? '重新生成失败，上一版成片已保留'
            : '封面生成失败，请检查后重试',
        }
      : resultStale
        ? { tone: 'stale' as const, label: '封面设置已变化，需要重新添加' }
        : resultReady
          ? {
              tone: 'ready' as const,
              label: draft.coverEnabled
                ? '封面成片已保存到当前项目'
                : '已保存跳过封面设置',
            }
          : { tone: 'idle' as const, label: '完成设置并添加封面后保存成片' }

  const openNextStep = async () => {
    if (!resultReady || exiting || controlsDisabled) return
    setExiting(true)
    try {
      if (baselineRef.current !== serializeDraft(draft)) {
        await persistDraft(draft)
      }
      sourceVideoRef.current?.pause()
      navigate(
        `/creation?project=${encodeURIComponent(project.project_name)}&step=8&edit=8`,
      )
    } catch (error) {
      showError(errorMessage(error, '进入发布前保存封面设置失败，请重试。'))
    } finally {
      setExiting(false)
    }
  }

  return (
    <>
      <div className="relative mx-auto min-h-[calc(100dvh-66px-env(safe-area-inset-bottom))] w-full max-w-[430px] bg-slate-50 pb-[calc(164px+env(safe-area-inset-bottom))] text-slate-950">
        <header className="relative flex h-[calc(48px+env(safe-area-inset-top))] items-end justify-between border-b border-slate-100 bg-white px-2 pb-0 pt-[env(safe-area-inset-top)]">
          <button type="button" onClick={() => void handleExit()} className="flex h-12 w-12 items-center justify-center text-slate-700" aria-label="返回全部步骤">
            <ChevronLeft size={24} strokeWidth={2.15} aria-hidden="true" />
          </button>
          <h2 className="absolute inset-x-14 bottom-0 flex h-12 items-center justify-center text-center text-[17px] font-semibold tracking-tight">新建口播</h2>
          <button type="button" onClick={() => setMoreMenuOpen(true)} className="flex h-12 w-12 items-center justify-center text-slate-700" aria-label="更多操作">
            <MoreHorizontal size={22} aria-hidden="true" />
          </button>
        </header>
        <MobileCreationMoreMenu
          open={moreMenuOpen}
          onClose={() => setMoreMenuOpen(false)}
          onShowAllSteps={() => void handleExit()}
          onOpenTasks={() => navigate('/tasks')}
        />

        <CoverPrototypeProgress onExit={() => void handleExit()} />

        <main className="px-4 pt-[11px]">
          <h1 className="text-[17.5px] font-[550] leading-7 tracking-tight">设置视频封面</h1>

          <div className="mt-0.5 [&>div]:h-12 [&>div]:min-h-0 [&>div]:items-center [&>div]:overflow-visible [&>div]:rounded-lg [&>div]:px-3 [&>div]:py-1.5 [&>div]:gap-2 [&>div>div>h3]:text-[12px] [&>div>div>h3]:font-[550] [&>div>div>p]:mt-0.5 [&>div>div>p]:truncate [&>div>div>p]:text-[10.25px] [&>div>div>p]:leading-4 [&>div>button]:h-12 [&>div>button]:min-w-[86px] [&>div>button]:rounded-full">
            <MobileWorkflowSkipCard
              title="跳过封面设置"
              description="开启后将直接使用上一环节视频继续制作。"
              checked={!draft.coverEnabled}
              disabled={controlsDisabled}
              onChange={handleSkipChange}
            />
          </div>

          <section className={`mt-2 flex h-[34px] items-center rounded-lg border bg-white px-3 ${
            draft.sourceVideoPath ? 'border-emerald-100' : 'border-amber-200'
          }`}>
            <span className={`flex h-7 w-7 items-center justify-center rounded-full ${
              draft.sourceVideoPath
                ? 'bg-emerald-50 text-emerald-600'
                : 'bg-amber-50 text-amber-600'
            }`}>
              {draft.sourceVideoPath
                ? <Play size={13} fill="currentColor" aria-hidden="true" />
                : <AlertCircle size={13} aria-hidden="true" />}
            </span>
            <span className="ml-2 flex-1 text-[14px] font-semibold">
              {draft.sourceVideoPath ? '源视频已就绪' : '等待源视频'}
            </span>
            <span className="text-[12px] font-medium text-slate-400">
              {draft.sourceVideoPath
                ? draft.sourceVideoLabel || '上一环节成片'
                : '请先完成口播视频'}
            </span>
            {draft.sourceVideoPath ? (
              <Check size={15} className="ml-2 text-emerald-600" strokeWidth={2.5} aria-hidden="true" />
            ) : null}
          </section>

          <div className="mt-1.5 grid grid-cols-2 rounded-lg bg-slate-100 p-1 text-[11px] font-semibold">
            <button
              type="button"
              onClick={() => setPreviewMode('preview')}
              className={`relative min-h-12 after:absolute after:inset-x-0 after:top-1/2 after:h-12 after:-translate-y-1/2 after:content-[''] ${
                activePreviewMode === 'preview' ? 'rounded-md bg-white text-violet-700 shadow-sm' : 'rounded-md text-slate-400'
              }`}
            >
              封面预览
            </button>
            <button
              type="button"
              onClick={() => setPreviewMode('result')}
              disabled={!resultPreviewUrl}
              className={`relative min-h-12 after:absolute after:inset-x-0 after:top-1/2 after:h-12 after:-translate-y-1/2 after:content-[''] ${
                activePreviewMode === 'result'
                ? 'rounded-md bg-white text-violet-700 shadow-sm'
                : 'rounded-md text-slate-400 disabled:text-slate-300'
              }`}
            >
              {resultStale ? '上一版成片' : '带封面成片'}
            </button>
          </div>

          {activePreviewMode === 'result' && resultPreviewUrl ? (
            <MobileVideoPreview
              videoUrl={resultPreviewUrl}
              mediaKey={`${project.project_name}:step7:${draft.generatedAt || resultPreviewUrl}`}
              fallbackLabel="还没有带封面的成片"
              statusLabel={resultStale ? '待更新' : '已生成'}
              statusClassName={resultStale
                ? 'bg-amber-500 text-white'
                : 'bg-emerald-500 text-white'}
              assetName={resultStale ? '上一版封面成片' : '带封面成片'}
              mediaLabel={resultStale ? '上一版封面成片' : '带封面成片'}
              fullscreenTitle={resultStale ? '上一版封面成片预览' : '带封面成片预览'}
              durationHint={draft.sourceDuration || undefined}
              canPlay={!controlsDisabled}
              onFailed={() => showError('带封面成片暂时无法播放')}
            />
          ) : (
          <section className="relative mx-auto mt-1.5 aspect-[9/16] w-[211px] overflow-hidden rounded-lg bg-[#b7ada1] shadow-[0_10px_28px_-18px_rgba(15,23,42,0.7)]">
            {composition?.html ? (
              <HyperframesCoverPreview
                html={composition.html}
                width={composition.width}
                height={composition.height}
                style={previewStyle}
                textLayers={draft.textLayout.layers}
                imageBlurStrength={draft.textLayout.canvas.image_blur_strength}
                selectedLayerId={primaryLayer?.id}
                className="h-full w-full"
                onReadyChange={setCompositionReady}
                onError={(message, context) => {
                  if (!context?.hasActive) setCompositionReady(false)
                  setCompositionError(message || '封面预览显示失败。')
                }}
              />
            ) : selectedTemplate ? (
              <MobileCoverTemplatePreview
                template={selectedTemplate}
                baseImageUrl={templatePreviewSource(selectedTemplate)}
                titleText={displayTitle || selectedTemplate.previewTitleText}
                className="h-full w-full"
              />
            ) : sourcePreviewUrl ? (
              <video
                ref={sourceVideoRef}
                src={sourcePreviewUrl}
                className="h-full w-full object-cover"
                muted
                playsInline
                preload="metadata"
              />
            ) : (
              <div className="h-full w-full bg-[radial-gradient(circle_at_50%_20%,#eee8df_0,#d6c8b7_42%,#7f7468_100%)]" />
            )}
            {activePreviewMode === 'preview' && !composition?.html && !selectedTemplate && sourcePreviewUrl ? (
              <>
                {displayTitle ? (
                  <div className="absolute inset-x-3 top-8 text-center">
                    <span className="inline-block rounded bg-violet-600/95 px-2 py-1 text-[16px] font-semibold leading-6 text-white">
                      {displayTitle}
                    </span>
                  </div>
                ) : null}
                <span className="absolute bottom-2 left-1/2 -translate-x-1/2 rounded-full bg-black/60 px-2 py-1 text-[10px] font-semibold text-white">封面预览</span>
              </>
            ) : null}
            {activePreviewMode === 'preview' && (compositionLoading || (composition?.html && !compositionReady)) && !compositionError ? (
              <div role="status" className="absolute inset-0 flex flex-col items-center justify-center bg-slate-950/35 text-white backdrop-blur-[1px]">
                <Loader2 size={20} className="animate-spin" aria-hidden="true" />
                <span className="mt-2 text-[11px] font-semibold">正在生成真实封面预览</span>
              </div>
            ) : null}
            {activePreviewMode === 'preview' && compositionError ? (
              <button
                type="button"
                onClick={() => setCompositionVersion((value) => value + 1)}
                className="absolute inset-0 flex flex-col items-center justify-center bg-slate-950/70 px-4 text-center text-white"
              >
                <AlertCircle size={20} className="text-amber-300" aria-hidden="true" />
                <span className="mt-2 text-[11px] font-semibold">真实预览生成失败</span>
                <span className="mt-1 text-[11px] font-medium text-white/70">点此重试</span>
              </button>
            ) : null}
          </section>
          )}

          <div className="mt-2 overflow-visible rounded-lg border border-slate-200 bg-white">
            <button
              type="button"
              onClick={() => setEditorSheet('templates')}
              disabled={controlsDisabled || !draft.coverEnabled}
              className="relative flex h-12 w-full items-center border-b border-slate-100 px-2 text-left disabled:opacity-50"
            >
              <span className="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg bg-violet-100 text-violet-700">
                <ImageIcon size={15} strokeWidth={1.9} aria-hidden="true" />
              </span>
              <span className="ml-2.5 min-w-0 flex-1">
                <span className="block text-[11.25px] font-[550] leading-[14px]">封面模板</span>
                <span className="mt-px block truncate text-[9.5px] font-normal leading-[12px] text-slate-400">
                  {templateCatalogPending
                    ? '模板仍在加载，请稍候'
                    : templateCatalogBlocking
                    ? '模板加载失败，请重新加载'
                    : templateSelectionInvalid
                    ? missingTemplateFallback === 'project_cover'
                      ? '原模板已删除 · 使用项目封面'
                      : missingTemplateFallback === 'project_snapshot'
                        ? '原模板已删除 · 使用项目快照'
                        : '原模板已删除，请重新选择'
                    : selectedTemplate?.name || '未选择模板'}
                </span>
              </span>
              <span className="ml-2 flex h-9 items-center text-[11px] font-[550] text-violet-700">
                {templateCatalogPending ? '加载中' : templateCatalogBlocking ? '重试' : templateSelectionInvalid ? '重选' : '更换'} <ChevronRight size={14} aria-hidden="true" />
              </span>
            </button>
            <button
              type="button"
              onClick={() => setEditorSheet('title')}
              disabled={controlsDisabled || !draft.coverEnabled || !primaryLayer}
              className="relative flex h-12 w-full items-center border-b border-slate-100 px-2 text-left disabled:opacity-50"
            >
              <span className="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg bg-violet-100 text-violet-700">
                <span className="flex h-4 w-4 items-center justify-center rounded-[3px] bg-violet-600 text-[9px] font-semibold leading-none text-white">T</span>
              </span>
              <span className="ml-2.5 min-w-0 flex-1">
                <span className="block text-[11.25px] font-[550] leading-[14px]">标题文字</span>
                <span className="mt-px block truncate text-[9.5px] font-normal leading-[12px] text-slate-400">
                  {displayTitle || '未设置标题'}
                </span>
              </span>
              <PenLine size={14} strokeWidth={1.8} className="ml-2 text-slate-400" aria-hidden="true" />
            </button>
            <button
              type="button"
              onClick={() => setEditorSheet('layout')}
              disabled={controlsDisabled || !draft.coverEnabled}
              className="relative flex h-12 w-full items-center px-2 text-left disabled:opacity-50"
            >
              <span className="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg bg-violet-100 text-violet-700">
                <LayoutTemplate size={15} strokeWidth={1.9} aria-hidden="true" />
              </span>
              <span className="ml-2.5 min-w-0 flex-1">
                <span className="block text-[11.25px] font-[550] leading-[14px]">布局与样式</span>
                <span className="mt-px block truncate text-[9.5px] font-normal leading-[12px] text-slate-400">
                  {previewStyle.is_vertical ? '竖排' : alignmentLabel(previewStyle.align)} · {previewStyle.font_color}
                </span>
              </span>
              <ChevronRight size={14} className="ml-2 text-slate-400" aria-hidden="true" />
            </button>
          </div>

          <div className={`mt-2 flex h-[28px] items-center rounded-lg px-3 ${
            coverStatus.tone === 'ready'
              ? 'bg-emerald-50 text-emerald-800'
              : coverStatus.tone === 'error'
                ? 'bg-rose-50 text-rose-700'
                : coverStatus.tone === 'stale'
                  ? 'bg-amber-50 text-amber-800'
                  : 'bg-violet-50 text-violet-700'
          }`}>
            {coverStatus.tone === 'processing'
              ? <Loader2 size={15} className="animate-spin" aria-hidden="true" />
              : coverStatus.tone === 'ready'
                ? <Check size={15} strokeWidth={2.5} aria-hidden="true" />
                : <AlertCircle size={15} aria-hidden="true" />}
            <span className="ml-2 truncate text-[11px] font-semibold">{coverStatus.label}</span>
          </div>
        </main>

        <div className="fixed inset-x-0 bottom-[calc(66px+env(safe-area-inset-bottom))] z-30 mx-auto max-w-[430px] border-t border-slate-200 bg-white px-4 py-2">
          <div className="grid grid-cols-[0.88fr_1.12fr] gap-3">
            <button
              type="button"
              onClick={() => void startApply()}
              disabled={controlsDisabled || !draft.coverEnabled || !draft.sourceVideoPath || templateSelectionBlocking || templateCatalogPending || templateCatalogBlocking || exiting}
              className="h-12 rounded-lg border border-violet-200 bg-white text-[14px] font-semibold text-violet-700 disabled:opacity-60"
            >
              {draft.coverEnabled && draft.generatedVideoUrl && !draft.resultStale
                ? '重新添加封面'
                : '添加封面'}
            </button>
            <button
              type="button"
              onClick={() => void openNextStep()}
              disabled={!resultReady || exiting || controlsDisabled}
              className="h-12 rounded-lg bg-violet-600 text-[14px] font-semibold text-white disabled:bg-violet-300"
            >
              下一步：视频发布
            </button>
          </div>
        </div>
      </div>

      <CoverSettingsSheet
        open={editorSheet !== null}
        type={editorSheet}
        busy={controlsDisabled}
        draft={draft}
        displayTitle={displayTitle}
        selectedTemplate={selectedTemplate}
        templateSelectionInvalid={templateSelectionInvalid}
        missingTemplateFallback={missingTemplateFallback}
        sortedTemplates={sortedTemplates}
        templatesLoading={templatesLoading}
        templatesError={templatesError}
        templateApplyingId={templateApplyingId}
        previewStyle={previewStyle}
        saveState={saveState}
        customCoverName={customCoverName}
        primaryLayerAvailable={Boolean(primaryLayer)}
        onClose={() => {
          if (!controlsDisabled) setEditorSheet(null)
        }}
        onTitleChange={handleTitleChange}
        onRestoreTitle={() => handleTitleChange('')}
        onTemplateSelect={(template) => void handleTemplateSelect(template)}
        onManageTemplates={() => void handleManageTemplates()}
        onRetryTemplates={() => void loadTemplates()}
        onPickImage={() => fileInputRef.current?.click()}
        onClearImage={clearCustomCover}
        onSetCustomCoverMode={setCustomCoverMode}
      />

      <input
        ref={fileInputRef}
        type="file"
        accept="image/jpeg,image/png,image/webp"
        className="sr-only"
        tabIndex={-1}
        aria-hidden="true"
        onChange={(event) => {
          const file = event.target.files?.[0]
          if (file) void handleUpload(file)
        }}
      />

      <UploadProgressModal
        open={Boolean(uploadProgress)}
        progress={uploadProgress}
        title="正在上传封面图片"
        description="这里只显示浏览器到服务器的真实传输进度。"
        processingTitle="上传完成，正在检查图片"
        processingDescription="服务器正在执行安全检查与保存，当前没有可靠百分比。"
      />

      {(taskActive || submitting || templateApplying) && (
        <BusyOverlay
          variant="bar"
          title={busyTitle}
          detail={busyDetail}
          message={templateApplying ? undefined : taskMessage}
          nextMessage={templateApplying ? undefined : taskNextMessage}
          progress={templateApplying ? null : taskProgress}
          progressVisible={templateApplying ? false : taskProgressVisible}
          className="fixed inset-0 z-[110]"
          action={taskActive ? (
            onExit ? (
              <button
                type="button"
                onClick={onExit}
                className="min-h-12 rounded-xl px-4 text-sm font-semibold text-violet-700"
              >
                返回项目步骤
              </button>
            ) : (
              <Link
                to="/tasks"
                className="flex min-h-12 items-center rounded-xl px-4 text-sm font-semibold text-violet-700"
              >
                到任务页查看
              </Link>
            )
          ) : undefined}
        />
      )}

    </>
  )
}

function CoverSettingsSheet({
  open,
  type,
  busy,
  draft,
  displayTitle,
  selectedTemplate,
  templateSelectionInvalid,
  missingTemplateFallback,
  sortedTemplates,
  templatesLoading,
  templatesError,
  templateApplyingId,
  previewStyle,
  saveState,
  customCoverName,
  primaryLayerAvailable,
  onClose,
  onTitleChange,
  onRestoreTitle,
  onTemplateSelect,
  onManageTemplates,
  onRetryTemplates,
  onPickImage,
  onClearImage,
  onSetCustomCoverMode,
}: {
  open: boolean
  type: CoverEditorSheet
  busy: boolean
  draft: MobileCoverDraft
  displayTitle: string
  selectedTemplate: CoverTemplate | null
  templateSelectionInvalid: boolean
  missingTemplateFallback: MobileCoverMissingTemplateFallback
  sortedTemplates: CoverTemplate[]
  templatesLoading: boolean
  templatesError: string
  templateApplyingId: string
  previewStyle: ReturnType<typeof composeCoverLayerStyle>
  saveState: SaveState
  customCoverName: string
  primaryLayerAvailable: boolean
  onClose: () => void
  onTitleChange: (value: string) => void
  onRestoreTitle: () => void
  onTemplateSelect: (template: CoverTemplate) => void
  onManageTemplates: () => void
  onRetryTemplates: () => void
  onPickImage: () => void
  onClearImage: () => void
  onSetCustomCoverMode: (mode: 'image_only' | 'overlay_text') => void
}) {
  const dialogRef = useRef<HTMLDivElement | null>(null)
  const closeRef = useRef(onClose)
  closeRef.current = onClose

  useEffect(() => {
    if (!open || !type) return
    const previousFocus = document.activeElement instanceof HTMLElement
      ? document.activeElement
      : null
    const previousOverflow = document.body.style.overflow
    document.body.style.overflow = 'hidden'
    let focusFrame = 0
    const mountFrame = window.requestAnimationFrame(() => {
      focusFrame = window.requestAnimationFrame(() => {
        const autoFocus = dialogRef.current?.querySelector<HTMLElement>('[data-autofocus]')
        ;(autoFocus ?? dialogRef.current)?.focus()
      })
    })
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape' && !busy) {
        event.preventDefault()
        closeRef.current()
        return
      }
      if (event.key === 'Tab') trapCoverFocus(dialogRef.current, event)
    }
    window.addEventListener('keydown', handleKeyDown)
    return () => {
      window.cancelAnimationFrame(mountFrame)
      window.cancelAnimationFrame(focusFrame)
      window.removeEventListener('keydown', handleKeyDown)
      document.body.style.overflow = previousOverflow
      window.requestAnimationFrame(() => {
        if (previousFocus?.isConnected) previousFocus.focus()
      })
    }
  }, [busy, open, type])

  if (!open || !type) return null
  const title = type === 'templates'
    ? '选择封面模板'
    : type === 'title'
      ? '标题文字'
      : '布局与样式'

  return (
    <ModalPortal>
      <div
        className="fixed inset-0 z-[105] flex items-end justify-center bg-slate-950/45"
        onMouseDown={(event) => {
          if (event.target === event.currentTarget && !busy) onClose()
        }}
      >
        <div
          ref={dialogRef}
          role="dialog"
          aria-modal="true"
          aria-label={title}
          tabIndex={-1}
          className="mobile-feedback-enter w-full max-w-[430px] rounded-t-[22px] bg-white px-4 pb-[max(18px,env(safe-area-inset-bottom))] pt-3 shadow-[0_-18px_46px_rgba(15,23,42,0.2)] outline-none"
        >
          <div className="mx-auto h-1 w-9 rounded-full bg-slate-200" />
          <div className="mt-2 flex h-12 items-center">
            <h3 className="text-[18px] font-semibold text-slate-950">{title}</h3>
            {saveState !== 'idle' ? (
              <span className={`ml-2 text-[11px] font-semibold ${
                saveState === 'error'
                  ? 'text-rose-600'
                  : saveState === 'saved'
                    ? 'text-emerald-600'
                    : 'text-slate-400'
              }`}>
                {saveState === 'saving'
                  ? '保存中…'
                  : saveState === 'saved'
                    ? '已保存'
                    : '保存失败'}
              </span>
            ) : null}
            <button
              type="button"
              onClick={onClose}
              disabled={busy}
              aria-label="关闭"
              className="ml-auto flex h-12 w-12 items-center justify-end text-slate-500 disabled:opacity-40"
            >
              <X size={20} aria-hidden="true" />
            </button>
          </div>

          {type === 'title' ? (
            <>
              <p className="text-[12px] font-medium leading-5 text-slate-500">
                留空时使用文案步骤生成的标题。修改后，已有封面成片会标记为需要重新添加。
              </p>
              <textarea
                data-autofocus
                value={draft.titleText}
                disabled={busy || !primaryLayerAvailable}
                maxLength={MAX_COVER_TEXT_LAYER_LENGTH}
                placeholder={draft.generatedTitle || '输入封面标题'}
                onChange={(event) => onTitleChange(event.target.value)}
                className="mt-3 h-24 w-full resize-none rounded-lg border border-slate-200 bg-white px-3 py-2.5 text-[16px] font-normal leading-6 text-slate-800 outline-none focus:border-violet-500 focus:ring-2 focus:ring-violet-500/20 disabled:bg-slate-100"
              />
              <div className="mt-2 flex items-center justify-between text-[11px] font-medium text-slate-400">
                <span className="min-w-0 truncate">当前显示：{displayTitle || '不显示标题'}</span>
                <span className="shrink-0 tabular-nums">{draft.titleText.length}/{MAX_COVER_TEXT_LAYER_LENGTH}</span>
              </div>
              <div className="mt-4 grid grid-cols-2 gap-3">
                <button
                  type="button"
                  onClick={onRestoreTitle}
                  disabled={busy || !primaryLayerAvailable}
                  className="h-12 rounded-lg border border-slate-300 bg-white text-[13px] font-semibold text-slate-700 disabled:opacity-40"
                >
                  恢复生成标题
                </button>
                <button
                  type="button"
                  onClick={onClose}
                  disabled={busy}
                  className="h-12 rounded-lg bg-violet-600 text-[13px] font-semibold text-white disabled:bg-slate-300"
                >
                  完成
                </button>
              </div>
            </>
          ) : null}

          {type === 'templates' ? (
            <>
              <div className="mb-3 flex items-center justify-between text-[12px] font-medium text-slate-500">
                <span className={templateSelectionInvalid ? 'text-amber-700' : ''}>
                  {templateSelectionInvalid
                    ? missingTemplateFallback === 'project_cover'
                      ? '原模板已删除 · 使用项目封面'
                      : missingTemplateFallback === 'project_snapshot'
                        ? '原模板已删除 · 使用项目快照'
                        : '原模板已删除，请重新选择'
                    : selectedTemplate
                      ? `当前：${selectedTemplate.name}`
                      : '当前未选择模板'}
                </span>
                <button
                  type="button"
                  onClick={onManageTemplates}
                  disabled={busy}
                  className="flex h-12 items-center font-semibold text-violet-700 disabled:opacity-40"
                >
                  管理模板 <ChevronRight size={14} aria-hidden="true" />
                </button>
              </div>
              {templateSelectionInvalid ? (
                <div role={missingTemplateFallback ? 'status' : 'alert'} className="mb-3 rounded-lg border border-amber-200 bg-amber-50 px-3 py-2.5 text-[12px] font-medium leading-5 text-amber-800">
                  {missingTemplateFallback === 'project_cover'
                    ? '原模板已经删除，当前项目自有封面仍然可用，可以直接重新生成；选择新模板会替换当前设置。'
                    : missingTemplateFallback === 'project_snapshot'
                      ? '原模板已经删除，项目内保存的完整样式快照仍然可用，可以直接重新生成；也可以选择新模板。'
                      : '原模板已经删除，项目内没有可用的样式快照或自有封面。请先从下方重新选择模板。'}
                </div>
              ) : null}
              <div className="max-h-[56vh] overflow-y-auto pb-1">
                {templatesLoading ? (
                  <div role="status" className="flex h-36 flex-col items-center justify-center text-[12px] font-semibold text-slate-500">
                    <Loader2 size={22} className="animate-spin text-violet-600" aria-hidden="true" />
                    <span className="mt-2">正在加载封面模板</span>
                  </div>
                ) : templatesError ? (
                  <div role="alert" className="rounded-lg bg-rose-50 px-3 py-3 text-[12px] font-semibold leading-5 text-rose-700">
                    <p>{templatesError}</p>
                    <button type="button" onClick={onRetryTemplates} className="mt-2 h-12 text-rose-700">
                      重新加载
                    </button>
                  </div>
                ) : sortedTemplates.length ? (
                  <div className="grid grid-cols-2 gap-3">
                    {sortedTemplates.map((template) => {
                      const selected = template.id === draft.templateId
                      const applying = template.id === templateApplyingId
                      return (
                        <div
                          key={template.id}
                          className={`relative overflow-hidden rounded-lg border bg-white text-left ${
                            selected
                              ? 'border-violet-500 ring-2 ring-violet-100'
                              : 'border-slate-200'
                          } ${busy ? 'opacity-50' : ''}`}
                        >
                          <div className="aspect-[9/16] overflow-hidden bg-black">
                            <MobileCoverTemplatePreview
                              template={template}
                              baseImageUrl={templatePreviewSource(template)}
                              titleText={displayTitle || template.previewTitleText}
                              className="h-full w-full"
                            />
                          </div>
                          <button
                            type="button"
                            onClick={() => onTemplateSelect(template)}
                            disabled={busy}
                            aria-pressed={selected}
                            aria-label={`选择封面模板：${template.name}`}
                            className="flex h-11 w-full items-center px-2 text-[11px] font-semibold text-slate-800 outline-none transition focus-visible:bg-violet-50 focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-violet-400 disabled:cursor-not-allowed"
                          >
                            <span className="min-w-0 flex-1 truncate">{template.name}</span>
                            {template.isDefault ? (
                              <span className="mr-1 rounded-full bg-violet-50 px-1.5 py-0.5 text-[9px] font-semibold text-violet-700">
                                默认
                              </span>
                            ) : null}
                            {selected ? <Check size={15} className="text-violet-600" aria-hidden="true" /> : null}
                          </button>
                          {applying ? (
                            <span className="absolute inset-0 flex items-center justify-center bg-white/75 text-violet-600">
                              <Loader2 size={22} className="animate-spin" aria-hidden="true" />
                            </span>
                          ) : null}
                        </div>
                      )
                    })}
                  </div>
                ) : (
                  <div className="rounded-lg border border-dashed border-slate-300 px-4 py-6 text-center">
                    <LayoutTemplate size={25} className="mx-auto text-slate-300" aria-hidden="true" />
                    <p className="mt-2 text-[13px] font-semibold text-slate-800">还没有封面模板</p>
                    <p className="mt-1 text-[11px] font-medium text-slate-500">仍可使用默认首帧和标题生成封面。</p>
                  </div>
                )}
              </div>
            </>
          ) : null}

          {type === 'layout' ? (
            <div className="max-h-[60vh] overflow-y-auto pb-1">
              <div className="overflow-hidden rounded-lg border border-slate-200">
                <CompactSummaryRow
                  label="模板"
                  value={templateSelectionInvalid
                    ? missingTemplateFallback === 'project_cover'
                      ? '原模板已删除 · 项目封面'
                      : missingTemplateFallback === 'project_snapshot'
                        ? '原模板已删除 · 项目快照'
                        : '原模板已删除'
                    : selectedTemplate?.name || '未选择模板'}
                />
                <CompactSummaryRow label="文字图层" value={`${draft.textLayout.layers.length} 个`} />
                <CompactSummaryRow
                  label="标题布局"
                  value={previewStyle.is_vertical ? '竖排' : alignmentLabel(previewStyle.align)}
                />
                <CompactSummaryRow
                  label="标题配色"
                  value={`${previewStyle.font_color} / ${previewStyle.stroke_color}`}
                  last
                />
              </div>

              <div className="mt-4">
                <div className="flex items-center">
                  <h4 className="text-[13px] font-semibold text-slate-900">自定义封面图片</h4>
                  <span className="ml-auto text-[11px] font-medium text-slate-400">JPG / PNG / WebP · 10MB 内</span>
                </div>
                {draft.customCoverPath ? (
                  <div className="mt-2 rounded-lg border border-slate-200 px-3 py-3">
                    <div className="flex min-h-11 items-center">
                      <ImageIcon size={19} className="shrink-0 text-violet-600" aria-hidden="true" />
                      <span className="ml-2 min-w-0 flex-1 truncate text-[12px] font-semibold text-slate-800">
                        {customCoverName || selectedTemplate?.name || '项目自定义封面'}
                      </span>
                      <button
                        type="button"
                        onClick={onClearImage}
                        disabled={busy}
                        className="flex h-12 w-12 items-center justify-end text-slate-400"
                        aria-label="移除自定义封面"
                      >
                        <X size={18} aria-hidden="true" />
                      </button>
                    </div>
                    <div className="mt-2 grid grid-cols-2 gap-2 rounded-lg bg-slate-100 p-1">
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() => onSetCustomCoverMode('image_only')}
                        className={`h-12 rounded-md text-[11px] font-semibold ${
                          draft.customCoverMode === 'image_only'
                            ? 'bg-white text-violet-700 shadow-sm'
                            : 'text-slate-500'
                        }`}
                      >
                        直接使用图片
                      </button>
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() => onSetCustomCoverMode('overlay_text')}
                        className={`h-12 rounded-md text-[11px] font-semibold ${
                          draft.customCoverMode === 'overlay_text'
                            ? 'bg-white text-violet-700 shadow-sm'
                            : 'text-slate-500'
                        }`}
                      >
                        图片叠加标题
                      </button>
                    </div>
                  </div>
                ) : null}
                <button
                  type="button"
                  onClick={onPickImage}
                  disabled={busy}
                  className="mt-2 flex h-12 w-full items-center justify-center gap-2 rounded-lg border border-violet-200 bg-white text-[12px] font-semibold text-violet-700 disabled:opacity-40"
                >
                  {draft.customCoverPath
                    ? <RefreshCw size={16} aria-hidden="true" />
                    : <Upload size={16} aria-hidden="true" />}
                  {draft.customCoverPath ? '更换图片' : '上传封面图片'}
                </button>
              </div>

              <div className="mt-4 flex items-start gap-3 rounded-lg bg-slate-50 px-3 py-3">
                <MonitorUp size={18} className="mt-0.5 shrink-0 text-violet-600" aria-hidden="true" />
                <div className="min-w-0 flex-1">
                  <p className="text-[12px] font-semibold text-slate-800">完整图层编辑请使用电脑端</p>
                  <p className="mt-1 text-[11px] font-medium leading-4 text-slate-500">手机保留真实模板样式，不伪造拖拽、坐标和字体编辑能力。</p>
                </div>
                <Link to="/download" className="flex h-12 shrink-0 items-center text-[11px] font-semibold text-violet-700">
                  电脑端 <ChevronRight size={13} aria-hidden="true" />
                </Link>
              </div>
            </div>
          ) : null}
        </div>
      </div>
    </ModalPortal>
  )
}

function CompactSummaryRow({
  label,
  value,
  last = false,
}: {
  label: string
  value: string
  last?: boolean
}) {
  return (
    <div className={`flex h-11 items-center px-3 text-[12px] ${last ? '' : 'border-b border-slate-100'}`}>
      <span className="font-medium text-slate-500">{label}</span>
      <span className="ml-auto max-w-[220px] truncate text-right font-semibold text-slate-800">{value}</span>
    </div>
  )
}

function trapCoverFocus(
  dialog: HTMLElement | null,
  event: KeyboardEvent,
) {
  if (!dialog) return
  const focusable = Array.from(dialog.querySelectorAll<HTMLElement>(
    'button:not([disabled]), input:not([disabled]), textarea:not([disabled]), a[href], [tabindex]:not([tabindex="-1"])',
  )).filter((element) => element.getClientRects().length > 0)
  if (!focusable.length) {
    event.preventDefault()
    dialog.focus()
    return
  }
  const first = focusable[0]
  const last = focusable[focusable.length - 1]
  if (event.shiftKey && document.activeElement === first) {
    event.preventDefault()
    last.focus()
  } else if (!event.shiftKey && document.activeElement === last) {
    event.preventDefault()
    first.focus()
  }
}

function CoverPrototypeProgress({ onExit }: { onExit: () => void }) {
  return (
    <section className="mx-4 h-[64px] rounded-b-lg border-x border-b border-slate-200 bg-white px-3 pt-2.5">
      <div className="grid grid-cols-[1fr_auto_1fr] items-center text-[11px] font-medium">
        <span className="text-slate-500">第 7/8 步</span>
        <span className="text-[14px] font-semibold text-slate-900">封面设置</span>
        <span className="justify-self-end text-slate-400">下一步：视频发布</span>
      </div>
      <div className="mt-2.5 flex items-center gap-3">
        <div className="h-1 flex-1 overflow-hidden rounded-full bg-slate-100"><div className="h-full w-[87.5%] rounded-full bg-violet-600" /></div>
        <button
          type="button"
          onClick={onExit}
          className="relative flex min-h-12 items-center text-[12px] font-semibold text-violet-700"
        >
          全部步骤
          <ChevronRight size={13} />
        </button>
      </div>
    </section>
  )
}

function alignmentLabel(value: string) {
  const labels: Record<string, string> = {
    'top-left': '左上',
    'top-center': '上方居中',
    'top-right': '右上',
    'middle-left': '左侧居中',
    'middle-center': '画面居中',
    'middle-right': '右侧居中',
    'bottom-left': '左下',
    'bottom-center': '下方居中',
    'bottom-right': '右下',
  }
  return labels[value] || '模板布局'
}
