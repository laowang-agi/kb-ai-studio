import {
  useEffect,
  useMemo,
  useRef,
  useState,
  type ChangeEvent,
  type CSSProperties,
  type DragEvent,
  type ReactNode,
} from 'react'
import { useNavigate, useSearchParams } from 'react-router-dom'
import {
  clearDigitalHumans,
  commitDigitalHumans,
  deleteDigitalHuman,
  discardPreparedDigitalHumans,
  getDigitalHuman,
  listDigitalHumans,
  prepareDigitalHumans,
  resolveDigitalHumanThumbnailUrl,
  resolveDigitalHumanVideoUrl,
  resolvePreparedDigitalHumanThumbnailUrl,
  updateDigitalHuman,
  type DigitalHumanItem,
  type PreparedDigitalHumanItem,
} from '../api/digitalHuman'
import {
  clearVideoGroups,
  commitVideoGroup,
  deleteVideoGroup,
  discardPreparedVideoGroup,
  getVideoGroup,
  listVideoGroups,
  prepareVideoGroup,
  resolveVideoGroupThumbnailUrl,
  updateVideoGroup,
  type VideoGroupItem,
  type VideoGroupVideo,
} from '../api/videoGroup'
import {
  generateMetahumanUploadTask,
  resolveDriverAudioUrl,
  resolveGeneratedVideoUrl,
  uploadMetahumanDriverAudio,
} from '../api/videoGeneration'
import { UPLOAD_LIMIT_BYTES, assertFileWithinLimit } from '../api/uploadLimits'
import {
  REFERENCE_AUDIO_UPLOAD_ACCEPT,
  SERVER_CONVERSION_PREVIEW_MESSAGE,
  SUPPORTED_REFERENCE_AUDIO_FORMATS_TEXT,
  localAudioPreviewMode,
  validateAudioUploadFile,
} from '../api/audioUploadFormats'
import { useToast } from '../features/feedback/ToastContext'
import { Search } from 'lucide-react'
import ModalPortal from '../features/feedback/ModalPortal'
import { formatTaskPollErrorDetail, useTaskPolling } from '../features/tasks/useTaskPolling'
import ConfirmDialogB from '../features/feedback/ConfirmDialogB'
import LazyThumb from '../components/common/LazyThumb'
import ControlCenterLayout, {
  type ControlCenterNavItem,
} from '../features/layout/ControlCenterLayout'
import { getWorkflowReturnTo } from '../features/navigation/workflowReturn'
import {
  IOS_COMPATIBILITY_COPY_WARNING,
  isLikelyIosCompatibilityCopy,
  parseVideoResolution,
} from '../features/media/iosCompatibilityCopy'
import { getApiUserId, type UploadProgressInfo } from '../api/client'

type SectionKey = 'generate' | 'single-camera' | 'multi-camera'
type GenerationMode = 'single-camera' | 'multi-camera'
type GenerationCutTempo = 'fast_sales' | 'knowledge' | 'story' | 'news'
type GenerationPasteMethod = 'direct' | 'seamless' | 'mask' | 'mask_nose'
type UploadStep = 'idle' | 'processing' | 'success'
type UploadProgressView = {
  phase: 'uploading' | 'processing'
  loaded: number
  total: number
  percent: number
  speedBytesPerSecond: number
  remainingMs: number | null
}
type PreparedSingleAsset = PreparedDigitalHumanItem & {
  name: string
}
type PreparedGroupAsset = {
  tempGroupId: string
  groupName: string
  videos: VideoGroupVideo[]
}

const navItems: ControlCenterNavItem[] = [
  { key: 'generate', label: '数字人生成', icon: 'fa-wand-magic-sparkles' },
  { key: 'single-camera', label: '单镜头分身', icon: 'fa-user' },
  { key: 'multi-camera', label: '多镜头分身', icon: 'fa-layer-group' },
]

const generationCutTempoOptions: Array<{
  value: GenerationCutTempo
  label: string
  range: string
  description: string
}> = [
  { value: 'fast_sales', label: '快切节奏', range: '1.2-4s', description: '高频切镜，突出信息密度' },
  { value: 'knowledge', label: '均衡节奏', range: '1.5-6s', description: '中等节奏，通用首选' },
  { value: 'story', label: '叙事节奏', range: '2.0-8s', description: '舒缓切镜，保留表达空间' },
  { value: 'news', label: '稳重节奏', range: '2.5-10s', description: '低频切镜，适合长段表达' },
]

const generationPasteMethodOptions: Array<{ value: GenerationPasteMethod; label: string }> = [
  { value: 'direct', label: '直接贴回' },
  { value: 'seamless', label: '无缝融合' },
  { value: 'mask', label: '遮罩贴回' },
  { value: 'mask_nose', label: '鼻部遮罩' },
]

const generationBatchSizeOptions = [4, 8, 12, 16, 24, 32]
const MAX_DRIVER_AUDIO_DURATION_SECONDS = 10 * 60
const MIN_MULTI_CAMERA_AUDIO_DURATION_SECONDS = 20

type CachedGenerationResult = {
  videoUrl: string
  duration: number | null
}

type PersistedGenerationWorkbench = {
  mode?: GenerationMode
  assetId?: string
  singleAssetId?: string
  multiAssetId?: string
  cutTempo?: GenerationCutTempo
  enableGfpgan?: boolean
  enableMotion?: boolean
  randomTrim?: boolean
  pingpongLoop?: boolean
  batchSize?: number
  pasteMethod?: GenerationPasteMethod
  audioId?: string
  audioName?: string
  audioPreviewUrl?: string
  audioDuration?: number | null
  audioConvertedByServer?: boolean
  taskId?: string
  resultsByKey?: Record<string, CachedGenerationResult>
}

function getDigitalHumanWorkbenchStorageKey() {
  return `kb_ai_digital_human_workbench_v1:${getApiUserId() || 'anonymous'}`
}

function readPersistedGenerationWorkbench(): PersistedGenerationWorkbench | null {
  try {
    const raw = window.sessionStorage.getItem(getDigitalHumanWorkbenchStorageKey())
    if (!raw) return null
    return JSON.parse(raw) as PersistedGenerationWorkbench
  } catch {
    return null
  }
}

function buildGenerationResultCacheKey(mode: GenerationMode, assetId: string, audioId: string) {
  if (!assetId || !audioId) return ''
  return `${mode}:${assetId}:${audioId}`
}

export default function DigitalHuman() {
  const navigate = useNavigate()
  const [searchParams, setSearchParams] = useSearchParams()
  const workflowReturnTo = getWorkflowReturnTo(searchParams)
  const { showError, showInfo, showSuccess } = useToast()
  const initialWorkbench = useMemo(() => readPersistedGenerationWorkbench(), [])
  const [section, setSection] = useState<SectionKey>('generate')
  const [searchQuery, setSearchQuery] = useState('')
  const [generationMode, setGenerationMode] =
    useState<GenerationMode>(() => initialWorkbench?.mode === 'multi-camera' ? 'multi-camera' : 'single-camera')
  const [generationAssetId, setGenerationAssetId] = useState(() => initialWorkbench?.assetId ?? '')
  const lastSingleAssetIdRef = useRef(
    initialWorkbench?.singleAssetId ?? (initialWorkbench?.mode !== 'multi-camera' ? initialWorkbench?.assetId ?? '' : ''),
  )
  const lastMultiAssetIdRef = useRef(
    initialWorkbench?.multiAssetId ?? (initialWorkbench?.mode === 'multi-camera' ? initialWorkbench?.assetId ?? '' : ''),
  )
  const [generationCutTempo, setGenerationCutTempo] =
    useState<GenerationCutTempo>(() => initialWorkbench?.cutTempo ?? 'knowledge')
  const [generationEnableGfpgan, setGenerationEnableGfpgan] = useState(() => Boolean(initialWorkbench?.enableGfpgan))
  const [generationEnableMotion, setGenerationEnableMotion] = useState(() => Boolean(initialWorkbench?.enableMotion))
  const [generationRandomTrim, setGenerationRandomTrim] = useState(() => Boolean(initialWorkbench?.randomTrim))
  const [generationPingpongLoop, setGenerationPingpongLoop] = useState(() => Boolean(initialWorkbench?.pingpongLoop))
  const [generationBatchSize, setGenerationBatchSize] = useState(() =>
    generationBatchSizeOptions.includes(Number(initialWorkbench?.batchSize)) ? Number(initialWorkbench?.batchSize) : 8,
  )
  const [generationPasteMethod, setGenerationPasteMethod] =
    useState<GenerationPasteMethod>(() => initialWorkbench?.pasteMethod ?? 'direct')
  const [generationAudioId, setGenerationAudioId] = useState(() => initialWorkbench?.audioId ?? '')
  const [generationAudioName, setGenerationAudioName] = useState(() => initialWorkbench?.audioName ?? '')
  const [generationAudioPreviewUrl, setGenerationAudioPreviewUrl] = useState(() => initialWorkbench?.audioPreviewUrl ?? '')
  const [generationAudioDuration, setGenerationAudioDuration] = useState<number | null>(() =>
    typeof initialWorkbench?.audioDuration === 'number' && Number.isFinite(initialWorkbench.audioDuration)
      ? initialWorkbench.audioDuration
      : null,
  )
  const [generationAudioConvertedByServer, setGenerationAudioConvertedByServer] = useState(() =>
    Boolean(initialWorkbench?.audioConvertedByServer),
  )
  const [generationAudioUploading, setGenerationAudioUploading] = useState(false)
  const [generationAudioUploadModalOpen, setGenerationAudioUploadModalOpen] = useState(false)
  const [generationAudioUploadProgress, setGenerationAudioUploadProgress] =
    useState<UploadProgressView | null>(null)
  const generationAudioUploadSeqRef = useRef(0)
  const [generationResultsByKey, setGenerationResultsByKey] = useState<Record<string, CachedGenerationResult>>(
    () => initialWorkbench?.resultsByKey ?? {},
  )
  const initialResultKey = buildGenerationResultCacheKey(
    initialWorkbench?.mode === 'multi-camera' ? 'multi-camera' : 'single-camera',
    initialWorkbench?.assetId ?? '',
    initialWorkbench?.audioId ?? '',
  )
  const initialCachedResult = initialResultKey ? initialWorkbench?.resultsByKey?.[initialResultKey] : undefined
  const [generationTaskId, setGenerationTaskId] = useState(() => initialWorkbench?.taskId ?? '')
  const [generationGenerating, setGenerationGenerating] = useState(() => Boolean(initialWorkbench?.taskId))
  const [generationGeneratedVideoUrl, setGenerationGeneratedVideoUrl] = useState(() => initialCachedResult?.videoUrl ?? '')
  const [generationGeneratedDuration, setGenerationGeneratedDuration] = useState<number | null>(
    () => initialCachedResult?.duration ?? null,
  )
  const [generationPreviewReady, setGenerationPreviewReady] = useState(() => Boolean(initialCachedResult?.videoUrl))

  const [singleItems, setSingleItems] = useState<DigitalHumanItem[]>([])
  const [singleLoading, setSingleLoading] = useState(true)
  const [multiItems, setMultiItems] = useState<VideoGroupItem[]>([])
  const [multiLoading, setMultiLoading] = useState(true)

  const [singleUploadOpen, setSingleUploadOpen] = useState(false)
  const [singleUploadStep, setSingleUploadStep] = useState<UploadStep>('idle')
  const [singleUploadBusy, setSingleUploadBusy] = useState(false)
  const [singleUploadError, setSingleUploadError] = useState<string | null>(
    null,
  )
  const [singleUploadProgress, setSingleUploadProgress] =
    useState<UploadProgressView | null>(null)
  const [singlePrepareTaskId, setSinglePrepareTaskId] = useState('')
  const [singlePreparedItems, setSinglePreparedItems] = useState<
    PreparedSingleAsset[]
  >([])

  const [multiUploadOpen, setMultiUploadOpen] = useState(false)
  const [multiUploadStep, setMultiUploadStep] = useState<UploadStep>('idle')
  const [multiUploadBusy, setMultiUploadBusy] = useState(false)
  const [multiUploadError, setMultiUploadError] = useState<string | null>(null)
  const [multiUploadProgress, setMultiUploadProgress] =
    useState<UploadProgressView | null>(null)
  const [multiPrepareTaskId, setMultiPrepareTaskId] = useState('')
  const [preparedGroup, setPreparedGroup] =
    useState<PreparedGroupAsset | null>(null)

  const [detailItem, setDetailItem] = useState<DigitalHumanItem | null>(null)
  const [detailBusy, setDetailBusy] = useState(false)
  const [detailError, setDetailError] = useState<string | null>(null)
  const [detailName, setDetailName] = useState('')
  const [detailDescription, setDetailDescription] = useState('')

  const [groupDetail, setGroupDetail] = useState<VideoGroupItem | null>(null)
  const [groupDetailBusy, setGroupDetailBusy] = useState(false)
  const [groupDetailError, setGroupDetailError] = useState<string | null>(null)
  const [groupDetailName, setGroupDetailName] = useState('')

  const [deleteSingleTarget, setDeleteSingleTarget] =
    useState<DigitalHumanItem | null>(null)
  const [deleteSingleBusy, setDeleteSingleBusy] = useState(false)
  const [clearSingleOpen, setClearSingleOpen] = useState(false)
  const [clearSingleBusy, setClearSingleBusy] = useState(false)
  const [deleteGroupTarget, setDeleteGroupTarget] =
    useState<VideoGroupItem | null>(null)
  const [deleteGroupBusy, setDeleteGroupBusy] = useState(false)
  const [clearGroupOpen, setClearGroupOpen] = useState(false)
  const [clearGroupBusy, setClearGroupBusy] = useState(false)

  useEffect(() => {
    void loadSingleItems()
    void loadMultiItems()
  }, [])

  useEffect(() => {
    const sectionParam = searchParams.get('section')
    if (sectionParam === 'multi-camera' || sectionParam === 'multi') {
      setSection('multi-camera')
    } else if (sectionParam === 'single-camera' || sectionParam === 'single') {
      setSection('single-camera')
    } else if (sectionParam === 'generate') {
      setSection('generate')
    } else if (sectionParam === 'public-library' || sectionParam === 'public') {
      setSection('generate')
      setSearchParams({})
    }
  }, [searchParams])

  function updateSectionSearchParams(nextSection: SectionKey) {
    setSection(nextSection)
    setSearchQuery('')
    const next = new URLSearchParams(searchParams)
    if (nextSection === 'generate') {
      next.delete('section')
    } else {
      next.set('section', nextSection)
    }
    setSearchParams(next)
  }

  useTaskPolling<{ success: boolean; message: string; items: PreparedDigitalHumanItem[] }>({
    taskId: singlePrepareTaskId,
    intervalMs: 1500,
    onTask: async (task) => {
        if (task.status === 'pending' || task.status === 'running') return

        setSinglePrepareTaskId('')
        setSingleUploadBusy(false)

        if (task.status === 'completed' && task.result) {
          setSingleUploadProgress(null)
          setSinglePreparedItems(
            task.result.items.map((item) => ({
              ...item,
              name: item.suggested_name,
            })),
          )
          setSingleUploadStep('success')
          return
        }

        setSingleUploadStep('idle')
        setSingleUploadProgress(null)
        setSingleUploadError(task.error || '上传解析失败')
    },
    onNoticeablePollError: (error) => {
      setSingleUploadError(`上传解析任务状态查询失败，正在重试中${formatTaskPollErrorDetail(error)}`)
    },
  })

  useTaskPolling<{ success: boolean; message: string; temp_group_id: string; videos: VideoGroupVideo[] }>({
    taskId: multiPrepareTaskId,
    intervalMs: 1500,
    onTask: async (task) => {
        if (task.status === 'pending' || task.status === 'running') return

        setMultiPrepareTaskId('')
        setMultiUploadBusy(false)

        if (task.status === 'completed' && task.result) {
          setMultiUploadProgress(null)
          setPreparedGroup({
            tempGroupId: task.result.temp_group_id,
            groupName: `多镜头数字人_${new Date().toISOString().slice(0, 10)}`,
            videos: task.result.videos,
          })
          setMultiUploadStep('success')
          return
        }

        setMultiUploadStep('idle')
        setMultiUploadProgress(null)
        setMultiUploadError(task.error || '视频组解析失败')
    },
    onNoticeablePollError: (error) => {
      setMultiUploadError(`视频组任务状态查询失败，正在重试中${formatTaskPollErrorDetail(error)}`)
    },
  })

  const singleGrid = useMemo(
    () =>
      [...singleItems].sort(
        (a, b) =>
          new Date(b.updated_at).getTime() - new Date(a.updated_at).getTime(),
      ),
    [singleItems],
  )

  const multiGrid = useMemo(
    () =>
      [...multiItems].sort(
        (a, b) =>
          new Date(b.created_at).getTime() - new Date(a.created_at).getTime(),
      ),
    [multiItems],
  )

  const normalizedSearch = searchQuery.trim().toLowerCase()
  const filteredSingleGrid = useMemo(() => {
    if (!normalizedSearch) return singleGrid
    return singleGrid.filter((item) => {
      const source = [item.name, item.description, item.original_filename].filter(Boolean).join(' ').toLowerCase()
      return source.includes(normalizedSearch)
    })
  }, [singleGrid, normalizedSearch])
  const filteredMultiGrid = useMemo(() => {
    if (!normalizedSearch) return multiGrid
    return multiGrid.filter((item) => item.name.toLowerCase().includes(normalizedSearch))
  }, [multiGrid, normalizedSearch])

  const generationAssets = generationMode === 'single-camera' ? singleGrid : multiGrid
  const selectedGenerationAsset =
    generationMode === 'single-camera'
      ? singleGrid.find((item) => item.id === generationAssetId) ?? null
      : multiGrid.find((item) => item.id === generationAssetId) ?? null

  const generationLoading = generationMode === 'single-camera' ? singleLoading : multiLoading

  useEffect(() => {
    if (generationLoading) return
    const rememberedId = generationMode === 'single-camera' ? lastSingleAssetIdRef.current : lastMultiAssetIdRef.current
    setGenerationAssetId((current) => {
      if (generationAssets.some((item) => item.id === current)) return current
      if (rememberedId && generationAssets.some((item) => item.id === rememberedId)) return rememberedId
      return generationAssets[0]?.id ?? ''
    })
  }, [generationAssets, generationLoading, generationMode])

  useEffect(() => {
    if (!generationAssetId) return
    if (generationMode === 'single-camera' && singleGrid.some((item) => item.id === generationAssetId)) {
      lastSingleAssetIdRef.current = generationAssetId
    } else if (generationMode === 'multi-camera' && multiGrid.some((item) => item.id === generationAssetId)) {
      lastMultiAssetIdRef.current = generationAssetId
    }
  }, [generationAssetId, generationMode, multiGrid, singleGrid])

  useEffect(() => {
    if (generationGenerating) return
    const cacheKey = buildGenerationResultCacheKey(generationMode, generationAssetId, generationAudioId)
    const cached = cacheKey ? generationResultsByKey[cacheKey] : undefined
    if (cached?.videoUrl) {
      setGenerationGeneratedVideoUrl(cached.videoUrl)
      setGenerationGeneratedDuration(cached.duration)
      setGenerationPreviewReady(true)
    } else {
      setGenerationGeneratedVideoUrl('')
      setGenerationGeneratedDuration(null)
      setGenerationPreviewReady(Boolean(selectedGenerationAsset && generationAudioId))
    }
  }, [generationAssetId, generationAudioId, generationGenerating, generationMode, generationResultsByKey, selectedGenerationAsset])

  useEffect(() => {
    try {
      const payload: PersistedGenerationWorkbench = {
        mode: generationMode,
        assetId: generationAssetId,
        singleAssetId: lastSingleAssetIdRef.current,
        multiAssetId: lastMultiAssetIdRef.current,
        cutTempo: generationCutTempo,
        enableGfpgan: generationEnableGfpgan,
        enableMotion: generationEnableMotion,
        randomTrim: generationRandomTrim,
        pingpongLoop: generationPingpongLoop,
        batchSize: generationBatchSize,
        pasteMethod: generationPasteMethod,
        audioId: generationAudioId,
        audioName: generationAudioName,
        audioPreviewUrl: generationAudioPreviewUrl,
        audioDuration: generationAudioDuration,
        audioConvertedByServer: generationAudioConvertedByServer,
        taskId: generationTaskId,
        resultsByKey: generationResultsByKey,
      }
      window.sessionStorage.setItem(getDigitalHumanWorkbenchStorageKey(), JSON.stringify(payload))
    } catch {
      // Ignore storage quota or privacy-mode errors.
    }
  }, [
    generationAssetId,
    generationAudioConvertedByServer,
    generationAudioDuration,
    generationAudioId,
    generationAudioName,
    generationAudioPreviewUrl,
    generationBatchSize,
    generationCutTempo,
    generationEnableGfpgan,
    generationEnableMotion,
    generationMode,
    generationPasteMethod,
    generationPingpongLoop,
    generationRandomTrim,
    generationResultsByKey,
    generationTaskId,
  ])

  useTaskPolling<{
    video_url: string
    duration?: number | null
    project_video_path?: string | null
  }>({
    taskId: generationTaskId,
    intervalMs: 1500,
    onTask: async (task) => {
        if (task.status === 'pending' || task.status === 'running') return

        setGenerationTaskId('')
        setGenerationGenerating(false)

        if (task.status === 'completed' && task.result?.video_url) {
          const duration = Number(task.result.duration)
          const resolvedUrl = resolveGeneratedVideoUrl(task.result.video_url)
          const resolvedDuration = Number.isFinite(duration) && duration > 0 ? duration : null
          const cacheKey = buildGenerationResultCacheKey(generationMode, generationAssetId, generationAudioId)
          if (cacheKey) {
            setGenerationResultsByKey((prev) => ({
              ...prev,
              [cacheKey]: { videoUrl: resolvedUrl, duration: resolvedDuration },
            }))
          }
          setGenerationGeneratedVideoUrl(resolvedUrl)
          setGenerationGeneratedDuration(resolvedDuration)
          setGenerationPreviewReady(true)
          showSuccess('数字人口播生成完成')
          return
        }

        showError(task.error || '数字人口播生成失败')
    },
    onNoticeablePollError: (error) => {
      showError(`数字人口播任务状态查询失败，正在重试中${formatTaskPollErrorDetail(error)}`)
    },
  })

  async function loadSingleItems() {
    setSingleLoading(true)
    try {
      setSingleItems(await listDigitalHumans())
    } catch (error) {
      showError(error instanceof Error ? error.message : '加载单镜头数字人失败')
    } finally {
      setSingleLoading(false)
    }
  }

  async function loadMultiItems() {
    setMultiLoading(true)
    try {
      setMultiItems(await listVideoGroups())
    } catch (error) {
      showError(error instanceof Error ? error.message : '加载多镜头数字人失败')
    } finally {
      setMultiLoading(false)
    }
  }

  async function handleStartGenerationPreview() {
    if (!selectedGenerationAsset) {
      showError('请先选择一个数字分身')
      return
    }
    if (!generationAudioId) {
      showError(generationAudioUploading ? '驱动音频正在上传，请稍候' : '请先上传驱动音频')
      return
    }
    if (
      generationMode === 'multi-camera' &&
      generationAudioDuration !== null &&
      Number.isFinite(generationAudioDuration) &&
      generationAudioDuration < MIN_MULTI_CAMERA_AUDIO_DURATION_SECONDS
    ) {
      showError(`多镜头模式需要驱动音频不少于 20 秒（当前约 ${generationAudioDuration.toFixed(1)} 秒），请更换更长音频或切换单镜头模式`)
      return
    }
    if (generationGenerating || generationAudioUploading) return

    setGenerationGenerating(true)
    setGenerationGeneratedVideoUrl('')
    setGenerationGeneratedDuration(null)
    setGenerationPreviewReady(false)
    try {
      const task = await generateMetahumanUploadTask({
        audioId: generationAudioId,
        mode: generationMode === 'multi-camera' ? 'multi' : 'single',
        digital_human_id: generationMode === 'single-camera' ? selectedGenerationAsset.id : undefined,
        video_group_name: generationMode === 'multi-camera' ? selectedGenerationAsset.name : undefined,
        cut_tempo: generationCutTempo,
        enable_gfpgan: generationEnableGfpgan,
        enable_motion: generationEnableMotion,
        random_trim: generationRandomTrim,
        pingpong_loop: generationPingpongLoop,
        batch_size: generationBatchSize,
        paste_method: generationPasteMethod,
      })
      setGenerationTaskId(task.task_id)
      showInfo('已开始生成数字人口播')
    } catch (error) {
      setGenerationGenerating(false)
      showError(error instanceof Error ? error.message : '数字人口播生成任务创建失败')
    }
  }

  async function handleGenerationAudioFile(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0]
    event.target.value = ''
    if (!file) return
    const validation = validateAudioUploadFile(file, UPLOAD_LIMIT_BYTES.metahumanDriverAudio)
    if (validation) {
      showError(validation)
      return
    }
    const needsServerConversion = localAudioPreviewMode(file) === 'server-conversion'
    if (needsServerConversion) showInfo(SERVER_CONVERSION_PREVIEW_MESSAGE)
    const uploadSeq = generationAudioUploadSeqRef.current + 1
    generationAudioUploadSeqRef.current = uploadSeq

    setGenerationAudioId('')
    setGenerationAudioName(file.name)
    setGenerationAudioPreviewUrl('')
    setGenerationAudioDuration(null)
    setGenerationAudioConvertedByServer(needsServerConversion)
    setGenerationAudioUploading(true)
    setGenerationAudioUploadModalOpen(true)
    setGenerationAudioUploadProgress(createInitialUploadProgressFromSize(file.size))
    setGenerationPreviewReady(false)
    setGenerationGeneratedVideoUrl('')
    setGenerationGeneratedDuration(null)

    try {
      assertFileWithinLimit(file, UPLOAD_LIMIT_BYTES.metahumanDriverAudio, '驱动音频')
      const duration = await probeAudioFileDuration(file)
      if (generationAudioUploadSeqRef.current !== uploadSeq) return
      if (duration !== null && duration > MAX_DRIVER_AUDIO_DURATION_SECONDS + 0.5) {
        throw new Error(`驱动音频不能超过 ${formatDuration(MAX_DRIVER_AUDIO_DURATION_SECONDS)}，当前约 ${formatDuration(duration)}`)
      }

      const uploaded = await uploadMetahumanDriverAudio(file, {
        onUploadProgress: (progress) => {
          if (generationAudioUploadSeqRef.current !== uploadSeq) return
          setGenerationAudioUploadProgress(toUploadProgressView(progress))
        },
      })
      if (generationAudioUploadSeqRef.current !== uploadSeq) return

      setGenerationAudioId(uploaded.audio_id)
      setGenerationAudioName(uploaded.filename || file.name)
      setGenerationAudioPreviewUrl(resolveDriverAudioUrl(uploaded.audio_url))
      setGenerationAudioDuration(Number.isFinite(uploaded.duration) ? uploaded.duration : duration)
      setGenerationPreviewReady(Boolean(selectedGenerationAsset))
      showSuccess('驱动音频已上传，可直接预览')
    } catch (error) {
      if (generationAudioUploadSeqRef.current !== uploadSeq) return
      setGenerationAudioId('')
      setGenerationAudioName('')
      setGenerationAudioPreviewUrl('')
      setGenerationAudioDuration(null)
      setGenerationAudioConvertedByServer(false)
      showError(error instanceof Error ? error.message : '驱动音频上传失败')
    } finally {
      if (generationAudioUploadSeqRef.current === uploadSeq) {
        setGenerationAudioUploading(false)
        setGenerationAudioUploadModalOpen(false)
        setGenerationAudioUploadProgress(null)
      }
    }
  }

  function clearGenerationAudio() {
    generationAudioUploadSeqRef.current += 1
    setGenerationAudioId('')
    setGenerationAudioName('')
    setGenerationAudioPreviewUrl('')
    setGenerationAudioDuration(null)
    setGenerationAudioConvertedByServer(false)
    setGenerationAudioUploading(false)
    setGenerationAudioUploadModalOpen(false)
    setGenerationAudioUploadProgress(null)
    setGenerationPreviewReady(false)
    setGenerationGeneratedVideoUrl('')
    setGenerationGeneratedDuration(null)
  }

  function resetSingleUploadModal() {
    setSingleUploadOpen(false)
    setSingleUploadStep('idle')
    setSingleUploadBusy(false)
    setSingleUploadError(null)
    setSingleUploadProgress(null)
    setSinglePrepareTaskId('')
    setSinglePreparedItems([])
  }

  function closeSingleUploadModal() {
    const tempIds = singlePreparedItems.map((item) => item.temp_id)
    resetSingleUploadModal()
    if (tempIds.length > 0) {
      void discardPreparedDigitalHumans(tempIds)
    }
  }

  async function handleSingleFiles(files: FileList | File[] | null) {
    if (!files?.length) return
    const validFiles = Array.from(files).filter((file) =>
      file.type.startsWith('video/'),
    )
    if (!validFiles.length) {
      setSingleUploadError('请上传视频文件')
      return
    }

    setSingleUploadBusy(true)
    setSingleUploadError(null)
    setSingleUploadStep('processing')
    setSingleUploadProgress(createInitialUploadProgress(validFiles))

    try {
      const task = await prepareDigitalHumans(validFiles, {
        onUploadProgress: (progress) => {
          setSingleUploadProgress(toUploadProgressView(progress))
        },
      })
      setSingleUploadProgress((current) =>
        toUploadProcessingProgress(current, validFiles),
      )
      setSinglePrepareTaskId(task.task_id)
    } catch (error) {
      setSingleUploadStep('idle')
      setSingleUploadProgress(null)
      setSingleUploadError(error instanceof Error ? error.message : '上传解析失败')
    } finally {
      setSingleUploadBusy(false)
    }
  }

  async function commitSingleAssets() {
    if (!singlePreparedItems.length) {
      setSingleUploadError('请先上传视频')
      return
    }
    if (singlePreparedItems.some((item) => !item.name.trim())) {
      setSingleUploadError('数字人命名不能为空')
      return
    }

    setSingleUploadBusy(true)
    setSingleUploadError(null)

    try {
      const response = await commitDigitalHumans(
        singlePreparedItems.map((item) => ({
          temp_id: item.temp_id,
          name: item.name.trim(),
          tags: [],
        })),
      )
      setSingleItems((current) => [...response.digital_humans, ...current])
      showSuccess(`已添加 ${response.total} 个单镜头数字人`)
      resetSingleUploadModal()
    } catch (error) {
      setSingleUploadError(error instanceof Error ? error.message : '提交资产失败')
    } finally {
      setSingleUploadBusy(false)
    }
  }

  function closeMultiUploadModal(saved = false) {
    if (!saved && preparedGroup?.tempGroupId) {
      void discardPreparedVideoGroup(preparedGroup.tempGroupId)
    }
    setMultiUploadOpen(false)
    setMultiUploadStep('idle')
    setMultiUploadBusy(false)
    setMultiUploadError(null)
    setMultiUploadProgress(null)
    setMultiPrepareTaskId('')
    setPreparedGroup(null)
  }

  async function handleGroupFiles(files: FileList | File[] | null) {
    if (!files?.length) return
    const validFiles = Array.from(files).filter((file) =>
      file.type.startsWith('video/'),
    )
    if (!validFiles.length) {
      setMultiUploadError('请上传视频文件')
      return
    }

    setMultiUploadBusy(true)
    setMultiUploadError(null)
    setMultiUploadStep('processing')
    setMultiUploadProgress(createInitialUploadProgress(validFiles))

    try {
      const task = await prepareVideoGroup(validFiles, {
        onUploadProgress: (progress) => {
          setMultiUploadProgress(toUploadProgressView(progress))
        },
      })
      setMultiUploadProgress((current) =>
        toUploadProcessingProgress(current, validFiles),
      )
      setMultiPrepareTaskId(task.task_id)
    } catch (error) {
      setMultiUploadStep('idle')
      setMultiUploadProgress(null)
      setMultiUploadError(error instanceof Error ? error.message : '视频组解析失败')
    } finally {
      setMultiUploadBusy(false)
    }
  }

  async function commitGroupAsset() {
    if (!preparedGroup) {
      setMultiUploadError('请先上传视频组')
      return
    }
    if (!preparedGroup.groupName.trim()) {
      setMultiUploadError('多镜头数字人命名不能为空')
      return
    }
    if (preparedGroup.videos.length < 2) {
      setMultiUploadError('多镜头资产组至少需要保留 2 个视频')
      return
    }

    setMultiUploadBusy(true)
    setMultiUploadError(null)

    try {
      const response = await commitVideoGroup({
        temp_group_id: preparedGroup.tempGroupId,
        group_name: preparedGroup.groupName.trim(),
        keep_indices: preparedGroup.videos.map((video) => video.index),
      })
      if (response.data) {
        setMultiItems((current) => [response.data!, ...current])
      }
      showSuccess('多镜头数字人资产已创建')
      closeMultiUploadModal(true)
    } catch (error) {
      setMultiUploadError(
        error instanceof Error ? error.message : '创建多镜头资产组失败',
      )
    } finally {
      setMultiUploadBusy(false)
    }
  }

  async function openSingleDetail(item: DigitalHumanItem) {
    setDetailBusy(true)
    setDetailError(null)
    try {
      const latest = await getDigitalHuman(item.id)
      setDetailItem(latest)
      setDetailName(latest.name)
      setDetailDescription(latest.description ?? '')
    } catch (error) {
      setDetailItem(item)
      setDetailName(item.name)
      setDetailDescription(item.description ?? '')
      setDetailError(error instanceof Error ? error.message : '加载详情失败')
    } finally {
      setDetailBusy(false)
    }
  }

  async function saveSingleDetail() {
    if (!detailItem) return
    if (!detailName.trim()) {
      setDetailError('名称不能为空')
      return
    }

    setDetailBusy(true)
    setDetailError(null)
    try {
      const response = await updateDigitalHuman(detailItem.id, {
        name: detailName.trim(),
        description: detailDescription.trim(),
      })
      if (response.data) {
        setSingleItems((current) =>
          current.map((item) =>
            item.id === response.data!.id ? response.data! : item,
          ),
        )
      }
      showSuccess('数字人信息已更新')
      setDetailItem(null)
    } catch (error) {
      setDetailError(error instanceof Error ? error.message : '保存失败')
    } finally {
      setDetailBusy(false)
    }
  }

  async function openGroupDetail(item: VideoGroupItem) {
    setGroupDetailBusy(true)
    setGroupDetailError(null)
    try {
      const latest = (await getVideoGroup(item.name)) ?? item
      setGroupDetail(latest)
      setGroupDetailName(latest.name)
    } catch (error) {
      setGroupDetail(item)
      setGroupDetailName(item.name)
      setGroupDetailError(error instanceof Error ? error.message : '加载镜头组详情失败')
    } finally {
      setGroupDetailBusy(false)
    }
  }

  async function saveGroupDetail() {
    if (!groupDetail) return
    if (!groupDetailName.trim()) {
      setGroupDetailError('多镜头数字人命名不能为空')
      return
    }

    setGroupDetailBusy(true)
    setGroupDetailError(null)
    try {
      const response = await updateVideoGroup(groupDetail.name, {
        name: groupDetailName.trim(),
      })
      if (!response.data) {
        throw new Error(response.message || '保存失败')
      }
      setMultiItems((current) =>
        current.map((item) =>
          item.name === groupDetail.name ? response.data! : item,
        ),
      )
      setGroupDetail(response.data)
      setGroupDetailName(response.data.name)
      showSuccess(response.message || '多镜头数字人信息已更新')
      setGroupDetail(null)
      setGroupDetailError(null)
      setGroupDetailName('')
    } catch (error) {
      setGroupDetailError(error instanceof Error ? error.message : '保存失败')
    } finally {
      setGroupDetailBusy(false)
    }
  }

  async function confirmDeleteSingle() {
    if (!deleteSingleTarget) return
    setDeleteSingleBusy(true)
    try {
      await deleteDigitalHuman(deleteSingleTarget.id)
      setSingleItems((current) =>
        current.filter((item) => item.id !== deleteSingleTarget.id),
      )
      showSuccess('数字人已删除')
      setDeleteSingleTarget(null)
      if (detailItem?.id === deleteSingleTarget.id) {
        setDetailItem(null)
      }
    } catch (error) {
      showError(error instanceof Error ? error.message : '删除失败')
    } finally {
      setDeleteSingleBusy(false)
    }
  }

  async function confirmClearSingle() {
    setClearSingleBusy(true)
    try {
      await clearDigitalHumans()
      setSingleItems([])
      setDetailItem(null)
      setDeleteSingleTarget(null)
      setClearSingleOpen(false)
      showSuccess('单镜头数字人已全部清空')
    } catch (error) {
      showError(error instanceof Error ? error.message : '全部清空失败')
    } finally {
      setClearSingleBusy(false)
    }
  }

  async function confirmDeleteGroup() {
    if (!deleteGroupTarget) return
    setDeleteGroupBusy(true)
    try {
      await deleteVideoGroup(deleteGroupTarget.name)
      setMultiItems((current) =>
        current.filter((item) => item.name !== deleteGroupTarget.name),
      )
      showSuccess('多镜头资产组已删除')
      setDeleteGroupTarget(null)
      if (groupDetail?.name === deleteGroupTarget.name) {
        setGroupDetail(null)
      }
    } catch (error) {
      showError(error instanceof Error ? error.message : '删除失败')
    } finally {
      setDeleteGroupBusy(false)
    }
  }

  async function confirmClearGroup() {
    setClearGroupBusy(true)
    try {
      await clearVideoGroups()
      setMultiItems([])
      setGroupDetail(null)
      setGroupDetailError(null)
      setGroupDetailName('')
      setDeleteGroupTarget(null)
      setClearGroupOpen(false)
      showSuccess('多镜头数字人已全部清空')
    } catch (error) {
      showError(error instanceof Error ? error.message : '全部清空失败')
    } finally {
      setClearGroupBusy(false)
    }
  }

  const uploadModalBusy =
    singleUploadBusy ||
    Boolean(singlePrepareTaskId) ||
    multiUploadBusy ||
    Boolean(multiPrepareTaskId) ||
    generationAudioUploading

  const layoutBusy =
    detailBusy ||
    groupDetailBusy ||
    generationGenerating ||
    Boolean(generationTaskId) ||
    deleteSingleBusy ||
    clearSingleBusy ||
    deleteGroupBusy ||
    clearGroupBusy

  const layoutBusyDetail =
    generationGenerating || generationTaskId
      ? '正在使用驱动音频生成数字人口播，请稍候...'
      : detailBusy || groupDetailBusy
        ? '正在保存数字分身信息，请稍候...'
        : deleteSingleBusy || clearSingleBusy || deleteGroupBusy || clearGroupBusy
          ? '正在处理删除或清空操作，请稍候...'
          : '正在处理中，请稍候...'

  useEffect(() => {
    const handleWorkflowReturnRequest = (event: Event) => {
      if (!workflowReturnTo) return
      event.preventDefault()
      if (layoutBusy || uploadModalBusy) return
      navigate(workflowReturnTo)
    }
    window.addEventListener('workflow-return-request', handleWorkflowReturnRequest)
    return () => window.removeEventListener('workflow-return-request', handleWorkflowReturnRequest)
  }, [layoutBusy, navigate, uploadModalBusy, workflowReturnTo])

  return (
    <ControlCenterLayout
      title="数字分身中心"
      subtitle="数字人生成、单镜头与多镜头资产管理"
      menuTitle="数字分身"
      navItems={navItems}
      activeKey={section}
      onBack={() => navigate(workflowReturnTo || '/')}
      onSelect={(key) => {
        updateSectionSearchParams(key as SectionKey)
      }}
      busy={layoutBusy}
      busyTitle="处理中"
      busyDetail={layoutBusyDetail}
      busyFullScreen
      showHeader={false}
    >
      <div className="flex h-full min-h-0 flex-col">
        {section === 'generate' ? (
          <GenerationWorkbench
            mode={generationMode}
            onModeChange={(value) => {
              setGenerationMode(value)
            }}
            singleItems={singleGrid}
            multiItems={multiGrid}
            selectedId={generationAssetId}
            onSelectedIdChange={(value) => {
              setGenerationAssetId(value)
            }}
            cutTempo={generationCutTempo}
            onCutTempoChange={setGenerationCutTempo}
            enableGfpgan={generationEnableGfpgan}
            onEnableGfpganChange={setGenerationEnableGfpgan}
            enableMotion={generationEnableMotion}
            onEnableMotionChange={setGenerationEnableMotion}
            randomTrim={generationRandomTrim}
            onRandomTrimChange={setGenerationRandomTrim}
            pingpongLoop={generationPingpongLoop}
            onPingpongLoopChange={setGenerationPingpongLoop}
            batchSize={generationBatchSize}
            onBatchSizeChange={setGenerationBatchSize}
            pasteMethod={generationPasteMethod}
            onPasteMethodChange={setGenerationPasteMethod}
            audioName={generationAudioName}
            audioPreviewUrl={generationAudioPreviewUrl}
            audioDuration={generationAudioDuration}
            audioConvertedByServer={generationAudioConvertedByServer}
            audioUploading={generationAudioUploading}
            onAudioFile={handleGenerationAudioFile}
            onClearAudio={clearGenerationAudio}
            generating={generationGenerating}
            generatedVideoUrl={generationGeneratedVideoUrl}
            generatedDuration={generationGeneratedDuration}
            selectedAsset={selectedGenerationAsset}
            previewReady={generationPreviewReady}
            onStart={handleStartGenerationPreview}
            onOpenSingleUpload={() => setSingleUploadOpen(true)}
            onOpenMultiUpload={() => setMultiUploadOpen(true)}
          />
        ) : (
          <div className="animate-fade-in flex h-full min-h-0 flex-col overflow-hidden">
            <div className="mb-5 flex shrink-0 items-center justify-between gap-5 border-b border-slate-100 pb-4">
              <div className="min-w-0">
                <h3 className="flex items-center text-xl font-extrabold tracking-tight text-slate-800">
                  <i className={`fa-solid ${section === 'single-camera' ? 'fa-user' : 'fa-layer-group'} mr-2.5 text-violet-600`}></i>
                  {section === 'single-camera' ? '单镜头分身' : '多镜头分身'}
                </h3>
                <p className="ml-7 mt-1.5 text-xs font-medium leading-relaxed text-slate-500">
                  {section === 'single-camera'
                    ? '管理单一镜头数字人素材，适合稳定口播与常规出镜内容'
                    : '管理多机位数字人素材，适合运镜叙事与多镜头切换内容'}
                </p>
              </div>
              <div className="flex shrink-0 items-center gap-3">
                <div className="relative">
                  <Search size={16} className="absolute left-3 top-1/2 -translate-y-1/2 text-slate-400" />
                  <input
                    type="text"
                    value={searchQuery}
                    onChange={(event) => setSearchQuery(event.target.value)}
                    placeholder="搜索数字分身..."
                    className="h-9 w-64 rounded-lg border border-slate-200 bg-white pl-9 pr-3 text-sm font-medium text-slate-800 outline-none transition focus:border-violet-400 focus:ring-2 focus:ring-violet-100 placeholder-slate-400"
                  />
                </div>
                {section === 'single-camera' && singleGrid.length > 0 ? (
                  <button
                    type="button"
                    onClick={() => setClearSingleOpen(true)}
                    disabled={singleLoading || clearSingleBusy}
                    className="inline-flex h-9 items-center gap-1.5 rounded-lg border border-rose-100 bg-rose-50 px-3 text-xs font-bold text-rose-500 transition hover:border-rose-200 hover:bg-rose-100 disabled:cursor-not-allowed disabled:opacity-50"
                  >
                    <i className="fa-regular fa-trash-can text-[11px]"></i>
                    清空
                  </button>
                ) : null}
                {section === 'multi-camera' && multiGrid.length > 0 ? (
                  <button
                    type="button"
                    onClick={() => setClearGroupOpen(true)}
                    disabled={multiLoading || clearGroupBusy}
                    className="inline-flex h-9 items-center gap-1.5 rounded-lg border border-rose-100 bg-rose-50 px-3 text-xs font-bold text-rose-500 transition hover:border-rose-200 hover:bg-rose-100 disabled:cursor-not-allowed disabled:opacity-50"
                  >
                    <i className="fa-regular fa-trash-can text-[11px]"></i>
                    清空
                  </button>
                ) : null}
              </div>
            </div>

            <div className="min-h-0 flex-1 overflow-y-auto pr-1 custom-scrollbar">
              {section === 'single-camera' ? (
                singleLoading ? (
                  <LoadingSection text="正在加载单镜头数字人..." />
                ) : (
                  <div className="grid grid-cols-2 gap-6 pb-6 md:grid-cols-3 lg:grid-cols-4 xl:grid-cols-5">
                    <OpenAvatarCard
                      accent="purple"
                      label="添加单镜头"
                      onClick={() => setSingleUploadOpen(true)}
                    />
                    {filteredSingleGrid.map((item) => (
                      <SingleAssetCard
                        key={item.id}
                        item={item}
                        onOpen={() => void openSingleDetail(item)}
                        onDelete={() => setDeleteSingleTarget(item)}
                      />
                    ))}
                    {!filteredSingleGrid.length && normalizedSearch ? (
                      <div className="col-span-full py-10 text-center text-sm text-slate-400">
                        没有匹配的数字分身
                      </div>
                    ) : null}
                  </div>
                )
              ) : multiLoading ? (
                <LoadingSection text="正在加载多镜头数字人..." />
              ) : (
                <div className="grid gap-3 pb-6 xl:grid-cols-2">
                  <OpenMultiGroupRow onClick={() => setMultiUploadOpen(true)} />
                  {filteredMultiGrid.map((item) => (
                    <MultiAssetCard
                      key={item.id}
                      item={item}
                      onOpen={() => void openGroupDetail(item)}
                      onDelete={() => setDeleteGroupTarget(item)}
                    />
                  ))}
                  {!filteredMultiGrid.length && normalizedSearch ? (
                    <div className="py-10 text-center text-sm text-slate-400">
                      没有匹配的多镜头资产
                    </div>
                  ) : null}
                </div>
              )}
            </div>
          </div>
        )}
      </div>

      {singleUploadOpen ? (
        <SingleUploadModal
          step={singleUploadStep}
          busy={singleUploadBusy}
          error={singleUploadError}
          uploadProgress={singleUploadProgress}
          items={singlePreparedItems}
          onClose={closeSingleUploadModal}
          onFiles={handleSingleFiles}
          onUpdateItem={(tempId, patch) =>
            setSinglePreparedItems((current) =>
              current.map((item) =>
                item.temp_id === tempId ? { ...item, ...patch } : item,
              ),
            )
          }
          onRemoveItem={(tempId) => {
            void discardPreparedDigitalHumans([tempId])
            setSinglePreparedItems((current) => {
              const next = current.filter((item) => item.temp_id !== tempId)
              if (next.length === 0) {
                setSingleUploadStep('idle')
                setSingleUploadError(null)
              }
              return next
            })
          }}
          onConfirm={() => void commitSingleAssets()}
        />
      ) : null}

      {multiUploadOpen ? (
        <MultiUploadModal
          step={multiUploadStep}
          busy={multiUploadBusy}
          error={multiUploadError}
          uploadProgress={multiUploadProgress}
          asset={preparedGroup}
          onClose={() => closeMultiUploadModal()}
          onFiles={handleGroupFiles}
          onGroupName={(value) =>
            setPreparedGroup((current) =>
              current ? { ...current, groupName: value } : current,
            )
          }
          onRemoveVideo={(index) =>
            setPreparedGroup((current) => {
              if (!current) return current
              const nextVideos = current.videos.filter((video) => video.index !== index)
              if (nextVideos.length === 0) {
                void discardPreparedVideoGroup(current.tempGroupId)
                setMultiUploadStep('idle')
                setMultiUploadError(null)
                return null
              }
              return {
                ...current,
                videos: nextVideos,
              }
            })
          }
          onConfirm={() => void commitGroupAsset()}
        />
      ) : null}

      {generationAudioUploading && generationAudioUploadModalOpen ? (
        <AudioUploadProgressModal
          progress={generationAudioUploadProgress}
          onClose={() => setGenerationAudioUploadModalOpen(false)}
        />
      ) : null}

      {detailItem ? (
        <SingleDetailModal
          item={detailItem}
          name={detailName}
          description={detailDescription}
          busy={detailBusy}
          error={detailError}
          onClose={() => setDetailItem(null)}
          onSave={() => void saveSingleDetail()}
          onDelete={() => setDeleteSingleTarget(detailItem)}
          onName={setDetailName}
          onDescription={setDetailDescription}
        />
      ) : null}

      {groupDetail ? (
        <GroupDetailModal
          item={groupDetail}
          name={groupDetailName}
          busy={groupDetailBusy}
          error={groupDetailError}
          onClose={() => {
            setGroupDetail(null)
            setGroupDetailError(null)
            setGroupDetailName('')
          }}
          onSave={() => void saveGroupDetail()}
          onNameChange={setGroupDetailName}
        />
      ) : null}

      <ConfirmDialogB
        open={deleteSingleTarget !== null}
        title="删除数字人"
        description={deleteSingleTarget ? `确定删除数字人"${deleteSingleTarget.name}"吗？删除后将无法恢复。` : ''}
        tone="danger"
        confirmLabel="确认删除"
        onCancel={() => setDeleteSingleTarget(null)}
        onConfirm={() => confirmDeleteSingle()}
      />

      <ConfirmDialogB
        open={clearSingleOpen}
        title="全部清空单镜头数字人"
        description="确定清空当前全部单镜头数字人吗？这会同时删除数据库记录和相关视频、缩略图文件，且无法恢复。"
        tone="danger"
        confirmLabel="确认清空"
        onCancel={() => setClearSingleOpen(false)}
        onConfirm={() => confirmClearSingle()}
      />

      <ConfirmDialogB
        open={clearGroupOpen}
        title="全部清空多镜头数字人"
        description="确定清空当前全部多镜头数字人吗？这会同时删除相关配置记录、视频文件和临时上传文件，且无法恢复。"
        tone="danger"
        confirmLabel="确认清空"
        onCancel={() => setClearGroupOpen(false)}
        onConfirm={() => confirmClearGroup()}
      />

      <ConfirmDialogB
        open={deleteGroupTarget !== null}
        title="删除多镜头数字人"
        description={deleteGroupTarget ? `确定删除多镜头数字人"${deleteGroupTarget.name}"吗？组内镜头文件会一并删除。` : ''}
        tone="danger"
        confirmLabel="确认删除"
        onCancel={() => setDeleteGroupTarget(null)}
        onConfirm={() => confirmDeleteGroup()}
      />
    </ControlCenterLayout>
  )
}

function GenerationWorkbench({
  mode,
  onModeChange,
  singleItems,
  multiItems,
  selectedId,
  onSelectedIdChange,
  cutTempo,
  onCutTempoChange,
  enableGfpgan,
  onEnableGfpganChange,
  enableMotion,
  onEnableMotionChange,
  randomTrim,
  onRandomTrimChange,
  pingpongLoop,
  onPingpongLoopChange,
  batchSize,
  onBatchSizeChange,
  pasteMethod,
  onPasteMethodChange,
  audioName,
  audioPreviewUrl,
  audioDuration,
  audioConvertedByServer,
  audioUploading,
  onAudioFile,
  onClearAudio,
  generating,
  generatedVideoUrl,
  generatedDuration,
  selectedAsset,
  previewReady,
  onStart,
  onOpenSingleUpload,
  onOpenMultiUpload,
}: {
  mode: GenerationMode
  onModeChange: (value: GenerationMode) => void
  singleItems: DigitalHumanItem[]
  multiItems: VideoGroupItem[]
  selectedId: string
  onSelectedIdChange: (value: string) => void
  cutTempo: GenerationCutTempo
  onCutTempoChange: (value: GenerationCutTempo) => void
  enableGfpgan: boolean
  onEnableGfpganChange: (value: boolean) => void
  enableMotion: boolean
  onEnableMotionChange: (value: boolean) => void
  randomTrim: boolean
  onRandomTrimChange: (value: boolean) => void
  pingpongLoop: boolean
  onPingpongLoopChange: (value: boolean) => void
  batchSize: number
  onBatchSizeChange: (value: number) => void
  pasteMethod: GenerationPasteMethod
  onPasteMethodChange: (value: GenerationPasteMethod) => void
  audioName: string
  audioPreviewUrl: string
  audioDuration: number | null
  audioConvertedByServer: boolean
  audioUploading: boolean
  onAudioFile: (event: ChangeEvent<HTMLInputElement>) => void
  onClearAudio: () => void
  generating: boolean
  generatedVideoUrl: string
  generatedDuration: number | null
  selectedAsset: DigitalHumanItem | VideoGroupItem | null
  previewReady: boolean
  onStart: () => void
  onOpenSingleUpload: () => void
  onOpenMultiUpload: () => void
}) {
  const assets = mode === 'single-camera' ? singleItems : multiItems
  const assetName = selectedAsset?.name || '未选择数字分身'
  const selectedSingle = mode === 'single-camera' ? (selectedAsset as DigitalHumanItem | null) : null
  const selectedGroup = mode === 'multi-camera' ? (selectedAsset as VideoGroupItem | null) : null
  const selectedGroupPreviewVideos = selectedGroup?.videos.slice(0, 5) ?? []
  const [assetPickerOpen, setAssetPickerOpen] = useState(false)
  const quickPickGridRef = useRef<HTMLDivElement | null>(null)
  const [quickPickColumns, setQuickPickColumns] = useState(8)
  const quickPickCardWidth = mode === 'single-camera' ? 88 : 124
  const quickPickGap = mode === 'single-camera' ? 12 : 12
  const maxQuickPickSlots = Math.max(2, quickPickColumns * 2)
  const hasHiddenQuickPickAssets = assets.length > maxQuickPickSlots
  const quickPickAssets = hasHiddenQuickPickAssets
    ? assets.slice(0, Math.max(1, maxQuickPickSlots - 1))
    : assets

  useEffect(() => {
    const node = quickPickGridRef.current
    if (!node) return

    const updateColumns = () => {
      const style = window.getComputedStyle(node)
      const paddingX = Number.parseFloat(style.paddingLeft || '0') + Number.parseFloat(style.paddingRight || '0')
      const innerWidth = Math.max(0, node.clientWidth - paddingX)
      const nextColumns = Math.max(1, Math.floor((innerWidth + quickPickGap) / (quickPickCardWidth + quickPickGap)))
      setQuickPickColumns(nextColumns)
    }

    updateColumns()
    if (typeof ResizeObserver === 'undefined') {
      window.addEventListener('resize', updateColumns)
      return () => window.removeEventListener('resize', updateColumns)
    }

    const observer = new ResizeObserver(updateColumns)
    observer.observe(node)
    return () => observer.disconnect()
  }, [assets.length, quickPickCardWidth, quickPickGap])

  return (
    <div className="animate-fade-in flex h-full min-h-0 flex-col overflow-hidden">
      <div className="mb-5 flex shrink-0 items-center justify-between gap-5 border-b border-slate-100 pb-4">
        <div className="min-w-0">
          <h3 className="flex items-center text-xl font-extrabold tracking-tight text-slate-800">
            <i className="fa-solid fa-wand-magic-sparkles mr-2.5 text-violet-600"></i>
            数字人生成
          </h3>
          <p className="ml-7 mt-1.5 text-xs font-medium leading-relaxed text-slate-500">
            独立生成数字人口播素材 · 单镜头 / 多镜头数字分身 · 支持驱动音频、参数配置与画面预览
          </p>
        </div>
        <div className="flex shrink-0 items-center rounded-xl bg-slate-100 p-1">
          <button
            type="button"
            onClick={() => onModeChange('single-camera')}
            className={`rounded-lg px-4 py-2 text-left text-xs font-black transition ${
              mode === 'single-camera'
                ? 'bg-white text-violet-700 shadow'
                : 'text-slate-500 hover:bg-white/60 hover:text-slate-700'
            }`}
          >
            单镜头模式
          </button>
          <button
            type="button"
            onClick={() => onModeChange('multi-camera')}
            className={`rounded-lg px-4 py-2 text-left text-xs font-black transition ${
              mode === 'multi-camera'
                ? 'bg-white text-pink-600 shadow'
                : 'text-slate-500 hover:bg-white/60 hover:text-slate-700'
            }`}
          >
            多镜头模式
          </button>
        </div>
      </div>

      <div className="grid min-h-0 flex-1 gap-5 xl:grid-cols-[minmax(0,1fr)_360px]">
        <div className="grid min-h-0 min-w-0 content-start gap-4">
          <section className="flex min-h-0 flex-col overflow-hidden rounded-2xl border border-slate-200 bg-slate-50/45">
            <div className="flex shrink-0 items-center justify-between gap-4 border-b border-slate-200/80 bg-white/70 px-4 py-3">
              <div className="min-w-0">
                <h4 className="text-sm font-black text-slate-900">
                  {mode === 'single-camera' ? '选择出镜数字人' : '选择多镜头数字人'}
                </h4>
                <p className="mt-1 text-xs text-slate-500">
                  {mode === 'single-camera'
                    ? '从数字分身中心选择一个可用的单镜头数字人'
                    : '选择一组多机位资产，用于自动切镜生成口播'}
                </p>
              </div>
              <div className="flex shrink-0 items-center gap-2">
                <span className="rounded-full border border-purple-100 bg-white px-2.5 py-1 text-[11px] font-bold text-purple-600">
                  共 {assets.length} 个
                </span>
                {assets.length ? (
                  <button
                    type="button"
                    onClick={() => setAssetPickerOpen(true)}
                    className="rounded-lg border border-slate-200 bg-white px-3 py-2 text-xs font-bold text-slate-600 transition hover:border-purple-200 hover:bg-purple-50 hover:text-purple-700"
                  >
                    展开选择
                  </button>
                ) : null}
                <button
                  type="button"
                  onClick={mode === 'single-camera' ? onOpenSingleUpload : onOpenMultiUpload}
                  className="rounded-lg border border-purple-200 bg-purple-50 px-3 py-2 text-xs font-bold text-purple-700 transition hover:bg-purple-100"
                >
                  {mode === 'single-camera' ? '添加数字人' : '新建多镜头'}
                </button>
              </div>
            </div>

            {assets.length ? (
              <div
                ref={quickPickGridRef}
                className={`grid shrink-0 content-start justify-start overflow-hidden custom-scrollbar ${
                  mode === 'single-camera' ? 'gap-3 p-3' : 'gap-4 p-4'
                }`}
                style={mode === 'single-camera'
                  ? { gridTemplateColumns: 'repeat(auto-fill, 88px)', maxHeight: 270 }
                  : { gridTemplateColumns: 'repeat(auto-fill, minmax(116px, 124px))' }}
              >
                  {quickPickAssets.map((item) => {
                    const isActive = item.id === selectedId
                    if (mode === 'multi-camera') {
                      return (
                        <MultiGroupPickerCard
                          key={item.id}
                          item={item as VideoGroupItem}
                          active={isActive}
                          onSelect={() => onSelectedIdChange(item.id)}
                        />
                      )
                    }

                    const thumbnailUrl = resolveDigitalHumanThumbnailUrl(item.id)
                    return (
                      <button
                        key={item.id}
                        type="button"
                        onClick={() => onSelectedIdChange(item.id)}
                        className={`group relative aspect-[3/4] w-full overflow-hidden rounded-[18px] border bg-white text-left shadow-[0_8px_20px_rgba(15,23,42,0.04)] transition ${
                          isActive
                            ? 'border-purple-400 ring-4 ring-purple-500/15'
                            : 'border-slate-200 hover:border-purple-200'
                        }`}
                        title={item.name}
                      >
                        <div className="absolute inset-0 bg-slate-100">
                          {thumbnailUrl ? (
                            <LazyThumb
                              src={thumbnailUrl}
                              alt={item.name}
                              className="h-full w-full object-cover object-top transition-transform duration-500 group-hover:scale-[1.025]"
                            />
                          ) : (
                            <div className="flex h-full w-full items-center justify-center text-slate-300">
                              <i className="fa-solid fa-user text-2xl"></i>
                            </div>
                          )}
                          {isActive ? (
                            <span className="absolute right-2 top-2 flex h-6 w-6 items-center justify-center rounded-full bg-purple-500 text-white shadow-lg">
                              <i className="fa-solid fa-check text-[10px]"></i>
                            </span>
                          ) : null}
                          <div className="pointer-events-none absolute inset-x-0 bottom-0 bg-gradient-to-t from-black/45 to-transparent px-2.5 pb-2 pt-8 opacity-0 transition-opacity duration-200 group-hover:opacity-100">
                            <div className="truncate text-xs font-black text-white">{item.name}</div>
                          </div>
                        </div>
                      </button>
                    )
                  })}
                  {hasHiddenQuickPickAssets ? (
                    <button
                      type="button"
                      onClick={() => setAssetPickerOpen(true)}
                      className="group aspect-[3/4] overflow-hidden rounded-[18px] border border-dashed border-purple-200 bg-purple-50/70 text-center shadow-[0_8px_20px_rgba(124,58,237,0.04)] transition hover:border-purple-300 hover:bg-purple-50"
                    >
                      <div className="flex h-full flex-col items-center justify-center px-3">
                        <span className="mb-2 flex h-10 w-10 items-center justify-center rounded-full bg-purple-500/15 text-purple-600 shadow-lg shadow-purple-500/10 transition group-hover:scale-105">
                          <i className="fa-solid fa-users text-sm"></i>
                        </span>
                        <span className="text-sm font-black text-purple-700">选择更多</span>
                      </div>
                    </button>
                  ) : null}
              </div>
            ) : (
              <div className="flex h-[270px] flex-col items-center justify-center px-3 text-center">
                <div className="text-xs font-black text-slate-800">还没有可用数字分身</div>
                <p className="mt-0.5 text-[11px] font-medium leading-relaxed text-slate-500">
                  {mode === 'single-camera'
                    ? '添加单镜头数字人后，会在这里选择。'
                    : '新建多镜头资产后，会在这里选择。'}
                </p>
              </div>
            )}
          </section>

          <section className="shrink-0 rounded-2xl border border-slate-200 bg-white/85 p-3">
            <div className="flex items-center justify-between gap-3">
              <div className="min-w-0">
                <div className="text-xs font-black text-slate-800">驱动音频</div>
                <div className="mt-0.5 truncate text-[11px] font-medium text-slate-500">
                  {audioName || '上传一段口播音频，用于驱动口型和成片时长'}
                </div>
              </div>
              <div className="flex shrink-0 items-center gap-2">
                {audioName ? (
                  <button
                    type="button"
                    onClick={onClearAudio}
                    disabled={generating || audioUploading}
                    className="rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-[11px] font-bold text-slate-500 transition hover:bg-slate-100 disabled:cursor-not-allowed disabled:opacity-50"
                  >
                    移除
                  </button>
                ) : null}
                <label className={`rounded-lg px-3 py-1.5 text-[11px] font-bold text-white transition ${
                  generating || audioUploading ? 'cursor-not-allowed bg-slate-400' : 'cursor-pointer bg-slate-900 hover:bg-slate-800'
                }`}>
                  {audioUploading ? '上传中...' : audioName ? '重新上传' : '选择音频'}
                  <input type="file" accept={REFERENCE_AUDIO_UPLOAD_ACCEPT} className="hidden" disabled={generating || audioUploading} onChange={onAudioFile} />
                </label>
              </div>
            </div>
            <div className="mt-2 text-[10px] font-medium text-slate-400">
              支持 {SUPPORTED_REFERENCE_AUDIO_FORMATS_TEXT}；AMR / 3GP 手机录音由服务器检查并转换。
            </div>
            {audioPreviewUrl ? (
              <audio controls src={audioPreviewUrl} preload="metadata" className="mt-2 h-8 w-full" />
            ) : null}
            {generatedVideoUrl ? (
              <div className="mt-2 text-[11px] font-medium text-emerald-600">
                已生成{generatedDuration ? ` · ${formatDuration(generatedDuration)}` : ''}
              </div>
            ) : audioPreviewUrl && mode === 'multi-camera' && audioDuration !== null && audioDuration > 0 && audioDuration < MIN_MULTI_CAMERA_AUDIO_DURATION_SECONDS ? (
              <div className="mt-2 text-[11px] font-medium text-amber-600">
                当前音频约 {audioDuration.toFixed(1)} 秒，多镜头混剪需不少于 20 秒，请更换更长音频或切回单镜头
              </div>
            ) : audioPreviewUrl ? (
              <div className="mt-2 text-[11px] font-medium text-emerald-600">
                {audioConvertedByServer ? '手机录音已由服务器检查并转换，可预览' : '驱动音频已上传到服务器，可预览'}{audioDuration ? ` · ${formatDuration(audioDuration)}` : ''}
              </div>
            ) : previewReady ? (
              <div className="mt-2 text-[11px] font-medium text-emerald-600">当前数字人资产与驱动音频已就绪</div>
            ) : null}
          </section>

          <section className="shrink-0 rounded-2xl border border-slate-200 bg-white/85 p-3">
            <div className="mb-3 flex items-center justify-between gap-3">
              <div>
                <h4 className="text-sm font-black text-slate-900">高级能力设置</h4>
                <p className="mt-1 text-[11px] font-medium text-slate-500">
                  {mode === 'multi-camera' ? '配置切镜节奏、融合方式与增强策略' : '配置超清人像、融合方式与生成性能'}
                </p>
              </div>
              {mode === 'multi-camera' ? (
                <span className="shrink-0 text-xs font-medium text-amber-700">多镜头音频需不少于 20 秒</span>
              ) : null}
            </div>

            {mode === 'multi-camera' ? (
              <div className="mb-3 grid grid-cols-2 gap-2 md:grid-cols-4">
                {generationCutTempoOptions.map((option) => {
                  const active = cutTempo === option.value
                  return (
                    <button
                      key={option.value}
                      type="button"
                      onClick={() => onCutTempoChange(option.value)}
                      className={`rounded-lg border px-2.5 py-2 text-left transition ${
                        active
                          ? 'border-pink-400 bg-pink-50 text-pink-700'
                          : 'border-slate-200 bg-white text-slate-600 hover:border-pink-200'
                      }`}
                    >
                      <span className="block text-xs font-black">{option.label}</span>
                      <span className={`mt-0.5 block text-[10px] font-medium leading-3 ${active ? 'text-pink-500' : 'text-slate-400'}`}>
                        {option.range}
                      </span>
                    </button>
                  )
                })}
              </div>
            ) : null}

            <div className="grid grid-cols-1 gap-2 md:grid-cols-3">
              <ToggleOptionButton label="超清人像" iconClass="fa-wand-magic-sparkles" active={enableGfpgan} onClick={() => onEnableGfpganChange(!enableGfpgan)} />
              <ToggleOptionButton label="动作衍生" iconClass="fa-person-running" active={enableMotion} onClick={() => onEnableMotionChange(!enableMotion)} />
              <InlineSelect
                label="Batch Size"
                value={String(batchSize)}
                options={generationBatchSizeOptions.map((value) => ({ value: String(value), label: String(value) }))}
                onChange={(value) => onBatchSizeChange(Number(value))}
              />
            </div>
            <div className="mt-2 grid grid-cols-1 gap-2 md:grid-cols-3">
              <ToggleOptionButton label="随机起始" iconClass="fa-shuffle" active={randomTrim} onClick={() => onRandomTrimChange(!randomTrim)} />
              <ToggleOptionButton label="正序循环" iconClass="fa-repeat" active={pingpongLoop} onClick={() => onPingpongLoopChange(!pingpongLoop)} />
              <InlineSelect
                label="贴回方式"
                value={pasteMethod}
                options={generationPasteMethodOptions}
                onChange={(value) => onPasteMethodChange(value as GenerationPasteMethod)}
              />
            </div>
          </section>
        </div>

        <aside className="flex min-h-0 flex-col overflow-hidden rounded-2xl border border-slate-200 bg-white">
          <div className="flex shrink-0 items-start justify-between gap-3 border-b border-slate-200 px-5 py-4">
            <div className="min-w-0">
              <div className="text-sm font-black text-slate-900">结果预览</div>
              <p className="mt-1 truncate text-xs font-medium text-slate-500">{assetName}</p>
            </div>
            <div className="flex shrink-0 items-center gap-2">
              {generatedVideoUrl ? (
                <a
                  href={generatedVideoUrl}
                  download={`digital_human_${(assetName || mode).replace(/[\\/:*?"<>|\s]+/g, '_')}.mp4`}
                  className="inline-flex h-7 items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-2.5 text-[11px] font-bold text-slate-600 transition hover:border-purple-200 hover:bg-purple-50 hover:text-purple-700"
                >
                  <i className="fa-solid fa-download text-[10px]"></i>
                  下载
                </a>
              ) : null}
              <span className="rounded-full bg-purple-50 px-2.5 py-1 text-[11px] font-black text-purple-600">
                {mode === 'single-camera' ? '单镜头' : '多镜头'}
              </span>
            </div>
          </div>
          <div className="flex min-h-0 flex-1 flex-col gap-4 p-5">
            <div className="flex min-h-0 flex-1 items-center justify-center rounded-2xl bg-zinc-950 p-4">
              <div className="flex aspect-[9/16] h-full max-h-[520px] w-auto max-w-full items-center justify-center overflow-hidden rounded-xl bg-black">
                {generatedVideoUrl ? (
                  <video controls src={generatedVideoUrl} preload="metadata" className="h-full w-full bg-black object-contain" />
                ) : selectedSingle ? (
                  <LazyThumb src={resolveDigitalHumanThumbnailUrl(selectedSingle.id)} alt={selectedSingle.name} className="h-full w-full object-cover opacity-90" />
                ) : selectedGroupPreviewVideos.length > 0 ? (
                  <div className="grid h-full w-full grid-cols-2 gap-1 bg-zinc-900 p-1">
                    {selectedGroupPreviewVideos.map((video, index) => {
                      const preview = resolveVideoGroupThumbnailUrl(video.thumbnail_url)
                      return (
                        <div key={`${video.filename}_${index}_generation_preview`} className="relative overflow-hidden rounded-lg bg-zinc-800">
                          {preview ? <LazyThumb src={preview} alt={video.filename} className="h-full w-full object-cover" /> : null}
                          <span className="absolute bottom-1 left-1 rounded bg-black/65 px-1.5 py-0.5 text-[9px] font-bold text-white">机位 {String.fromCharCode(65 + index)}</span>
                        </div>
                      )
                    })}
                  </div>
                ) : (
                  <div className="px-6 text-center text-sm font-medium text-zinc-400">选择数字人后在这里预览</div>
                )}
              </div>
            </div>

            <button
              type="button"
              onClick={onStart}
              disabled={generating || audioUploading}
              className="mt-auto flex h-12 items-center justify-center gap-2 rounded-xl bg-gradient-to-r from-purple-500 to-fuchsia-500 text-sm font-black text-white shadow-lg shadow-purple-500/20 transition hover:from-purple-600 hover:to-fuchsia-600 disabled:cursor-not-allowed disabled:opacity-70"
            >
              <i className={`fa-solid ${generating || audioUploading ? 'fa-spinner fa-spin' : 'fa-video'}`}></i>
              {audioUploading ? '音频上传中...' : generating ? '生成中...' : '生成口播'}
            </button>
          </div>
        </aside>
      </div>

      {assetPickerOpen ? (
        <ModalShell
          title={mode === 'single-camera' ? '选择出镜数字人' : '选择多镜头数字人'}
          iconClass={mode === 'single-camera' ? 'fa-user' : 'fa-layer-group'}
          accent="purple"
          size="wide"
          onClose={() => setAssetPickerOpen(false)}
        >
          <div className="max-h-[68vh] overflow-y-auto custom-scrollbar pr-1">
            <div className="grid grid-cols-2 gap-4 md:grid-cols-3 lg:grid-cols-4">
              {assets.map((item) => {
                const isActive = item.id === selectedId
                const isSingleMode = mode === 'single-camera'
                const thumbnailUrl = resolveDigitalHumanThumbnailUrl(item.id)
                const meta = `${formatDuration((item as DigitalHumanItem).duration)}${(item as DigitalHumanItem).resolution ? ` · ${(item as DigitalHumanItem).resolution}` : ''}`

                if (!isSingleMode) {
                  return (
                    <MultiGroupPickerCard
                      key={item.id}
                      item={item as VideoGroupItem}
                      active={isActive}
                      onSelect={() => {
                        onSelectedIdChange(item.id)
                        setAssetPickerOpen(false)
                      }}
                    />
                  )
                }

                return (
                  <button
                    key={item.id}
                    type="button"
                    onClick={() => {
                      onSelectedIdChange(item.id)
                      setAssetPickerOpen(false)
                    }}
                    className={`group overflow-hidden rounded-[18px] border bg-white text-left transition ${
                      isSingleMode ? 'relative isolate aspect-[3/4] shadow-[0_10px_24px_rgba(124,58,237,0.10)]' : ''
                    } ${
                      isActive
                        ? isSingleMode
                          ? 'border-purple-400 ring-4 ring-purple-500/15'
                          : 'border-pink-400 ring-4 ring-pink-500/15'
                        : 'border-slate-200 hover:border-purple-200'
                    }`}
                    style={isSingleMode ? { clipPath: 'inset(0 round 18px)' } : undefined}
                  >
                    <div className="absolute inset-0 rounded-[inherit] bg-slate-100">
                      {thumbnailUrl ? (
                        <LazyThumb
                          src={thumbnailUrl}
                          alt={item.name}
                          className="h-full w-full rounded-[inherit] object-cover object-top transition-transform duration-500 group-hover:scale-[1.025]"
                        />
                      ) : (
                        <div className="flex h-full w-full items-center justify-center text-slate-300">
                          <i className="fa-solid fa-user text-2xl"></i>
                        </div>
                      )}
                    </div>
                    <div className="absolute inset-0 rounded-[inherit] bg-gradient-to-t from-black/55 via-black/12 to-transparent transition-colors duration-200 group-hover:from-black/48"></div>
                    <span className="absolute left-2 top-2 rounded-md border border-white/10 bg-black/55 px-1.5 py-0.5 text-[9px] font-mono text-white shadow-md backdrop-blur-md">
                      {formatDuration((item as DigitalHumanItem).duration)}
                    </span>
                    {isActive ? (
                      <span className="absolute right-2 top-2 flex h-6 w-6 items-center justify-center rounded-full bg-purple-500 text-white shadow-lg">
                        <i className="fa-solid fa-check text-[10px]"></i>
                      </span>
                    ) : null}
                    <div className="absolute inset-x-0 bottom-0 p-3">
                      <div className="line-clamp-2 break-all text-sm font-black leading-snug text-white drop-shadow-lg" title={item.name}>
                        {item.name}
                      </div>
                      <div className="mt-1.5 flex min-w-0 items-center gap-1.5 text-[10px] font-bold text-white/80">
                        <span className="rounded-md bg-emerald-400/95 px-1.5 py-0.5 text-emerald-950">可用</span>
                        <span className="min-w-0 truncate">{meta}</span>
                      </div>
                    </div>
                  </button>
                )
              })}
            </div>
          </div>
        </ModalShell>
      ) : null}
    </div>
  )
}

function MultiGroupPickerCard({
  item,
  active,
  onSelect,
}: {
  item: VideoGroupItem
  active: boolean
  onSelect: () => void
}) {
  const previewVideos = item.videos.slice(0, 4)
  const sideVideos = previewVideos.slice(1)
  const hiddenVideoCount = Math.max(0, item.video_count - previewVideos.length)

  const renderPreviewTile = (video: VideoGroupVideo, index: number, className = '', showMore = false) => {
    const thumbnail = resolveVideoGroupThumbnailUrl(video.thumbnail_url)
    const labelIndex = Number.isFinite(video.index) && video.index > 0 ? video.index : index + 1
    const label = String.fromCharCode(64 + labelIndex)

    return (
      <div key={`${item.id}_${video.index}_${index}_picker`} className={`relative min-h-0 overflow-hidden bg-slate-800 ${className}`}>
        {thumbnail ? (
          <LazyThumb
            src={thumbnail}
            alt={video.filename || item.name}
            className="h-full w-full object-cover object-top transition-transform duration-500 group-hover:scale-[1.035]"
          />
        ) : (
          <div className="flex h-full w-full items-center justify-center text-slate-500">
            <i className="fa-solid fa-video text-sm"></i>
          </div>
        )}
        <div className="absolute inset-0 bg-gradient-to-t from-black/45 via-transparent to-black/15"></div>
        <span className="absolute left-1.5 top-1.5 rounded bg-black/55 px-1.5 py-0.5 text-[9px] font-black text-white shadow-sm backdrop-blur-sm">
          {label}
        </span>
        {showMore && hiddenVideoCount > 0 ? (
          <div className="absolute inset-0 flex items-center justify-center bg-black/50 text-sm font-black text-white backdrop-blur-[1px]">
            +{hiddenVideoCount}
          </div>
        ) : null}
      </div>
    )
  }

  return (
    <button
      type="button"
      onClick={onSelect}
      className={`group relative isolate aspect-[3/4] w-full overflow-hidden rounded-[18px] border bg-slate-950 text-left shadow-[0_8px_20px_rgba(15,23,42,0.05)] transition duration-200 ${
        active
          ? 'border-violet-400 ring-4 ring-violet-500/15'
          : 'border-slate-200 hover:border-violet-200 hover:ring-4 hover:ring-violet-500/10'
      }`}
      title={item.name}
    >
      {previewVideos.length ? (
        <div className="absolute inset-0 bg-slate-950 p-1.5">
          {previewVideos.length === 1 ? (
            renderPreviewTile(previewVideos[0], 0, 'h-full rounded-[14px]')
          ) : (
            <div className="grid h-full grid-cols-[1.12fr_0.88fr] gap-1.5">
              {renderPreviewTile(previewVideos[0], 0, 'rounded-[14px]')}
              <div
                className="grid min-h-0 gap-1.5"
                style={{ gridTemplateRows: `repeat(${sideVideos.length}, minmax(0, 1fr))` }}
              >
                {sideVideos.map((video, index) => (
                  renderPreviewTile(video, index + 1, 'rounded-xl', index === sideVideos.length - 1)
                ))}
              </div>
            </div>
          )}
        </div>
      ) : (
        <div className="absolute inset-0 flex items-center justify-center bg-slate-100 text-slate-300">
          <i className="fa-solid fa-layer-group text-3xl"></i>
        </div>
      )}

      <div className="absolute inset-0 bg-gradient-to-t from-black/12 via-transparent to-black/10"></div>
      {active ? (
        <span className="absolute right-2 top-2 flex h-6 w-6 items-center justify-center rounded-full bg-violet-500 text-white shadow-lg shadow-violet-500/25">
          <i className="fa-solid fa-check text-[10px]"></i>
        </span>
      ) : null}
      <span className="absolute bottom-2 left-2 rounded-md bg-black/55 px-1.5 py-0.5 text-[9px] font-black text-white shadow-sm backdrop-blur-sm">
        {item.video_count} 机位
      </span>
      <div className="pointer-events-none absolute inset-x-0 bottom-0 bg-gradient-to-t from-black/58 to-transparent px-2.5 pb-7 pt-8 opacity-0 transition-opacity duration-200 group-hover:opacity-100 group-focus-visible:opacity-100">
        <div className="truncate text-xs font-black text-white drop-shadow-lg" title={item.name}>
          {item.name}
        </div>
      </div>
    </button>
  )
}

function ToggleOptionButton({
  active,
  iconClass,
  label,
  onClick,
}: {
  active: boolean
  iconClass: string
  label: string
  onClick: () => void
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      className={`group flex h-9 w-full items-center justify-between gap-2 rounded-lg border px-2.5 text-left transition ${
        active
          ? 'border-violet-300 bg-white shadow-sm shadow-violet-500/5 ring-1 ring-violet-500/10'
          : 'border-slate-200 bg-white/75 hover:border-violet-200 hover:bg-violet-50/35'
      }`}
    >
      <span className="flex min-w-0 items-center gap-2">
        <span className={`flex h-5 w-5 shrink-0 items-center justify-center rounded-md text-[10px] transition ${
          active
            ? 'bg-violet-50 text-violet-600'
            : 'bg-slate-100 text-slate-400 group-hover:bg-white group-hover:text-violet-500'
        }`}>
          <i className={`fa-solid ${iconClass}`}></i>
        </span>
        <span className="min-w-0 truncate text-sm font-bold text-slate-800">{label}</span>
      </span>
      <span className="flex shrink-0 items-center gap-1.5">
        <span className={`text-[10px] font-black ${active ? 'text-violet-600' : 'text-slate-400'}`}>
          {active ? '开' : '关'}
        </span>
        <span className={`relative h-4 w-7 rounded-full transition ${active ? 'bg-violet-500' : 'bg-slate-200'}`}>
          <span className={`absolute top-0.5 h-3 w-3 rounded-full bg-white shadow-sm transition ${active ? 'left-[14px]' : 'left-0.5'}`} />
        </span>
      </span>
    </button>
  )
}

function InlineSelect({
  label,
  value,
  options,
  onChange,
}: {
  label: string
  value: string
  options: Array<{ value: string; label: string }>
  onChange: (value: string) => void
}) {
  const [open, setOpen] = useState(false)
  const [placement, setPlacement] = useState<'bottom' | 'top'>('bottom')
  const [menuStyle, setMenuStyle] = useState<CSSProperties | null>(null)
  const rootRef = useRef<HTMLDivElement | null>(null)
  const menuRef = useRef<HTMLDivElement | null>(null)
  const selected = options.find((option) => option.value === value) ?? options[0]

  const updateMenuPosition = () => {
    if (!rootRef.current) return

    const rect = rootRef.current.getBoundingClientRect()
    const gap = 6
    const estimatedMenuHeight = Math.min(260, options.length * 32 + 8)
    const spaceBelow = window.innerHeight - rect.bottom - gap
    const spaceAbove = rect.top - gap
    const nextPlacement = spaceBelow < estimatedMenuHeight && spaceAbove > spaceBelow ? 'top' : 'bottom'

    setPlacement(nextPlacement)
    setMenuStyle({
      left: rect.left,
      width: rect.width,
      ...(nextPlacement === 'top'
        ? { bottom: window.innerHeight - rect.top + gap }
        : { top: rect.bottom + gap }),
    })
  }

  const toggleOpen = () => {
    if (!open) {
      updateMenuPosition()
    }
    setOpen((current) => !current)
  }

  useEffect(() => {
    if (!open) return

    const handlePointerDown = (event: MouseEvent) => {
      const target = event.target as Node
      if (!rootRef.current?.contains(target) && !menuRef.current?.contains(target)) {
        setOpen(false)
      }
    }
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setOpen(false)
    }
    const handleReposition = () => updateMenuPosition()

    updateMenuPosition()
    document.addEventListener('mousedown', handlePointerDown)
    document.addEventListener('keydown', handleKeyDown)
    window.addEventListener('resize', handleReposition)
    window.addEventListener('scroll', handleReposition, true)
    return () => {
      document.removeEventListener('mousedown', handlePointerDown)
      document.removeEventListener('keydown', handleKeyDown)
      window.removeEventListener('resize', handleReposition)
      window.removeEventListener('scroll', handleReposition, true)
    }
  }, [open, options.length])

  return (
    <div ref={rootRef} className="relative">
      <button
        type="button"
        onClick={toggleOpen}
        className={`flex h-9 w-full items-center gap-2 rounded-lg border bg-white/80 px-2.5 text-left transition ${
          open
            ? 'border-violet-300 bg-white shadow-[0_0_0_3px_rgba(124,58,237,0.10)]'
            : 'border-slate-200 hover:border-violet-200 hover:bg-violet-50/25'
        }`}
        aria-haspopup="listbox"
        aria-expanded={open}
      >
        <span className="shrink-0 text-xs font-black text-slate-500">{label}</span>
        <span className="min-w-0 flex-1 truncate text-right text-sm font-black text-slate-800">
          {selected?.label ?? value}
        </span>
        <i className={`fa-solid fa-chevron-down shrink-0 text-[10px] text-slate-400 transition ${open ? 'rotate-180 text-violet-500' : ''}`}></i>
      </button>

      {open && menuStyle ? (
        <ModalPortal>
        <div
          ref={menuRef}
          className="fixed z-[180] overflow-hidden rounded-xl border border-violet-100 bg-white/95 p-1 shadow-[0_16px_36px_rgba(15,23,42,0.16)] backdrop-blur-xl"
          style={menuStyle}
          role="listbox"
          data-placement={placement}
        >
        {options.map((option) => (
          <button
            key={option.value}
            type="button"
            onClick={() => {
              onChange(option.value)
              setOpen(false)
            }}
            className={`flex h-8 w-full items-center justify-between rounded-lg px-2.5 text-left text-xs font-black transition ${
              option.value === value
                ? 'bg-violet-50 text-violet-700'
                : 'text-slate-600 hover:bg-slate-50 hover:text-slate-900'
            }`}
            role="option"
            aria-selected={option.value === value}
          >
            <span className="min-w-0 truncate">{option.label}</span>
            {option.value === value ? <i className="fa-solid fa-check text-[10px] text-violet-500"></i> : null}
          </button>
        ))}
        </div>
        </ModalPortal>
      ) : null}
    </div>
  )
}

function OpenAvatarCard({
  accent,
  label,
  onClick,
}: {
  accent: 'purple' | 'pink'
  label: string
  onClick: () => void
}) {
  const ring = accent === 'purple'
    ? 'border-violet-300 bg-violet-50/50 hover:border-violet-400 hover:bg-violet-100/45'
    : 'border-pink-300 bg-pink-50/50 hover:border-pink-400 hover:bg-pink-100/45'
  const iconWrap = accent === 'purple' ? 'group-hover:shadow-violet-100' : 'group-hover:shadow-pink-100'
  const iconColor = accent === 'purple' ? 'text-violet-600' : 'text-pink-500'
  const labelColor = accent === 'purple' ? 'text-violet-700' : 'text-pink-600'

  return (
    <button
      type="button"
      onClick={onClick}
      className={`aspect-[3/4] rounded-3xl border-2 border-dashed flex flex-col items-center justify-center transition-all duration-200 shadow-sm hover:ring-4 hover:ring-violet-500/10 group ${ring}`}
    >
      <div className={`w-16 h-16 rounded-full bg-white shadow-sm flex items-center justify-center mb-4 transition-all duration-200 group-hover:scale-[1.04] ${iconWrap}`}>
        <i className={`fa-solid fa-plus text-2xl ${iconColor}`}></i>
      </div>
      <span className={`text-base font-bold ${labelColor}`}>{label}</span>
    </button>
  )
}

function OpenMultiGroupRow({ onClick }: { onClick: () => void }) {
  return (
    <button
      type="button"
      onClick={onClick}
      className="group flex h-16 w-full items-center gap-3 rounded-xl border border-dashed border-slate-200 bg-white px-4 text-left transition hover:border-violet-200 hover:bg-violet-50/45 hover:ring-2 hover:ring-violet-500/10 xl:col-span-2"
    >
      <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-violet-50 text-violet-600 transition group-hover:bg-white group-hover:shadow-sm">
        <i className="fa-solid fa-plus text-base"></i>
      </span>
      <span className="min-w-0">
        <span className="block text-sm font-black text-violet-700">新建多镜头</span>
        <span className="mt-0.5 block truncate text-xs font-medium text-slate-500">
          上传一组机位素材，创建后会按一行展示完整分镜头
        </span>
      </span>
      <span className="ml-auto hidden rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-[11px] font-bold text-slate-500 transition group-hover:border-violet-100 group-hover:text-violet-600 md:inline-flex">
        添加素材
      </span>
    </button>
  )
}

function SingleAssetCard({
  item,
  onOpen,
  onDelete,
}: {
  item: DigitalHumanItem
  onOpen: () => void
  onDelete: () => void
}) {
  return (
    <div
      className="group relative isolate aspect-[3/4] cursor-pointer overflow-hidden rounded-[18px] border border-purple-200/70 bg-white shadow-[0_10px_24px_rgba(124,58,237,0.10)] transition-all duration-200 hover:border-purple-300 hover:ring-4 hover:ring-purple-500/10"
      style={{ clipPath: 'inset(0 round 18px)' }}
      onClick={onOpen}
      role="button"
      tabIndex={0}
      onKeyDown={(event) => {
        if (event.key === 'Enter' || event.key === ' ') {
          event.preventDefault()
          onOpen()
        }
      }}
    >
      <LazyThumb
        src={resolveDigitalHumanThumbnailUrl(item.id)}
        className="absolute inset-0 h-full w-full rounded-[inherit] object-cover transition-transform duration-500 group-hover:scale-[1.025]"
        alt={item.name}
      />
      <div className="absolute inset-0 rounded-[inherit] bg-gradient-to-t from-black/55 via-black/12 to-transparent transition-colors duration-200 group-hover:from-black/48"></div>

      <div className="absolute right-2 top-2">
        <span className="rounded-md border border-white/10 bg-black/55 px-1.5 py-0.5 text-[9px] font-mono text-white backdrop-blur-md shadow-md">
          {formatDuration(item.duration)}
        </span>
      </div>

      <div className="absolute inset-0 flex items-center justify-center">
        <div className="flex h-11 w-11 items-center justify-center rounded-full border border-white/20 bg-black/35 text-white opacity-0 shadow-xl backdrop-blur-md transition-all duration-200 group-hover:scale-[1.06] group-hover:border-purple-300 group-hover:bg-purple-500/85 group-hover:opacity-100 group-focus-visible:opacity-100">
          <i className="fa-solid fa-play ml-0.5 text-sm"></i>
        </div>
      </div>

      <div className="absolute inset-x-0 bottom-0 flex items-end justify-between gap-3 p-3.5">
        <div className="min-w-0 flex-1">
          <h4 className="line-clamp-2 text-lg font-black leading-snug tracking-[-0.02em] text-white drop-shadow-lg">
            {item.name}
          </h4>
        </div>
        <button
          type="button"
          onClick={(event) => {
            event.stopPropagation()
            onDelete()
          }}
          className="flex h-7 w-7 shrink-0 items-center justify-center rounded-full border border-white/10 bg-black/45 text-white/85 opacity-0 transition hover:bg-red-500/85 hover:text-white group-hover:opacity-100"
          aria-label={`Delete ${item.name}`}
        >
          <i className="fa-regular fa-trash-can text-[10px]"></i>
        </button>
      </div>
    </div>
  )
}

function MultiAssetCard({
  item,
  onOpen,
  onDelete,
}: {
  item: VideoGroupItem
  onOpen: () => void
  onDelete: () => void
}) {
  const previewLimit = 6
  const visibleVideos = item.videos.slice(0, previewLimit)
  const hiddenVideoCount = Math.max(0, item.video_count - visibleVideos.length)

  return (
    <div
      className="group relative flex min-h-[218px] w-full cursor-pointer flex-col gap-3 overflow-hidden rounded-2xl border border-slate-200 bg-white p-3 shadow-sm transition-all duration-200 hover:border-violet-200 hover:shadow-[0_12px_28px_rgba(15,23,42,0.08)] hover:ring-2 hover:ring-violet-500/10"
      onClick={onOpen}
      role="button"
      tabIndex={0}
      onKeyDown={(event) => {
        if (event.key === 'Enter' || event.key === ' ') {
          event.preventDefault()
          onOpen()
        }
      }}
    >
      <div className="flex min-w-0 items-start gap-3 pr-9">
        <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-violet-50 text-violet-600">
            <i className="fa-solid fa-layer-group text-sm"></i>
        </div>
        <div className="min-w-0 flex-1">
          <h4 className="line-clamp-2 text-base font-black leading-snug text-slate-900">
            {item.name}
          </h4>
          <div className="mt-2 flex flex-wrap items-center gap-1.5">
            <span className="rounded-md bg-slate-100 px-2 py-1 text-[11px] font-mono font-bold text-slate-600">
              {formatDuration(item.total_duration)}
            </span>
            <span className="rounded-md bg-violet-50 px-2 py-1 text-[11px] font-bold text-violet-600">
              {item.video_count} 机位
            </span>
          </div>
        </div>
      </div>

      <div className="flex min-w-0 flex-1 items-center gap-2 overflow-x-auto pb-1 custom-scrollbar">
        {visibleVideos.map((video, index) => {
          const thumbnail = video ? resolveVideoGroupThumbnailUrl(video.thumbnail_url) : ''
          const showMore = index === visibleVideos.length - 1 && hiddenVideoCount > 0
          return (
            <div
              key={`${item.id}_${video.index}_${index}`}
              className="relative h-[136px] w-[76px] shrink-0 overflow-hidden rounded-xl bg-slate-950 shadow-[0_8px_18px_rgba(15,23,42,0.10)]"
            >
              {thumbnail ? (
                <LazyThumb
                  src={thumbnail}
                  alt={video.filename || item.name}
                  className="h-full w-full object-cover transition-transform duration-500 group-hover:scale-[1.02]"
                />
              ) : (
                <div className="flex h-full w-full items-center justify-center text-slate-500">
                  <i className="fa-solid fa-video text-sm"></i>
                </div>
              )}
              <div className="absolute inset-0 bg-gradient-to-t from-black/55 via-transparent to-black/15"></div>
              <span className="absolute left-1.5 top-1.5 rounded-md bg-black/55 px-1.5 py-0.5 text-[9px] font-black text-white backdrop-blur-sm">
                {String.fromCharCode(65 + index)}
              </span>
              <span className="absolute bottom-1.5 right-1.5 rounded-md bg-black/55 px-1.5 py-0.5 text-[9px] font-mono text-white backdrop-blur-sm">
                {formatDuration(video.duration)}
              </span>
              {showMore ? (
                <div className="absolute inset-0 flex items-center justify-center bg-black/50 text-sm font-black text-white backdrop-blur-[1px]">
                  +{hiddenVideoCount}
                </div>
              ) : null}
            </div>
          )
        })}
      </div>

      <button
        type="button"
        onClick={(event) => {
          event.stopPropagation()
          onDelete()
        }}
        className="absolute right-3 top-3 flex h-8 w-8 shrink-0 items-center justify-center rounded-full border border-slate-200 bg-white/90 text-slate-400 opacity-0 shadow-lg backdrop-blur-md transition hover:border-red-100 hover:bg-red-50 hover:text-red-500 group-hover:opacity-100"
        aria-label={`Delete ${item.name}`}
      >
        <i className="fa-regular fa-trash-can text-[10px]"></i>
      </button>
    </div>
  )
}

function AudioUploadProgressModal({
  progress,
  onClose,
}: {
  progress: UploadProgressView | null
  onClose: () => void
}) {
  return (
    <ModalShell title="上传驱动音频" iconClass="fa-file-audio" accent="purple" onClose={onClose}>
      <ProcessingState
        accent="purple"
        title="正在上传驱动音频"
        description="上传完成后可直接播放预览，并用于本次口型驱动。"
        progress={progress}
        uploadingTitle="正在上传驱动音频"
        uploadingDescription="音频正在传输到服务器，请保持页面打开"
      />
    </ModalShell>
  )
}

function SingleUploadModal({
  step,
  busy,
  error,
  uploadProgress,
  items,
  onClose,
  onFiles,
  onUpdateItem,
  onRemoveItem,
  onConfirm,
}: {
  step: UploadStep
  busy: boolean
  error: string | null
  uploadProgress: UploadProgressView | null
  items: PreparedSingleAsset[]
  onClose: () => void
  onFiles: (files: FileList | File[] | null) => void
  onUpdateItem: (tempId: string, patch: Partial<PreparedSingleAsset>) => void
  onRemoveItem: (tempId: string) => void
  onConfirm: () => void
}) {
  const compatibilityCopyDetected = items.some((item) => (
    isLikelyIosCompatibilityCopy(item.original_name, ...(parseVideoResolution(item.resolution) || []))
  ))
  return (
    <ModalShell title="添加单镜头数字人 (支持批量)" iconClass="fa-video" accent="purple" onClose={onClose}>
      {step === 'idle' ? (
        <div className="p-2">
          <UploadDropzone accent="purple" description="点击或将多个视频拖拽至此处" hint="支持同时上传多个；iPhone 原片建议从“文件”App选择" onFiles={onFiles} />
        </div>
      ) : step === 'processing' ? (
        <ProcessingState accent="purple" title="正在上传与解析视频..." description="正在提取文件信息及视频帧，请不要关闭窗口" progress={uploadProgress} />
      ) : (
        <div className="space-y-6 max-h-[60vh] overflow-y-auto custom-scrollbar animate-fade-in">
          <div className="text-xs font-bold text-slate-600">已识别文件（支持自定义命名）</div>
          {compatibilityCopyDetected ? (
            <div className="flex items-start gap-2 rounded-xl border border-amber-200 bg-amber-50 px-3.5 py-3 text-xs leading-5 text-amber-800">
              <i className="fa-solid fa-circle-info mt-0.5 shrink-0" aria-hidden="true"></i>
              <span>{IOS_COMPATIBILITY_COPY_WARNING}</span>
            </div>
          ) : null}
          {items.map((item) => (
            <div key={item.temp_id} className="rounded-2xl border border-slate-200 bg-white p-4 shadow-[0_12px_32px_-24px_rgba(15,23,42,0.45)] transition hover:border-purple-200">
              <div className="flex items-start gap-4">
                <div className="relative h-24 w-[84px] shrink-0 overflow-hidden rounded-2xl bg-black shadow-sm">
                  <LazyThumb
                    src={resolvePreparedDigitalHumanThumbnailUrl(item.temp_id)}
                    alt={item.original_name}
                    className="h-full w-full object-cover"
                  />
                  <div className="absolute inset-x-0 bottom-0 bg-gradient-to-t from-black/70 to-transparent px-2 pb-2 pt-6">
                    <div className="flex justify-end">
                      <span className="rounded-md bg-black/55 px-1.5 py-0.5 text-[10px] font-mono text-white backdrop-blur-sm">
                        {formatDuration(item.duration)}
                      </span>
                    </div>
                  </div>
                </div>
                <div className="min-w-0 flex-1">
                  <div className="flex items-start justify-between gap-3">
                    <div className="min-w-0 space-y-2">
                      <div className="flex items-center gap-2 text-[12px] text-slate-500">
                        <span className="flex h-6 w-6 items-center justify-center rounded-full bg-slate-100 text-slate-400">
                          <i className="fa-solid fa-folder-open text-[11px]"></i>
                        </span>
                        <span className="truncate font-medium">本地上传 / {item.original_name}</span>
                      </div>
                      <div className="flex flex-wrap gap-2">
                        <span className="rounded-full border border-slate-200 bg-slate-50 px-2.5 py-1 text-[11px] font-semibold text-slate-500">
                          {item.resolution || '--'}
                        </span>
                        <span className="rounded-full border border-slate-200 bg-slate-50 px-2.5 py-1 text-[11px] font-semibold text-slate-500">
                          {item.fps ? `${item.fps.toFixed(2)} FPS` : '--'}
                        </span>
                      </div>
                    </div>
                    <button
                      type="button"
                      onClick={() => onRemoveItem(item.temp_id)}
                      className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full text-slate-300 transition hover:bg-red-50 hover:text-red-500"
                    >
                      <i className="fa-solid fa-xmark text-lg"></i>
                    </button>
                  </div>
                  <div className="mt-4 border-t border-slate-100 pt-4">
                    <SimpleInput
                      label="数字人命名"
                      required
                      value={item.name}
                      onChange={(value) => onUpdateItem(item.temp_id, { name: value })}
                    />
                  </div>
                </div>
              </div>
            </div>
          ))}
        </div>
      )}
      <ModalFooter accent="purple" onClose={onClose} onConfirm={onConfirm} disabled={step !== 'success' || busy || !items.length} confirmLabel={step === 'success' ? '确认添加资产' : '请先上传视频'} showCheckIcon={step === 'success'} />
      {error ? <InlineError text={error} /> : null}
    </ModalShell>
  )
}

function MultiUploadModal({
  step,
  busy,
  error,
  uploadProgress,
  asset,
  onClose,
  onFiles,
  onGroupName,
  onRemoveVideo,
  onConfirm,
}: {
  step: UploadStep
  busy: boolean
  error: string | null
  uploadProgress: UploadProgressView | null
  asset: PreparedGroupAsset | null
  onClose: () => void
  onFiles: (files: FileList | File[] | null) => void
  onGroupName: (value: string) => void
  onRemoveVideo: (index: number) => void
  onConfirm: () => void
}) {
  return (
    <ModalShell title="新建多镜头数字人" iconClass="fa-layer-group" accent="purple" size="wide" onClose={onClose}>
      {step === 'idle' ? (
        <div className="p-2">
          <UploadDropzone accent="purple" description="拖拽一组多机位视频至此处" hint="请确保同一次录制；iPhone 原片建议从“文件”App选择" onFiles={onFiles} />
        </div>
      ) : step === 'processing' ? (
        <ProcessingState accent="purple" title="正在上传与解析视频..." description="正在提取文件信息及视频帧，请不要关闭窗口" progress={uploadProgress} />
      ) : (
        <div className="space-y-6 max-h-[60vh] overflow-y-auto custom-scrollbar animate-fade-in">
          <div className="bg-violet-50/60 border border-violet-100 p-4 rounded-2xl">
            <label className="block text-xs font-bold text-violet-700 mb-2">
              多镜头数字人命名 <span className="text-rose-500">*</span>
            </label>
            <input
              type="text"
              value={asset?.groupName ?? ''}
              onChange={(event) => onGroupName(event.target.value)}
              placeholder="例如：2026产品发布会_三机位"
              className="w-full bg-white border border-violet-200 rounded-xl px-4 py-2.5 text-sm text-slate-800 outline-none focus:border-violet-400 focus:ring-2 focus:ring-violet-100 transition"
            />
          </div>
          <div className="space-y-3">
            {asset?.videos.map((video) => (
              <div key={`${video.index}_${video.filename}`} className="grid gap-4 rounded-2xl border border-slate-200 bg-slate-50/80 p-4 transition hover:border-violet-200 hover:bg-violet-50/30 md:grid-cols-[128px_minmax(0,1fr)_32px]">
                <div className="relative h-24 overflow-hidden rounded-xl bg-black shadow-sm md:h-20">
                  <LazyThumb src={resolveVideoGroupThumbnailUrl(video.thumbnail_url)} alt={video.filename} className="h-full w-full object-cover opacity-90" />
                  <div className="absolute bottom-1.5 right-1.5 rounded bg-black/60 px-1.5 py-0.5 text-[9px] font-mono text-white backdrop-blur-sm">{formatDuration(video.duration)}</div>
                </div>
                <div className="min-w-0 space-y-3">
                  <div className="flex items-start justify-between gap-3">
                    <div className="min-w-0">
                      <div className="mb-1 flex items-center gap-2">
                        <span className="rounded-full bg-violet-50 px-2.5 py-1 text-[11px] font-black text-violet-600">
                          机位 {String.fromCharCode(64 + video.index)}
                        </span>
                        {video.index === 1 ? (
                          <span className="rounded-full border border-slate-200 bg-white px-2.5 py-1 text-[11px] font-bold text-slate-500">主机位</span>
                        ) : null}
                      </div>
                      <div className="break-all text-sm font-bold leading-5 text-slate-800">
                        {video.filename}
                      </div>
                      <div className="mt-1 flex items-center gap-1.5 text-[11px] font-medium text-slate-400">
                        <i className="fa-solid fa-folder-open text-slate-300"></i>
                        本地上传
                      </div>
                    </div>
                  </div>
                  <div className="flex flex-wrap gap-2">
                    <span className="rounded-lg border border-slate-200 bg-white px-2.5 py-1 text-[11px] font-bold text-slate-500">{video.resolution || '--'}</span>
                    <span className="rounded-lg border border-slate-200 bg-white px-2.5 py-1 text-[11px] font-bold text-slate-500">{video.fps ? `${video.fps.toFixed(2)} FPS` : '--'}</span>
                    <span className="rounded-lg border border-slate-200 bg-white px-2.5 py-1 text-[11px] font-bold text-slate-500">{formatDuration(video.duration)}</span>
                  </div>
                </div>
                <button type="button" onClick={() => onRemoveVideo(video.index)} className="flex h-8 w-8 items-center justify-center rounded-full text-slate-300 transition hover:bg-red-50 hover:text-rose-500">
                  <i className="fa-solid fa-xmark text-lg"></i>
                </button>
              </div>
            ))}
          </div>
        </div>
      )}
      <ModalFooter accent="purple" onClose={onClose} onConfirm={onConfirm} disabled={step !== 'success' || busy || !asset || asset.videos.length < 2} confirmLabel={step === 'success' ? '确认添加资产' : '请先上传视频'} showCheckIcon={step === 'success'} />
      {error ? <InlineError text={error} /> : null}
    </ModalShell>
  )
}

function SingleDetailModal({
  item,
  name,
  description,
  busy,
  error,
  onClose,
  onSave,
  onDelete,
  onName,
  onDescription,
}: {
  item: DigitalHumanItem
  name: string
  description: string
  busy: boolean
  error: string | null
  onClose: () => void
  onSave: () => void
  onDelete: () => void
  onName: (value: string) => void
  onDescription: (value: string) => void
}) {
  void description
  void onDescription

  return (
    <ModalShell title="数字人详情" iconClass="fa-pen-to-square" accent="purple" onClose={onClose}>
      <div className="space-y-5">
        <video
          src={resolveDigitalHumanVideoUrl(item.id)}
          poster={resolveDigitalHumanThumbnailUrl(item.id)}
          controls
          className="max-h-[360px] w-full rounded-2xl bg-black object-contain"
        />

        <div className="space-y-3">
          <SimpleInput label="数字人名称" value={name} onChange={onName} required />

          <div className="rounded-2xl border border-slate-200 bg-slate-50 px-4 py-3">
            <div className="flex flex-wrap gap-x-5 gap-y-2 text-xs text-slate-600">
              <div className="flex items-center gap-2">
                <span className="font-bold text-slate-800">分辨率</span>
                <span className="font-mono">{item.resolution || '--'}</span>
              </div>
              <div className="flex items-center gap-2">
                <span className="font-bold text-slate-800">FPS</span>
                <span className="font-mono">{item.fps ? `${item.fps.toFixed(2)} FPS` : '--'}</span>
              </div>
              <div className="flex items-center gap-2">
                <span className="font-bold text-slate-800">时长</span>
                <span className="font-mono">{formatDuration(item.duration)}</span>
              </div>
              <div className="flex items-center gap-2">
                <span className="font-bold text-slate-800">文件大小</span>
                <span className="font-mono">{formatFileSize(item.file_size)}</span>
              </div>
            </div>
            <div className="mt-3 border-t border-slate-200 pt-3 text-xs text-slate-600">
              <span className="font-bold text-slate-800">原文件名</span>
              <span className="ml-2 break-all font-mono">{item.original_filename || '--'}</span>
            </div>
          </div>
        </div>
      </div>
      <div className="flex items-center justify-end gap-2 border-t border-slate-100/80 bg-white/40 backdrop-blur-sm mt-6 -mx-7 px-7 py-4">
        <button
          type="button"
          onClick={onClose}
          disabled={busy}
          className="rounded-xl border border-slate-200 bg-white px-4 py-2.5 text-xs font-bold text-slate-600 transition hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-50"
        >
          取消
        </button>
        <button
          type="button"
          onClick={onSave}
          disabled={busy}
          className="rounded-xl px-5 py-2.5 text-xs font-bold text-white bg-gradient-to-br from-violet-500 to-indigo-600 shadow-[0_8px_20px_rgba(124,58,237,0.22)] hover:opacity-90 transition disabled:cursor-not-allowed disabled:opacity-50"
        >
          保存修改
        </button>
      </div>
      {error ? <InlineError text={error} /> : null}
    </ModalShell>
  )
}

function GroupDetailModal({
  item,
  name,
  busy,
  error,
  onClose,
  onSave,
  onNameChange,
}: {
  item: VideoGroupItem
  name: string
  busy: boolean
  error: string | null
  onClose: () => void
  onSave: () => void
  onNameChange: (value: string) => void
}) {
  return (
    <ModalShell title="多镜头数字人详情" iconClass="fa-clapperboard" accent="purple" onClose={onClose}>
      {busy ? <LoadingSection text="正在加载镜头组..." compact /> : null}
      <div className="space-y-5">
        <SimpleInput label="多镜头数字人命名" value={name} onChange={onNameChange} required />
        {item.videos.map((video) => (
          <div key={`${video.index}_${video.filename}`} className="flex items-start gap-4 bg-slate-50 border border-slate-200 p-4 rounded-2xl transition hover:border-violet-200 hover:bg-violet-50/30">
            <div className="w-28 h-16 bg-black rounded-lg overflow-hidden shrink-0">
              <LazyThumb src={resolveVideoGroupThumbnailUrl(video.thumbnail_url)} alt={video.filename} className="w-full h-full object-cover" />
            </div>
            <div className="flex-1 min-w-0">
              <div className="text-sm font-bold text-slate-800">机位 {String.fromCharCode(64 + video.index)}</div>
              <div className="text-xs text-slate-500 font-mono truncate mt-1">{video.filename}</div>
              <div className="flex flex-wrap gap-2 mt-2 text-[10px]">
                <span className="bg-slate-100 border border-slate-200 text-slate-500 px-2 py-1 rounded-md font-bold">{video.resolution}</span>
                <span className="bg-slate-100 border border-slate-200 text-slate-500 px-2 py-1 rounded-md font-bold">{video.fps ? `${video.fps.toFixed(2)} FPS` : '--'}</span>
                <span className="bg-slate-100 border border-slate-200 text-slate-500 px-2 py-1 rounded-md font-bold">{formatDuration(video.duration)}</span>
              </div>
            </div>
          </div>
        ))}
      </div>
      <div className="flex items-center justify-end gap-2 border-t border-slate-100/80 bg-white/40 backdrop-blur-sm mt-6 -mx-7 px-7 py-4">
        <button
          type="button"
          onClick={onClose}
          disabled={busy}
          className="rounded-xl border border-slate-200 bg-white px-4 py-2.5 text-xs font-bold text-slate-600 transition hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-50"
        >
          取消
        </button>
        <button
          type="button"
          onClick={onSave}
          disabled={busy}
          className="rounded-xl px-5 py-2.5 text-xs font-bold text-white bg-gradient-to-br from-violet-500 to-indigo-600 shadow-[0_8px_20px_rgba(124,58,237,0.22)] hover:opacity-90 transition disabled:cursor-not-allowed disabled:opacity-50"
        >
          保存修改
        </button>
      </div>
      {error ? <InlineError text={error} /> : null}
    </ModalShell>
  )
}

function ModalShell({
  title,
  iconClass,
  accent,
  size = 'default',
  onClose,
  children,
}: {
  title: string
  iconClass: string
  accent: 'purple' | 'pink'
  size?: 'default' | 'wide'
  onClose: () => void
  children: ReactNode
}) {
  useEffect(() => {
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.stopPropagation()
        onClose()
      }
    }
    window.addEventListener('keydown', handleKeyDown)
    return () => window.removeEventListener('keydown', handleKeyDown)
  }, [onClose])

  const chipClass = accent === 'purple'
    ? 'bg-violet-50 text-violet-500 border-violet-100 shadow-[0_10px_28px_rgba(124,58,237,0.12)]'
    : 'bg-pink-50 text-pink-500 border-pink-100 shadow-[0_10px_28px_rgba(244,114,182,0.12)]'

  return (
    <ModalPortal>
    <div className="fixed inset-0 z-[120] bg-black/40 backdrop-blur-sm flex items-center justify-center animate-fade-in p-4">
      <div className={`w-full ${size === 'wide' ? 'max-w-4xl' : 'max-w-2xl'} overflow-hidden rounded-[2rem] border border-white/50 bg-white/95 text-slate-900 shadow-2xl backdrop-blur-xl flex flex-col`}>
        <div className="px-7 pt-6 pb-4 flex items-center justify-between">
          <div className="flex items-center gap-3.5 min-w-0">
            <div className={`flex h-11 w-11 shrink-0 items-center justify-center rounded-2xl border ${chipClass}`}>
              <i className={`fa-solid ${iconClass} text-[15px]`}></i>
            </div>
            <h3 className="text-lg font-extrabold leading-snug tracking-tight text-slate-900 truncate">{title}</h3>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full border border-slate-200 bg-white text-slate-400 transition hover:border-slate-300 hover:bg-slate-50 hover:text-slate-700"
          >
            <i className="fa-solid fa-xmark text-sm"></i>
          </button>
        </div>
        <div className="px-7 pb-7 pt-1">{children}</div>
      </div>
    </div>
    </ModalPortal>
  )
}

function UploadDropzone({
  accent,
  description,
  hint,
  onFiles,
}: {
  accent: 'purple' | 'pink'
  description: string
  hint: string
  onFiles: (files: FileList | File[] | null) => void
}) {
  const hoverClass = accent === 'purple'
    ? 'hover:border-violet-300 hover:bg-violet-50/60'
    : 'hover:border-pink-300 hover:bg-pink-50/60'
  const iconClass = accent === 'purple'
    ? 'text-violet-200 group-hover:text-violet-500'
    : 'text-pink-200 group-hover:text-pink-500'
  return (
    <label className={`relative border-2 border-dashed border-slate-200 bg-slate-50/60 rounded-2xl flex flex-col items-center justify-center h-56 transition cursor-pointer group ${hoverClass}`}>
      <input type="file" accept="video/*" multiple className="hidden" onChange={(event: ChangeEvent<HTMLInputElement>) => onFiles(event.target.files)} />
      <div
        className="absolute inset-0"
        onDragOver={(event: DragEvent<HTMLDivElement>) => event.preventDefault()}
        onDrop={(event: DragEvent<HTMLDivElement>) => {
          event.preventDefault()
          onFiles(event.dataTransfer.files)
        }}
      ></div>
      <i className={`fa-solid fa-cloud-arrow-up text-5xl mb-4 transition-colors ${iconClass}`}></i>
      <span className="text-base font-bold text-slate-700 mb-1">{description}</span>
      <span className="text-xs text-slate-400">{hint}</span>
    </label>
  )
}

function ProcessingState({
  accent,
  title,
  description,
  progress,
  uploadingTitle = '正在上传视频',
  uploadingDescription = '文件正在传输到服务器，请保持页面打开',
}: {
  accent: 'purple' | 'pink'
  title: string
  description: string
  progress?: UploadProgressView | null
  uploadingTitle?: string
  uploadingDescription?: string
}) {
  const spinnerClass = accent === 'purple'
    ? 'border-violet-100 border-t-violet-500'
    : 'border-pink-100 border-t-pink-500'
  const barClass = accent === 'purple'
    ? 'from-violet-500 to-indigo-500'
    : 'from-pink-500 to-rose-500'
  const isUploading = progress?.phase === 'uploading'
  const progressPercent = progress ? Math.round(progress.percent * 100) : 0
  const displayTitle = progress
    ? isUploading
      ? uploadingTitle
      : '上传完成，正在处理素材'
    : title
  const displayDescription = progress
    ? isUploading
      ? uploadingDescription
      : description
    : description

  return (
    <div className="p-10 flex flex-col items-center justify-center space-y-6">
      <div className={`w-16 h-16 border-4 rounded-full animate-spin ${spinnerClass}`}></div>
      <div className="text-center">
        <h3 className="text-lg font-extrabold text-slate-800 tracking-tight mb-1">{displayTitle}</h3>
        <p className="text-sm text-slate-500">{displayDescription}</p>
      </div>
      {progress ? (
        <div className="w-full max-w-md rounded-2xl border border-slate-200 bg-white/85 p-4 shadow-[0_18px_40px_-32px_rgba(15,23,42,0.45)]">
          <div className="mb-2 flex items-center justify-between text-xs font-bold text-slate-500">
            <span>{isUploading ? '上传进度' : '处理状态'}</span>
            <span className="font-mono text-slate-700">{progressPercent}%</span>
          </div>
          <div className="h-2.5 overflow-hidden rounded-full bg-slate-100">
            <div
              className={`h-full rounded-full bg-gradient-to-r ${barClass} transition-[width] duration-300 ease-out`}
              style={{ width: `${progressPercent}%` }}
            />
          </div>
          <div className="mt-4 grid grid-cols-3 gap-2 text-[11px]">
            <div className="rounded-xl bg-slate-50 px-3 py-2">
              <div className="mb-1 text-slate-400">已上传</div>
              <div className="truncate font-mono font-bold text-slate-700">
                {formatUploadBytes(progress.loaded)} / {formatUploadBytes(progress.total)}
              </div>
            </div>
            <div className="rounded-xl bg-slate-50 px-3 py-2">
              <div className="mb-1 text-slate-400">当前速度</div>
              <div className="truncate font-mono font-bold text-slate-700">
                {isUploading ? formatUploadSpeed(progress.speedBytesPerSecond) : '--'}
              </div>
            </div>
            <div className="rounded-xl bg-slate-50 px-3 py-2">
              <div className="mb-1 text-slate-400">{isUploading ? '预计剩余' : '后端处理'}</div>
              <div className="truncate font-mono font-bold text-slate-700">
                {isUploading ? formatRemainingTime(progress.remainingMs) : '进行中'}
              </div>
            </div>
          </div>
        </div>
      ) : null}
    </div>
  )
}

function ModalFooter({
  accent,
  onClose,
  onConfirm,
  disabled,
  confirmLabel,
  showCheckIcon = false,
}: {
  accent: 'purple' | 'pink'
  onClose: () => void
  onConfirm: () => void
  disabled: boolean
  confirmLabel: string
  showCheckIcon?: boolean
}) {
  const buttonClass = accent === 'purple'
    ? 'bg-gradient-to-br from-violet-500 to-indigo-600 text-white shadow-[0_8px_20px_rgba(124,58,237,0.22)] hover:opacity-90'
    : 'bg-gradient-to-br from-pink-500 to-rose-500 text-white shadow-[0_8px_20px_rgba(244,114,182,0.22)] hover:opacity-90'
  return (
    <div className="flex justify-end gap-2 border-t border-slate-100/80 bg-white/40 px-7 py-4 mt-6 -mx-7 -mb-7 backdrop-blur-sm">
      <button
        type="button"
        onClick={onClose}
        className="rounded-xl border border-slate-200 bg-white px-5 py-2.5 text-xs font-bold text-slate-600 transition hover:border-slate-300 hover:bg-slate-50"
      >
        取消
      </button>
      <button
        type="button"
        disabled={disabled}
        onClick={onConfirm}
        className={`flex items-center gap-2 rounded-xl px-5 py-2.5 text-xs font-bold transition disabled:cursor-not-allowed disabled:opacity-50 ${
          disabled ? 'bg-slate-200 text-slate-400' : buttonClass
        }`}
      >
        {showCheckIcon ? <i className="fa-solid fa-check text-[11px]"></i> : null}
        {confirmLabel}
      </button>
    </div>
  )
}

function InlineError({ text }: { text: string }) {
  return <div className="mt-4 rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-xs font-bold text-rose-600">{text}</div>
}

function SimpleInput({
  label,
  value,
  onChange,
  required = false,
}: {
  label: string
  value: string
  onChange: (value: string) => void
  required?: boolean
}) {
  return (
    <label className="block">
      <div className="mb-2 text-xs font-bold text-slate-600">
        {label} {required ? <span className="text-rose-500">*</span> : null}
      </div>
      <input
        type="text"
        value={value}
        onChange={(event) => onChange(event.target.value)}
        className="w-full bg-white border border-slate-200 rounded-xl px-4 py-2.5 text-sm text-slate-800 outline-none focus:border-violet-400 focus:ring-2 focus:ring-violet-100 transition"
      />
    </label>
  )
}

function LoadingSection({ text, compact = false }: { text: string; compact?: boolean }) {
  return (
    <div className={`flex ${compact ? 'min-h-[120px]' : 'min-h-[280px]'} items-center justify-center rounded-2xl border border-slate-200 bg-slate-50/60`}>
      <div className="flex items-center gap-2 text-sm font-bold text-slate-500">
        <i className="fa-solid fa-spinner fa-spin text-violet-500"></i>
        {text}
      </div>
    </div>
  )
}


function getTotalFileSize(files: File[]) {
  return files.reduce((total, file) => total + file.size, 0)
}

function createInitialUploadProgress(files: File[]): UploadProgressView {
  const total = getTotalFileSize(files)
  return {
    phase: 'uploading',
    loaded: 0,
    total,
    percent: 0,
    speedBytesPerSecond: 0,
    remainingMs: null,
  }
}

function createInitialUploadProgressFromSize(total: number): UploadProgressView {
  return {
    phase: 'uploading',
    loaded: 0,
    total,
    percent: 0,
    speedBytesPerSecond: 0,
    remainingMs: null,
  }
}

function toUploadProgressView(progress: UploadProgressInfo): UploadProgressView {
  return {
    phase: 'uploading',
    loaded: progress.loaded,
    total: progress.total,
    percent: progress.percent,
    speedBytesPerSecond: progress.bytesPerSecond,
    remainingMs: progress.remainingMs,
  }
}

function probeAudioFileDuration(file: File): Promise<number | null> {
  if (localAudioPreviewMode(file) === 'server-conversion') return Promise.resolve(null)
  return new Promise((resolve) => {
    const url = URL.createObjectURL(file)
    const audio = new Audio()
    const cleanup = () => {
      audio.removeAttribute('src')
      URL.revokeObjectURL(url)
    }
    audio.preload = 'metadata'
    audio.onloadedmetadata = () => {
      const duration = Number(audio.duration)
      cleanup()
      resolve(Number.isFinite(duration) && duration > 0 ? duration : null)
    }
    audio.onerror = () => {
      cleanup()
      resolve(null)
    }
    audio.src = url
  })
}

function toUploadProcessingProgress(
  current: UploadProgressView | null,
  files: File[],
): UploadProgressView {
  const total = current?.total || getTotalFileSize(files)
  return {
    phase: 'processing',
    loaded: total,
    total,
    percent: 1,
    speedBytesPerSecond: current?.speedBytesPerSecond || 0,
    remainingMs: null,
  }
}

function formatUploadBytes(value: number | null | undefined) {
  if (!value || value <= 0) return '0 B'
  return formatFileSize(value)
}

function formatUploadSpeed(value: number | null | undefined) {
  if (!value || value <= 0) return '--'
  return `${formatFileSize(value)}/s`
}

function formatRemainingTime(value: number | null | undefined) {
  if (!value || value <= 0) return '--'
  const seconds = Math.ceil(value / 1000)
  if (seconds < 60) return `${seconds}s`
  const minutes = Math.floor(seconds / 60)
  const restSeconds = seconds % 60
  if (minutes < 60) return restSeconds ? `${minutes}m ${restSeconds}s` : `${minutes}m`
  const hours = Math.floor(minutes / 60)
  const restMinutes = minutes % 60
  return restMinutes ? `${hours}h ${restMinutes}m` : `${hours}h`
}

function formatDuration(value: number | null | undefined) {
  const duration = Number(value)
  if (!Number.isFinite(duration) || duration <= 0) return '--'
  const totalSeconds = Math.round(duration)
  const minutes = Math.floor(totalSeconds / 60)
  const seconds = totalSeconds % 60
  return `${String(minutes).padStart(2, '0')}:${String(seconds).padStart(2, '0')}`
}

function formatFileSize(value: number | null | undefined) {
  if (!value || value <= 0) return '--'
  const units = ['B', 'KB', 'MB', 'GB']
  let size = value
  let unitIndex = 0
  while (size >= 1024 && unitIndex < units.length - 1) {
    size /= 1024
    unitIndex += 1
  }
  const digits = unitIndex === 0 ? 0 : size >= 10 ? 1 : 2
  return `${size.toFixed(digits)} ${units[unitIndex]}`
}

function formatDate(value: string) {
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return value
  return new Intl.DateTimeFormat('zh-CN', { year: 'numeric', month: '2-digit', day: '2-digit' }).format(date)
}

function formatRecentTime(value: string) {
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return value

  const now = new Date()
  const startOfToday = new Date(now.getFullYear(), now.getMonth(), now.getDate())
  const startOfTarget = new Date(date.getFullYear(), date.getMonth(), date.getDate())
  const diffDays = Math.round((startOfToday.getTime() - startOfTarget.getTime()) / 86400000)
  const timeText = new Intl.DateTimeFormat('zh-CN', { hour: '2-digit', minute: '2-digit', hour12: false }).format(date)

  if (diffDays === 0) return `Today ${timeText}`
  if (diffDays === 1) return `Yesterday ${timeText}`
  if (diffDays > 1 && diffDays < 7) return `${diffDays}d ago`

  return new Intl.DateTimeFormat('zh-CN', { year: 'numeric', month: '2-digit', day: '2-digit' }).format(date)
}

function cameraDescriptor(video: VideoGroupVideo, index: number) {
  if (index === 0) return '(主机位)'
  if (index === 1) return video.orientation === 'portrait' ? '(侧机位竖构图)' : '(侧机位近景)'
  if (index === 2) return '(辅助机位)'
  return ''
}
