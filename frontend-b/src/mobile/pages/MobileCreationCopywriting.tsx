import {
  AlertCircle,
  CloudUpload,
  ChevronLeft,
  ChevronRight,
  FileAudio2,
  FileVideo2,
  Link,
  MoreHorizontal,
  Loader2,
  Pencil,
  Sparkles,
  ShieldCheck,
  WandSparkles,
  X,
} from 'lucide-react'
import {
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from 'react'
import { useLocation, useNavigate } from 'react-router-dom'

import {
  extractTextFromAudio,
  extractTextFromLink,
  extractTextFromVideo,
  rewriteText,
  type ExtractResult,
} from '../../api/extract'
import {
  listBenchmarkLibraries,
  type BenchmarkLibrary,
} from '../../api/benchmark'
import {
  checkForbiddenWords,
  type ForbiddenWordCheckResult,
} from '../../api/forbiddenWord'
import {
  getProject,
  updateProjectStep,
  type ProjectState,
} from '../../api/project'
import {
  getRewriteTemplate,
  listRewriteTemplateNames,
} from '../../api/settings'
import {
  listStyleTemplates,
  type StyleTemplate,
} from '../../api/styleTemplate'
import type { TaskResult } from '../../api/tasks'
import type { UploadProgressInfo } from '../../api/client'
import {
  COPYWRITING_UPLOAD_ACCEPT,
  SERVER_CONVERSION_PREVIEW_MESSAGE,
  SUPPORTED_REFERENCE_AUDIO_FORMATS_TEXT,
  localAudioPreviewMode,
  validateAudioUploadFile,
} from '../../api/audioUploadFormats'
import { UPLOAD_LIMIT_BYTES } from '../../api/uploadLimits'
import {
  buildTopicCopyRequest,
  buildTopicIdeasRequest,
} from '../../features/creation/steps/step1/topicGeneration'
import BusyOverlay from '../../features/feedback/BusyOverlay'
import ModalPortal from '../../features/feedback/ModalPortal'
import { useToast } from '../../features/feedback/ToastContext'
import {
  UploadProgressModal,
  createInitialUploadProgress,
  toUploadProcessingProgress,
  toUploadProgressView,
  type UploadProgressView,
} from '../../features/feedback/UploadProgress'
import { useTaskPolling } from '../../features/tasks/useTaskPolling'
import MobileCreationMoreMenu from '../components/MobileCreationMoreMenu'
import MobileTopicComposer from '../components/MobileTopicComposer'
import useMobileUnsavedNavigationGuard from '../components/MobileUnsavedNavigationGuard'
import {
  buildMobileCopywritingUpdates,
  classifyMobileCopywritingUpload,
  isMobileCopywritingDirty,
  MOBILE_COPY_TEXT_LIMIT,
  readPersistedMobileCopyTask,
  readMobileCopywritingDraft,
  type MobileCopyTaskKind,
  type PersistedMobileCopyTask,
  type MobileCopywritingDraft,
} from './mobileCreationCopywritingModel'
import {
  applyMobileTopicCatalogDefaults,
  buildMobileTopicTemplateReturnTo,
  buildTopicDraftSnapshotUpdates,
  buildTopicTaskFailureUpdates,
  consumeMobileTopicReturnSource,
  isPersistedMobileTopicTaskUnresolved,
  readMobileTopicDraft,
  readMobileTopicReturnSource,
  type MobileTopicDraft,
} from './mobileCreationTopicModel'
import { buildMobileTemplateEditorPath } from './mobileSettingsPresentation'

const STEP_KEY = 'step1_copywriting'
const POLL_INTERVAL_MS = 1500

type SourceSheet = 'topic' | 'link' | 'upload' | 'rewrite' | null
type ExtractMode = 'link' | 'video' | 'audio'

type MobileCopyTask = PersistedMobileCopyTask & {
  message?: string
  nextMessage?: string
  progress?: number | null
  progressVisible?: boolean
}

export type MobileCreationCopywritingProps = {
  project: ProjectState
  onProjectUpdated: (project: ProjectState) => void
  onExit?: () => void
}

export default function MobileCreationCopywriting({
  project,
  onProjectUpdated,
  onExit,
}: MobileCreationCopywritingProps) {
  const location = useLocation()
  const navigate = useNavigate()
  const [moreMenuOpen, setMoreMenuOpen] = useState(false)
  const { showError, showInfo, showSuccess } = useToast()
  const incomingDraft = useMemo(
    () => readMobileCopywritingDraft(project.steps?.[STEP_KEY]),
    [project],
  )
  const incomingTopicDraft = useMemo(
    () => readMobileTopicDraft(project.steps?.[STEP_KEY]),
    [project],
  )
  const incomingFingerprint = useMemo(
    () => JSON.stringify({
      copywriting: incomingDraft,
      topic: incomingTopicDraft,
    }),
    [incomingDraft, incomingTopicDraft],
  )
  const incomingVersionKey = `${project.project_name}\u0000${project.last_updated}\u0000${incomingFingerprint}`
  const [baseline, setBaseline] = useState<MobileCopywritingDraft>(incomingDraft)
  const [draft, setDraft] = useState<MobileCopywritingDraft>(incomingDraft)
  const [topicBaseline, setTopicBaseline] = useState<MobileTopicDraft>(incomingTopicDraft)
  const [topicDraft, setTopicDraft] = useState<MobileTopicDraft>(incomingTopicDraft)
  const [acceptedIncomingKey, setAcceptedIncomingKey] = useState(incomingVersionKey)
  const [loadedProjectName, setLoadedProjectName] = useState(project.project_name)
  const [saving, setSaving] = useState(false)
  const [sourceSheet, setSourceSheet] = useState<SourceSheet>(() =>
    readMobileTopicReturnSource(location.search),
  )
  const [sourceInput, setSourceInput] = useState('')
  const [sourceError, setSourceError] = useState('')
  const [activeTask, setActiveTask] = useState<MobileCopyTask | null>(() =>
    readPersistedMobileCopyTask(project.steps?.[STEP_KEY]),
  )
  const [uploadProgress, setUploadProgress] = useState<UploadProgressView | null>(null)
  const [uploading, setUploading] = useState(false)
  const [forbiddenOpen, setForbiddenOpen] = useState(() =>
    readPersistedMobileCopyTask(project.steps?.[STEP_KEY])?.kind === 'forbidden'
    || Boolean(readForbiddenResult(project.steps?.[STEP_KEY])),
  )
  const [forbiddenSource, setForbiddenSource] = useState(() =>
    readString(project.steps?.[STEP_KEY], 'mobile_forbidden_source_text'),
  )
  const [forbiddenResult, setForbiddenResult] = useState<ForbiddenWordCheckResult | null>(() =>
    readForbiddenResult(project.steps?.[STEP_KEY]),
  )
  const [rewriteTemplateNames, setRewriteTemplateNames] = useState<string[]>([])
  const [rewriteTemplatesLoading, setRewriteTemplatesLoading] = useState(false)
  const [rewriteTemplatesLoaded, setRewriteTemplatesLoaded] = useState(false)
  const [selectedRewriteTemplateName, setSelectedRewriteTemplateName] = useState(() =>
    readString(project.steps?.[STEP_KEY], 'selected_rewrite_template_name'),
  )
  const [benchmarkLibraries, setBenchmarkLibraries] = useState<BenchmarkLibrary[]>([])
  const [topicStyleTemplates, setTopicStyleTemplates] = useState<StyleTemplate[]>([])
  const [topicCatalogsLoading, setTopicCatalogsLoading] = useState(false)
  const [topicCatalogsLoaded, setTopicCatalogsLoaded] = useState(false)
  const [topicCatalogError, setTopicCatalogError] = useState('')
  const [topicCatalogReloadKey, setTopicCatalogReloadKey] = useState(0)
  const [topicSubmitting, setTopicSubmitting] = useState(false)
  const fileInputRef = useRef<HTMLInputElement | null>(null)
  const topicSubmittingRef = useRef(false)
  const topicSyncErrorTaskRef = useRef<string | null>(null)
  const processedTaskIdsRef = useRef(new Set<string>())
  const terminalTaskRef = useRef<string | null>(null)
  const projectRef = useRef(project)
  projectRef.current = project

  const modelDirty = useMemo(
    () => isMobileCopywritingDirty(draft, baseline),
    [baseline, draft],
  )
  const topicDirty = useMemo(
    () => JSON.stringify(topicDraft) !== JSON.stringify(topicBaseline),
    [topicBaseline, topicDraft],
  )
  const dirty = modelDirty || topicDirty
  const {
    dialog: unsavedNavigationDialog,
    navigateWithoutBlocking,
    requestNavigation,
  } = useMobileUnsavedNavigationGuard(dirty)
  const finalCharacterCount = Array.from(draft.finalText).length
  const taskBusy = Boolean(activeTask) || topicSubmitting
  const blockingTask = activeTask?.kind !== 'forbidden' ? activeTask : null
  const displayedRewriteTemplate = selectedRewriteTemplateName.trim() || '不使用模板'
  const displayedTopicIdea = (
    draft.method === 'topic'
    && topicDraft.generatedCopy.trim()
    && draft.finalText.trim() === topicDraft.generatedCopy.trim()
  )
    ? topicDraft.selectedIdea.trim()
    : ''

  useEffect(() => {
    if (readMobileTopicReturnSource(location.search) !== 'topic') return
    const nextSearch = consumeMobileTopicReturnSource(location.search)
    navigateWithoutBlocking(() => {
      navigate(
        `${location.pathname}${nextSearch}${location.hash}`,
        { replace: true },
      )
    })
  }, [
    location.hash,
    location.pathname,
    location.search,
    navigate,
    navigateWithoutBlocking,
  ])

  useEffect(() => {
    const projectChanged = loadedProjectName !== project.project_name
    if (acceptedIncomingKey === incomingVersionKey) return
    if (!projectChanged && dirty) return
    setLoadedProjectName(project.project_name)
    setAcceptedIncomingKey(incomingVersionKey)
    setBaseline(incomingDraft)
    setDraft(incomingDraft)
    setTopicBaseline(incomingTopicDraft)
    setTopicDraft(incomingTopicDraft)
  }, [
    acceptedIncomingKey,
    dirty,
    incomingDraft,
    incomingTopicDraft,
    incomingVersionKey,
    loadedProjectName,
    project.project_name,
  ])

  useEffect(() => {
    const step = project.steps?.[STEP_KEY]
    const persisted = readPersistedMobileCopyTask(step)
    if (
      persisted
      && !processedTaskIdsRef.current.has(persisted.id)
      && activeTask?.id !== persisted.id
    ) {
      setActiveTask(persisted)
      if (persisted.kind === 'forbidden') {
        setForbiddenSource(readString(step, 'mobile_forbidden_source_text'))
        setForbiddenResult(null)
        setForbiddenOpen(true)
      }
    }
    const persistedForbiddenResult = readForbiddenResult(step)
    if (!persisted && persistedForbiddenResult && !forbiddenResult) {
      setForbiddenSource(readString(step, 'mobile_forbidden_source_text'))
      setForbiddenResult(persistedForbiddenResult)
      setForbiddenOpen(true)
    }
    setSelectedRewriteTemplateName(readString(step, 'selected_rewrite_template_name'))
  }, [activeTask?.id, forbiddenResult, project.last_updated, project.steps])

  useEffect(() => {
    if (
      sourceSheet !== 'rewrite'
      || rewriteTemplatesLoaded
    ) return
    let cancelled = false
    setRewriteTemplatesLoading(true)
    listRewriteTemplateNames()
      .then((names) => {
        if (cancelled) return
        setRewriteTemplateNames(names)
        setRewriteTemplatesLoaded(true)
        setSelectedRewriteTemplateName((current) => current || names[0] || '')
      })
      .catch((error) => {
        if (!cancelled) {
          setSourceError(errorMessage(error, '读取仿写模板失败，请稍后重试'))
        }
      })
      .finally(() => {
        if (!cancelled) setRewriteTemplatesLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [rewriteTemplatesLoaded, sourceSheet])

  useEffect(() => {
    if (
      sourceSheet !== 'topic'
      || topicCatalogsLoaded
    ) return
    let cancelled = false
    setTopicCatalogsLoading(true)
    setTopicCatalogError('')
    void Promise.allSettled([
      listBenchmarkLibraries(),
      listStyleTemplates(),
    ]).then(([librariesResult, stylesResult]) => {
      if (cancelled) return
      const libraries = librariesResult.status === 'fulfilled'
        ? librariesResult.value
        : []
      const styles = stylesResult.status === 'fulfilled'
        ? stylesResult.value
        : []
      setBenchmarkLibraries(libraries)
      setTopicStyleTemplates(styles)
      setTopicDraft((current) => applyMobileTopicCatalogDefaults(current, {
        benchmarkLibraryId: libraries[0]?.id,
        styleTemplateId: styles[0]?.id,
      }))
      const failures = [
        librariesResult.status === 'rejected' ? '对标选题库' : '',
        stylesResult.status === 'rejected' ? '文案风格模板' : '',
      ].filter(Boolean)
      setTopicCatalogError(failures.length
        ? `${failures.join('、')}读取失败；可以重试，直接输入主题仍可先生成选题。`
        : '')
      setTopicCatalogsLoaded(true)
    }).finally(() => {
      if (!cancelled) setTopicCatalogsLoading(false)
    })
    return () => {
      cancelled = true
    }
  }, [sourceSheet, topicCatalogReloadKey, topicCatalogsLoaded])

  useTaskPolling<unknown>({
    taskId: activeTask?.id,
    intervalMs: POLL_INTERVAL_MS,
    onTask: async (task) => {
      if (!activeTask || activeTask.id !== task.task_id) return
      if (task.status === 'pending' || task.status === 'running') {
        setActiveTask((current) => current?.id === task.task_id
          ? {
              ...current,
              message: task.message,
              nextMessage: task.next_message,
              progress: task.progress,
              progressVisible: task.progress_visible,
            }
          : current)
        return
      }
      if (terminalTaskRef.current === task.task_id) return
      terminalTaskRef.current = task.task_id
      try {
        await completeMobileTask(task, activeTask.kind)
      } finally {
        terminalTaskRef.current = null
      }
    },
    onNoticeablePollError: (error) => {
      showError(`任务状态查询暂时失败，正在自动重试${error instanceof Error && error.message ? `：${error.message}` : ''}`)
    },
  })

  const handleFinalTextChange = (value: string) => {
    setDraft((current) => {
      if (current.method === 'custom' && current.finalSource === 'custom') {
        return {
          ...current,
          customText: value,
          finalText: value,
        }
      }
      return {
        ...current,
        method: 'custom',
        finalText: value,
        finalSource: value === current.customText ? 'custom' : 'custom_rewrite',
      }
    })
  }

  const handleTopicDraftChange = (nextTopic: MobileTopicDraft) => {
    const generatedCopyChanged = nextTopic.generatedCopy !== topicDraft.generatedCopy
    setTopicDraft(nextTopic)
    if (generatedCopyChanged) {
      setDraft((current) => current.finalSource === 'topic'
        ? {
            ...current,
            method: 'topic',
            finalText: nextTopic.generatedCopy,
          }
        : current)
    }
    setSourceError('')
  }

  const openSourceSheet = (sheet: Exclude<SourceSheet, null>) => {
    setSourceError('')
    if (sheet === 'topic') {
      const persistedTopic = readMobileTopicDraft(
        projectRef.current.steps?.[STEP_KEY],
      )
      setTopicDraft(applyMobileTopicCatalogDefaults(persistedTopic, {
        benchmarkLibraryId: benchmarkLibraries[0]?.id,
        styleTemplateId: topicStyleTemplates[0]?.id,
      }))
    } else if (sheet === 'link') {
      setSourceInput(readString(projectRef.current.steps?.[STEP_KEY], 'link_url'))
    } else {
      setSourceInput('')
    }
    setSourceSheet(sheet)
  }

  const selectCustomSource = () => {
    if (taskBusy) return
    setSourceSheet(null)
    setSourceError('')
    setDraft((current) => {
      const customText = current.customText || current.finalText
      return {
        ...current,
        method: 'custom',
        customText,
        finalText: customText,
        finalSource: 'custom',
      }
    })
  }

  const persistStepUpdates = async (
    updates: Record<string, unknown>,
  ): Promise<ProjectState> => {
    const currentProject = projectRef.current
    const updatedProject = await updateProjectStep(currentProject.project_name, {
      step_key: STEP_KEY,
      updates,
    })
    projectRef.current = updatedProject
    onProjectUpdated(updatedProject)
    return updatedProject
  }

  const synchronizeSavedProject = (updatedProject: ProjectState) => {
    const savedDraft = readMobileCopywritingDraft(
      updatedProject.steps?.[STEP_KEY],
    )
    const savedTopicDraft = readMobileTopicDraft(
      updatedProject.steps?.[STEP_KEY],
    )
    const fingerprint = JSON.stringify({
      copywriting: savedDraft,
      topic: savedTopicDraft,
    })
    setLoadedProjectName(updatedProject.project_name)
    setAcceptedIncomingKey(
      `${updatedProject.project_name}\u0000${updatedProject.last_updated}\u0000${fingerprint}`,
    )
    setBaseline(savedDraft)
    setDraft(savedDraft)
    setTopicBaseline(savedTopicDraft)
    setTopicDraft(savedTopicDraft)
    projectRef.current = updatedProject
    onProjectUpdated(updatedProject)
  }

  const registerSubmittedTask = async (
    id: string,
    kind: MobileCopyTaskKind,
    updates: Record<string, unknown>,
  ): Promise<ProjectState | null> => {
    const nextTask: MobileCopyTask = { id, kind }
    setActiveTask(nextTask)
    try {
      return await persistStepUpdates({
        ...updates,
        mobile_active_task: {
          task_id: id,
          task_type: kind,
          draft_id: `${projectRef.current.project_name}:${STEP_KEY}`,
          step: STEP_KEY,
          project_name: projectRef.current.project_name,
        },
      })
    } catch (error) {
      showError(errorMessage(
        error,
        '任务已提交，但任务恢复状态保存失败；请暂时不要刷新页面',
      ))
      return null
    }
  }

  const submitTopicIdeas = async () => {
    const submittedTopic = topicDraft
    let request: ReturnType<typeof buildTopicIdeasRequest>
    try {
      request = buildTopicIdeasRequest({
        method: submittedTopic.method,
        inputTheme: submittedTopic.inputTheme,
        library: benchmarkLibraries.find(
          (library) => library.id === submittedTopic.benchmarkLibraryId,
        ),
      })
    } catch (error) {
      setSourceError(errorMessage(error, '请完善选题来源'))
      return
    }
    if (topicSubmittingRef.current || activeTask || uploading || saving) return
    topicSubmittingRef.current = true
    setTopicSubmitting(true)
    try {
      if (dirty && !await save({ silent: true })) return
      setSourceError('')
      const generationToken = createTopicGenerationToken('ideas')
      const task = await rewriteText({
        text: request.text,
        template: request.template,
        project_name: projectRef.current.project_name,
        step_key: STEP_KEY,
        purpose: 'topic_ideas',
        generation_token: generationToken,
      })
      const acceptedTopicDraft: MobileTopicDraft = {
        ...submittedTopic,
        ideas: [],
        selectedIdea: '',
        generatedCopy: '',
        ideasStatus: 'processing',
        copyStatus: 'idle',
        ideasError: '',
        copyError: '',
        ideasTaskId: task.task_id,
        copyTaskId: null,
        ideasGenerationToken: generationToken,
        copyGenerationToken: '',
      }
      const persistedCopyDraft = readMobileCopywritingDraft(
        projectRef.current.steps?.[STEP_KEY],
      )
      const acceptedCopyDraft: MobileCopywritingDraft = {
        ...persistedCopyDraft,
        method: 'topic',
        finalText: persistedCopyDraft.finalSource === 'topic'
          ? ''
          : persistedCopyDraft.finalText,
      }
      // The purpose-aware backend persisted this exact processing snapshot
      // before returning 202. Treat it as the local baseline immediately so
      // refresh/leave never warns about data that is already durable.
      setTopicDraft(acceptedTopicDraft)
      setTopicBaseline(acceptedTopicDraft)
      setDraft(acceptedCopyDraft)
      setBaseline(acceptedCopyDraft)
      setActiveTask({ id: task.task_id, kind: 'topic_ideas' })
    } catch (error) {
      setSourceError(errorMessage(error, '生成选题任务提交失败，请重试'))
    } finally {
      topicSubmittingRef.current = false
      setTopicSubmitting(false)
    }
  }

  const submitTopicCopy = async () => {
    const submittedTopic = topicDraft
    const selectedStyle = topicStyleTemplates.find(
      (template) => template.id === submittedTopic.styleTemplateId,
    )
    if (!submittedTopic.selectedIdea.trim()) {
      setSourceError('请先选择一个选题')
      return
    }
    if (!selectedStyle) {
      setSourceError('请先选择一个真实的文案风格模板')
      return
    }
    if (!selectedStyle.prompt.trim()) {
      setSourceError('当前文案风格模板缺少提示词，请先进入模板管理智能解析或手动补充')
      return
    }
    if (!submittedTopic.ideas.includes(submittedTopic.selectedIdea.trim())) {
      setSourceError('已选选题不在当前候选列表中，请重新选择')
      return
    }
    if (topicSubmittingRef.current || activeTask || uploading || saving) return
    topicSubmittingRef.current = true
    setTopicSubmitting(true)
    try {
      if (dirty && !await save({ silent: true })) return
      setSourceError('')
      const generationToken = createTopicGenerationToken('copy')
      const request = buildTopicCopyRequest({
        selectedIdea: submittedTopic.selectedIdea,
        stylePrompt: selectedStyle.prompt,
      })
      const task = await rewriteText({
        text: request.text,
        template: request.template,
        project_name: projectRef.current.project_name,
        step_key: STEP_KEY,
        purpose: 'topic_copy',
        generation_token: generationToken,
      })
      const acceptedTopicDraft: MobileTopicDraft = {
        ...submittedTopic,
        generatedCopy: '',
        copyStatus: 'processing',
        copyError: '',
        copyTaskId: task.task_id,
        ideasGenerationToken: '',
        copyGenerationToken: generationToken,
      }
      const persistedCopyDraft = readMobileCopywritingDraft(
        projectRef.current.steps?.[STEP_KEY],
      )
      const acceptedCopyDraft: MobileCopywritingDraft = {
        ...persistedCopyDraft,
        method: 'topic',
        finalText: persistedCopyDraft.finalSource === 'topic'
          ? ''
          : persistedCopyDraft.finalText,
      }
      setTopicDraft(acceptedTopicDraft)
      setTopicBaseline(acceptedTopicDraft)
      setDraft(acceptedCopyDraft)
      setBaseline(acceptedCopyDraft)
      setActiveTask({ id: task.task_id, kind: 'topic_copy' })
    } catch (error) {
      setSourceError(errorMessage(error, '生成口播文案任务提交失败，请重试'))
    } finally {
      topicSubmittingRef.current = false
      setTopicSubmitting(false)
    }
  }

  const submitLinkExtract = async () => {
    const url = sourceInput.trim()
    if (!isHttpUrl(url)) {
      setSourceError('请输入完整的 http:// 或 https:// 链接')
      return
    }
    if (dirty && !await save()) return
    setSourceError('')
    try {
      const task = await extractTextFromLink({
        url,
        projectName: projectRef.current.project_name,
      })
      const step = asRecord(projectRef.current.steps?.[STEP_KEY])
      const modeDrafts = asRecord(step.mode_drafts)
      const linkDraft = asRecord(modeDrafts.link)
      await registerSubmittedTask(task.task_id, 'link_extract', {
        method: 'link',
        link_url: url,
        extract_task_id: task.task_id,
        extract_status: 'processing',
        mode_drafts: {
          ...modeDrafts,
          link: {
            ...linkDraft,
            extractStatus: 'processing',
            extractError: '',
            extractTaskId: task.task_id,
            rewriteStatus: 'idle',
            rewriteError: '',
            rewriteTaskId: null,
          },
        },
        mobile_task_error: '',
      })
      setSourceSheet(null)
    } catch (error) {
      setSourceError(errorMessage(error, '链接提取任务提交失败，请重试'))
    }
  }

  const submitUpload = async (file: File) => {
    const mode = classifyMobileCopywritingUpload(file)
    if (!mode) {
      setSourceError('请选择视频或音频文件')
      return
    }
    if (mode === 'audio') {
      const validation = validateAudioUploadFile(file, UPLOAD_LIMIT_BYTES.audio)
      if (validation) {
        setSourceError(validation)
        return
      }
      if (localAudioPreviewMode(file) === 'server-conversion') {
        showInfo(SERVER_CONVERSION_PREVIEW_MESSAGE)
      }
    }
    if (dirty && !await save()) {
      if (fileInputRef.current) fileInputRef.current.value = ''
      return
    }
    const kind: MobileCopyTaskKind = mode === 'video' ? 'video_extract' : 'audio_extract'
    setSourceError('')
    setSourceSheet(null)
    setUploading(true)
    setUploadProgress(createInitialUploadProgress([file]))
    try {
      const onUploadProgress = (progress: UploadProgressInfo) => {
        setUploadProgress(toUploadProgressView(progress))
      }
      const task = mode === 'video'
        ? await extractTextFromVideo(
            { file, projectName: projectRef.current.project_name },
            { onUploadProgress },
          )
        : await extractTextFromAudio(
            { file, projectName: projectRef.current.project_name },
            { onUploadProgress },
          )
      setUploadProgress((current) =>
        toUploadProcessingProgress(current, [file]))
      const step = asRecord(projectRef.current.steps?.[STEP_KEY])
      const modeDrafts = asRecord(step.mode_drafts)
      const modeDraft = asRecord(modeDrafts[mode])
      await registerSubmittedTask(task.task_id, kind, {
        method: mode,
        [mode === 'video' ? 'video_file_name' : 'audio_file_name']: file.name,
        extract_task_id: task.task_id,
        extract_status: 'processing',
        mode_drafts: {
          ...modeDrafts,
          [mode]: {
            ...modeDraft,
            extractStatus: 'processing',
            extractError: '',
            extractTaskId: task.task_id,
            rewriteStatus: 'idle',
            rewriteError: '',
            rewriteTaskId: null,
          },
        },
        mobile_task_error: '',
      })
    } catch (error) {
      setSourceError(errorMessage(error, '素材上传或提取任务提交失败，请重试'))
      setSourceSheet('upload')
    } finally {
      setUploading(false)
      setUploadProgress(null)
      if (fileInputRef.current) fileInputRef.current.value = ''
    }
  }

  const submitPolish = async () => {
    const sourceText = draft.finalText.trim()
    if (!sourceText) {
      showInfo('请先输入或生成口播文案')
      return
    }
    if (taskBusy) return
    if (dirty && !await save()) return
    try {
      let template: string | undefined
      if (selectedRewriteTemplateName.trim()) {
        try {
          const selected = await getRewriteTemplate(selectedRewriteTemplateName)
          template = selected.content || undefined
        } catch {
          template = undefined
        }
      }
      const task = await rewriteText({
        text: sourceText,
        template,
        project_name: projectRef.current.project_name,
        step_key: STEP_KEY,
      })
      await registerSubmittedTask(task.task_id, 'polish', {
        custom_rewrite_status: 'processing',
        custom_rewrite_error: '',
        custom_rewrite_task_id: task.task_id,
        mobile_polish_source_text: sourceText,
        mobile_task_error: '',
      })
    } catch (error) {
      showError(errorMessage(error, 'AI 润色任务提交失败，请重试'))
    }
  }

  const submitForbiddenCheck = async () => {
    const sourceText = draft.finalText.trim()
    if (!sourceText) {
      showInfo('请先输入或生成口播文案')
      return
    }
    if (taskBusy) return
    if (dirty && !await save()) return
    setForbiddenSource(sourceText)
    setForbiddenResult(null)
    setForbiddenOpen(true)
    try {
      const task = await checkForbiddenWords({
        text: sourceText,
        project_name: projectRef.current.project_name,
        step_key: STEP_KEY,
      })
      await registerSubmittedTask(task.task_id, 'forbidden', {
        mobile_forbidden_source_text: sourceText,
        mobile_forbidden_result: null,
        mobile_forbidden_task_id: task.task_id,
        mobile_task_error: '',
      })
    } catch (error) {
      setForbiddenOpen(false)
      showError(errorMessage(error, '违禁词检查任务提交失败，请重试'))
    }
  }

  const selectRewriteTemplate = async (name: string) => {
    if (!name.trim()) return
    setSourceError('')
    try {
      await persistStepUpdates({
        selected_rewrite_template_name: name,
      })
      setSelectedRewriteTemplateName(name)
      setSourceSheet(null)
      showSuccess('仿写模板已更新')
    } catch (error) {
      setSourceError(errorMessage(error, '保存仿写模板失败，请重试'))
    }
  }

  const completeMobileTask = async (
    task: TaskResult<unknown>,
    kind: MobileCopyTaskKind,
  ) => {
    const taskId = task.task_id
    if (processedTaskIdsRef.current.has(taskId)) return

    if (kind === 'topic_ideas' || kind === 'topic_copy') {
      try {
        const latestProject = await getProject(projectRef.current.project_name)
        const latestTopic = readMobileTopicDraft(
          latestProject.steps?.[STEP_KEY],
        )
        synchronizeSavedProject(latestProject)
        setSourceError('')

        if (isPersistedMobileTopicTaskUnresolved(
          latestProject.steps?.[STEP_KEY],
          kind,
          taskId,
        )) {
          // The async task is terminal, but the durable project transition is
          // not. Keep the recovery lock and retry instead of consuming the
          // task and leaving a permanent processing snapshot behind.
          if (topicSyncErrorTaskRef.current !== taskId) {
            topicSyncErrorTaskRef.current = taskId
            showError('任务已结束，但项目结果尚未完成同步；正在自动恢复')
          }
          return
        }

        if (
          kind === 'topic_ideas'
          && latestTopic.ideasStatus === 'success'
          && latestTopic.ideas.length
        ) {
          setSourceSheet('topic')
          showSuccess(`已生成 ${latestTopic.ideas.length} 条候选选题`)
        } else if (
          kind === 'topic_copy'
          && latestTopic.copyStatus === 'success'
          && latestTopic.generatedCopy.trim()
        ) {
          setSourceSheet(null)
          showSuccess('AI 文案已生成')
        } else if (
          latestTopic.ideasStatus === 'error'
          || latestTopic.copyStatus === 'error'
          || task.status !== 'completed'
        ) {
          setSourceSheet('topic')
          showError(
            kind === 'topic_ideas'
              ? latestTopic.ideasError || taskErrorMessage(task)
              : latestTopic.copyError || taskErrorMessage(task),
          )
        } else {
          showInfo('项目已在其他设备更新，已载入最新状态')
        }
        topicSyncErrorTaskRef.current = null
        processedTaskIdsRef.current.add(taskId)
        setActiveTask(null)
      } catch (error) {
        // The task result is already durable on the backend, but the local
        // processing snapshot must stay locked until we can load that result.
        // Polling remains active and retries this synchronization.
        if (topicSyncErrorTaskRef.current !== taskId) {
          topicSyncErrorTaskRef.current = taskId
          showError(errorMessage(
            error,
            '任务已结束，但读取项目最新结果失败；正在自动重试',
          ))
        }
      }
      return
    }

    if (task.status !== 'completed') {
      const message = taskErrorMessage(task)
      try {
        const updatedProject = await persistStepUpdates(taskFailureUpdates(
          projectRef.current.steps?.[STEP_KEY],
          kind,
          message,
        ))
        projectRef.current = updatedProject
      } catch {
        // The backend task already reached a terminal state. Keep the local
        // failure visible even if the project-state cleanup needs a later save.
      }
      processedTaskIdsRef.current.add(taskId)
      setActiveTask(null)
      if (kind === 'forbidden') {
        setForbiddenOpen(false)
      }
      setSourceError(message)
      showError(message)
      return
    }

    try {
      if (kind === 'forbidden') {
        const result = normalizeForbiddenResult(task.result)
        if (!result) throw new Error('违禁词检查返回了无法识别的结果')
        const updatedProject = await persistStepUpdates({
          mobile_active_task: null,
          mobile_forbidden_task_id: null,
          mobile_forbidden_source_text: forbiddenSource,
          mobile_forbidden_result: result,
          mobile_task_error: '',
        })
        projectRef.current = updatedProject
        setForbiddenResult(result)
        setForbiddenOpen(true)
        showSuccess(result.is_clean ? '文案未发现违禁词' : `发现 ${result.replacements.length} 处需复核内容`)
      } else if (kind === 'polish') {
        const text = taskResultText(task.result)
        if (!text.trim()) throw new Error('AI 润色结果为空')
        const step = asRecord(projectRef.current.steps?.[STEP_KEY])
        const updates = polishTaskSuccessUpdates(step, text)
        const updatedProject = await persistStepUpdates(updates)
        synchronizeSavedProject(updatedProject)
        showSuccess('AI 润色已完成')
      } else {
        const result = normalizeExtractResult(task.result)
        if (!result?.text.trim()) throw new Error('素材中未提取到可用文案')
        const mode: ExtractMode = kind === 'link_extract'
          ? 'link'
          : kind === 'video_extract'
            ? 'video'
            : 'audio'
        const updatedProject = await persistStepUpdates(
          extractTaskSuccessUpdates(
            projectRef.current.steps?.[STEP_KEY],
            mode,
            result,
          ),
        )
        synchronizeSavedProject(updatedProject)
        showSuccess('已提取口播文案')
      }
      processedTaskIdsRef.current.add(taskId)
      setActiveTask(null)
    } catch (error) {
      const message = errorMessage(error, '任务结果保存失败，请稍后重试')
      try {
        const updatedProject = await persistStepUpdates(taskFailureUpdates(
          projectRef.current.steps?.[STEP_KEY],
          kind,
          message,
        ))
        projectRef.current = updatedProject
      } catch {
        // Keep the visible failure; the task remains available in task history.
      }
      processedTaskIdsRef.current.add(taskId)
      setActiveTask(null)
      if (kind === 'forbidden') setForbiddenOpen(false)
      setSourceError(message)
      showError(message)
    }
  }

  const acceptForbiddenResult = async (useReplacement: boolean) => {
    if (!forbiddenResult) return
    const nextText = useReplacement
      ? forbiddenResult.revised_text.trim() || forbiddenSource
      : forbiddenSource
    const nextDraft: MobileCopywritingDraft = {
      ...draft,
      method: 'custom',
      finalText: nextText,
      finalSource: nextText === draft.customText ? 'custom' : 'custom_rewrite',
    }
    try {
      const updatedProject = await persistStepUpdates({
        ...buildMobileCopywritingUpdates(nextDraft, baseline),
        last_checked_final_copy_text: nextText,
        mobile_forbidden_result: null,
        mobile_forbidden_source_text: '',
        mobile_forbidden_task_id: null,
      })
      synchronizeSavedProject(updatedProject)
      setForbiddenOpen(false)
      setForbiddenResult(null)
      setForbiddenSource('')
      showSuccess(
        forbiddenResult.is_clean
          ? '文案已通过违禁词检查'
          : useReplacement
            ? '已采用替换后的文案'
            : '已保留原文并记录检查结果',
      )
    } catch (error) {
      showError(errorMessage(error, '保存检查结果失败，请重试'))
    }
  }

  const closeForbiddenResult = () => {
    if (activeTask?.kind === 'forbidden') return
    setForbiddenOpen(false)
  }

  const save = async (
    options: { silent?: boolean } = {},
  ): Promise<boolean> => {
    if (saving) return false
    if (!dirty) return true
    const projectName = project.project_name.trim()
    if (!projectName) {
      showError('当前项目名称无效，无法保存文案')
      return false
    }

    setSaving(true)
    try {
      const currentStep = projectRef.current.steps?.[STEP_KEY]
      const updatedProject = await updateProjectStep(projectName, {
        step_key: STEP_KEY,
        updates: {
          ...buildMobileCopywritingUpdates(draft, baseline),
          ...buildTopicDraftSnapshotUpdates(currentStep, topicDraft),
        },
      })
      const savedDraft = readMobileCopywritingDraft(
        updatedProject.steps?.[STEP_KEY],
      )
      const savedTopicDraft = readMobileTopicDraft(
        updatedProject.steps?.[STEP_KEY],
      )
      projectRef.current = updatedProject
      setBaseline(savedDraft)
      setDraft(savedDraft)
      setTopicBaseline(savedTopicDraft)
      setTopicDraft(savedTopicDraft)
      onProjectUpdated(updatedProject)
      if (!options.silent) {
        showSuccess(modelDirty
          ? savedDraft.finalText.trim()
            ? '创意文案已保存'
            : '创意文案草稿已保存'
          : 'AI 选题设置已保存')
      }
      return true
    } catch (error) {
      showError(errorMessage(error, '保存创意文案失败，请稍后重试'))
      return false
    } finally {
      setSaving(false)
    }
  }

  const openTopicTemplateManagement = async (
    category: 'benchmark' | 'style',
  ) => {
    if (!await save({ silent: true })) return
    setSourceSheet(null)
    navigateWithoutBlocking(() => {
      navigate(buildMobileTemplateEditorPath(
        category,
        undefined,
        buildMobileTopicTemplateReturnTo(project.project_name),
      ))
    })
  }

  const closeSourceSheet = async () => {
    if (taskBusy || uploading) return
    if (
      sourceSheet === 'topic'
      && dirty
      && !await save({ silent: true })
    ) return
    setSourceSheet(null)
    setSourceError('')
  }

  const openNextStep = async () => {
    if (!draft.finalText.trim()) {
      showInfo('请先确认用于配音的口播文案')
      return
    }
    if (!await save()) return
    navigate(
      `/creation?project=${encodeURIComponent(project.project_name)}&step=2&edit=2`,
    )
  }

  const navigateBack = () => {
    requestNavigation(() => {
      if (onExit) {
        onExit()
        return
      }
      if (window.history.length > 1) navigate(-1)
      else navigate('/home', { replace: true })
    })
  }

  return (
    <section className="mx-auto w-full max-w-xl px-4 pb-0">
      <header className="relative flex h-14 items-center justify-center">
        <button type="button" onClick={navigateBack} aria-label="返回全部步骤" className="absolute left-0 flex h-11 w-11 translate-y-[6px] items-center justify-start text-slate-800">
          <ChevronLeft size={24} strokeWidth={2.15} aria-hidden="true" />
        </button>
        <h1 className="translate-y-1 text-[17px] font-semibold text-slate-950">新建口播</h1>
        <button type="button" onClick={() => setMoreMenuOpen(true)} aria-label="更多操作" className="absolute right-0 flex h-11 w-11 translate-y-[6px] items-center justify-end text-slate-800">
          <MoreHorizontal size={22} aria-hidden="true" />
        </button>
      </header>
      <MobileCreationMoreMenu
        open={moreMenuOpen}
        onClose={() => setMoreMenuOpen(false)}
        onShowAllSteps={navigateBack}
        onOpenTasks={() => navigate('/tasks')}
      />

      <div className="pt-[10px]">
        <PrototypeProgress step={1} title="创意文案" next="TTS 配音" onAll={navigateBack} />
      </div>

      <h2 className="mt-5 text-[22px] font-semibold tracking-tight text-slate-950">准备口播文案</h2>
      <p className="mt-1 text-[12px] font-medium text-slate-500">选择一种方式，生成或导入你的内容</p>

      <div className="mt-3 grid grid-cols-4 gap-3">
        <SourceMethod
          icon={<WandSparkles size={18} strokeWidth={1.9} />}
          label="AI 选题"
          active={draft.method === 'topic'}
          disabled={taskBusy}
          onClick={() => openSourceSheet('topic')}
        />
        <SourceMethod
          icon={<Link size={18} strokeWidth={1.9} />}
          label="链接提取"
          active={draft.method === 'link'}
          disabled={taskBusy}
          onClick={() => openSourceSheet('link')}
        />
        <SourceMethod
          icon={<CloudUpload size={18} strokeWidth={1.9} />}
          label="上传素材"
          active={draft.method === 'video' || draft.method === 'audio'}
          disabled={taskBusy}
          onClick={() => openSourceSheet('upload')}
        />
        <SourceMethod
          icon={<Pencil size={18} strokeWidth={1.9} />}
          label="自定义"
          active={draft.method === 'custom'}
          disabled={taskBusy}
          onClick={selectCustomSource}
        />
      </div>

      <div className="mt-3 flex h-[343px] flex-col overflow-hidden rounded-lg border border-slate-200 bg-white">
        <div className="flex items-center justify-between px-3 pt-3 text-[12px]">
          <span className="font-semibold text-slate-800">口播文案</span>
          {displayedTopicIdea ? (
            <span className="ml-3 min-w-0 max-w-[250px] truncate font-medium text-slate-400">
              选题：{displayedTopicIdea}
            </span>
          ) : null}
        </div>
        <textarea
          value={draft.finalText}
          maxLength={MOBILE_COPY_TEXT_LIMIT}
          onChange={(event) => handleFinalTextChange(event.target.value)}
          placeholder="在这里输入或粘贴口播文案…"
          className="min-h-0 flex-1 resize-none bg-transparent px-3 py-2 text-[14px] font-normal leading-8 text-slate-800 outline-none placeholder:text-slate-300"
        />
        <div className="px-3 pb-2 text-right text-[10px] font-medium text-slate-400">{finalCharacterCount} 字</div>
        <div className="grid h-12 shrink-0 grid-cols-2 border-t border-slate-200">
          <button
            type="button"
            onClick={() => void submitPolish()}
            disabled={!draft.finalText.trim() || taskBusy}
            className="flex items-center justify-center gap-2 border-r border-slate-200 text-[13px] font-semibold text-violet-600 disabled:text-slate-300"
          >
            {activeTask?.kind === 'polish'
              ? <Loader2 size={17} className="animate-spin" aria-hidden="true" />
              : <Sparkles size={17} aria-hidden="true" />}
            AI 润色
          </button>
          <button
            type="button"
            onClick={() => void submitForbiddenCheck()}
            disabled={!draft.finalText.trim() || taskBusy}
            className="flex items-center justify-center gap-2 text-[13px] font-semibold text-violet-600 disabled:text-slate-300"
          >
            {activeTask?.kind === 'forbidden'
              ? <Loader2 size={17} className="animate-spin" aria-hidden="true" />
              : <ShieldCheck size={17} aria-hidden="true" />}
            违禁词检查
          </button>
        </div>
      </div>

      <button
        type="button"
        onClick={() => openSourceSheet('rewrite')}
        disabled={taskBusy}
        className="mt-3 flex h-10 w-full items-center rounded-lg border border-slate-200 bg-white px-3 text-[12px] font-semibold text-slate-800 disabled:opacity-50"
      >
        AI 润色模板
        <span className="ml-auto max-w-[210px] truncate font-medium text-slate-600">{displayedRewriteTemplate}</span>
        <ChevronRight size={15} className="ml-2 text-slate-400" aria-hidden="true" />
      </button>

      <div className="sticky bottom-0 z-20 -mx-4 mt-3 border-t border-slate-200 bg-white px-4 py-2.5">
        <div className="grid grid-cols-[0.72fr_1fr] gap-3">
          <button type="button" onClick={() => void save()} disabled={saving || taskBusy} className="h-[42px] rounded-lg border border-slate-500 bg-white text-[14px] font-semibold text-slate-800 disabled:opacity-50">
            {saving ? '保存中…' : '保存草稿'}
          </button>
          <button type="button" onClick={() => void openNextStep()} disabled={!draft.finalText.trim() || saving || taskBusy} className="h-[42px] rounded-lg bg-violet-600 text-[14px] font-semibold text-white shadow-sm disabled:bg-slate-300">
            下一步：TTS 配音
          </button>
        </div>
      </div>

      <input
        ref={fileInputRef}
        type="file"
        accept={COPYWRITING_UPLOAD_ACCEPT}
        className="sr-only"
        tabIndex={-1}
        onChange={(event) => {
          const file = event.target.files?.[0]
          if (file) void submitUpload(file)
        }}
      />
      <CopySourceSheet
        open={sourceSheet !== null}
        type={sourceSheet}
        value={sourceInput}
        error={sourceError}
        busy={taskBusy || uploading || saving}
        topic={topicDraft}
        benchmarkLibraries={benchmarkLibraries}
        topicStyleTemplates={topicStyleTemplates}
        topicCatalogsLoading={topicCatalogsLoading}
        topicCatalogError={topicCatalogError}
        rewriteTemplateNames={rewriteTemplateNames}
        selectedRewriteTemplateName={selectedRewriteTemplateName}
        rewriteTemplatesLoading={rewriteTemplatesLoading}
        onValueChange={setSourceInput}
        onTopicChange={handleTopicDraftChange}
        onClose={() => void closeSourceSheet()}
        onSubmitTopicIdeas={() => void submitTopicIdeas()}
        onSubmitTopicCopy={() => void submitTopicCopy()}
        onSubmitLink={() => void submitLinkExtract()}
        onPickFile={() => fileInputRef.current?.click()}
        onSelectRewriteTemplate={(name) => void selectRewriteTemplate(name)}
        onRetryTopicCatalogs={() => {
          setTopicCatalogError('')
          setTopicCatalogsLoaded(false)
          setTopicCatalogReloadKey((current) => current + 1)
        }}
        onManageBenchmark={() => void openTopicTemplateManagement('benchmark')}
        onManageStyle={() => void openTopicTemplateManagement('style')}
      />
      <MobileForbiddenResult
        open={forbiddenOpen}
        loading={activeTask?.kind === 'forbidden'}
        sourceText={forbiddenSource}
        result={forbiddenResult}
        onClose={closeForbiddenResult}
        onKeepOriginal={() => void acceptForbiddenResult(false)}
        onAccept={() => void acceptForbiddenResult(true)}
      />
      <UploadProgressModal
        open={uploading}
        progress={uploadProgress}
        title="正在上传素材"
        description="文件正在传输到服务器，请保持页面打开"
        processingTitle="上传完成，正在创建提取任务"
        processingDescription="正在保存任务状态，完成后可离开本页"
        fileLabel="文案素材"
      />
      {blockingTask ? (
        <BusyOverlay
          variant="bar"
          className="fixed inset-0 z-[150]"
          title={mobileTaskTitle(blockingTask.kind)}
          detail="任务由服务器在后台处理，刷新页面后仍可恢复"
          message={blockingTask.message}
          nextMessage={blockingTask.nextMessage}
          progress={blockingTask.progress}
          progressVisible={blockingTask.progressVisible}
        />
      ) : null}
      {unsavedNavigationDialog}
    </section>
  )
}

function CopySourceSheet({
  open,
  type,
  value,
  error,
  busy,
  topic,
  benchmarkLibraries,
  topicStyleTemplates,
  topicCatalogsLoading,
  topicCatalogError,
  rewriteTemplateNames,
  selectedRewriteTemplateName,
  rewriteTemplatesLoading,
  onValueChange,
  onTopicChange,
  onClose,
  onSubmitTopicIdeas,
  onSubmitTopicCopy,
  onSubmitLink,
  onPickFile,
  onSelectRewriteTemplate,
  onRetryTopicCatalogs,
  onManageBenchmark,
  onManageStyle,
}: {
  open: boolean
  type: SourceSheet
  value: string
  error: string
  busy: boolean
  topic: MobileTopicDraft
  benchmarkLibraries: BenchmarkLibrary[]
  topicStyleTemplates: StyleTemplate[]
  topicCatalogsLoading: boolean
  topicCatalogError: string
  rewriteTemplateNames: string[]
  selectedRewriteTemplateName: string
  rewriteTemplatesLoading: boolean
  onValueChange: (value: string) => void
  onTopicChange: (topic: MobileTopicDraft) => void
  onClose: () => void
  onSubmitTopicIdeas: () => void
  onSubmitTopicCopy: () => void
  onSubmitLink: () => void
  onPickFile: () => void
  onSelectRewriteTemplate: (name: string) => void
  onRetryTopicCatalogs: () => void
  onManageBenchmark: () => void
  onManageStyle: () => void
}) {
  const dialogRef = useRef<HTMLDivElement | null>(null)
  const onCloseRef = useRef(onClose)
  onCloseRef.current = onClose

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
    const handleKeyDown = (event: globalThis.KeyboardEvent) => {
      if (event.key === 'Escape' && !busy) {
        event.preventDefault()
        onCloseRef.current()
        return
      }
      if (event.key !== 'Tab') return
      trapFocus(dialogRef.current, event)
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
  const title = type === 'topic'
    ? 'AI 选题'
    : type === 'link'
      ? '链接提取'
      : type === 'upload'
        ? '上传素材'
        : '仿写模板'

  return (
    <ModalPortal>
      <div
        className="fixed inset-0 z-[140] flex items-end justify-center bg-slate-950/45"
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
          className="mobile-feedback-enter flex max-h-[86svh] w-full max-w-[390px] flex-col rounded-t-[22px] bg-white px-4 pb-[max(18px,env(safe-area-inset-bottom))] pt-3 shadow-[0_-18px_46px_rgba(15,23,42,0.18)] outline-none"
        >
          <div className="mx-auto h-1 w-9 rounded-full bg-slate-200" />
          <div className="mt-2 flex h-11 items-center">
            <h3 className="text-[18px] font-semibold text-slate-950">{title}</h3>
            <button
              type="button"
              onClick={onClose}
              disabled={busy}
              aria-label="关闭"
              className="ml-auto flex h-11 w-11 items-center justify-end text-slate-500 disabled:opacity-40"
            >
              <X size={20} aria-hidden="true" />
            </button>
          </div>

          <div className="min-h-0 flex-1 overflow-y-auto pb-1">
            {type === 'topic' ? (
              <MobileTopicComposer
                topic={topic}
                libraries={benchmarkLibraries}
                styleTemplates={topicStyleTemplates}
                catalogsLoading={topicCatalogsLoading}
                catalogError={topicCatalogError}
                busy={busy}
                onChange={onTopicChange}
                onGenerateIdeas={onSubmitTopicIdeas}
                onGenerateCopy={onSubmitTopicCopy}
                onRetryCatalogs={onRetryTopicCatalogs}
                onManageBenchmark={onManageBenchmark}
                onManageStyle={onManageStyle}
              />
            ) : null}

            {type === 'link' ? (
              <>
              <p className="text-[12px] font-medium leading-5 text-slate-500">
                支持后端当前可解析的视频链接；提取完成后会直接回填口播文案。
              </p>
              <input
                data-autofocus
                type="url"
                inputMode="url"
                autoCapitalize="none"
                value={value}
                onChange={(event) => onValueChange(event.target.value)}
                placeholder="https://..."
                className="mt-3 h-11 w-full rounded-lg border border-slate-200 bg-white px-3 text-[14px] font-medium text-slate-800 outline-none focus:border-violet-500 focus:ring-2 focus:ring-violet-500/20"
              />
              <PrimarySheetButton
                disabled={busy || !value.trim()}
                onClick={onSubmitLink}
                label="开始提取"
              />
              </>
            ) : null}

            {type === 'upload' ? (
              <>
              <p className="text-[12px] font-medium leading-5 text-slate-500">
                选择一个视频或音频文件。上传阶段显示真实传输进度，服务器解析阶段不伪造百分比。
              </p>
              <p className="mt-2 text-[11px] font-medium leading-5 text-slate-400">
                音频支持 {SUPPORTED_REFERENCE_AUDIO_FORMATS_TEXT}；AMR / 3GP 手机录音由服务器检查并转换后转写。
              </p>
              <div className="mt-3 grid grid-cols-2 gap-3">
                <div className="flex h-[84px] flex-col items-center justify-center rounded-lg border border-slate-200 bg-slate-50 text-slate-700">
                  <FileVideo2 size={22} className="text-violet-600" aria-hidden="true" />
                  <span className="mt-1.5 text-[12px] font-semibold">视频转写</span>
                </div>
                <div className="flex h-[84px] flex-col items-center justify-center rounded-lg border border-slate-200 bg-slate-50 text-slate-700">
                  <FileAudio2 size={22} className="text-violet-600" aria-hidden="true" />
                  <span className="mt-1.5 text-[12px] font-semibold">音频转写</span>
                </div>
              </div>
              <PrimarySheetButton
                disabled={busy}
                onClick={onPickFile}
                label="选择视频或音频"
              />
              </>
            ) : null}

            {type === 'rewrite' ? (
              <div className="max-h-[52vh] overflow-y-auto pb-1">
              {rewriteTemplatesLoading ? (
                <div className="flex h-24 items-center justify-center gap-2 text-[13px] font-semibold text-slate-500">
                  <Loader2 size={17} className="animate-spin text-violet-600" />
                  正在读取仿写模板
                </div>
              ) : rewriteTemplateNames.length ? (
                <div className="space-y-2">
                  {rewriteTemplateNames.map((name) => {
                    const active = name === selectedRewriteTemplateName
                    return (
                      <button
                        key={name}
                        type="button"
                        onClick={() => onSelectRewriteTemplate(name)}
                        disabled={busy}
                        className={`flex min-h-11 w-full items-center rounded-lg border px-3 text-left text-[13px] font-semibold ${
                          active
                            ? 'border-violet-400 bg-violet-50 text-violet-700'
                            : 'border-slate-200 bg-white text-slate-700'
                        }`}
                      >
                        <span className="min-w-0 flex-1 truncate">{name}</span>
                        {active ? <ShieldCheck size={16} aria-hidden="true" /> : null}
                      </button>
                    )
                  })}
                </div>
              ) : (
                <div className="rounded-lg bg-slate-50 px-3 py-4 text-[12px] font-medium leading-5 text-slate-500">
                  当前没有可选仿写模板。现有文案仍可直接编辑和保存。
                </div>
              )}
              </div>
            ) : null}

            {error ? (
              <p role="alert" className="mt-3 flex items-start gap-2 rounded-lg bg-rose-50 px-3 py-2 text-[12px] font-semibold leading-5 text-rose-700">
                <AlertCircle size={15} className="mt-0.5 shrink-0" aria-hidden="true" />
                <span>{error}</span>
              </p>
            ) : null}
          </div>
        </div>
      </div>
    </ModalPortal>
  )
}

function PrimarySheetButton({
  disabled,
  onClick,
  label,
}: {
  disabled: boolean
  onClick: () => void
  label: string
}) {
  return (
    <button
      type="button"
      disabled={disabled}
      onClick={onClick}
      className="mt-4 h-11 w-full rounded-lg bg-violet-600 text-[14px] font-semibold text-white shadow-sm disabled:bg-slate-300"
    >
      {label}
    </button>
  )
}

function MobileForbiddenResult({
  open,
  loading,
  sourceText,
  result,
  onClose,
  onKeepOriginal,
  onAccept,
}: {
  open: boolean
  loading: boolean
  sourceText: string
  result: ForbiddenWordCheckResult | null
  onClose: () => void
  onKeepOriginal: () => void
  onAccept: () => void
}) {
  const dialogRef = useRef<HTMLDivElement | null>(null)
  const onCloseRef = useRef(onClose)
  onCloseRef.current = onClose

  useEffect(() => {
    if (!open) return
    const previousFocus = document.activeElement instanceof HTMLElement
      ? document.activeElement
      : null
    const previousOverflow = document.body.style.overflow
    document.body.style.overflow = 'hidden'
    let focusFrame = 0
    const mountFrame = window.requestAnimationFrame(() => {
      focusFrame = window.requestAnimationFrame(() => dialogRef.current?.focus())
    })
    const handleKeyDown = (event: globalThis.KeyboardEvent) => {
      if (event.key === 'Escape' && !loading) {
        event.preventDefault()
        onCloseRef.current()
        return
      }
      if (event.key === 'Tab') trapFocus(dialogRef.current, event)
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
  }, [loading, open])

  if (!open) return null
  const replacements = result?.replacements ?? []
  const clean = Boolean(result?.is_clean || (result && replacements.length === 0))

  return (
    <ModalPortal>
      <div className="fixed inset-0 z-[155] flex items-end justify-center bg-slate-950/45">
        <div
          ref={dialogRef}
          role="alertdialog"
          aria-modal="true"
          aria-label="违禁词检查结果"
          aria-busy={loading}
          tabIndex={-1}
          className="mobile-feedback-enter max-h-[82vh] w-full max-w-[390px] overflow-hidden rounded-t-[22px] bg-white pb-[max(18px,env(safe-area-inset-bottom))] shadow-[0_-18px_46px_rgba(15,23,42,0.18)] outline-none"
        >
          <div className="px-4 pt-3">
            <div className="mx-auto h-1 w-9 rounded-full bg-slate-200" />
            <div className="mt-2 flex h-11 items-center">
              <div className={`mr-2 flex h-8 w-8 items-center justify-center rounded-full ${
                clean ? 'bg-emerald-50 text-emerald-600' : 'bg-violet-50 text-violet-600'
              }`}>
                {loading
                  ? <Loader2 size={17} className="animate-spin" aria-hidden="true" />
                  : <ShieldCheck size={17} aria-hidden="true" />}
              </div>
              <h3 className="text-[18px] font-semibold text-slate-950">
                {loading ? '正在检查违禁词' : clean ? '检查通过' : '发现需复核内容'}
              </h3>
              <button
                type="button"
                onClick={onClose}
                disabled={loading}
                aria-label="关闭"
                className="ml-auto flex h-11 w-11 items-center justify-end text-slate-500 disabled:opacity-40"
              >
                <X size={20} aria-hidden="true" />
              </button>
            </div>
          </div>

          <div className="max-h-[55vh] overflow-y-auto px-4">
            {loading ? (
              <div className="rounded-lg bg-violet-50 px-3 py-4 text-[12px] font-medium leading-5 text-violet-700">
                任务正在服务器后台运行。结果未返回前不会显示虚假“已通过”状态。
              </div>
            ) : result ? (
              <>
                <div className="rounded-lg border border-slate-200 bg-slate-50 px-3 py-2.5">
                  <div className="text-[11px] font-semibold text-slate-500">原文</div>
                  <p className="mt-1 max-h-28 overflow-y-auto whitespace-pre-wrap text-[13px] font-medium leading-6 text-slate-700">
                    {sourceText}
                  </p>
                </div>
                {!clean ? (
                  <>
                    <div className="mt-3 rounded-lg border border-violet-200 bg-violet-50 px-3 py-2.5">
                      <div className="text-[11px] font-semibold text-violet-600">建议替换后</div>
                      <p className="mt-1 max-h-28 overflow-y-auto whitespace-pre-wrap text-[13px] font-medium leading-6 text-slate-800">
                        {result.revised_text || sourceText}
                      </p>
                    </div>
                    <div className="mt-3 space-y-2">
                      {replacements.map((item, index) => (
                        <div key={`${item.index}-${index}`} className="flex min-h-11 items-center gap-2 rounded-lg border border-slate-200 px-3 text-[12px]">
                          <span className="min-w-0 flex-1 truncate font-semibold text-rose-600">{item.original}</span>
                          <ChevronRight size={14} className="shrink-0 text-slate-400" aria-hidden="true" />
                          <span className="min-w-0 flex-1 truncate text-right font-semibold text-violet-700">{item.replacement}</span>
                        </div>
                      ))}
                    </div>
                  </>
                ) : (
                  <p className="mt-3 rounded-lg bg-emerald-50 px-3 py-2.5 text-[12px] font-semibold leading-5 text-emerald-700">
                    当前文案未发现需要替换的违禁表达。
                  </p>
                )}
              </>
            ) : (
              <p className="rounded-lg bg-rose-50 px-3 py-2.5 text-[12px] font-semibold text-rose-700">
                暂无可显示的检查结果，请重新检查。
              </p>
            )}
          </div>

          <div className="mt-4 grid grid-cols-2 gap-3 border-t border-slate-100 px-4 pt-3">
            <button
              type="button"
              onClick={onKeepOriginal}
              disabled={loading || !result}
              className="h-11 rounded-lg border border-slate-400 bg-white text-[13px] font-semibold text-slate-800 disabled:opacity-40"
            >
              {clean ? '确认原文' : '保留原文'}
            </button>
            <button
              type="button"
              onClick={onAccept}
              disabled={loading || !result}
              className="h-11 rounded-lg bg-violet-600 text-[13px] font-semibold text-white disabled:bg-slate-300"
            >
              {clean ? '确认通过' : '采用替换文案'}
            </button>
          </div>
        </div>
      </div>
    </ModalPortal>
  )
}

function SourceMethod({
  icon,
  label,
  active = false,
  disabled = false,
  onClick,
}: {
  icon: ReactNode
  label: string
  active?: boolean
  disabled?: boolean
  onClick: () => void
}) {
  return (
    <button
      type="button"
      aria-pressed={active}
      onClick={onClick}
      disabled={disabled}
      className={`flex h-[70px] flex-col items-center justify-center gap-1.5 rounded-lg border px-1 text-[12px] font-medium disabled:cursor-not-allowed disabled:opacity-50 ${
        active
          ? 'border-violet-400 bg-violet-50 text-violet-700'
          : 'border-slate-200 bg-white text-slate-700'
      }`}
    >
      <span className="text-violet-600">{icon}</span>
      <span>{label}</span>
    </button>
  )
}

function PrototypeProgress({
  step,
  title,
  next,
  onAll,
}: {
  step: number
  title: string
  next: string
  onAll: () => void
}) {
  return (
    <section className="h-[68px] rounded-lg border border-slate-200 bg-white px-3 py-2.5 shadow-sm shadow-slate-100">
      <div className="grid grid-cols-[1fr_auto_1fr] items-center text-[11px]">
        <span className="font-medium text-slate-500">第 {step}/8 步</span>
        <span className="text-[14px] font-semibold text-slate-900">{title}</span>
        <span className="text-right font-medium text-slate-500">下一步：{next}</span>
      </div>
      <div className="mt-3 flex items-center gap-3">
        <div className="h-1.5 flex-1 overflow-hidden rounded-full bg-slate-200">
          <div className="h-full rounded-full bg-violet-600" style={{ width: `${step * 12.5}%` }} />
        </div>
        <button
          type="button"
          onClick={onAll}
          className="relative flex items-center gap-1 text-[12px] font-semibold text-violet-600 after:absolute after:inset-x-0 after:top-1/2 after:h-11 after:-translate-y-1/2 after:content-['']"
        >
          全部步骤 <ChevronRight size={13} aria-hidden="true" />
        </button>
      </div>
    </section>
  )
}

function readForbiddenResult(stepValue: unknown): ForbiddenWordCheckResult | null {
  return normalizeForbiddenResult(
    asRecord(stepValue).mobile_forbidden_result,
  )
}

function mobileTaskTitle(kind: MobileCopyTaskKind) {
  if (kind === 'topic_ideas') return '正在生成候选选题'
  if (kind === 'topic_copy') return '正在生成口播文案'
  if (kind === 'link_extract') return '正在提取链接内容'
  if (kind === 'video_extract') return '正在解析视频文案'
  if (kind === 'audio_extract') return '正在识别音频文案'
  if (kind === 'polish') return '正在润色口播文案'
  return '正在检查违禁词'
}

function polishTaskSuccessUpdates(
  step: Record<string, unknown>,
  text: string,
): Record<string, unknown> {
  return {
    method: 'custom',
    custom_text: stringValue(step.custom_text),
    custom_rewrite_text: text,
    custom_rewrite_status: 'success',
    custom_rewrite_error: '',
    custom_rewrite_task_id: null,
    final_copy_source: 'custom_rewrite',
    final_copy_text: text,
    original_text: stringValue(step.custom_text),
    rewrite_text: '',
    platform: '',
    extract_status: 'skipped',
    rewrite_status: 'skipped',
    mobile_active_task: null,
    mobile_polish_source_text: '',
    mobile_task_error: '',
    status: 'completed',
    completed: true,
  }
}

function extractTaskSuccessUpdates(
  stepValue: unknown,
  mode: ExtractMode,
  result: ExtractResult,
): Record<string, unknown> {
  const step = asRecord(stepValue)
  const modeDrafts = asRecord(step.mode_drafts)
  const modeDraft = asRecord(modeDrafts[mode])
  const source = `${mode}_original`
  return {
    method: mode,
    mode_drafts: {
      ...modeDrafts,
      [mode]: {
        ...modeDraft,
        originalText: result.text,
        rewriteText: '',
        platform: result.platform || '',
        extractStatus: 'success',
        rewriteStatus: 'idle',
        extractError: '',
        rewriteError: '',
        extractTaskId: null,
        rewriteTaskId: null,
      },
    },
    original_text: result.text,
    rewrite_text: '',
    platform: result.platform || '',
    extract_status: 'success',
    rewrite_status: 'idle',
    extract_task_id: null,
    rewrite_task_id: null,
    final_copy_source: source,
    final_copy_text: result.text,
    mobile_active_task: null,
    mobile_task_error: '',
    status: 'completed',
    completed: true,
  }
}

function taskFailureUpdates(
  stepValue: unknown,
  kind: MobileCopyTaskKind,
  message: string,
): Record<string, unknown> {
  const step = asRecord(stepValue)
  const base: Record<string, unknown> = {
    mobile_active_task: null,
    mobile_task_error: message,
  }
  if (kind === 'forbidden') {
    return {
      ...base,
      mobile_forbidden_task_id: null,
      mobile_forbidden_result: null,
    }
  }
  if (kind === 'polish') {
    return {
      ...base,
      custom_rewrite_status: 'error',
      custom_rewrite_error: message,
      custom_rewrite_task_id: null,
    }
  }
  if (kind === 'topic_ideas' || kind === 'topic_copy') {
    return buildTopicTaskFailureUpdates(step, kind, message)
  }
  const mode: ExtractMode = kind === 'link_extract'
    ? 'link'
    : kind === 'video_extract'
      ? 'video'
      : 'audio'
  const modeDrafts = asRecord(step.mode_drafts)
  const modeDraft = asRecord(modeDrafts[mode])
  return {
    ...base,
    extract_status: 'error',
    extract_task_id: null,
    mode_drafts: {
      ...modeDrafts,
      [mode]: {
        ...modeDraft,
        extractStatus: 'error',
        extractError: message,
        extractTaskId: null,
      },
    },
  }
}

function normalizeExtractResult(value: unknown): ExtractResult | null {
  const result = asRecord(value)
  const text = stringValue(result.text)
  if (!text) return null
  const sourceType = result.source_type === 'audio'
    || result.source_type === 'video'
    || result.source_type === 'link'
    ? result.source_type
    : 'link'
  return {
    text,
    source_type: sourceType,
    platform: stringValue(result.platform) || null,
    video_path: stringValue(result.video_path) || null,
  }
}

function normalizeForbiddenResult(value: unknown): ForbiddenWordCheckResult | null {
  const result = asRecord(value)
  const revisedText = stringValue(result.revised_text)
  const rawReplacements = Array.isArray(result.replacements)
    ? result.replacements
    : []
  if (!revisedText && !Array.isArray(result.replacements)) return null
  const replacements = rawReplacements
    .map((item) => {
      const entry = asRecord(item)
      return {
        index: stringValue(entry.index),
        original: stringValue(entry.original),
        replacement: stringValue(entry.replacement),
        category: stringValue(entry.category),
        risk_level: stringValue(entry.risk_level),
      }
    })
    .filter((item) => item.original || item.replacement)
  return {
    revised_text: revisedText,
    replacements,
    is_clean: typeof result.is_clean === 'boolean'
      ? result.is_clean
      : replacements.length === 0,
    raw: stringValue(result.raw),
  }
}

function taskResultText(value: unknown): string {
  if (typeof value === 'string') return value
  const result = asRecord(value)
  return stringValue(result.text)
    || stringValue(result.result)
    || stringValue(result.rewrite_text)
}

function taskErrorMessage(task: TaskResult<unknown>) {
  const result = asRecord(task.result)
  return stringValue(result.error)
    || stringValue(task.error)
    || '任务处理失败，请重试'
}

function readString(value: unknown, key: string) {
  return stringValue(asRecord(value)[key])
}

function stringValue(value: unknown) {
  return typeof value === 'string' ? value : ''
}

function asRecord(value: unknown): Record<string, unknown> {
  return value && typeof value === 'object' && !Array.isArray(value)
    ? value as Record<string, unknown>
    : {}
}

function createTopicGenerationToken(stage: 'ideas' | 'copy') {
  const randomPart = typeof globalThis.crypto?.randomUUID === 'function'
    ? globalThis.crypto.randomUUID()
    : `${Date.now()}-${Math.random().toString(36).slice(2)}`
  return `mobile-topic-${stage}-${randomPart}`
}

function isHttpUrl(value: string) {
  try {
    const url = new URL(value)
    return url.protocol === 'http:' || url.protocol === 'https:'
  } catch {
    return false
  }
}

function trapFocus(
  dialog: HTMLElement | null,
  event: globalThis.KeyboardEvent,
) {
  if (!dialog) return
  const focusable = Array.from(dialog.querySelectorAll<HTMLElement>(
    'button:not([disabled]), input:not([disabled]), textarea:not([disabled]), [href], [tabindex]:not([tabindex="-1"])',
  )).filter((element) => !element.hasAttribute('hidden'))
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

function errorMessage(error: unknown, fallback: string) {
  return error instanceof Error && error.message.trim()
    ? error.message
    : fallback
}
