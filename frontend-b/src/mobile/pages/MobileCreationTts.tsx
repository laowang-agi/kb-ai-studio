import {
  AlertCircle,
  ChevronLeft,
  Check,
  ChevronRight,
  Loader2,
  MoreHorizontal,
  Pause,
  Play,
  Search,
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
  listEmotionReferenceItems,
  resolveEmotionReferenceAudioUrl,
  type EmotionReferenceItem,
} from '../../api/emotionReference'
import {
  getProject,
  updateProjectStep,
  type ProjectState,
} from '../../api/project'
import {
  cloneVoiceV2FromLibrary,
  cloneVoiceV3FromLibrary,
  resolveAudioUrl,
  type TTSResponse,
} from '../../api/tts'
import {
  listVoiceLibraryItems,
  resolveVoiceLibraryAudioUrl,
  type VoiceLibraryItem,
} from '../../api/voiceLibrary'
import { RangeSliderField } from '../../features/controls/RangeSliderField'
import BusyOverlay from '../../features/feedback/BusyOverlay'
import { useToast } from '../../features/feedback/ToastContext'
import { friendlyTtsTaskError } from '../../features/tasks/friendlyTtsError'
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
import MobileTtsSourceSummary from '../components/MobileTtsSourceSummary'
import {
  MOBILE_TTS_DEFAULTS,
  MOBILE_TTS_STEP_KEY,
  buildMobileTtsSignature,
  buildMobileTtsStepUpdates,
  createMobileTtsDraft,
  filterVoicesForMobileTts,
  formatMobileTtsDuration,
  resolveMobileTtsGenerationDraft,
  validateMobileTtsDraft,
  type MobileEmotionControlMode,
  type MobileTtsDraft,
} from './mobileCreationTtsModel'
import {
  formatMediaClock,
  getMobileMediaResultPresentation,
  mediaProgressPercent,
  mediaTimeFromPointer,
} from './mobileCreationMediaPresentation'

export type MobileCreationTtsProps = {
  project: ProjectState
  onProjectUpdated: (project: ProjectState) => void
  onExit?: () => void
}

type TtsTaskResult = Pick<
  TTSResponse,
  'audio_url' | 'engine' | 'duration' | 'project_audio_path'
>

type SaveState = 'idle' | 'saving' | 'saved' | 'error'

const ENGINE_OPTIONS = [
  {
    value: 'cosyvoice3',
    label: '方案二',
    title: '全球语言',
    description: '适合多语种和跨语言参考克隆',
  },
  {
    value: 'indextts2',
    label: '方案一',
    title: '中文情感',
    description: '支持音色情感、情感参考与已有高级参数',
  },
] as const

const EMOTION_FIELDS = [
  '喜悦',
  '愤怒',
  '哀伤',
  '恐惧',
  '厌恶',
  '低落',
  '惊喜',
  '平静',
] as const

function errorText(error: unknown, fallback: string) {
  return error instanceof Error && error.message.trim()
    ? error.message
    : fallback
}

function serializeDraft(draft: MobileTtsDraft) {
  return JSON.stringify(buildMobileTtsStepUpdates(draft))
}

export default function MobileCreationTts({
  project,
  onProjectUpdated,
  onExit,
}: MobileCreationTtsProps) {
  const navigate = useNavigate()
  const [moreMenuOpen, setMoreMenuOpen] = useState(false)
  const { showError, showInfo, showSuccess } = useToast()
  const [draft, setDraft] = useState<MobileTtsDraft>(() => createMobileTtsDraft(project))
  const [voices, setVoices] = useState<VoiceLibraryItem[]>([])
  const [emotions, setEmotions] = useState<EmotionReferenceItem[]>([])
  const [resourcesLoading, setResourcesLoading] = useState(true)
  const [resourceError, setResourceError] = useState('')
  const [emotionLoadError, setEmotionLoadError] = useState('')
  const [voiceSearch, setVoiceSearch] = useState('')
  const [voicePickerOpen, setVoicePickerOpen] = useState(false)
  const [emotionSearch, setEmotionSearch] = useState('')
  const [playingVoiceId, setPlayingVoiceId] = useState('')
  const [playingEmotionId, setPlayingEmotionId] = useState('')
  const [resultPlaying, setResultPlaying] = useState(false)
  const [resultCurrentTime, setResultCurrentTime] = useState(0)
  const [resultDuration, setResultDuration] = useState(draft.generatedDuration || 0)
  const [submitting, setSubmitting] = useState(false)
  const [taskMessage, setTaskMessage] = useState(
    draft.taskId ? '正在恢复配音生成任务' : '',
  )
  const [taskNextMessage, setTaskNextMessage] = useState(
    draft.taskId ? '查询后台任务阶段' : '',
  )
  const [taskProgress, setTaskProgress] = useState<number | null>(null)
  const [taskProgressVisible, setTaskProgressVisible] = useState(false)
  const [saveState, setSaveState] = useState<SaveState>('idle')
  const [sourceExpanded, setSourceExpanded] = useState(false)
  const voiceOnboardingUrl = useMemo(() => {
    const returnTo = `/creation?project=${encodeURIComponent(project.project_name)}&step=2&edit=2`
    const params = new URLSearchParams({ type: 'voice', returnTo })
    return `/voices/new?${params.toString()}`
  }, [project.project_name])

  const voiceAudioRef = useRef<HTMLAudioElement | null>(null)
  const emotionAudioRef = useRef<HTMLAudioElement | null>(null)
  const resultAudioRef = useRef<HTMLAudioElement | null>(null)
  const voicePreviewIdRef = useRef('')
  const emotionPreviewIdRef = useRef('')
  const projectNameRef = useRef(project.project_name)
  const baselineRef = useRef(serializeDraft(draft))
  const autosaveTimerRef = useRef<number | null>(null)
  const pendingSaveRef = useRef<Promise<ProjectState> | null>(null)

  const loadResources = useCallback(async () => {
    setResourcesLoading(true)
    setResourceError('')
    setEmotionLoadError('')
    const [voiceResult, emotionResult] = await Promise.allSettled([
      listVoiceLibraryItems(),
      listEmotionReferenceItems(),
    ])

    if (voiceResult.status === 'fulfilled') {
      setVoices(voiceResult.value)
    } else {
      setVoices([])
      setResourceError(errorText(
        voiceResult.reason,
        '加载音色库失败，请稍后重试。',
      ))
    }
    if (emotionResult.status === 'fulfilled') {
      setEmotions(emotionResult.value)
    } else {
      setEmotions([])
      setEmotionLoadError(errorText(
        emotionResult.reason,
        '加载情感参考失败，请稍后重试。',
      ))
    }
    setResourcesLoading(false)
  }, [])

  useEffect(() => {
    void loadResources()
  }, [loadResources])

  useEffect(() => {
    if (projectNameRef.current === project.project_name) return
    projectNameRef.current = project.project_name
    const next = createMobileTtsDraft(project)
    setDraft(next)
    baselineRef.current = serializeDraft(next)
    setSaveState('idle')
    setTaskMessage(next.taskId ? '正在恢复配音生成任务' : '')
    setTaskNextMessage(next.taskId ? '查询后台任务阶段' : '')
    setTaskProgress(null)
    setTaskProgressVisible(false)
    setVoiceSearch('')
    setEmotionSearch('')
    setSourceExpanded(false)
    setResultCurrentTime(0)
    setResultDuration(next.generatedDuration || 0)
    stopAllAudio()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [project.project_name])

  const engineVoices = useMemo(
    () => filterVoicesForMobileTts(voices, draft.engine),
    [draft.engine, voices],
  )
  const selectedVoice = voices.find((voice) => voice.id === draft.voiceId) ?? null
  const selectedEmotion = emotions.find((emotion) => emotion.id === draft.emotionReferenceId) ?? null
  const normalizedVoiceSearch = voiceSearch.trim().toLocaleLowerCase()
  const visibleVoices = useMemo(() => {
    if (!normalizedVoiceSearch) return engineVoices
    return engineVoices.filter((voice) => (
      [voice.name, voice.referenceText, voice.sourceAudioFilename]
        .some((value) => String(value || '').toLocaleLowerCase().includes(normalizedVoiceSearch))
    ))
  }, [engineVoices, normalizedVoiceSearch])
  const normalizedEmotionSearch = emotionSearch.trim().toLocaleLowerCase()
  const visibleEmotions = useMemo(() => {
    if (!normalizedEmotionSearch) return emotions
    return emotions.filter((emotion) => (
      [emotion.name, emotion.description, emotion.sourceAudioFilename]
        .some((value) => String(value || '').toLocaleLowerCase().includes(normalizedEmotionSearch))
    ))
  }, [emotions, normalizedEmotionSearch])

  useEffect(() => {
    if (resourcesLoading || resourceError || !draft.voiceId) return
    const selected = voices.find((voice) => voice.id === draft.voiceId)
    if (selected?.supportedEngines.includes(draft.engine)) return
    setDraft((current) => ({
      ...current,
      voiceId: '',
      voiceName: '',
    }))
  }, [
    draft.engine,
    draft.voiceId,
    resourceError,
    resourcesLoading,
    voices,
  ])

  useEffect(() => {
    if (
      resourcesLoading
      || emotionLoadError
      || draft.emotionControlMode !== 'emotion_audio'
      || !draft.emotionReferenceId
    ) return
    if (emotions.some((emotion) => emotion.id === draft.emotionReferenceId)) return
    setDraft((current) => ({ ...current, emotionReferenceId: '' }))
  }, [
    draft.emotionControlMode,
    draft.emotionReferenceId,
    emotionLoadError,
    emotions,
    resourcesLoading,
  ])

  const serializedDraft = useMemo(() => serializeDraft(draft), [draft])

  const persistDraft = useCallback(async (
    nextDraft: MobileTtsDraft,
    overrides: Record<string, unknown> = {},
  ) => {
    const updates = buildMobileTtsStepUpdates(nextDraft, overrides)
    const serialized = JSON.stringify(updates)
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
          // The newest snapshot must still get a chance to replace a failed one.
        }
      }
      try {
        const updated = await updateProjectStep(project.project_name, {
          step_key: MOBILE_TTS_STEP_KEY,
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
  }, [onProjectUpdated, project.project_name])

  const shouldFlushBeforeNavigation = (
    pendingSaveRef.current !== null
    || (
      !draft.taskId
      && !submitting
      && baselineRef.current !== serializedDraft
    )
  )
  const {
    navigationPending: navigationSaving,
    navigateAfterFlush,
  } = useMobileAsyncNavigationGuard({
    shouldFlush: shouldFlushBeforeNavigation,
    flush: async () => {
      const pendingSave = pendingSaveRef.current
      if (pendingSave) await pendingSave
      if (
        !draft.taskId
        && !submitting
        && baselineRef.current !== serializeDraft(draft)
      ) {
        await persistDraft(draft)
      }
    },
    onFlushError: (error) => {
      showError(errorText(error, '离开前保存配音设置失败，请重试。'))
    },
  })
  const exiting = navigationSaving

  useEffect(() => {
    if (draft.taskId || submitting || baselineRef.current === serializedDraft) return
    setSaveState('saving')
    const timer = window.setTimeout(() => {
      if (autosaveTimerRef.current === timer) autosaveTimerRef.current = null
      void persistDraft(draft).catch((error) => {
        showError(errorText(error, '保存配音设置失败，请稍后重试。'))
      })
    }, 900)
    autosaveTimerRef.current = timer
    return () => {
      window.clearTimeout(timer)
      if (autosaveTimerRef.current === timer) autosaveTimerRef.current = null
    }
  }, [draft, persistDraft, serializedDraft, showError, submitting])

  const clearOwnRecovery = useCallback((taskId = draft.taskId) => {
    const userId = String(project.user_id || '').trim()
    if (!userId) return
    const context = read(userId, 'creation')
    if (
      context?.project_name === project.project_name
      && context.step_key === MOBILE_TTS_STEP_KEY
      && (!taskId || context.task_id === taskId)
    ) {
      clearFeature(userId, 'creation')
    }
  }, [draft.taskId, project.project_name, project.user_id])

  useEffect(() => {
    if (draft.taskId || !draft.generatedAudioUrl) return
    clearOwnRecovery('')
  }, [clearOwnRecovery, draft.generatedAudioUrl, draft.taskId])

  useEffect(() => {
    if (!draft.taskId || !project.user_id) return
    write({
      version: MOBILE_RECOVERY_CONTEXT_VERSION,
      user_id: project.user_id,
      feature: 'creation',
      phase: 'processing',
      task_id: draft.taskId,
      draft_id: project.project_name,
      project_name: project.project_name,
      step_key: MOBILE_TTS_STEP_KEY,
      updated_at: new Date().toISOString(),
    })
  }, [draft.taskId, project.project_name, project.user_id])

  useTaskPolling<TtsTaskResult>({
    taskId: draft.taskId,
    intervalMs: 1500,
    onTask: async (task) => {
      const progress = typeof task.progress === 'number' ? task.progress : null
      const progressVisible = Boolean(task.progress_visible) && progress != null
      if (task.status === 'pending' || task.status === 'running') {
        setTaskProgress(progress)
        setTaskProgressVisible(progressVisible)
        setTaskMessage(String(task.message || '后台正在生成配音'))
        setTaskNextMessage(String(task.next_message || ''))
        return
      }

      const terminalTaskId = draft.taskId
      clearOwnRecovery(terminalTaskId)
      setTaskProgress(null)
      setTaskProgressVisible(false)
      setTaskMessage('')
      setTaskNextMessage('')

      if (task.status === 'completed' && task.result?.audio_url) {
        const generatedAt = Date.now()
        const nextDraft: MobileTtsDraft = {
          ...draft,
          taskId: '',
          generatedAudioUrl: task.result.audio_url,
          generatedEngine: task.result.engine || draft.engine,
          generatedDuration: typeof task.result.duration === 'number'
            ? task.result.duration
            : null,
          projectAudioPath: task.result.project_audio_path || '',
          generatedAt,
          generatedSignature: buildMobileTtsSignature(draft),
          persistedStatus: 'completed',
          errorMessage: '',
        }
        setDraft(nextDraft)
        try {
          await persistDraft(nextDraft, {
            completed: true,
            status: 'completed',
            task_id: '',
            generated_stale: false,
            error_message: '',
          })
          showSuccess('配音生成完成，可以直接试听。')
        } catch {
          await refreshProjectAfterTerminalTask()
          showInfo('配音已完成，正在使用服务器保存的结果。')
        }
        return
      }

      const message = friendlyTtsTaskError(task.error, task.error_code)
      const nextDraft: MobileTtsDraft = {
        ...draft,
        taskId: '',
        generatedAudioUrl: '',
        generatedEngine: '',
        generatedDuration: null,
        projectAudioPath: '',
        generatedAt: null,
        generatedSignature: '',
        persistedStatus: 'error',
        errorMessage: message,
      }
      setDraft(nextDraft)
      try {
        await persistDraft(nextDraft, {
          completed: false,
          status: 'error',
          task_id: '',
          error_message: message,
        })
      } catch {
        await refreshProjectAfterTerminalTask()
      }
      showError(message)
    },
    onNoticeablePollError: (error) => {
      showError(`配音任务状态查询暂时失败，系统仍会继续重试${formatTaskPollErrorDetail(error)}`)
    },
  })

  const refreshProjectAfterTerminalTask = async () => {
    try {
      const refreshed = await getProject(project.project_name)
      const next = createMobileTtsDraft(refreshed)
      setDraft(next)
      baselineRef.current = serializeDraft(next)
      onProjectUpdated(refreshed)
    } catch {
      // The worker persists terminal state; a later project refresh can recover it.
    }
  }

  const setEngine = (engine: MobileTtsDraft['engine']) => {
    if (draft.taskId || submitting || draft.engine === engine) return
    const currentVoice = voices.find((voice) => voice.id === draft.voiceId)
    const keepVoice = currentVoice?.supportedEngines.includes(engine)
    setDraft((current) => ({
      ...current,
      engine,
      voiceId: keepVoice ? current.voiceId : '',
      voiceName: keepVoice ? current.voiceName : '',
      errorMessage: '',
    }))
  }

  const selectVoice = (voice: VoiceLibraryItem) => {
    if (draft.taskId || submitting) return
    setDraft((current) => ({
      ...current,
      voiceId: voice.id,
      voiceName: voice.name,
      errorMessage: '',
    }))
  }

  const selectEmotion = (emotion: EmotionReferenceItem) => {
    if (draft.taskId || submitting) return
    setDraft((current) => ({
      ...current,
      emotionReferenceId: emotion.id,
      errorMessage: '',
    }))
  }

  const startGeneration = async () => {
    if (draft.taskId || submitting) return
    const validation = validateMobileTtsDraft(draft, voices, emotions)
    if (validation) {
      showInfo(validation.message)
      return
    }

    setSubmitting(true)
    setTaskMessage('正在提交配音任务')
    setTaskNextMessage('等待后端接收任务')
    setTaskProgress(null)
    setTaskProgressVisible(false)
    try {
      const generationDraft = resolveMobileTtsGenerationDraft(draft, voices)
      const signature = buildMobileTtsSignature(generationDraft)
      const task = generationDraft.engine === 'indextts2'
        ? await cloneVoiceV2FromLibrary({
          voice_id: generationDraft.voiceId,
          project_name: project.project_name,
          text: generationDraft.sourceText,
          speaking_speed: generationDraft.speakingSpeed,
          volume: generationDraft.volume,
          emo_vector: generationDraft.emotionControlMode === 'emotion_params'
            ? generationDraft.emotionVector
            : undefined,
          emotion_reference_id: generationDraft.emotionControlMode === 'emotion_audio'
            ? generationDraft.emotionReferenceId
            : undefined,
          emo_alpha: generationDraft.emotionAlpha,
          low_vram: true,
        })
        : await cloneVoiceV3FromLibrary({
          voice_id: generationDraft.voiceId,
          project_name: project.project_name,
          text: generationDraft.sourceText,
          prompt_text: generationDraft.promptText,
          speed: generationDraft.speakingSpeed,
          volume: generationDraft.volume,
          mode: generationDraft.v3Mode,
          language: generationDraft.v3Language || undefined,
        })

      const processingDraft: MobileTtsDraft = {
        ...generationDraft,
        taskId: task.task_id,
        generatedAudioUrl: '',
        generatedEngine: '',
        generatedDuration: null,
        projectAudioPath: '',
        generatedAt: null,
        generatedSignature: signature,
        persistedStatus: 'processing',
        errorMessage: '',
      }
      setDraft(processingDraft)
      baselineRef.current = serializeDraft(processingDraft)

      const userId = String(project.user_id || '').trim()
      if (userId) {
        write({
          version: MOBILE_RECOVERY_CONTEXT_VERSION,
          user_id: userId,
          feature: 'creation',
          phase: 'processing',
          task_id: task.task_id,
          draft_id: project.project_name,
          project_name: project.project_name,
          step_key: MOBILE_TTS_STEP_KEY,
          updated_at: new Date().toISOString(),
        })
      }

      try {
        await persistDraft(processingDraft, {
          completed: false,
          status: 'processing',
          task_id: task.task_id,
          generated_audio_url: '',
          generated_engine: '',
          generated_duration: null,
          project_audio_path: '',
          generated_at: null,
          generated_signature: signature,
          generated_stale: false,
          error_message: '',
        })
      } catch {
        showError('任务已提交，但页面状态同步失败；服务器已保存任务，可刷新项目恢复。')
      }
      showInfo('已提交配音任务，离开页面不会取消生成。')
    } catch (error) {
      setTaskMessage('')
      setTaskNextMessage('')
      showError(friendlyTtsTaskError(error))
    } finally {
      setSubmitting(false)
    }
  }

  const handleExit = () => {
    if (exiting || navigationSaving) return
    void navigateAfterFlush(() => {
      stopAllAudio()
      if (onExit) onExit()
      else navigate(-1)
    })
  }

  function stopAllAudio() {
    for (const audio of [
      voiceAudioRef.current,
      emotionAudioRef.current,
      resultAudioRef.current,
    ]) {
      audio?.pause()
      if (audio) audio.currentTime = 0
    }
    setPlayingVoiceId('')
    setPlayingEmotionId('')
    setResultPlaying(false)
    setResultCurrentTime(0)
    voicePreviewIdRef.current = ''
    emotionPreviewIdRef.current = ''
  }

  async function toggleVoicePreview(voice: VoiceLibraryItem) {
    const audio = voiceAudioRef.current
    if (!audio) return
    if (playingVoiceId === voice.id) {
      audio.pause()
      return
    }
    if (voicePreviewIdRef.current !== voice.id) {
      audio.src = resolveVoiceLibraryAudioUrl(voice.audioUrl)
      audio.currentTime = 0
      voicePreviewIdRef.current = voice.id
    }
    setPlayingVoiceId(voice.id)
    await audio.play().catch(() => setPlayingVoiceId(''))
  }

  async function toggleEmotionPreview(emotion: EmotionReferenceItem) {
    const audio = emotionAudioRef.current
    if (!audio) return
    if (playingEmotionId === emotion.id) {
      audio.pause()
      return
    }
    if (emotionPreviewIdRef.current !== emotion.id) {
      audio.src = resolveEmotionReferenceAudioUrl(emotion.audioUrl)
      audio.currentTime = 0
      emotionPreviewIdRef.current = emotion.id
    }
    setPlayingEmotionId(emotion.id)
    await audio.play().catch(() => setPlayingEmotionId(''))
  }

  const generatedPreviewUrl = draft.generatedAudioUrl
    ? `${resolveAudioUrl(draft.generatedAudioUrl)}${draft.generatedAt ? `?t=${draft.generatedAt}` : ''}`
    : ''
  const resultStale = Boolean(
    generatedPreviewUrl
    && draft.generatedSignature
    && draft.generatedSignature !== buildMobileTtsSignature(draft),
  )
  const sourceCharacterCount = Array.from(draft.sourceText).length
  const taskActive = Boolean(draft.taskId)
  const controlsDisabled = taskActive || submitting
  const resultReady = Boolean(generatedPreviewUrl && !resultStale && !taskActive)
  const resultPresentation = getMobileMediaResultPresentation({
    hasResult: Boolean(generatedPreviewUrl),
    stale: resultStale,
    busy: taskActive || submitting,
    failed: Boolean(draft.errorMessage && !generatedPreviewUrl),
  })
  const resultToneClass = {
    neutral: 'text-slate-400',
    success: 'text-emerald-500',
    warning: 'text-amber-600',
    danger: 'text-rose-600',
    progress: 'text-violet-600',
  }[resultPresentation.tone]
  const effectiveResultDuration = resultDuration || draft.generatedDuration || 0
  const resultProgress = mediaProgressPercent(resultCurrentTime, effectiveResultDuration)
  const prototypeVoices = [
    ...(selectedVoice ? [selectedVoice] : []),
    ...engineVoices.filter((voice) => voice.id !== selectedVoice?.id),
  ].slice(0, 3)

  useEffect(() => {
    setResultPlaying(false)
    setResultCurrentTime(0)
    const measuredDuration = resultAudioRef.current?.duration
    setResultDuration(
      measuredDuration && Number.isFinite(measuredDuration)
        ? measuredDuration
        : draft.generatedDuration || 0,
    )
  }, [generatedPreviewUrl]) // eslint-disable-line react-hooks/exhaustive-deps

  const toggleResultPlayback = async () => {
    const audio = resultAudioRef.current
    if (!audio || !resultPresentation.canPlay) return
    if (!audio.paused) {
      audio.pause()
      return
    }
    if (audio.ended || (audio.duration > 0 && audio.currentTime >= audio.duration)) {
      audio.currentTime = 0
    }
    await audio.play().catch(() => setResultPlaying(false))
  }

  const seekResult = (nextTime: number) => {
    const audio = resultAudioRef.current
    if (!audio || effectiveResultDuration <= 0) return
    const bounded = Math.min(effectiveResultDuration, Math.max(0, nextTime))
    audio.currentTime = bounded
    setResultCurrentTime(bounded)
  }

  const openNextStep = () => {
    if (!resultReady || exiting || navigationSaving) return
    void navigateAfterFlush(() => {
      stopAllAudio()
      navigate(
        `/creation?project=${encodeURIComponent(project.project_name)}&step=3&edit=3`,
      )
    })
  }

  return (
    <>
      <audio
        ref={voiceAudioRef}
        onEnded={() => setPlayingVoiceId('')}
        onPause={() => setPlayingVoiceId('')}
      />
      <audio
        ref={emotionAudioRef}
        onEnded={() => setPlayingEmotionId('')}
        onPause={() => setPlayingEmotionId('')}
      />
      <audio
        ref={resultAudioRef}
        src={generatedPreviewUrl || undefined}
        preload="metadata"
        onPlay={() => setResultPlaying(true)}
        onPause={() => setResultPlaying(false)}
        onEnded={(event) => {
          setResultPlaying(false)
          setResultCurrentTime(event.currentTarget.duration || effectiveResultDuration)
        }}
        onTimeUpdate={(event) => setResultCurrentTime(event.currentTarget.currentTime)}
        onLoadedMetadata={(event) => {
          const duration = event.currentTarget.duration
          if (!Number.isFinite(duration) || duration <= 0) return
          setResultDuration(duration)
          if (draft.generatedDuration == null) {
            setDraft((current) => ({ ...current, generatedDuration: duration }))
          }
        }}
      />

      <div
        data-mobile-tts-viewport-layout="true"
        className="mx-auto flex min-h-[calc(100dvh-66px-env(safe-area-inset-bottom))] w-full max-w-xl flex-col px-4 pb-0"
      >
        <header className="relative flex h-14 items-center justify-center">
          <button type="button" onClick={() => void handleExit()} aria-label="返回全部步骤" className="absolute left-0 flex h-11 w-11 translate-y-[6px] items-center justify-start text-slate-800">
            <ChevronLeft size={24} strokeWidth={2.15} aria-hidden="true" />
          </button>
          <h1 className="translate-y-0.5 text-[17px] font-semibold text-slate-950">新建口播</h1>
          <button type="button" onClick={() => setMoreMenuOpen(true)} aria-label="更多操作" className="absolute right-0 flex h-11 w-11 translate-y-[6px] items-center justify-end text-slate-800">
            <MoreHorizontal size={22} aria-hidden="true" />
          </button>
        </header>
        <MobileCreationMoreMenu
          open={moreMenuOpen}
          onClose={() => setMoreMenuOpen(false)}
          onShowAllSteps={() => void handleExit()}
          onOpenTasks={() => navigate('/tasks')}
        />

        <TtsPrototypeProgress onAll={() => void handleExit()} saveState={saveState} />

        <h2 className="mt-[11px] text-[21px] font-[550] leading-7 text-slate-950">选择声音并生成配音</h2>

        <div className="mt-2 grid h-9 grid-cols-2 gap-2">
          {ENGINE_OPTIONS.map((option) => (
            <button
              key={option.value}
              type="button"
              disabled={controlsDisabled}
              onClick={() => setEngine(option.value)}
              className={`relative rounded-md border text-[14px] font-medium leading-5 after:absolute after:inset-x-0 after:top-1/2 after:h-11 after:-translate-y-1/2 after:content-[''] ${
                draft.engine === option.value
                  ? 'border-violet-500 bg-violet-50 text-violet-600'
                  : 'border-slate-300 bg-white text-slate-500'
              }`}
            >
              TTS {option.label}
              {draft.engine === option.value && <Check size={13} className="absolute right-2 top-1/2 -translate-y-1/2 rounded-full bg-violet-600 p-0.5 text-white" />}
            </button>
          ))}
        </div>

        <MobileTtsSourceSummary
          characterCount={sourceCharacterCount}
          expanded={sourceExpanded}
          sourceText={draft.sourceText}
          onToggle={() => setSourceExpanded((value) => !value)}
        />

        <div className="mt-3 flex items-center">
          <h3 className="text-[14px] font-semibold leading-5 text-slate-900">选择音色</h3>
          <button type="button" onClick={() => setVoicePickerOpen(true)} className="ml-auto flex h-8 items-center gap-1 text-[13px] font-medium leading-5 text-violet-600">
            更多音色 <ChevronRight size={13} />
          </button>
        </div>

        <div className="space-y-2">
          {resourcesLoading ? (
            <div className="flex h-[104px] items-center justify-center rounded-lg border border-slate-200 bg-white text-[13px] font-medium leading-5 text-slate-400" role="status">
              <Loader2 size={16} className="mr-2 animate-spin motion-reduce:animate-none" aria-hidden="true" />
              正在加载音色
            </div>
          ) : resourceError ? (
            <div className="flex min-h-[104px] items-center gap-3 rounded-lg border border-rose-200 bg-rose-50 px-3 text-[12px] font-medium leading-5 text-rose-700" role="alert">
              <AlertCircle size={17} className="shrink-0" aria-hidden="true" />
              <span className="min-w-0 flex-1">{resourceError}</span>
              <button type="button" onClick={() => void loadResources()} className="h-10 shrink-0 rounded-lg px-2 text-violet-700">重试</button>
            </div>
          ) : prototypeVoices.length ? prototypeVoices.map((voice) => {
            const active = voice.id === draft.voiceId
            const playing = voice.id === playingVoiceId
            const unavailableForV3 = draft.engine === 'cosyvoice3' && !voice.referenceText.trim()
            return (
              <div key={voice.id} className={`flex h-12 items-center rounded-lg border bg-white px-2 ${active ? 'border-violet-500' : 'border-slate-200'}`}>
                <button
                  type="button"
                  disabled={controlsDisabled}
                  onClick={() => void toggleVoicePreview(voice)}
                  className="flex h-9 w-9 items-center justify-center rounded-full bg-violet-50 text-violet-600 disabled:opacity-40"
                  aria-label={playing ? `暂停试听${voice.name}` : `试听${voice.name}`}
                >
                  {playing ? <Pause size={14} /> : <Play size={14} fill="currentColor" />}
                </button>
                <button
                  type="button"
                  disabled={controlsDisabled || unavailableForV3}
                  onClick={() => selectVoice(voice)}
                  className="flex min-w-0 flex-1 items-center px-3 text-left disabled:opacity-40"
                >
                  <span className="min-w-0 flex-1">
                    <span className="block truncate text-[15px] font-semibold leading-5 text-slate-900">{voice.name}</span>
                    {unavailableForV3 ? <span className="block truncate text-[11px] font-normal leading-4 text-amber-600">缺少方案二参考文案</span> : null}
                  </span>
                  {active && <span className="ml-auto flex h-5 w-5 items-center justify-center rounded-full bg-violet-600 text-white"><Check size={12} /></span>}
                </button>
              </div>
            )
          }) : (
            <div className="flex h-[152px] items-center justify-center rounded-lg border border-dashed border-slate-300 text-[13px] font-normal leading-5 text-slate-400">
              暂无可用音色
            </div>
          )}
        </div>

        {draft.engine === 'indextts2' ? (
          <div className="mt-3">
            <h3 className="text-[14px] font-semibold leading-5 text-slate-900">情感控制</h3>
            <div className="mt-1 grid h-8 grid-cols-3 overflow-visible rounded-md border border-slate-300 bg-white">
              {[
                ['same_as_voice', '跟随音色'],
                ['emotion_audio', '情感参考'],
                ['emotion_params', '情绪参数'],
              ].map(([value, label]) => (
                <button
                  key={value}
                  type="button"
                  disabled={controlsDisabled}
                  onClick={() => setDraft((current) => ({
                    ...current,
                    emotionControlMode: value as MobileEmotionControlMode,
                    errorMessage: '',
                  }))}
                  className={`relative border-r border-slate-200 text-[13px] font-medium leading-5 after:absolute after:inset-x-0 after:top-1/2 after:h-11 after:-translate-y-1/2 after:content-[''] last:border-r-0 disabled:opacity-40 ${
                    draft.emotionControlMode === value ? 'bg-violet-50 text-violet-600' : 'text-slate-500'
                  }`}
                >
                  {label}
                </button>
              ))}
            </div>
            <p className="mt-1 text-[11px] font-normal leading-4 text-slate-400">
              {draft.emotionControlMode === 'emotion_audio'
                ? selectedEmotion
                  ? `已选择：${selectedEmotion.name}`
                  : '请选择一段真实情感参考'
                : draft.emotionControlMode === 'emotion_params'
                  ? '展开后可调整 8 维情绪参数'
                  : '沿用当前音色的自然表达'}
            </p>

            {draft.emotionControlMode === 'emotion_audio' ? (
              <details className="group mt-2 rounded-lg border border-slate-200 bg-white" open={!selectedEmotion}>
                <summary className="flex min-h-10 cursor-pointer list-none items-center px-3 text-[13px] font-semibold leading-5 text-slate-900">
                  情感参考
                  <span className="ml-auto max-w-[190px] truncate font-medium text-slate-500">{selectedEmotion?.name || '未选择'}</span>
                  <ChevronRight size={15} className="ml-2 text-slate-500 transition group-open:rotate-90" />
                </summary>
                <div className="border-t border-slate-100 px-3 py-3">
                  {emotionLoadError ? (
                    <div className="flex items-center gap-2 text-[11px] font-medium leading-4 text-rose-700" role="alert">
                      <AlertCircle size={15} className="shrink-0" />
                      <span className="flex-1">{emotionLoadError}</span>
                      <button type="button" onClick={() => void loadResources()} className="h-9 px-2 text-violet-700">重试</button>
                    </div>
                  ) : emotions.length === 0 ? (
                    <div className="flex min-h-16 items-center justify-center text-[12px] font-normal leading-5 text-slate-400">暂无可用情感参考</div>
                  ) : (
                    <>
                      <SearchField value={emotionSearch} onChange={setEmotionSearch} placeholder="搜索情感参考" label="搜索情感参考" />
                      <div className="mt-2 max-h-[160px] overflow-y-auto">
                        {visibleEmotions.map((emotion) => {
                          const active = emotion.id === draft.emotionReferenceId
                          const playing = emotion.id === playingEmotionId
                          return (
                            <div key={emotion.id} className={`flex min-h-12 items-center border-b border-slate-100 last:border-b-0 ${active ? 'bg-violet-50/60' : ''}`}>
                              <button
                                type="button"
                                disabled={controlsDisabled}
                                onClick={() => void toggleEmotionPreview(emotion)}
                                aria-label={playing ? `暂停试听${emotion.name}` : `试听${emotion.name}`}
                                className="flex h-10 w-10 shrink-0 items-center justify-center rounded-full text-violet-600 disabled:opacity-40"
                              >
                                {playing ? <Pause size={14} /> : <Play size={14} fill="currentColor" />}
                              </button>
                              <button
                                type="button"
                                disabled={controlsDisabled}
                                onClick={() => selectEmotion(emotion)}
                                className="flex min-h-11 min-w-0 flex-1 items-center px-2 text-left disabled:opacity-40"
                              >
                                <span className="truncate text-[14px] font-medium leading-5 text-slate-900">{emotion.name}</span>
                                {active ? <Check size={15} className="ml-auto shrink-0 text-violet-600" /> : null}
                              </button>
                            </div>
                          )
                        })}
                      </div>
                    </>
                  )}
                  <div className="mt-3 border-t border-slate-100 pt-3">
                    <RangeSliderField
                      label="情感权重"
                      value={draft.emotionAlpha}
                      min={0}
                      max={1}
                      step={0.05}
                      defaultValue={MOBILE_TTS_DEFAULTS.emotionAlpha}
                      disabled={controlsDisabled}
                      onChange={(value) => setDraft((current) => ({ ...current, emotionAlpha: value }))}
                      formatValue={(value) => value.toFixed(2)}
                      helperText="数值越高，参考音频对表达的影响越明显。"
                    />
                  </div>
                </div>
              </details>
            ) : null}

            {draft.emotionControlMode === 'emotion_params' ? (
              <details className="group mt-2 rounded-lg border border-slate-200 bg-white">
                <summary className="flex min-h-10 cursor-pointer list-none items-center px-3 text-[13px] font-semibold leading-5 text-slate-900">
                  8 维情绪参数
                  <span className="ml-auto font-medium text-slate-500">点击展开编辑</span>
                  <ChevronRight size={15} className="ml-2 text-slate-500 transition group-open:rotate-90" />
                </summary>
                <div className="space-y-4 border-t border-slate-100 px-3 py-3">
                  {EMOTION_FIELDS.map((label, index) => (
                    <RangeSliderField
                      key={label}
                      label={label}
                      value={draft.emotionVector[index] ?? 0}
                      min={0}
                      max={1}
                      step={0.05}
                      defaultValue={MOBILE_TTS_DEFAULTS.emotionVector[index] ?? 0}
                      disabled={controlsDisabled}
                      onChange={(value) => setDraft((current) => {
                        const emotionVector = [...current.emotionVector]
                        emotionVector[index] = value
                        return { ...current, emotionVector }
                      })}
                      formatValue={(value) => value.toFixed(2)}
                    />
                  ))}
                  <RangeSliderField
                    label="情感强度"
                    value={draft.emotionAlpha}
                    min={0}
                    max={1}
                    step={0.05}
                    defaultValue={MOBILE_TTS_DEFAULTS.emotionAlpha}
                    disabled={controlsDisabled}
                    onChange={(value) => setDraft((current) => ({ ...current, emotionAlpha: value }))}
                    formatValue={(value) => value.toFixed(2)}
                  />
                </div>
              </details>
            ) : null}
          </div>
        ) : (
          <details className="group mt-3 rounded-lg border border-slate-200 bg-white">
            <summary className="flex min-h-10 cursor-pointer list-none items-center px-3 text-[13px] font-semibold leading-5 text-slate-900">
              方案二设置
              <span className="ml-auto max-w-[180px] truncate font-medium text-slate-500">{draft.v3Language || '自动语言'}</span>
              <ChevronRight size={15} className="ml-2 text-slate-500 transition group-open:rotate-90" />
            </summary>
            <div className="space-y-3 border-t border-slate-100 px-3 py-3">
              <label className="block text-[12px] font-medium leading-5 text-slate-700">
                语言
                <input
                  type="text"
                  value={draft.v3Language}
                  disabled={controlsDisabled}
                  onChange={(event) => setDraft((current) => ({ ...current, v3Language: event.target.value }))}
                  placeholder="留空自动识别"
                  className="mt-1 h-10 w-full rounded-lg border border-slate-300 px-3 text-[16px] font-normal leading-5 outline-none focus:border-violet-500 focus:ring-2 focus:ring-violet-500/20 disabled:bg-slate-100"
                />
              </label>
              <label className="block text-[12px] font-medium leading-5 text-slate-700">
                参考文案
                <textarea
                  value={draft.promptText}
                  disabled={controlsDisabled}
                  onChange={(event) => setDraft((current) => ({ ...current, promptText: event.target.value }))}
                  placeholder={selectedVoice?.referenceText || '可补充与参考音频一致的文案'}
                  className="mt-1 min-h-20 w-full resize-y rounded-lg border border-slate-300 px-3 py-2 text-[16px] font-normal leading-6 outline-none focus:border-violet-500 focus:ring-2 focus:ring-violet-500/20 disabled:bg-slate-100"
                />
              </label>
            </div>
          </details>
        )}

        <details className="group mt-2 rounded-lg border border-slate-200 bg-white">
          <summary className="flex h-10 cursor-pointer list-none items-center px-3 text-[13px] font-semibold leading-5 text-slate-900">
            音频调节
            <span className="ml-auto font-medium text-slate-500">语速 {draft.speakingSpeed.toFixed(1)}x · 音量 {Math.round(draft.volume * 100)}%</span>
            <ChevronRight size={15} className="ml-2 text-slate-500 transition group-open:rotate-90" />
          </summary>
          <div className="space-y-4 border-t border-slate-100 px-3 py-3">
            <RangeSliderField label="语速" value={draft.speakingSpeed} min={0.1} max={2} step={0.1} defaultValue={1} disabled={controlsDisabled} onChange={(value) => setDraft((current) => ({ ...current, speakingSpeed: value }))} />
            <RangeSliderField label="音量" value={draft.volume} min={0} max={5} step={0.1} defaultValue={1} disabled={controlsDisabled} onChange={(value) => setDraft((current) => ({ ...current, volume: value }))} />
          </div>
        </details>

        <div className="mt-2 min-h-[104px] rounded-lg border border-slate-200 bg-white px-3 py-2">
          <div className="flex items-center text-[14px] leading-5">
            <span className="font-semibold text-slate-900">最终配音</span>
            <span className={`ml-auto font-semibold ${resultToneClass}`}>
              {resultPresentation.label}
            </span>
          </div>
          <div className="mt-2 flex items-center gap-3">
            <button
              type="button"
              disabled={!resultPresentation.canPlay}
              onClick={() => void toggleResultPlayback()}
              aria-label={resultPlaying ? '暂停最终配音' : '播放最终配音'}
              className="flex h-11 w-11 shrink-0 items-center justify-center rounded-full bg-violet-600 text-white disabled:bg-slate-300"
            >
              {resultPlaying ? <Pause size={17} /> : <Play size={17} fill="currentColor" />}
            </button>
            <div className="min-w-0 flex-1">
              <div
                role="slider"
                tabIndex={resultPresentation.canPlay ? 0 : -1}
                aria-label="最终配音播放进度"
                aria-valuemin={0}
                aria-valuemax={Math.max(0, Math.round(effectiveResultDuration))}
                aria-valuenow={Math.round(resultCurrentTime)}
                aria-disabled={!resultPresentation.canPlay}
                onClick={(event) => {
                  const rect = event.currentTarget.getBoundingClientRect()
                  seekResult(mediaTimeFromPointer(event.clientX, rect.left, rect.width, effectiveResultDuration))
                }}
                onKeyDown={(event) => {
                  if (!resultPresentation.canPlay) return
                  if (event.key === 'ArrowRight' || event.key === 'ArrowLeft') {
                    event.preventDefault()
                    seekResult(resultCurrentTime + (event.key === 'ArrowRight' ? 5 : -5))
                  }
                }}
                className="relative flex h-8 cursor-pointer items-center gap-[2px] overflow-hidden rounded focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-violet-500"
              >
                {Array.from({ length: 42 }, (_, index) => (
                  <span
                    key={index}
                    className={`w-[2px] rounded-full ${index / 42 * 100 <= resultProgress ? 'bg-violet-600' : 'bg-violet-200'}`}
                    style={{ height: `${8 + ((index * 7) % 22)}px` }}
                  />
                ))}
              </div>
              <span className="text-[11px] font-normal leading-4 text-slate-400">
                {formatMediaClock(resultCurrentTime)} / {formatMediaClock(effectiveResultDuration)}
              </span>
            </div>
          </div>
          {resultStale ? <p className="mt-1 text-[11px] font-medium leading-4 text-amber-700">参数已变化，重新生成后才能继续。</p> : null}
        </div>

        {draft.errorMessage && !taskActive ? (
          <div className="mt-2 flex items-start gap-2 rounded-lg bg-rose-50 px-3 py-2 text-[12px] font-medium leading-5 text-rose-700" role="alert">
            <AlertCircle size={15} className="mt-0.5 shrink-0" aria-hidden="true" />
            <span>{draft.errorMessage}</span>
          </div>
        ) : null}

        <div
          data-mobile-tts-actions="true"
          className="sticky bottom-0 z-20 -mx-4 mt-2 border-t border-slate-200 bg-white px-4 py-2.5"
        >
          <div className="grid grid-cols-[0.72fr_1fr] gap-3">
            <button type="button" onClick={() => void startGeneration()} disabled={controlsDisabled || resourcesLoading || !draft.sourceText.trim()} className="h-11 rounded-lg border border-slate-500 bg-white text-[14px] font-semibold text-slate-800 disabled:text-slate-300">
              {taskActive ? '生成中' : generatedPreviewUrl ? '重新生成' : '生成配音'}
            </button>
            <button type="button" onClick={openNextStep} disabled={!resultReady || exiting || navigationSaving} className="h-11 rounded-lg bg-violet-600 text-[14px] font-semibold text-white disabled:bg-slate-300">
              下一步：生成口播
            </button>
          </div>
        </div>
      </div>

      {voicePickerOpen && (
        <div className="fixed inset-0 z-[140] flex items-end bg-slate-950/35" role="dialog" aria-modal="true" aria-label="选择更多音色">
          <button type="button" aria-label="关闭音色选择" onClick={() => setVoicePickerOpen(false)} className="absolute inset-0" />
          <div className="relative z-10 mx-auto max-h-[72dvh] w-full max-w-[430px] rounded-t-3xl bg-white px-4 pb-[max(1rem,env(safe-area-inset-bottom))] pt-4">
            <div className="flex items-center"><h3 className="text-[18px] font-semibold leading-6">选择音色</h3><button type="button" onClick={() => setVoicePickerOpen(false)} className="ml-auto h-11 px-3 text-[14px] font-semibold leading-5 text-violet-600">完成</button></div>
            <SearchField value={voiceSearch} onChange={setVoiceSearch} placeholder="搜索音色" label="搜索音色" />
            <div className="mt-3 max-h-[48dvh] overflow-y-auto">
              {visibleVoices.map((voice) => {
                const playing = voice.id === playingVoiceId
                const unavailableForV3 = draft.engine === 'cosyvoice3' && !voice.referenceText.trim()
                return (
                  <div key={voice.id} className="flex min-h-14 items-center border-b border-slate-100">
                    <button
                      type="button"
                      disabled={controlsDisabled}
                      onClick={() => void toggleVoicePreview(voice)}
                      aria-label={playing ? `暂停试听${voice.name}` : `试听${voice.name}`}
                      className="flex h-11 w-11 shrink-0 items-center justify-center rounded-full text-violet-600 disabled:opacity-40"
                    >
                      {playing ? <Pause size={15} /> : <Play size={15} fill="currentColor" />}
                    </button>
                    <button
                      type="button"
                      disabled={controlsDisabled || unavailableForV3}
                      onClick={() => {
                        selectVoice(voice)
                        setVoicePickerOpen(false)
                      }}
                      className="flex min-h-14 min-w-0 flex-1 items-center px-2 text-left text-[14px] font-semibold leading-5 disabled:opacity-40"
                    >
                      <span className="min-w-0 flex-1">
                        <span className="block truncate">{voice.name}</span>
                        <span className="block truncate text-[11px] font-normal leading-4 text-slate-400">
                          {unavailableForV3 ? '缺少方案二参考文案' : voice.referenceText || voice.sourceAudioFilename || '参考音色'}
                        </span>
                      </span>
                      {voice.id === draft.voiceId && <Check size={16} className="ml-auto shrink-0 text-violet-600" />}
                    </button>
                  </div>
                )
              })}
              {!visibleVoices.length ? (
                <div className="flex min-h-28 flex-col items-center justify-center gap-2 text-center">
                  <p className="text-[14px] font-medium leading-5 text-slate-400">没有匹配的音色</p>
                  <Link
                    to={voiceOnboardingUrl}
                    className="inline-flex min-h-11 items-center justify-center rounded-xl bg-violet-600 px-5 text-[14px] font-semibold text-white active:bg-violet-700"
                  >
                    添加音色
                  </Link>
                </div>
              ) : null}
            </div>
          </div>
        </div>
      )}

      {(submitting || taskActive) && (
        <BusyOverlay
          variant="bar"
          title={submitting ? '正在提交配音任务' : '正在生成配音'}
          detail="任务由后台继续执行，离开页面不会取消。"
          message={taskMessage}
          nextMessage={taskNextMessage}
          progress={taskProgress}
          progressVisible={taskProgressVisible}
          className="fixed inset-0 z-[110]"
          action={onExit ? (
            <button
              type="button"
              onClick={handleExit}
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

function TtsPrototypeProgress({
  onAll,
  saveState,
}: {
  onAll: () => void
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
    <section className="h-[68px] rounded-lg border border-slate-200 bg-white px-3 py-2.5 shadow-sm shadow-slate-100">
      <div className="grid grid-cols-[1fr_auto_1fr] items-center text-[11px] leading-4">
        <span className="font-normal text-slate-500">第 2/8 步</span>
        <span className="inline-flex items-center gap-1.5 text-[14px] font-semibold text-slate-900">
          TTS 配音
          <span className={`h-1.5 w-1.5 rounded-full ${saveTone}`} aria-label={saveLabel} title={saveLabel} />
        </span>
        <span className="text-right font-normal text-slate-500">下一步：生成口播</span>
      </div>
      <div className="mt-3 flex items-center gap-3">
        <div className="h-1.5 flex-1 overflow-hidden rounded-full bg-slate-200">
          <div className="h-full w-1/4 rounded-full bg-violet-600" />
        </div>
        <button
          type="button"
          onClick={onAll}
          className="relative flex items-center gap-1 text-[12px] font-medium leading-4 text-violet-600 after:absolute after:inset-x-0 after:top-1/2 after:h-11 after:-translate-y-1/2 after:content-['']"
        >
          全部步骤 <ChevronRight size={13} />
        </button>
      </div>
    </section>
  )
}

function SearchField({
  value,
  onChange,
  placeholder,
  label,
}: {
  value: string
  onChange: (value: string) => void
  placeholder: string
  label: string
}) {
  return (
    <label className="relative block">
      <span className="sr-only">{label}</span>
      <Search
        size={18}
        className="pointer-events-none absolute left-4 top-1/2 -translate-y-1/2 text-slate-400"
        aria-hidden="true"
      />
      <input
        type="search"
        value={value}
        onChange={(event) => onChange(event.target.value)}
        placeholder={placeholder}
        className="h-12 w-full rounded-2xl border border-slate-200 bg-white pl-11 pr-4 text-base text-slate-900 outline-none placeholder:text-slate-400 focus:border-violet-400 focus:ring-4 focus:ring-violet-500/10"
      />
    </label>
  )
}
