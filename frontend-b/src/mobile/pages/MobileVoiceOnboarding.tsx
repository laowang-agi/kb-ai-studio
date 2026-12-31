import {
  useEffect,
  useMemo,
  useRef,
  useState,
  type ChangeEvent,
  type ReactNode,
} from 'react'
import { createPortal } from 'react-dom'
import {
  AlertCircle,
  ArrowRight,
  Check,
  CheckCircle2,
  CircleAlert,
  Clock3,
  FileAudio2,
  AudioLines,
  Info,
  LoaderCircle,
  Mic,
  Music2,
  Pause,
  Play,
  Plus,
  RotateCcw,
  Upload,
  WandSparkles,
  X,
} from 'lucide-react'
import { Link, useSearchParams } from 'react-router-dom'

import {
  createBgmLibraryItem,
  processBgmReferenceAudio,
  type ProcessBgmReferenceResult,
} from '../../api/bgmLibrary'
import {
  ApiResponseError,
  SENSITIVE_CONSENT_ACCEPTED_EVENT,
  getApiUserId,
} from '../../api/client'
import {
  createEmotionReferenceItem,
  processEmotionReferenceAudio,
  resolveEmotionReferenceAudioUrl,
  type ProcessEmotionReferenceResult,
} from '../../api/emotionReference'
import {
  getTaskResult,
  type TaskResult,
} from '../../api/tasks'
import {
  createVoiceLibraryItem,
  processVoiceReferenceAudio,
  resolveVoiceLibraryAudioUrl,
  type ProcessVoiceReferenceResult,
} from '../../api/voiceLibrary'
import BusyOverlay from '../../features/feedback/BusyOverlay'
import ConfirmDialogB from '../../features/feedback/ConfirmDialogB'
import { useToast } from '../../features/feedback/ToastContext'
import { sanitizeLegalReturnTo } from '../../features/auth/legalReturnTo'
import {
  createInitialUploadProgress,
  formatUploadBytes,
  toUploadProcessingProgress,
  toUploadProgressView,
  UploadProgressModal,
  type UploadProgressView,
} from '../../features/feedback/UploadProgress'
import {
  MOBILE_RECOVERY_CONTEXT_VERSION,
  clearFeature,
  read,
  write,
  type MobileRecoveryFeature,
  type MobileRecoveryPhase,
} from '../../features/tasks/mobileRecoveryContext'
import {
  formatTaskPollErrorDetail,
  useTaskPolling,
} from '../../features/tasks/useTaskPolling'
import { friendlyAudioProcessingTaskError } from '../../features/tasks/friendlyTtsError'
import {
  BGM_AUDIO_UPLOAD_ACCEPT,
  REFERENCE_AUDIO_UPLOAD_ACCEPT,
  SERVER_CONVERSION_PREVIEW_MESSAGE,
  SUPPORTED_BGM_AUDIO_FORMATS_TEXT,
  SUPPORTED_REFERENCE_AUDIO_FORMATS_TEXT,
  localAudioPreviewMode,
} from '../../api/audioUploadFormats'
import {
  optimizedVoiceReferenceMessage,
  VOICE_REFERENCE_GUIDANCE,
  VOICE_REFERENCE_TARGET_SECONDS,
} from '../../features/voice/voiceReferenceDuration'
import {
  appendBgmRecoveryTaskId,
  classifyAudioTaskStatus,
  audioFormatLabel,
  EMOTION_PRESET_LABELS,
  fileStem,
  nextBgmQueueIndex,
  mobileVoiceReferenceDurationError,
  mobileVoiceReferenceDurationInfo,
  normalizeBgmRecoveryTaskIds,
  normalizeMobileAudioType,
  resolveEmotionName,
  validateAudioFiles,
  type MobileAudioType,
} from './mobileVoiceOnboardingModel'

type FlowStage =
  | 'select'
  | 'processing'
  | 'review'
  | 'committing'
  | 'completed'
  | 'interrupted'
  | 'failed'
  | 'expired'
  | 'commit_unknown'

type VoiceDraft = ProcessVoiceReferenceResult
type EmotionDraft = ProcessEmotionReferenceResult
type BgmDraft = ProcessBgmReferenceResult & {
  name: string
  description: string
}

type ConfirmIntent = { kind: 'discard' }

type LocalAudioPreview = {
  file: File
  key: string
  url: string
  duration: number | null
  status: 'loading' | 'ready' | 'server-conversion'
}

type InterruptedUploadInfo = {
  fileName: string
  loaded: number
  total: number
  percent: number
}

const typeDetails: Record<MobileAudioType, {
  title: string
  feature: MobileRecoveryFeature
  accent: 'purple' | 'pink' | 'emerald'
}> = {
  voice: {
    title: '添加音色',
    feature: 'voice',
    accent: 'purple',
  },
  emotion: {
    title: '添加情感参考',
    feature: 'emotion',
    accent: 'pink',
  },
  bgm: {
    title: '添加背景音乐',
    feature: 'bgm',
    accent: 'emerald',
  },
}

export default function MobileVoiceOnboarding({ userId: userIdProp = '' }: { userId?: string }) {
  const [searchParams] = useSearchParams()
  const audioType = normalizeMobileAudioType(searchParams.get('type'))
  const requestedReturnTo = sanitizeLegalReturnTo(searchParams.get('returnTo'), '')
  const returnTo = requestedReturnTo === '/creation' || requestedReturnTo.startsWith('/creation?')
    ? requestedReturnTo
    : ''
  const libraryUrl = `/voices?tab=${audioType}`
  const exitUrl = returnTo || libraryUrl
  const details = typeDetails[audioType]
  const storedUserId = useMemo(() => getApiUserId(), [])
  const userId = userIdProp.trim() || storedUserId
  const toast = useToast()
  const processedTaskIdsRef = useRef(new Set<string>())
  const bgmDraftsRef = useRef<BgmDraft[]>([])
  const bgmBatchTaskIdsRef = useRef<string[]>([])
  const lastReadyBgmTaskIdRef = useRef('')
  const audioRefs = useRef(new Map<string, HTMLAudioElement>())
  const uploadProgressRef = useRef<UploadProgressView | null>(null)

  const [stage, setStage] = useState<FlowStage>('select')
  const [selectedFiles, setSelectedFiles] = useState<File[]>([])
  const [audioPreviews, setAudioPreviews] = useState<LocalAudioPreview[]>([])
  const [enhanceAudio, setEnhanceAudio] = useState(true)
  const [recognizeText, setRecognizeText] = useState(true)
  const [selectionError, setSelectionError] = useState('')
  const [operationError, setOperationError] = useState('')
  const [pollWarning, setPollWarning] = useState('')
  const [uploadOpen, setUploadOpen] = useState(false)
  const [uploadProgress, setUploadProgress] = useState<UploadProgressView | null>(null)
  const [taskId, setTaskId] = useState('')
  const [taskSnapshot, setTaskSnapshot] = useState<TaskResult<unknown> | null>(null)
  const [restoring, setRestoring] = useState(false)
  const [voiceDraft, setVoiceDraft] = useState<VoiceDraft | null>(null)
  const [voiceName, setVoiceName] = useState('')
  const [referenceText, setReferenceText] = useState('')
  const [emotionDraft, setEmotionDraft] = useState<EmotionDraft | null>(null)
  const [emotionPreset, setEmotionPreset] = useState('')
  const [emotionCustomLabel, setEmotionCustomLabel] = useState('')
  const [emotionDescription, setEmotionDescription] = useState('')
  const [bgmDrafts, setBgmDrafts] = useState<BgmDraft[]>([])
  const [bgmRestoreIncomplete, setBgmRestoreIncomplete] = useState(false)
  const [bgmQueueIndex, setBgmQueueIndex] = useState(0)
  const [completedCount, setCompletedCount] = useState(0)
  const [playingKey, setPlayingKey] = useState('')
  const [confirmIntent, setConfirmIntent] = useState<ConfirmIntent | null>(null)
  const [confirmBusy, setConfirmBusy] = useState(false)
  const [interruptedInfo, setInterruptedInfo] = useState<InterruptedUploadInfo | null>(null)

  useEffect(() => {
    const handleSensitiveConsentAccepted = () => {
      setOperationError((current) => (
        current.includes('声音与肖像信息单独同意')
          ? '单独同意已保存，请重新点击上传；文件将从 0 开始传输。'
          : current
      ))
    }
    window.addEventListener(SENSITIVE_CONSENT_ACCEPTED_EVENT, handleSensitiveConsentAccepted)
    return () => {
      window.removeEventListener(SENSITIVE_CONSENT_ACCEPTED_EVENT, handleSensitiveConsentAccepted)
    }
  }, [])

  useEffect(() => {
    let cancelled = false
    resetLocalState()
    processedTaskIdsRef.current.clear()
    if (!userId) return

    const context = read(userId, details.feature)
    if (context?.phase === 'committing') {
      setStage('commit_unknown')
      return
    }

    const bgmBatch = details.feature === 'bgm'
      ? readBgmRecoveryBatch(userId)
      : null
    if (bgmBatch?.taskIds.length) {
      bgmBatchTaskIdsRef.current = bgmBatch.taskIds
      setRestoring(true)
      setStage('processing')

      void (async () => {
        const settled = await Promise.allSettled(
          bgmBatch.taskIds.map(async (completedTaskId) => ({
            completedTaskId,
            task: await getTaskResult<ProcessBgmReferenceResult>(completedTaskId),
          })),
        )
        if (cancelled) return

        const restoredEntries = settled.flatMap((entry) => {
          if (entry.status !== 'fulfilled') return []
          const { completedTaskId, task } = entry.value
          const result = task.result
          if (
            classifyAudioTaskStatus(task.status) !== 'ready'
            || !result?.tempAudioId
            || !result.audioUrl
          ) {
            return []
          }
          return [{
            completedTaskId,
            draft: {
              ...result,
              name: fileStem(result.sourceAudioFilename) || '背景音乐',
              description: '',
            } satisfies BgmDraft,
          }]
        })
        const incomplete = restoredEntries.length !== bgmBatch.taskIds.length
        const restoredDrafts = restoredEntries.map((entry) => entry.draft)
        replaceBgmDrafts(restoredDrafts)
        setBgmRestoreIncomplete(incomplete)
        if (incomplete) {
          setOperationError('部分已处理草稿暂时未能恢复，请先刷新重试；若草稿已过期，请重新上传。')
        }

        const lastRestored = restoredEntries[restoredEntries.length - 1]
        lastReadyBgmTaskIdRef.current = lastRestored?.completedTaskId || ''
        const currentTaskAlreadyRestored = Boolean(
          context?.task_id
          && restoredEntries.some((entry) => entry.completedTaskId === context.task_id),
        )

        if (restoredDrafts.length > 0 && (!context?.task_id || currentTaskAlreadyRestored)) {
          setRestoring(false)
          setStage('review')
          if (!context?.task_id && !incomplete) {
            setOperationError('后续文件尚未完成上传，已恢复此前处理完成的草稿。')
          }
          persistRecovery(
            'ready_to_confirm',
            lastRestored?.completedTaskId,
            lastRestored?.draft.tempAudioId,
          )
          return
        }

        if (!context) {
          setRestoring(false)
          setStage(restoredDrafts.length > 0 ? 'review' : 'select')
          return
        }
        if (!context.task_id) {
          setRestoring(false)
          setStage(restoredDrafts.length > 0
            ? 'review'
            : context.phase === 'processing'
              ? 'interrupted'
              : 'expired')
          return
        }

        setTaskId(context.task_id)
        setStage('processing')
      })()

      return () => {
        cancelled = true
      }
    }

    if (!context) return
    if (!context.task_id) {
      setStage(context.phase === 'processing' ? 'interrupted' : 'expired')
      return
    }

    setRestoring(true)
    setTaskId(context.task_id)
    setStage('processing')
    return () => {
      cancelled = true
    }
  // Each recovery feature is an independent flow boundary.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [details.feature, userId])

  useEffect(() => {
    const next = selectedFiles.map((file) => {
      const previewMode = localAudioPreviewMode(file)
      return {
        file,
        key: fileIdentity(file),
        url: previewMode === 'browser' ? URL.createObjectURL(file) : '',
        duration: null,
        status: previewMode === 'browser' ? 'loading' as const : 'server-conversion' as const,
      }
    })
    setAudioPreviews(next)
    return () => {
      next.forEach((item) => {
        if (item.url) URL.revokeObjectURL(item.url)
      })
    }
  }, [selectedFiles])

  useEffect(() => () => {
    audioRefs.current.forEach((audio) => {
      audio.pause()
      audio.currentTime = 0
    })
  }, [])

  useTaskPolling<ProcessVoiceReferenceResult | ProcessEmotionReferenceResult | ProcessBgmReferenceResult>({
    taskId,
    intervalMs: 1500,
    onTask: (task) => {
      setTaskSnapshot(task as TaskResult<unknown>)
      setPollWarning('')
      const taskStage = classifyAudioTaskStatus(task.status)
      if (taskStage === 'processing') return
      if (processedTaskIdsRef.current.has(task.task_id)) return
      processedTaskIdsRef.current.add(task.task_id)

      setTaskId('')
      if (taskStage === 'failed') {
        const message = friendlyAudioProcessingTaskError(
          task.error,
          task.error_code,
          audioType,
        )
        setOperationError(message)
        setRestoring(false)
        const readyBgmDrafts = bgmDraftsRef.current
        if (audioType === 'bgm' && readyBgmDrafts.length > 0 && !restoring) {
          const lastDraft = readyBgmDrafts[readyBgmDrafts.length - 1]
          persistRecovery(
            'ready_to_confirm',
            lastReadyBgmTaskIdRef.current || undefined,
            lastDraft?.tempAudioId,
          )
          setStage('review')
        } else {
          setStage('failed')
        }
        return
      }

      if (audioType === 'voice') {
        const result = task.result as ProcessVoiceReferenceResult | null | undefined
        if (!result?.tempAudioId || !result.audioUrl) {
          setOperationError('音色处理已结束，但没有返回可确认的音频草稿。')
          setStage('failed')
          setRestoring(false)
          return
        }
        setVoiceDraft(result)
        setVoiceName(fileStem(result.sourceAudioFilename) || '新音色')
        setReferenceText(result.recognizedText || '')
        setEnhanceAudio(Boolean(result.purificationEnabled))
        setRecognizeText(Boolean(result.recognitionEnabled))
        persistRecovery('ready_to_confirm', task.task_id, result.tempAudioId)
        setStage('review')
        setRestoring(false)
        return
      }

      if (audioType === 'emotion') {
        const result = task.result as ProcessEmotionReferenceResult | null | undefined
        if (!result?.tempAudioId || !result.audioUrl) {
          setOperationError('情感参考处理已结束，但没有返回可确认的音频草稿。')
          setStage('failed')
          setRestoring(false)
          return
        }
        setEmotionDraft(result)
        setEmotionCustomLabel(fileStem(result.sourceAudioFilename))
        setEnhanceAudio(Boolean(result.purificationEnabled))
        persistRecovery('ready_to_confirm', task.task_id, result.tempAudioId)
        setStage('review')
        setRestoring(false)
        return
      }

      const result = task.result as ProcessBgmReferenceResult | null | undefined
      if (!result?.tempAudioId || !result.audioUrl) {
        setOperationError('背景音乐处理已结束，但没有返回可确认的草稿。')
        const readyBgmDrafts = bgmDraftsRef.current
        if (readyBgmDrafts.length > 0) {
          const lastDraft = readyBgmDrafts[readyBgmDrafts.length - 1]
          persistRecovery(
            'ready_to_confirm',
            lastReadyBgmTaskIdRef.current || undefined,
            lastDraft?.tempAudioId,
          )
          setStage('review')
        } else {
          setStage('failed')
        }
        setRestoring(false)
        return
      }
      const draft: BgmDraft = {
        ...result,
        name: fileStem(result.sourceAudioFilename) || '背景音乐',
        description: '',
      }
      const currentBgmDrafts = bgmDraftsRef.current
      const nextBgmDrafts = currentBgmDrafts.some((item) => item.tempAudioId === draft.tempAudioId)
        ? currentBgmDrafts
        : [...currentBgmDrafts, draft]
      replaceBgmDrafts(nextBgmDrafts)
      const nextBatchTaskIds = appendBgmRecoveryTaskId(
        bgmBatchTaskIdsRef.current,
        task.task_id,
      )
      bgmBatchTaskIdsRef.current = nextBatchTaskIds
      if (userId) writeBgmRecoveryBatch(userId, nextBatchTaskIds)
      lastReadyBgmTaskIdRef.current = task.task_id
      persistRecovery('ready_to_confirm', task.task_id, result.tempAudioId)

      const nextIndex = nextBgmQueueIndex(bgmQueueIndex, selectedFiles.length)
      if (!restoring && nextIndex !== null) {
        setRestoring(false)
        void uploadBgmAt(nextIndex)
        return
      }
      setStage('review')
      setRestoring(false)
    },
    onPollError: (error) => {
      if (error instanceof ApiResponseError && error.status === 404) {
        setTaskId('')
        setRestoring(false)
        setOperationError('服务器已找不到这条临时音频任务，请重新上传。')
        setStage('expired')
        if (userId) clearFeature(userId, details.feature)
      }
    },
    onNoticeablePollError: (error) => {
      setPollWarning(`任务状态暂时无法刷新，仍会继续重试${formatTaskPollErrorDetail(error)}`)
      toast.showInfo('网络波动，正在继续恢复后台音频任务。')
    },
  })

  function resetLocalState() {
    stopAllAudio()
    setStage('select')
    setSelectedFiles([])
    setEnhanceAudio(true)
    setRecognizeText(true)
    setSelectionError('')
    setOperationError('')
    setPollWarning('')
    setUploadOpen(false)
    setUploadProgress(null)
    setTaskId('')
    setTaskSnapshot(null)
    setRestoring(false)
    setVoiceDraft(null)
    setVoiceName('')
    setReferenceText('')
    setEmotionDraft(null)
    setEmotionPreset('')
    setEmotionCustomLabel('')
    setEmotionDescription('')
    replaceBgmDrafts([])
    bgmBatchTaskIdsRef.current = []
    lastReadyBgmTaskIdRef.current = ''
    setBgmRestoreIncomplete(false)
    setBgmQueueIndex(0)
    setCompletedCount(0)
    setConfirmIntent(null)
    setConfirmBusy(false)
    setInterruptedInfo(null)
    uploadProgressRef.current = null
  }

  function stopAllAudio() {
    audioRefs.current.forEach((audio) => {
      audio.pause()
      audio.currentTime = 0
    })
    setPlayingKey('')
  }

  function replaceBgmDrafts(next: BgmDraft[]) {
    bgmDraftsRef.current = next
    setBgmDrafts(next)
  }

  function persistRecovery(
    phase: MobileRecoveryPhase,
    nextTaskId?: string,
    draftId?: string,
  ) {
    if (!userId) return
    write({
      version: MOBILE_RECOVERY_CONTEXT_VERSION,
      user_id: userId,
      feature: details.feature,
      phase,
      updated_at: new Date().toISOString(),
      ...(nextTaskId ? { task_id: nextTaskId } : {}),
      ...(draftId ? { draft_id: draftId } : {}),
      step_key: `mobile-${audioType}-onboarding`,
    })
  }

  function handleFileSelection(event: ChangeEvent<HTMLInputElement>) {
    const files = Array.from(event.currentTarget.files ?? [])
    event.currentTarget.value = ''
    setSelectedFiles(files)
    setSelectionError(validateAudioFiles(audioType, files) || '')
    setOperationError('')
    if (stage !== 'select') setStage('select')
  }

  function removeSelectedFile(index: number) {
    setSelectedFiles((current) => {
      const next = current.filter((_, itemIndex) => itemIndex !== index)
      setSelectionError(validateAudioFiles(audioType, next) || '')
      return next
    })
    setOperationError('')
  }

  function updateAudioMetadata(
    key: string,
    patch: Pick<LocalAudioPreview, 'duration' | 'status'>,
  ) {
    setAudioPreviews((current) => current.map((item) => (
      item.key === key ? { ...item, ...patch } : item
    )))
    if (audioType === 'voice' && patch.status === 'ready') {
      setSelectionError(
        mobileVoiceReferenceDurationError(patch.duration)
          || validateAudioFiles(audioType, selectedFiles)
          || '',
      )
    }
  }

  async function startProcessing() {
    const validation = validateAudioFiles(audioType, selectedFiles)
    if (validation) {
      setSelectionError(validation)
      return
    }
    if (audioType === 'voice') {
      const preview = audioPreviews[0]
      if (!preview || preview.status === 'loading') {
        setSelectionError('正在读取音频时长，请稍候。')
        return
      }
      const durationError = mobileVoiceReferenceDurationError(preview.duration)
      if (durationError) {
        setSelectionError(durationError)
        return
      }
    }
    setSelectionError('')
    setOperationError('')
    setPollWarning('')
    setTaskSnapshot(null)
    processedTaskIdsRef.current.clear()

    if (audioType === 'bgm') {
      replaceBgmDrafts([])
      bgmBatchTaskIdsRef.current = []
      lastReadyBgmTaskIdRef.current = ''
      setBgmRestoreIncomplete(false)
      if (userId) clearBgmRecoveryBatch(userId)
      await uploadBgmAt(0)
      return
    }

    const file = selectedFiles[0]
    const initialProgress = createInitialUploadProgress([file])
    uploadProgressRef.current = initialProgress
    setUploadProgress(initialProgress)
    setUploadOpen(true)
    persistRecovery('processing')
    try {
      const task = audioType === 'voice'
        ? await processVoiceReferenceAudio({
            file,
            enhanceAudio,
            recognizeText,
          }, {
            onUploadProgress: (progress) => {
              const next = toUploadProgressView(progress)
              const view = progress.percent >= 1
                ? toUploadProcessingProgress(next)
                : next
              uploadProgressRef.current = view
              setUploadProgress(view)
            },
          })
        : await processEmotionReferenceAudio({
            file,
            enhanceAudio,
          }, {
            onUploadProgress: (progress) => {
              const next = toUploadProgressView(progress)
              const view = progress.percent >= 1
                ? toUploadProcessingProgress(next)
                : next
              uploadProgressRef.current = view
              setUploadProgress(view)
            },
          })

      persistRecovery('processing', task.task_id)
      setTaskId(task.task_id)
      setStage('processing')
    } catch (error) {
      handleUploadFailure(error)
      if (!(error instanceof ApiResponseError)) {
        captureInterruptedUpload(file)
        setStage('interrupted')
      } else if (userId && !isSensitiveConsentRequired(error)) {
        clearFeature(userId, details.feature)
      }
    } finally {
      setUploadOpen(false)
      setUploadProgress(null)
      uploadProgressRef.current = null
    }
  }

  async function uploadBgmAt(index: number) {
    const file = selectedFiles[index]
    if (!file) {
      setOperationError('本地背景音乐队列已失效，请重新选择文件。')
      setStage(index > 0 || bgmDraftsRef.current.length > 0 ? 'review' : 'failed')
      return
    }
    setBgmQueueIndex(index)
    setStage('processing')
    const initialProgress = createInitialUploadProgress([file])
    uploadProgressRef.current = initialProgress
    setUploadProgress(initialProgress)
    setUploadOpen(true)
    persistRecovery('processing')
    try {
      const task = await processBgmReferenceAudio({ file }, {
        onUploadProgress: (progress) => {
          const next = toUploadProgressView(progress)
          const view = progress.percent >= 1
            ? toUploadProcessingProgress(next)
            : next
          uploadProgressRef.current = view
          setUploadProgress(view)
        },
      })
      persistRecovery('processing', task.task_id)
      setTaskId(task.task_id)
    } catch (error) {
      handleUploadFailure(error)
      const readyBgmDrafts = bgmDraftsRef.current
      if (!(error instanceof ApiResponseError) && readyBgmDrafts.length === 0) {
        captureInterruptedUpload(file)
        setStage('interrupted')
      } else if (index > 0 || readyBgmDrafts.length > 0) {
        const lastDraft = readyBgmDrafts[readyBgmDrafts.length - 1]
        persistRecovery(
          'ready_to_confirm',
          lastReadyBgmTaskIdRef.current || taskSnapshot?.task_id,
          lastDraft?.tempAudioId,
        )
        setStage('review')
      } else {
        if (userId && !isSensitiveConsentRequired(error)) clearFeature(userId, details.feature)
        setStage('select')
      }
    } finally {
      setUploadOpen(false)
      setUploadProgress(null)
      uploadProgressRef.current = null
    }
  }

  function captureInterruptedUpload(file: File) {
    const current = uploadProgressRef.current
    const total = current?.total || file.size
    const loaded = Math.min(current?.loaded || 0, total)
    setInterruptedInfo({
      fileName: file.name,
      loaded,
      total,
      percent: total > 0 ? Math.min(1, Math.max(0, loaded / total)) : 0,
    })
  }

  function handleUploadFailure(error: unknown) {
    const message = uploadErrorMessage(error)
    setOperationError(message)
    if (isSensitiveConsentRequired(error)) {
      toast.showInfo('完成声音与肖像信息单独同意后，请从头重新上传。')
    }
  }

  async function commitVoice() {
    if (!voiceDraft?.tempAudioId) {
      setOperationError('音色草稿已失效，请重新上传。')
      return
    }
    if (!voiceName.trim()) {
      setOperationError('请填写音色名称。')
      return
    }
    setOperationError('')
    setStage('committing')
    persistRecovery('committing', taskSnapshot?.task_id, voiceDraft.tempAudioId)
    try {
      await createVoiceLibraryItem({
        name: voiceName.trim(),
        referenceText: referenceText.trim(),
        tempAudioId: voiceDraft.tempAudioId,
      })
      completeFlow(1, '音色已保存到声音素材库。')
    } catch (error) {
      handleSingleCommitFailure(error, voiceDraft.tempAudioId)
    }
  }

  async function commitEmotion() {
    if (!emotionDraft?.tempAudioId) {
      setOperationError('情感参考草稿已失效，请重新上传。')
      return
    }
    const name = resolveEmotionName(emotionCustomLabel, emotionPreset)
    if (!name) {
      setOperationError('请选择预设情感，或填写自定义情感标签。')
      return
    }
    setOperationError('')
    setStage('committing')
    persistRecovery('committing', taskSnapshot?.task_id, emotionDraft.tempAudioId)
    try {
      await createEmotionReferenceItem({
        name,
        description: emotionDescription.trim(),
        tempAudioId: emotionDraft.tempAudioId,
      })
      completeFlow(1, '情感参考已保存。')
    } catch (error) {
      handleSingleCommitFailure(error, emotionDraft.tempAudioId)
    }
  }

  async function commitBgm() {
    if (bgmRestoreIncomplete) {
      setOperationError('部分已处理草稿尚未恢复，不能只保存当前列表；请刷新重试或重新上传。')
      return
    }
    if (!bgmDrafts.length) {
      setOperationError('没有可保存的背景音乐草稿。')
      return
    }
    if (bgmDrafts.some((draft) => !draft.name.trim())) {
      setOperationError('请为每首背景音乐填写名称。')
      return
    }

    setOperationError('')
    setStage('committing')
    persistRecovery('committing', taskSnapshot?.task_id, bgmDrafts[0]?.tempAudioId)
    let savedCount = 0
    try {
      for (const draft of bgmDrafts) {
        await createBgmLibraryItem({
          name: draft.name.trim(),
          description: draft.description.trim(),
          tempAudioId: draft.tempAudioId,
        })
        savedCount += 1
      }
      completeFlow(savedCount, `已保存 ${savedCount} 首背景音乐。`)
    } catch (error) {
      const message = operationErrorMessage(error, '背景音乐保存状态暂时无法确认。')
      setOperationError(message)
      if (savedCount === 0 && error instanceof ApiResponseError && error.status < 500) {
        setStage('review')
        persistRecovery('ready_to_confirm', taskSnapshot?.task_id, bgmDrafts[0]?.tempAudioId)
        return
      }
      setStage('commit_unknown')
      toast.showError('可能已有部分背景音乐保存成功，请先到声音中心核验。')
    }
  }

  function completeFlow(count: number, message: string) {
    if (userId) clearFeature(userId, details.feature)
    if (audioType === 'bgm' && userId) clearBgmRecoveryBatch(userId)
    stopAllAudio()
    setCompletedCount(count)
    setStage('completed')
    toast.showSuccess(message)
  }

  function handleSingleCommitFailure(error: unknown, draftId: string) {
    const message = isSensitiveConsentRequired(error)
      ? '请先完成声音与肖像信息单独同意，然后再次确认保存。'
      : operationErrorMessage(error, '保存状态暂时无法确认。')
    setOperationError(message)
    if (error instanceof ApiResponseError && error.status < 500) {
      setStage('review')
      persistRecovery('ready_to_confirm', taskSnapshot?.task_id, draftId)
      if (isSensitiveConsentRequired(error)) {
        toast.showInfo('完成单独同意后，可以再次确认保存。')
      }
      return
    }
    setStage('commit_unknown')
    toast.showError('保存结果暂时无法确认，请先到声音中心核验。')
  }

  function requestDiscard() {
    setConfirmIntent({ kind: 'discard' })
  }

  async function confirmDiscard() {
    if (!confirmIntent) return
    setConfirmBusy(true)
    try {
      if (userId) clearFeature(userId, details.feature)
      if (audioType === 'bgm' && userId) clearBgmRecoveryBatch(userId)
      resetLocalState()
    } finally {
      setConfirmBusy(false)
    }
  }

  function restartFromZero() {
    if (userId) clearFeature(userId, details.feature)
    if (audioType === 'bgm' && userId) clearBgmRecoveryBatch(userId)
    resetLocalState()
  }

  async function togglePlayback(key: string) {
    const target = audioRefs.current.get(key)
    if (!target) return
    if (playingKey === key) {
      target.pause()
      target.currentTime = 0
      setPlayingKey('')
      return
    }
    audioRefs.current.forEach((audio) => {
      if (audio !== target) {
        audio.pause()
        audio.currentTime = 0
      }
    })
    try {
      await target.play()
      setPlayingKey(key)
    } catch (error) {
      setPlayingKey('')
      toast.showError('当前浏览器无法试听此音频；仍可继续上传，由服务器转换后使用。')
    }
  }

  const currentProcessingFile = audioType === 'bgm'
    ? selectedFiles[bgmQueueIndex]?.name || ''
    : selectedFiles[0]?.name || ''
  const showBgmQueue = (
    stage === 'processing'
    && audioType === 'bgm'
    && selectedFiles.length > 0
  )
  const headerTitle = stage === 'review'
    ? audioType === 'voice'
      ? '确认音色'
      : audioType === 'emotion'
        ? '确认情感参考'
        : '确认背景音乐'
    : details.title

  return (
    <>
      <WizardHeaderOverlay
        title={headerTitle}
        actionLabel={showBgmQueue ? '关闭' : '取消'}
        actionTo={exitUrl}
      />
      <div data-mobile-onboarding="true" className="mx-auto w-full max-w-[430px] px-5 pb-32 pt-5">
        {(stage === 'select' || stage === 'review' || showBgmQueue) && (
          <StepRail type={audioType} currentStep={stage === 'review' ? 1 : 0} />
        )}
        <div
          className={stage === 'review' && audioType === 'bgm' ? 'mt-4' : 'mt-8'}
          aria-busy={uploadOpen || stage === 'processing' || stage === 'committing'}
        >
          {stage === 'select' && (
            <SelectAudioStage
              type={audioType}
              previews={audioPreviews}
              enhanceAudio={enhanceAudio}
              recognizeText={recognizeText}
              selectionError={selectionError}
              operationError={operationError}
              onEnhance={setEnhanceAudio}
              onRecognize={setRecognizeText}
              onSelect={handleFileSelection}
              onRemove={removeSelectedFile}
              onMetadata={updateAudioMetadata}
              registerAudio={(key, node) => registerAudio(audioRefs.current, key, node)}
              playingKey={playingKey}
              onToggle={(key) => void togglePlayback(key)}
              onEnded={() => setPlayingKey('')}
              onStart={() => void startProcessing()}
            />
          )}

          {stage === 'processing' && !showBgmQueue && (
            <ProcessingPlaceholder
              type={audioType}
              taskId={taskId || taskSnapshot?.task_id || ''}
              fileName={currentProcessingFile}
              queueIndex={bgmQueueIndex}
              queueTotal={selectedFiles.length}
              pollWarning={pollWarning}
            />
          )}

          {showBgmQueue && (
            <BgmProcessingQueue
              files={selectedFiles}
              queueIndex={bgmQueueIndex}
              completedCount={bgmDrafts.length}
              pollWarning={pollWarning}
            />
          )}

          {stage === 'review' && audioType === 'voice' && voiceDraft && (
            <VoiceReview
              draft={voiceDraft}
              localPreview={audioPreviews[0] || null}
              name={voiceName}
              referenceText={referenceText}
              playing={playingKey === 'voice'}
              error={operationError}
              registerAudio={(node) => registerAudio(audioRefs.current, 'voice', node)}
              onEnded={() => setPlayingKey('')}
              onToggle={() => void togglePlayback('voice')}
              onName={(value) => {
                setVoiceName(value)
                setOperationError('')
              }}
              onReferenceText={(value) => {
                setReferenceText(value)
                setOperationError('')
              }}
              onCommit={() => void commitVoice()}
              onDiscard={requestDiscard}
            />
          )}

          {stage === 'review' && audioType === 'emotion' && emotionDraft && (
            <EmotionReview
              draft={emotionDraft}
              localPreview={audioPreviews[0] || null}
              preset={emotionPreset}
              customLabel={emotionCustomLabel}
              description={emotionDescription}
              playing={playingKey === 'emotion'}
              error={operationError}
              registerAudio={(node) => registerAudio(audioRefs.current, 'emotion', node)}
              onEnded={() => setPlayingKey('')}
              onToggle={() => void togglePlayback('emotion')}
              onPreset={(value) => {
                setEmotionPreset(value)
                setOperationError('')
              }}
              onCustomLabel={(value) => {
                setEmotionCustomLabel(value)
                setOperationError('')
              }}
              onDescription={(value) => {
                setEmotionDescription(value)
                setOperationError('')
              }}
              onCommit={() => void commitEmotion()}
              onDiscard={requestDiscard}
            />
          )}

          {stage === 'review' && audioType === 'bgm' && (
            <BgmReview
              drafts={bgmDrafts}
              files={selectedFiles}
              error={operationError}
              commitDisabled={bgmRestoreIncomplete}
              onPatch={(tempAudioId, patch) => {
                replaceBgmDrafts(bgmDraftsRef.current.map((draft) => (
                  draft.tempAudioId === tempAudioId ? { ...draft, ...patch } : draft
                )))
                setOperationError('')
              }}
              onCommit={() => void commitBgm()}
              onDiscard={requestDiscard}
            />
          )}

          {stage === 'completed' && (
            <CompletedStage
              type={audioType}
              count={completedCount}
              onAgain={restartFromZero}
              returnTo={returnTo}
            />
          )}

          {stage === 'interrupted' && (
            <UploadInterruptedDialog
              info={interruptedInfo}
              canRetry={selectedFiles.length > 0}
              cancelTo={`/voices?tab=${audioType}`}
              onCancel={restartFromZero}
              onRetry={() => {
                if (!selectedFiles.length) {
                  restartFromZero()
                  return
                }
                setStage('select')
                void startProcessing()
              }}
            />
          )}

          {stage === 'failed' && (
            <RecoveryState
              icon={<CircleAlert size={25} aria-hidden="true" />}
              tone="rose"
              title="服务器未能完成处理"
              description={operationError || '请检查音频后重新上传。'}
              primaryLabel="重新选择音频"
              onPrimary={restartFromZero}
            />
          )}

          {stage === 'expired' && (
            <RecoveryState
              icon={<Clock3 size={25} aria-hidden="true" />}
              tone="amber"
              title="临时草稿已过期"
              description={operationError || '服务器已找不到这条临时任务，请重新上传。'}
              primaryLabel="重新上传"
              onPrimary={restartFromZero}
            />
          )}

          {stage === 'commit_unknown' && (
            <RecoveryState
              icon={<Info size={25} aria-hidden="true" />}
              tone="slate"
              title="保存结果需要核验"
              description={audioType === 'bgm'
                ? '可能已有部分背景音乐保存成功。为避免重复创建，请先到声音中心逐首核验。'
                : '请求可能已在服务器完成。为避免重复创建，请先到声音中心检查结果。'}
              primaryLabel="核验后重新开始"
              onPrimary={requestDiscard}
              secondary={(
                <Link
                  to={`/voices?tab=${audioType}`}
                  className="inline-flex min-h-12 items-center justify-center gap-2 rounded-2xl bg-violet-600 px-5 text-sm font-semibold text-white shadow-lg shadow-violet-200 transition active:scale-[0.985] focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-violet-200"
                >
                  查看声音中心
                  <ArrowRight size={17} aria-hidden="true" />
                </Link>
              )}
            />
          )}
        </div>
      </div>

      <UploadProgressModal
        open={uploadOpen}
        progress={uploadProgress}
        title={uploadTitle(audioType, bgmQueueIndex, selectedFiles.length)}
        description="这里只显示浏览器到服务器的真实传输进度，请保持页面打开。"
        processingTitle="上传完成，等待任务创建"
        processingDescription="任务创建后转入后台处理，不显示虚假百分比或 ETA。"
        accent={details.accent}
      />

      {stage === 'processing' && !uploadOpen && !showBgmQueue && (
        <BusyOverlay
          title={restoring ? '正在恢复音频任务' : processingTitle(audioType)}
          detail={processingDetail(audioType, currentProcessingFile, bgmQueueIndex, selectedFiles.length)}
          message={taskSnapshot?.message}
          nextMessage={taskSnapshot?.next_message}
          progressVisible={false}
          className="fixed inset-0 z-[150] px-4"
          action={(
            <Link
              to={taskId ? `/tasks/${encodeURIComponent(taskId)}` : '/tasks'}
              className="inline-flex min-h-11 items-center gap-2 rounded-xl border border-violet-200 bg-violet-50 px-4 text-sm font-semibold text-violet-700 transition active:scale-[0.98]"
            >
              稍后到任务页查看
              <ArrowRight size={16} aria-hidden="true" />
            </Link>
          )}
        />
      )}

      {stage === 'committing' && (
        <BusyOverlay
          title="正在保存声音素材"
          detail="正在提交已确认的名称与说明，请不要重复操作。"
          progressVisible={false}
          className="fixed inset-0 z-[150] px-4"
        />
      )}

      <ConfirmDialogB
        open={Boolean(confirmIntent)}
        title="放弃这份临时草稿？"
        description={(
          <p>
            尚未保存的音频不会进入素材库；现有接口没有即时删除临时音频的能力，服务器会按临时资源策略清理。
          </p>
        )}
        confirmLabel="放弃草稿"
        busyLabel="正在处理..."
        cancelLabel="继续编辑"
        tone="danger"
        busy={confirmBusy}
        zIndexClassName="z-[190]"
        onConfirm={confirmDiscard}
        onCancel={() => {
          if (!confirmBusy) setConfirmIntent(null)
        }}
      />
    </>
  )
}

function WizardHeaderOverlay({
  title,
  actionLabel,
  actionTo,
}: {
  title: string
  actionLabel: string
  actionTo: string
}) {
  if (typeof document === 'undefined') return null
  return createPortal((
    <div className="pointer-events-none fixed inset-x-0 top-[env(safe-area-inset-top)] z-30 mx-auto h-14 max-w-[1023px]">
      <div className="pointer-events-none absolute inset-y-0 left-14 right-16 flex items-center justify-center bg-white">
        <span className="mobile-onboarding-topbar-title truncate text-slate-950">{title}</span>
      </div>
      <Link
        to={actionTo}
        className="mobile-onboarding-header-action pointer-events-auto absolute inset-y-0 right-3 flex min-h-11 min-w-11 items-center justify-center px-2 text-slate-500 transition active:text-violet-700"
      >
        {actionLabel}
      </Link>
    </div>
  ), document.body)
}

function StepRail({
  type,
  currentStep,
}: {
  type: MobileAudioType
  currentStep: 0 | 1
}) {
  const labels = type === 'voice'
    ? ['上传设置', '命名确认']
    : type === 'emotion'
      ? ['上传设置', '标签确认']
      : ['上传处理', '命名确认']
  return (
    <ol className="mx-auto flex max-w-[270px] items-center" aria-label="添加进度">
      {labels.map((label, index) => {
        const complete = index < currentStep
        const active = index === currentStep
        return (
          <li
            key={label}
            aria-current={active ? 'step' : undefined}
            className={`flex items-center ${index === 0 ? 'flex-1' : ''}`}
          >
            <span className={`mobile-onboarding-step-number flex h-6 w-6 shrink-0 items-center justify-center rounded-full border ${
              active
                ? 'border-violet-600 bg-violet-600 text-white'
                : complete
                  ? 'border-violet-400 bg-white text-violet-600'
                  : 'border-slate-300 bg-white text-slate-400'
            }`}>
              {complete ? <Check size={14} strokeWidth={2.5} aria-label={`${label}已完成`} /> : index + 1}
            </span>
            <span className={`mobile-onboarding-step-label ml-2 whitespace-nowrap ${
              active || complete ? 'font-semibold text-violet-600' : 'font-normal text-slate-400'
            }`}>
              {label}
            </span>
            {index === 0 && <span className="mx-4 h-px min-w-8 flex-1 bg-slate-200" aria-hidden="true" />}
          </li>
        )
      })}
    </ol>
  )
}

function SelectAudioStage({
  type,
  previews,
  enhanceAudio,
  recognizeText,
  selectionError,
  operationError,
  onEnhance,
  onRecognize,
  onSelect,
  onRemove,
  onMetadata,
  registerAudio,
  playingKey,
  onToggle,
  onEnded,
  onStart,
}: {
  type: MobileAudioType
  previews: LocalAudioPreview[]
  enhanceAudio: boolean
  recognizeText: boolean
  selectionError: string
  operationError: string
  onEnhance: (value: boolean) => void
  onRecognize: (value: boolean) => void
  onSelect: (event: ChangeEvent<HTMLInputElement>) => void
  onRemove: (index: number) => void
  onMetadata: (key: string, patch: Pick<LocalAudioPreview, 'duration' | 'status'>) => void
  registerAudio: (key: string, node: HTMLAudioElement | null) => void
  playingKey: string
  onToggle: (key: string) => void
  onEnded: () => void
  onStart: () => void
}) {
  const Icon = type === 'voice' ? Mic : type === 'emotion' ? AudioLines : Music2
  const title = type === 'voice'
    ? '上传音色样本'
    : type === 'emotion'
      ? '上传情感参考'
      : '选择背景音乐'
  const helper = type === 'voice'
    ? VOICE_REFERENCE_GUIDANCE
    : type === 'emotion'
      ? '上传一段情绪表达清晰、背景安静的参考音频。'
      : '可一次选择多首音乐，系统会按顺序上传并处理。'
  const durationInfo = type === 'voice'
    ? mobileVoiceReferenceDurationInfo(previews[0]?.duration)
    : null
  return (
    <section>
      <h2 className="mobile-onboarding-page-title text-slate-950">{title}</h2>
      <p className="mobile-onboarding-body mt-2 text-slate-500">{helper}</p>

      <label className={`mobile-onboarding-dropzone mt-3 flex cursor-pointer flex-col items-center justify-center border border-dashed border-violet-300 bg-white px-6 py-8 text-center transition active:bg-violet-50 focus-within:ring-4 focus-within:ring-violet-100 ${
        type === 'emotion' ? 'min-h-[202px]' : 'min-h-[182px]'
      }`}>
        <input
          type="file"
          accept={type === 'bgm' ? BGM_AUDIO_UPLOAD_ACCEPT : REFERENCE_AUDIO_UPLOAD_ACCEPT}
          multiple={type === 'bgm'}
          onChange={onSelect}
          className="sr-only"
        />
        <span className="relative flex h-12 w-12 items-center justify-center text-violet-600">
          <Icon size={35} strokeWidth={type === 'emotion' ? 2.1 : 1.9} aria-hidden="true" />
          <span className="absolute -bottom-1 -right-1 flex h-5 w-5 items-center justify-center rounded-full border-2 border-white bg-violet-600 text-white">
            <Plus size={12} strokeWidth={3} aria-hidden="true" />
          </span>
        </span>
        <span className="mobile-onboarding-card-title mt-3 text-violet-600">选择音频</span>
        <span className="mobile-onboarding-meta mt-2 text-slate-400">
          {type === 'bgm' ? SUPPORTED_BGM_AUDIO_FORMATS_TEXT : SUPPORTED_REFERENCE_AUDIO_FORMATS_TEXT}，单个不超过 50 MB
        </span>
      </label>

      {previews.length > 0 && (
        <ul className="mt-4 space-y-2">
          {previews.map((item, index) => {
            const key = `selected:${item.key}`
            const playing = playingKey === key
            return (
              <li key={item.key} className="mobile-onboarding-card flex items-center gap-3 border border-slate-200 bg-white p-2">
                <button
                  type="button"
                  aria-label={playing ? `停止播放 ${item.file.name}` : `播放 ${item.file.name}`}
                  onClick={() => onToggle(key)}
                  disabled={item.status !== 'ready'}
                  className="flex h-11 w-11 shrink-0 items-center justify-center rounded-full bg-violet-100 text-violet-800 disabled:cursor-not-allowed disabled:bg-slate-100 disabled:text-slate-400"
                >
                  {playing
                    ? <Pause size={17} fill="currentColor" aria-hidden="true" />
                    : <Play size={17} className="ml-0.5" fill="currentColor" aria-hidden="true" />}
                </button>
                <div className="min-w-0 flex-1">
                  <div className="mobile-onboarding-card-title truncate text-slate-800">{item.file.name}</div>
                  <div className="mobile-onboarding-meta mt-1 text-slate-500">
                    {formatUploadBytes(item.file.size)}
                    {item.duration != null ? ` · ${formatDuration(item.duration)}` : ''}
                  </div>
                  <div className={`mobile-onboarding-status mt-1 ${
                    item.status === 'server-conversion' ? 'text-amber-600' : item.status === 'ready' ? 'text-emerald-600' : 'text-slate-400'
                  }`}>
                    {item.status === 'server-conversion'
                      ? SERVER_CONVERSION_PREVIEW_MESSAGE
                      : item.status === 'ready'
                        ? '格式检查通过，可在本机试听'
                        : '正在读取音频信息…'}
                  </div>
                </div>
                <button
                  type="button"
                  aria-label={`移除 ${item.file.name}`}
                  onClick={() => onRemove(index)}
                  className="flex h-11 w-11 shrink-0 items-center justify-center rounded-full text-slate-500 transition active:bg-rose-50 active:text-rose-600"
                >
                  <X size={19} aria-hidden="true" />
                </button>
                {item.url && item.status !== 'server-conversion' ? (
                  <audio
                    ref={(node) => registerAudio(key, node)}
                    src={item.url}
                    preload="metadata"
                    onLoadedMetadata={(event) => {
                      const duration = event.currentTarget.duration
                      onMetadata(item.key, {
                        duration: Number.isFinite(duration) ? duration : null,
                        status: 'ready',
                      })
                    }}
                    onError={() => onMetadata(item.key, { duration: null, status: 'server-conversion' })}
                    onEnded={onEnded}
                    className="hidden"
                  />
                ) : null}
              </li>
            )
          })}
        </ul>
      )}

      {durationInfo && !selectionError && (
        <div
          role="status"
          aria-live="polite"
          className="mobile-onboarding-status mt-4 flex items-start gap-2 rounded-md border border-violet-200 bg-violet-50 px-3.5 py-2 text-violet-700"
        >
          <Info size={16} className="mt-0.5 shrink-0" aria-hidden="true" />
          <span>{durationInfo}</span>
        </div>
      )}
      {selectionError && <InlineError message={selectionError} />}

      {type !== 'bgm' && (
        <>
          <h3 className="mobile-onboarding-section-title mt-6 text-slate-950">处理设置</h3>
          <div className="mobile-onboarding-card mt-3 divide-y divide-slate-100 border border-slate-200 bg-white px-3">
            <ToggleRow
              title="智能提纯"
              description={type === 'voice' ? '降低噪声并保留清晰人声' : '降低背景噪声并保留情绪细节'}
              checked={enhanceAudio}
              onChange={onEnhance}
            />
            {type === 'voice' && (
              <ToggleRow
                title="语音识别（ASR）"
                description="生成参考文本，保存前可校对"
                checked={recognizeText}
                onChange={onRecognize}
              />
            )}
          </div>
        </>
      )}

      {type === 'emotion' && (
        <>
          <div className="mobile-onboarding-status mobile-onboarding-card mt-4 flex items-start gap-2 border border-violet-200 bg-violet-50 px-3 py-3 text-violet-700">
            <Info size={16} className="mt-0.5 shrink-0" aria-hidden="true" />
            <span>处理完成后再选择情感标签和填写说明。</span>
          </div>
          <p className="mobile-onboarding-meta mt-4 flex items-start gap-2 text-slate-400">
            <Info size={15} className="mt-0.5 shrink-0" aria-hidden="true" />
            此流程不会生成语音识别文本。
          </p>
        </>
      )}

      {operationError && <InlineError message={operationError} />}

      {type === 'voice' && (
        <p className="mobile-onboarding-meta mt-5 flex items-start gap-2 text-slate-400">
          <Info size={15} className="mt-0.5 shrink-0" aria-hidden="true" />
          上传完成后将进入后台处理，请勿把上传 100% 当作处理完成。
        </p>
      )}

      <WizardBottomBar>
        <button
          type="button"
          onClick={onStart}
          disabled={
            !previews.length
            || Boolean(selectionError)
            || (type === 'voice' && previews.some((item) => item.status === 'loading'))
          }
          className="mobile-onboarding-cta inline-flex min-h-[52px] w-full items-center justify-center bg-gradient-to-r from-violet-600 to-indigo-600 px-5 text-white transition active:scale-[0.99] disabled:cursor-not-allowed disabled:bg-none disabled:bg-slate-300 disabled:text-slate-500"
        >
          {type === 'bgm' ? `上传并处理 ${previews.length} 首` : '上传并处理'}
        </button>
      </WizardBottomBar>
    </section>
  )
}

function ToggleRow({
  title,
  description,
  checked,
  onChange,
}: {
  title: string
  description: string
  checked: boolean
  onChange: (checked: boolean) => void
}) {
  return (
    <div className="flex min-h-[60px] items-center gap-4 py-2">
      <div className="min-w-0 flex-1">
        <div className="mobile-onboarding-card-title text-slate-900">{title}</div>
        <div className="mobile-onboarding-meta mt-0.5 text-slate-500">{description}</div>
      </div>
      <button
        type="button"
        role="switch"
        aria-checked={checked}
        aria-label={title}
        onClick={() => onChange(!checked)}
        className="relative flex h-11 w-14 shrink-0 items-center justify-center rounded-full focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-violet-200"
      >
        <span className={`relative h-7 w-11 rounded-full transition-colors ${
          checked ? 'bg-violet-600' : 'bg-slate-300'
        }`}>
          <span className={`absolute left-0 top-1 h-5 w-5 rounded-full bg-white shadow-sm transition-transform ${
            checked ? 'translate-x-5' : 'translate-x-1'
          }`} />
        </span>
      </button>
    </div>
  )
}

function BgmProcessingQueue({
  files,
  queueIndex,
  completedCount,
  pollWarning,
}: {
  files: File[]
  queueIndex: number
  completedCount: number
  pollWarning: string
}) {
  const total = files.length
  const currentPosition = Math.min(total, Math.max(1, queueIndex + 1))
  return (
    <section>
      <h2 className="mobile-onboarding-page-title text-slate-950">
        正在处理 {total} 首音乐
      </h2>
      <p className="mobile-onboarding-body mt-2 text-slate-500">所选文件将按顺序上传并处理。</p>

      <div className="mobile-onboarding-field-label mt-6 flex items-center gap-1 font-normal text-slate-500">
        队列进度 <span className="font-semibold text-violet-600">{currentPosition}</span> / {total}
      </div>
      <div
        role="status"
        aria-label={`背景音乐队列正在处理第 ${currentPosition} 首，共 ${total} 首`}
        className="mt-2 h-1.5 overflow-hidden rounded-full bg-slate-200"
      >
        <div
          className="h-full rounded-full bg-[repeating-linear-gradient(115deg,#6d28d9_0,#6d28d9_8px,#7c3aed_8px,#7c3aed_14px)] transition-[width]"
          style={{ width: `${total > 0 ? (currentPosition / total) * 100 : 0}%` }}
        />
      </div>

      <ul className="mt-5 divide-y divide-slate-200">
        {files.map((file, index) => {
          const completed = index < queueIndex || index < completedCount
          const processing = index === queueIndex && !completed
          return (
            <li key={fileIdentity(file)} className="flex items-center gap-4 py-4">
              <span className={`flex h-11 w-11 shrink-0 items-center justify-center rounded-full ${
                completed
                  ? 'bg-emerald-100 text-emerald-600'
                  : processing
                    ? 'bg-violet-50 text-violet-600'
                    : 'bg-slate-100 text-slate-500'
              }`}>
                {completed
                  ? <Check size={20} strokeWidth={2.5} aria-hidden="true" />
                  : processing
                    ? <LoaderCircle size={22} className="animate-spin" aria-hidden="true" />
                    : <Clock3 size={20} aria-hidden="true" />}
              </span>
              <div className="min-w-0 flex-1">
                <div className="mobile-onboarding-card-title truncate text-slate-900">{file.name}</div>
                <div className="mobile-onboarding-meta mt-1 text-slate-500">
                  {formatUploadBytes(file.size)} · {audioFormatLabel(file.name)}
                </div>
              </div>
              <span className={`mobile-onboarding-status shrink-0 ${
                completed ? 'text-emerald-600' : processing ? 'text-violet-600' : 'text-slate-500'
              }`}>
                {completed ? '处理完成' : processing ? '正在解析音频…' : '等待处理'}
              </span>
            </li>
          )
        })}
      </ul>

      <div className="mt-5">
        <h3 className="mobile-onboarding-field-label text-slate-800">文件规则</h3>
        <p className="mobile-onboarding-meta mt-2 text-slate-500">
          支持 MP3 / WAV / M4A / AAC / FLAC / OGG，每个不超过 50 MB。
        </p>
      </div>
      <div className="mobile-onboarding-status mobile-onboarding-card mt-4 flex items-start gap-2 border border-violet-100 bg-violet-50 px-3 py-3 text-violet-600">
        <Info size={16} className="mt-0.5 shrink-0" aria-hidden="true" />
        <span>已创建的后台任务离开本页仍会继续；尚未上传的队列需保持页面打开。</span>
      </div>
      {pollWarning && <InlineError message={pollWarning} tone="amber" />}
      <WizardBottomBar>
        <button
          type="button"
          disabled
          className="mobile-onboarding-cta inline-flex min-h-[52px] w-full items-center justify-center bg-slate-200 px-5 text-slate-500"
        >
          处理完成后继续确认
        </button>
      </WizardBottomBar>
    </section>
  )
}

function ProcessingPlaceholder({
  type,
  taskId,
  fileName,
  queueIndex,
  queueTotal,
  pollWarning,
}: {
  type: MobileAudioType
  taskId: string
  fileName: string
  queueIndex: number
  queueTotal: number
  pollWarning: string
}) {
  return (
    <section className="min-h-[52dvh] pt-4 text-center">
      <span className="mx-auto flex h-14 w-14 items-center justify-center rounded-2xl bg-violet-100 text-violet-700">
        <WandSparkles size={25} aria-hidden="true" />
      </span>
      <h3 className="mt-4 text-lg font-semibold text-slate-950">音频正在后台处理</h3>
      <p className="mt-2 text-sm font-normal leading-6 text-slate-500">
        {type === 'bgm' && queueTotal > 0
          ? `当前第 ${queueIndex + 1}/${queueTotal} 首：${fileName || '背景音乐'}`
          : fileName || '页面刷新或离开不会取消已经创建的后台任务。'}
      </p>
      {taskId && (
        <p className="mt-3 break-all font-mono text-[11px] text-slate-400">任务 {taskId}</p>
      )}
      {pollWarning && <InlineError message={pollWarning} tone="amber" />}
    </section>
  )
}

function VoiceReview({
  draft,
  localPreview,
  name,
  referenceText,
  playing,
  error,
  registerAudio,
  onEnded,
  onToggle,
  onName,
  onReferenceText,
  onCommit,
  onDiscard,
}: {
  draft: VoiceDraft
  localPreview: LocalAudioPreview | null
  name: string
  referenceText: string
  playing: boolean
  error: string
  registerAudio: (node: HTMLAudioElement | null) => void
  onEnded: () => void
  onToggle: () => void
  onName: (value: string) => void
  onReferenceText: (value: string) => void
  onCommit: () => void
  onDiscard: () => void
}) {
  const optimizedMessage = draft.referenceOptimized
    ? (
        Number.isFinite(draft.sourceDurationSeconds)
        && Number.isFinite(draft.preparedDurationSeconds)
          ? optimizedVoiceReferenceMessage(
              Number(draft.sourceDurationSeconds),
              Number(draft.preparedDurationSeconds),
            )
          : `参考音频较长，已自动优化为约 ${VOICE_REFERENCE_TARGET_SECONDS} 秒参考片段。`
      )
    : ''
  return (
    <section>
      <ReviewStatusBanner message={optimizedMessage || '音频处理完成，可以试听并校对。'} />
      <AudioPreview
        audioUrl={resolveVoiceLibraryAudioUrl(draft.audioUrl)}
        fileName={draft.sourceAudioFilename}
        subtitle={[
          localPreview?.duration != null ? formatDuration(localPreview.duration) : '',
          draft.purificationEnabled ? '智能提纯已完成' : '保留原始音频',
        ].filter(Boolean).join(' · ')}
        playing={playing}
        registerAudio={registerAudio}
        onEnded={onEnded}
        onToggle={onToggle}
        tone="purple"
      />

      <label className="mt-5 block">
        <span className="mobile-onboarding-field-label text-slate-800">
          音色名称 <span className="text-rose-500">*</span>
        </span>
        <input
          type="text"
          maxLength={80}
          value={name}
          onChange={(event) => onName(event.target.value)}
          className="mobile-onboarding-input mt-2 h-11 w-full border border-slate-200 bg-white text-slate-900 outline-none transition placeholder:text-slate-400 focus:border-violet-400 focus:ring-4 focus:ring-violet-500/10"
          placeholder="例如：知性女声"
        />
      </label>

      <label className="mt-3 block">
        <span className="mobile-onboarding-field-label text-slate-800">
          参考文本 <span className="font-medium text-slate-500">（选填）</span>
        </span>
        <textarea
          rows={6}
          maxLength={5000}
          value={referenceText}
          onChange={(event) => onReferenceText(event.target.value)}
          className="mobile-onboarding-input mt-2 h-40 w-full resize-none border border-slate-200 bg-white py-3 text-slate-900 outline-none transition placeholder:text-slate-400 focus:border-violet-400 focus:ring-4 focus:ring-violet-500/10"
          placeholder="核对识别结果，或输入音频中的原文"
        />
        <span className="mobile-onboarding-meta mt-2 block text-slate-400">
          {draft.recognitionEnabled ? '参考文本来自语音识别，可在保存前修改。' : 'ASR 已关闭，可按需手动填写。'}
        </span>
      </label>

      <div className="mobile-onboarding-meta mobile-onboarding-card mt-3 flex items-center gap-2 border border-slate-200 bg-white px-3 py-3 text-slate-500">
        <Info size={16} className="shrink-0" aria-hidden="true" />
        <span>
          样本时长 {localPreview?.duration != null ? formatDuration(localPreview.duration) : '未返回'}
          {localPreview ? ` · 文件大小 ${formatUploadBytes(localPreview.file.size)}` : ''}
        </span>
      </div>
      <p className="mobile-onboarding-meta mt-5 flex items-start gap-2 text-slate-400">
        <Info size={15} className="mt-0.5 shrink-0" aria-hidden="true" />
        保存后可在声音中心试听、重命名或更新参考文本。
      </p>
      {error && <InlineError message={error} />}
      <ReviewActions confirmLabel="保存音色" onConfirm={onCommit} onDiscard={onDiscard} />
    </section>
  )
}

function EmotionReview({
  draft,
  localPreview,
  preset,
  customLabel,
  description,
  playing,
  error,
  registerAudio,
  onEnded,
  onToggle,
  onPreset,
  onCustomLabel,
  onDescription,
  onCommit,
  onDiscard,
}: {
  draft: EmotionDraft
  localPreview: LocalAudioPreview | null
  preset: string
  customLabel: string
  description: string
  playing: boolean
  error: string
  registerAudio: (node: HTMLAudioElement | null) => void
  onEnded: () => void
  onToggle: () => void
  onPreset: (value: string) => void
  onCustomLabel: (value: string) => void
  onDescription: (value: string) => void
  onCommit: () => void
  onDiscard: () => void
}) {
  const resolvedName = resolveEmotionName(customLabel, preset)
  return (
    <section>
      <ReviewStatusBanner message="音频处理完成，可以试听并填写标签。" />
      <AudioPreview
        audioUrl={resolveEmotionReferenceAudioUrl(draft.audioUrl)}
        fileName={draft.sourceAudioFilename}
        subtitle={[
          localPreview?.duration != null ? formatDuration(localPreview.duration) : '',
          draft.purificationEnabled ? '智能提纯已完成' : '保留原始音频',
        ].filter(Boolean).join(' · ')}
        playing={playing}
        registerAudio={registerAudio}
        onEnded={onEnded}
        onToggle={onToggle}
        tone="purple"
      />

      <label className="mt-5 block">
        <span className="mobile-onboarding-field-label text-slate-800">
          情感名称 <span className="text-rose-500">*</span>
        </span>
        <input
          type="text"
          maxLength={80}
          value={resolvedName}
          onChange={(event) => {
            onPreset('')
            onCustomLabel(event.target.value)
          }}
          className="mobile-onboarding-input mt-2 h-12 w-full border border-slate-200 bg-white text-slate-900 outline-none transition placeholder:text-slate-400 focus:border-violet-400 focus:ring-4 focus:ring-violet-500/10"
          placeholder="例如：温柔安抚"
        />
      </label>

      <fieldset className="mt-5">
        <legend className="mobile-onboarding-field-label text-slate-800">
          选择情感标签 <span className="text-rose-500">*</span>
        </legend>
        <div className="mt-3 grid grid-cols-4 gap-3">
          {[...EMOTION_PRESET_LABELS, '自定义'].map((item) => {
            const active = item === '自定义'
              ? Boolean(customLabel.trim())
              : preset === item && !customLabel.trim()
            return (
              <button
                key={item}
                type="button"
                aria-pressed={active}
                onClick={() => {
                  if (item === '自定义') {
                    onPreset('')
                    if (!customLabel.trim()) onCustomLabel('')
                    return
                  }
                  onPreset(item)
                  onCustomLabel('')
                }}
                className={`mobile-onboarding-cta min-h-12 px-2 font-medium transition focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-violet-100 ${
                  active
                    ? 'bg-gradient-to-r from-violet-600 to-indigo-600 text-white'
                    : 'border border-slate-200 bg-white text-slate-700 active:bg-violet-50'
                }`}
              >
                {active && item !== '自定义' ? '✓ ' : ''}{item}
              </button>
            )
          })}
        </div>
      </fieldset>

      <label className="mt-5 block">
        <span className="mobile-onboarding-field-label text-slate-800">
          说明 <span className="font-medium text-slate-500">（选填）</span>
        </span>
        <textarea
          rows={5}
          maxLength={200}
          value={description}
          onChange={(event) => onDescription(event.target.value)}
          className="mobile-onboarding-input mt-2 h-32 w-full resize-none border border-slate-200 bg-white py-3 text-slate-900 outline-none transition placeholder:text-slate-400 focus:border-violet-400 focus:ring-4 focus:ring-violet-500/10"
          placeholder="例如：语气轻柔、节奏舒缓，适合陪伴与安抚类内容。"
        />
        <span className="mobile-onboarding-meta -mt-7 mr-3 block text-right text-slate-400">{description.length}/200</span>
      </label>

      <p className="mobile-onboarding-meta mt-4 text-slate-400">
        保存后可在声音中心试听、编辑名称或说明。
      </p>
      {error && <InlineError message={error} />}
      <ReviewActions confirmLabel="保存情感参考" onConfirm={onCommit} onDiscard={onDiscard} />
    </section>
  )
}

function BgmReview({
  drafts,
  files,
  error,
  commitDisabled,
  onPatch,
  onCommit,
  onDiscard,
}: {
  drafts: BgmDraft[]
  files: File[]
  error: string
  commitDisabled: boolean
  onPatch: (tempAudioId: string, patch: Partial<Pick<BgmDraft, 'name' | 'description'>>) => void
  onCommit: () => void
  onDiscard: () => void
}) {
  return (
    <section>
      <ReviewStatusBanner message={`${drafts.length} 首音乐处理完成，请逐首确认名称。`} />
      <p className="mobile-onboarding-meta mt-3 text-slate-500">BGM 名称为必填，说明可选填。</p>
      <div className="mt-2 divide-y divide-slate-200 border-t border-slate-200">
        {drafts.map((draft, index) => {
          const localFile = findAudioFile(files, draft.sourceAudioFilename, index)
          return (
            <article key={draft.tempAudioId} className="grid grid-cols-[40px_minmax(0,1fr)] gap-3 py-1">
              <span className="mt-0.5 flex h-6 w-6 items-center justify-center rounded-full bg-violet-600 text-xs font-black text-white">
                {index + 1}
              </span>
              <div className="min-w-0">
                <div className="mobile-onboarding-card-title truncate text-slate-900">{draft.sourceAudioFilename}</div>
                <div className="mobile-onboarding-meta mt-1 text-slate-500">
                  {localFile ? `${formatUploadBytes(localFile.size)} · ` : ''}{audioFormatLabel(draft.sourceAudioFilename)}
                </div>
                <label className="block">
                  <span className="mobile-onboarding-field-label block text-slate-700">
                    BGM 名称 <span className="text-rose-500">*</span>
                  </span>
                  <input
                    type="text"
                    maxLength={80}
                    value={draft.name}
                    onChange={(event) => onPatch(draft.tempAudioId, { name: event.target.value })}
                    className="mobile-onboarding-input mt-1 h-11 w-full border border-slate-200 bg-white text-slate-900 outline-none transition placeholder:text-slate-400 focus:border-violet-400 focus:ring-4 focus:ring-violet-500/10"
                    placeholder="输入背景音乐名称"
                  />
                </label>
                <label className="block">
                  <span className="mobile-onboarding-field-label block text-slate-700">说明（选填）</span>
                  <input
                    type="text"
                    maxLength={5000}
                    value={draft.description}
                    onChange={(event) => onPatch(draft.tempAudioId, { description: event.target.value })}
                    className="mobile-onboarding-input mt-1 h-11 w-full border border-slate-200 bg-white text-slate-900 outline-none transition placeholder:text-slate-400 focus:border-violet-400 focus:ring-4 focus:ring-violet-500/10"
                    placeholder="添加说明"
                  />
                </label>
              </div>
            </article>
          )
        })}
      </div>
      <p className="mobile-onboarding-meta mt-4 text-slate-400">
        保存后可在声音中心继续编辑名称和说明。
      </p>
      {error && <InlineError message={error} tone="amber" />}
      <ReviewActions
        confirmLabel={`保存 ${drafts.length} 首音乐`}
        confirmDisabled={commitDisabled}
        onConfirm={onCommit}
        onDiscard={onDiscard}
      />
    </section>
  )
}

function ReviewStatusBanner({ message }: { message: string }) {
  return (
    <div className="mobile-onboarding-status flex items-center gap-2 rounded-md border border-emerald-100 bg-emerald-50 px-3 py-2.5 text-emerald-700">
      <CheckCircle2 size={16} className="shrink-0" aria-hidden="true" />
      {message}
    </div>
  )
}

function AudioPreview({
  audioUrl,
  fileName,
  subtitle,
  playing,
  registerAudio,
  onEnded,
  onToggle,
  tone,
}: {
  audioUrl: string
  fileName: string
  subtitle?: string
  playing: boolean
  registerAudio: (node: HTMLAudioElement | null) => void
  onEnded: () => void
  onToggle: () => void
  tone: 'purple' | 'pink' | 'emerald'
}) {
  const toneClass = tone === 'pink'
    ? 'bg-pink-600 shadow-pink-100'
    : tone === 'emerald'
      ? 'bg-emerald-600 shadow-emerald-100'
      : 'bg-violet-600 shadow-violet-100'
  return (
    <div className="mobile-onboarding-card mt-4 flex items-center gap-3 border border-slate-200 bg-white p-2.5">
      <button
        type="button"
        aria-label={playing ? `停止播放 ${fileName}` : `播放 ${fileName}`}
        onClick={onToggle}
        className={`flex h-12 w-12 shrink-0 items-center justify-center rounded-full text-white shadow-lg transition active:scale-95 focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-violet-200 ${toneClass}`}
      >
        {playing
          ? <Pause size={19} fill="currentColor" aria-hidden="true" />
          : <Play size={19} className="ml-0.5" fill="currentColor" aria-hidden="true" />}
      </button>
      <div className="min-w-0 flex-1">
        <div className="mobile-onboarding-card-title truncate text-slate-900">{fileName || '处理后的音频'}</div>
        {subtitle && <div className="mobile-onboarding-meta mt-1 text-slate-500">{subtitle}</div>}
      </div>
      <audio
        ref={registerAudio}
        src={audioUrl}
        preload="metadata"
        onEnded={onEnded}
        className="hidden"
      />
    </div>
  )
}

function ReviewActions({
  confirmLabel,
  confirmDisabled = false,
  onConfirm,
  onDiscard,
}: {
  confirmLabel: string
  confirmDisabled?: boolean
  onConfirm: () => void
  onDiscard: () => void
}) {
  return (
    <WizardBottomBar columns>
      <button
        type="button"
        onClick={onDiscard}
        className="mobile-onboarding-cta inline-flex min-h-[52px] items-center justify-center border border-violet-500 bg-white px-4 text-violet-600 transition active:bg-violet-50"
      >
        重新上传
      </button>
      <button
        type="button"
        onClick={onConfirm}
        disabled={confirmDisabled}
        className="mobile-onboarding-cta inline-flex min-h-[52px] items-center justify-center bg-gradient-to-r from-violet-600 to-indigo-600 px-4 text-white transition active:scale-[0.99] disabled:cursor-not-allowed disabled:bg-none disabled:bg-slate-300 disabled:text-slate-500"
      >
        {confirmLabel}
      </button>
    </WizardBottomBar>
  )
}

function WizardBottomBar({
  children,
  columns = false,
}: {
  children: ReactNode
  columns?: boolean
}) {
  return (
    <div className="fixed inset-x-0 bottom-0 z-30 mx-auto max-w-[1023px] border-t border-slate-200 bg-white pb-[max(18px,env(safe-area-inset-bottom))] pt-3">
      <div className={`mx-auto w-full max-w-[430px] px-5 ${columns ? 'grid grid-cols-2 gap-3' : ''}`}>
        {children}
      </div>
    </div>
  )
}

function UploadInterruptedDialog({
  info,
  canRetry,
  cancelTo,
  onCancel,
  onRetry,
}: {
  info: InterruptedUploadInfo | null
  canRetry: boolean
  cancelTo: string
  onCancel: () => void
  onRetry: () => void
}) {
  const percent = Math.round(Math.min(1, Math.max(0, info?.percent || 0)) * 100)
  return createPortal((
    <div
      role="dialog"
      aria-modal="true"
      aria-labelledby="audio-upload-interrupted-title"
      className="fixed inset-0 z-[140] flex items-center justify-center bg-slate-950/50 px-5 py-8"
    >
      <div className="w-full max-w-[310px] -translate-y-1.5 rounded-xl bg-white px-5 pb-4 pt-9 text-center shadow-2xl">
        <span className="relative mx-auto flex h-[52px] w-[52px] items-center justify-center rounded-lg bg-rose-500 text-white">
          <FileAudio2 size={26} aria-hidden="true" />
          <span className="absolute -bottom-1 -right-1 flex h-6 w-6 items-center justify-center rounded-full border-2 border-white bg-rose-500">
            <X size={14} strokeWidth={3} aria-hidden="true" />
          </span>
        </span>
        <h2 id="audio-upload-interrupted-title" className="mt-5 text-xl font-semibold text-slate-950">
          上传已中断
        </h2>
        <p className="mt-1 text-sm font-normal text-slate-500">文件未完整传输到服务器。</p>

        {info ? (
          <>
            <div className="mt-5 flex h-14 items-center gap-3 rounded-lg bg-slate-50 px-3 text-left">
              <FileAudio2 size={18} className="shrink-0 text-slate-500" aria-hidden="true" />
              <div className="min-w-0">
                <div className="truncate text-xs font-semibold text-slate-700">{info.fileName}</div>
                <div className="mt-1 text-xs text-slate-400">
                  已上传 {formatUploadBytes(info.loaded)} / {formatUploadBytes(info.total)}
                </div>
              </div>
            </div>
            <div className="mt-3 text-lg font-black leading-6 text-violet-600">{percent}%</div>
            <div
              className="mt-1.5 h-1.5 overflow-hidden rounded-full bg-slate-200"
              role="progressbar"
              aria-label={`中断前已上传 ${percent}%`}
              aria-valuemin={0}
              aria-valuemax={100}
              aria-valuenow={percent}
            >
              <div className="h-full rounded-full bg-violet-600" style={{ width: `${percent}%` }} />
            </div>
          </>
        ) : (
          <div className="mt-5 rounded-lg bg-slate-50 px-3 py-3 text-xs font-normal leading-5 text-slate-500">
            页面刷新后无法保留本地文件，请重新选择原音频。
          </div>
        )}

        <div className="mt-7 flex h-[34px] items-center gap-1.5 rounded-lg bg-rose-50 px-2.5 text-left text-[11px] font-semibold leading-4 text-rose-600">
          <AlertCircle size={15} className="shrink-0" aria-hidden="true" />
          <span className="whitespace-nowrap">重新上传将从 0% 开始，不支持断点续传。</span>
        </div>
        <div className="mt-[17px] grid grid-cols-2 gap-3">
          <Link
            to={cancelTo}
            onClick={onCancel}
            className="relative inline-flex h-11 items-center justify-center text-sm font-semibold text-slate-700 before:absolute before:inset-x-0 before:inset-y-1 before:rounded-lg before:border before:border-slate-300"
          >
            <span className="relative">取消</span>
          </Link>
          <button
            type="button"
            onClick={onRetry}
            className="relative inline-flex h-11 items-center justify-center px-3 text-sm font-semibold text-white before:absolute before:inset-x-0 before:inset-y-1 before:rounded-lg before:bg-gradient-to-r before:from-violet-600 before:to-indigo-600"
          >
            <span className="relative">{canRetry ? '重新上传' : '重新选择'}</span>
          </button>
        </div>
      </div>
    </div>
  ), document.body)
}

function CompletedStage({
  type,
  count,
  onAgain,
  returnTo,
}: {
  type: MobileAudioType
  count: number
  onAgain: () => void
  returnTo: string
}) {
  const label = type === 'voice' ? '音色' : type === 'emotion' ? '情感参考' : '背景音乐'
  return (
    <section className="flex min-h-[54dvh] flex-col justify-center text-center">
      <span className="mx-auto flex h-16 w-16 items-center justify-center rounded-[24px] bg-emerald-100 text-emerald-700">
        <CheckCircle2 size={30} aria-hidden="true" />
      </span>
      <h3 className="mt-5 text-2xl font-bold text-slate-950">声音素材已保存</h3>
      <p className="mt-2 text-sm font-normal leading-6 text-slate-500">
        {type === 'bgm' ? `本次已保存 ${count} 首背景音乐。` : `${label}已进入素材库。`}
      </p>
      <div className="mt-8 grid gap-3">
        <Link
          to={returnTo || `/voices?tab=${type}`}
          className="inline-flex min-h-12 items-center justify-center gap-2 rounded-2xl bg-violet-600 px-5 text-sm font-semibold text-white shadow-lg shadow-violet-200 transition active:scale-[0.985] focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-violet-200"
        >
          {returnTo ? '返回创作' : '查看声音中心'}
          <ArrowRight size={17} aria-hidden="true" />
        </Link>
        <button
          type="button"
          onClick={onAgain}
          className="inline-flex min-h-12 items-center justify-center gap-2 rounded-2xl border border-slate-200 bg-white px-5 text-sm font-semibold text-slate-700 transition active:bg-slate-50 focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-slate-200"
        >
          <Upload size={17} aria-hidden="true" />
          继续添加
        </button>
      </div>
    </section>
  )
}

function RecoveryState({
  icon,
  tone,
  title,
  description,
  primaryLabel,
  onPrimary,
  secondary,
}: {
  icon: ReactNode
  tone: 'amber' | 'rose' | 'slate'
  title: string
  description: string
  primaryLabel: string
  onPrimary: () => void
  secondary?: ReactNode
}) {
  const toneClass = tone === 'rose'
    ? 'bg-rose-100 text-rose-700'
    : tone === 'amber'
      ? 'bg-amber-100 text-amber-700'
      : 'bg-slate-200 text-slate-700'
  return (
    <section className="flex min-h-[54dvh] flex-col justify-center text-center">
      <span className={`mx-auto flex h-16 w-16 items-center justify-center rounded-[24px] ${toneClass}`}>
        {icon}
      </span>
      <h3 className="mt-5 text-xl font-semibold text-slate-950">{title}</h3>
      <p className="mt-3 text-sm font-normal leading-6 text-slate-500">{description}</p>
      <div className="mt-7 grid gap-3">
        {secondary}
        <button
          type="button"
          onClick={onPrimary}
          className={`inline-flex min-h-12 items-center justify-center gap-2 rounded-2xl px-5 text-sm font-semibold transition active:scale-[0.985] focus-visible:outline-none focus-visible:ring-4 ${
            secondary
              ? 'border border-slate-200 bg-white text-slate-700 focus-visible:ring-slate-200'
              : 'bg-violet-600 text-white shadow-lg shadow-violet-200 focus-visible:ring-violet-200'
          }`}
        >
          <RotateCcw size={17} aria-hidden="true" />
          {primaryLabel}
        </button>
      </div>
    </section>
  )
}

function InlineError({
  message,
  tone = 'rose',
}: {
  message: string
  tone?: 'rose' | 'amber'
}) {
  const classes = tone === 'amber'
    ? 'border-amber-200 bg-amber-50 text-amber-800'
    : 'border-rose-200 bg-rose-50 text-rose-700'
  return (
    <div
      role="alert"
      aria-live="assertive"
      className={`mobile-onboarding-status mt-4 flex items-start gap-2 rounded-md border px-3.5 py-2 ${classes}`}
    >
      <AlertCircle size={16} className="mt-0.5 shrink-0" aria-hidden="true" />
      <span>{message}</span>
    </div>
  )
}

function registerAudio(
  registry: Map<string, HTMLAudioElement>,
  key: string,
  node: HTMLAudioElement | null,
) {
  if (node) registry.set(key, node)
  else registry.delete(key)
}

const BGM_RECOVERY_BATCH_VERSION = 1 as const
const BGM_RECOVERY_BATCH_PREFIX = `kb-ai:mobile-bgm-batch:v${BGM_RECOVERY_BATCH_VERSION}`

type BgmRecoveryBatch = {
  taskIds: string[]
}

function bgmRecoveryBatchStorageKey(userId: string) {
  try {
    const normalized = String(userId || '').trim()
    if (!normalized) return ''
    return `${BGM_RECOVERY_BATCH_PREFIX}:${encodeURIComponent(normalized)}`
  } catch {
    return ''
  }
}

function readBgmRecoveryBatch(userId: string): BgmRecoveryBatch | null {
  const key = bgmRecoveryBatchStorageKey(userId)
  if (!key || typeof window === 'undefined') return null
  try {
    const raw = window.localStorage.getItem(key)
    if (!raw) return null
    const parsed = JSON.parse(raw) as unknown
    if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) return null
    const record = parsed as Record<string, unknown>
    if (
      record.version !== BGM_RECOVERY_BATCH_VERSION
      || record.user_id !== userId
      || !Array.isArray(record.task_ids)
      || typeof record.updated_at !== 'string'
      || !Number.isFinite(Date.parse(record.updated_at))
    ) {
      return null
    }
    const taskIds = normalizeBgmRecoveryTaskIds(record.task_ids)
    return taskIds ? { taskIds } : null
  } catch {
    return null
  }
}

function writeBgmRecoveryBatch(userId: string, taskIds: readonly string[]) {
  const key = bgmRecoveryBatchStorageKey(userId)
  if (!key || typeof window === 'undefined') return
  const normalized = normalizeBgmRecoveryTaskIds(taskIds) || []
  try {
    window.localStorage.setItem(key, JSON.stringify({
      version: BGM_RECOVERY_BATCH_VERSION,
      user_id: userId,
      task_ids: normalized,
      updated_at: new Date().toISOString(),
    }))
  } catch {
    // Recovery pointers are best effort in restricted storage contexts.
  }
}

function clearBgmRecoveryBatch(userId: string) {
  const key = bgmRecoveryBatchStorageKey(userId)
  if (!key || typeof window === 'undefined') return
  try {
    window.localStorage.removeItem(key)
  } catch {
    // Recovery pointers are best effort in restricted storage contexts.
  }
}

function uploadTitle(type: MobileAudioType, queueIndex: number, queueTotal: number) {
  if (type === 'voice') return '正在上传声音素材'
  if (type === 'emotion') return '正在上传情感参考'
  return queueTotal > 0
    ? `正在上传第 ${queueIndex + 1}/${queueTotal} 首背景音乐`
    : '正在上传背景音乐'
}

function processingTitle(type: MobileAudioType) {
  if (type === 'voice') return '正在处理声音素材'
  if (type === 'emotion') return '正在处理情感参考'
  return '正在处理背景音乐'
}

function processingDetail(
  type: MobileAudioType,
  fileName: string,
  queueIndex: number,
  queueTotal: number,
) {
  if (type === 'bgm' && queueTotal > 0) {
    return `服务器正在处理第 ${queueIndex + 1}/${queueTotal} 首“${fileName || '背景音乐'}”；不会显示虚假 ETA。`
  }
  return '上传已完成，服务器正在处理音频；离开此页不会取消任务。'
}

function uploadErrorMessage(error: unknown) {
  if (isSensitiveConsentRequired(error)) {
    return '请先完成声音与肖像信息单独同意，然后从 0 重新上传。'
  }
  return operationErrorMessage(error, '音频上传失败，请重新尝试。')
}

function operationErrorMessage(error: unknown, fallback: string) {
  return error instanceof Error && error.message.trim() ? error.message : fallback
}

function isSensitiveConsentRequired(error: unknown) {
  return error instanceof ApiResponseError
    && error.status === 428
    && error.code === 'sensitive_consent_required'
}

function formatDuration(seconds: number | null | undefined) {
  const value = Number(seconds)
  if (!Number.isFinite(value) || value < 0) return '--:--'
  const rounded = Math.floor(value)
  const minutes = Math.floor(rounded / 60)
  const rest = rounded % 60
  return `${String(minutes).padStart(2, '0')}:${String(rest).padStart(2, '0')}`
}

function fileIdentity(file: File) {
  return `${file.name}:${file.size}:${file.lastModified}:${file.type}`
}

function findAudioFile(files: readonly File[], sourceName: string, fallbackIndex: number) {
  const normalizedSource = String(sourceName || '').trim().toLowerCase()
  return files.find((file) => file.name.trim().toLowerCase() === normalizedSource)
    || files[fallbackIndex]
    || null
}
