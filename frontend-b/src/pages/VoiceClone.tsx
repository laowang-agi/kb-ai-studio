import { useEffect, useRef, useState, type ChangeEvent, type DragEvent } from 'react'
import { useNavigate, useSearchParams } from 'react-router-dom'
import {
  clearVoiceLibraryItems,
  createVoiceLibraryItem,
  deleteVoiceLibraryItem,
  discardTempVoiceAudio,
  listVoiceLibraryItems,
  processVoiceReferenceAudio,
  resolveVoiceLibraryAudioUrl,
  updateVoiceLibraryItem,
  type ProcessVoiceReferenceResult,
  type VoiceLibraryItem,
} from '../api/voiceLibrary'
import {
  clearEmotionReferenceItems,
  createEmotionReferenceItem,
  deleteEmotionReferenceItem,
  discardTempEmotionAudio,
  listEmotionReferenceItems,
  processEmotionReferenceAudio,
  resolveEmotionReferenceAudioUrl,
  updateEmotionReferenceItem,
  type EmotionReferenceItem,
  type ProcessEmotionReferenceResult,
} from '../api/emotionReference'
import { UPLOAD_LIMIT_BYTES } from '../api/uploadLimits'
import { getApiUserId } from '../api/client'
import {
  cloneVoiceV2FromLibrary,
  cloneVoiceV3FromLibrary,
  getSupportedLanguages,
  resolveAudioUrl,
  type TTSLanguageOption,
} from '../api/tts'
import { useToast } from '../features/feedback/ToastContext'
import ModalPortal from '../features/feedback/ModalPortal'
import {
  UploadProgressModal,
  createInitialUploadProgressFromSize,
  toUploadProcessingProgress,
  toUploadProgressView,
  type UploadProgressView,
} from '../features/feedback/UploadProgress'
import ControlCenterLayout, { type ControlCenterNavItem } from '../features/layout/ControlCenterLayout'
import BgmLibraryPanel from '../features/voice/BgmLibraryPanel'
import OmniVoiceLanguagePicker from '../features/voice/OmniVoiceLanguagePicker'
import PolyphoneHelpModal from '../features/voice/PolyphoneHelpModal'
import {
  REFERENCE_AUDIO_UPLOAD_ACCEPT,
  SUPPORTED_REFERENCE_AUDIO_FORMATS_TEXT,
  validateAudioUploadFile,
} from '../api/audioUploadFormats'
import {
  VOICE_REFERENCE_GUIDANCE,
  optimizedVoiceReferenceMessage,
  readAudioFileDuration,
  voiceReferenceDurationMessage,
} from '../features/voice/voiceReferenceDuration'
import { formatTaskPollErrorDetail, useTaskPolling } from '../features/tasks/useTaskPolling'
import {
  friendlyAudioProcessingTaskError,
  friendlyTtsTaskError,
} from '../features/tasks/friendlyTtsError'
import { RangeSliderField } from '../features/controls/RangeSliderField'
import { getWorkflowReturnTo } from '../features/navigation/workflowReturn'

type VoiceSection = 'tts-tuning' | 'voice-library' | 'emotion-reference' | 'bgm-library'
type ProcessStatus = 'idle' | 'processing' | 'ready' | 'saving' | 'error'
type EmotionUploadStep = 'idle' | 'processing' | 'success'
type BannerMessage = null | { tone: 'success' | 'error' | 'info'; text: string }
type TtsEmotionControlMode = 'same_as_voice' | 'emotion_audio' | 'emotion_params'
type TtsV3Mode = 'zero_shot'
const EMOTION_PRESET_PLACEHOLDER = '预设情绪...'

const ttsEnginePlans = [
  {
    key: 'cosyvoice3' as const,
    planLabel: 'TTS方案二',
    navLabel: '全球语言',
    title: 'TTS方案二 · 全球语言',
    subtitle: '多语言参考克隆',
    description: '支持多国语言参考克隆，适合规模化跨语言内容生产。',
    languageSupport: '支持全球600多语言生成',
    accentClass: 'pink' as const,
  },
  {
    key: 'indextts2' as const,
    planLabel: 'TTS方案一',
    navLabel: '情感控制',
    title: 'TTS方案一 · 情感控制',
    subtitle: '情感控制型声音克隆',
    description: '适合中文口播和情绪起伏明显的内容，可用情感参考或 8 维情绪参数控制表达。',
    languageSupport: '中文为主，也可处理英文和中英混合文案',
    accentClass: 'purple' as const,
  },
] as const

const ttsV3ReferenceCloneHint = '使用所选参考音色朗读文案；跨语言效果由文案语言和参考音频共同决定。'
const ttsV3LanguageLabelMap: Record<string, string> = {
  zh: '中文',
  chinese: '中文',
  en: '英文',
  english: '英文',
  ja: '日语',
  japanese: '日语',
  ko: '韩语',
  korean: '韩语',
  de: '德语',
  german: '德语',
  es: '西班牙语',
  spanish: '西班牙语',
  fr: '法语',
  french: '法语',
  it: '意大利语',
  italian: '意大利语',
  ru: '俄语',
  russian: '俄语',
}

const ttsEmotionVectorFields = [
  { key: 'joy', label: '喜悦' },
  { key: 'anger', label: '愤怒' },
  { key: 'sorrow', label: '哀伤' },
  { key: 'fear', label: '恐惧' },
  { key: 'disgust', label: '厌恶' },
  { key: 'sadness', label: '低落' },
  { key: 'surprise', label: '惊喜' },
  { key: 'calm', label: '平静' },
] as const

const ttsEmotionPresets = [
  { key: 'neutral', label: '中性', values: { joy: 0, anger: 0, sorrow: 0, fear: 0, disgust: 0, sadness: 0, surprise: 0, calm: 0 } },
  { key: 'happy', label: '开心', values: { joy: 0.8, anger: 0, sorrow: 0, fear: 0, disgust: 0, sadness: 0, surprise: 0.1, calm: 0.1 } },
  { key: 'sad', label: '悲伤', values: { joy: 0, anger: 0, sorrow: 0.7, fear: 0, disgust: 0, sadness: 0.3, surprise: 0, calm: 0 } },
  { key: 'angry', label: '愤怒', values: { joy: 0, anger: 0.8, sorrow: 0, fear: 0, disgust: 0.1, sadness: 0, surprise: 0, calm: 0 } },
  { key: 'gentle', label: '温柔', values: { joy: 0.3, anger: 0, sorrow: 0, fear: 0, disgust: 0, sadness: 0, surprise: 0, calm: 0.7 } },
  { key: 'excited', label: '兴奋', values: { joy: 0.5, anger: 0, sorrow: 0, fear: 0, disgust: 0, sadness: 0, surprise: 0.5, calm: 0 } },
] as const

function parseVoiceSection(value: string | null): VoiceSection {
  if (value === 'tts-tuning' || value === 'emotion-reference' || value === 'bgm-library' || value === 'voice-library') {
    return value
  }
  return 'tts-tuning'
}

const navItems: ControlCenterNavItem[] = [
  { key: 'tts-tuning', label: 'TTS 配音', icon: 'fa-wand-magic-sparkles' },
  { key: 'voice-library', label: '音色库', icon: 'fa-microphone-lines' },
  { key: 'emotion-reference', label: '情感参考', icon: 'fa-face-smile-wink' },
  { key: 'bgm-library', label: '背景音乐', icon: 'fa-music' },
]

const emotionReferenceItems = [
  {
    id: 'emo_1',
    name: '愤怒咆哮',
    description: '激烈的情绪爆发，音量大，语速快。',
    duration: '00:06',
    accent: 'red' as const,
  },
  {
    id: 'emo_2',
    name: '悲伤低落',
    description: '语速缓慢，带有轻微的叹气和哽咽感。',
    duration: '00:08',
    accent: 'blue' as const,
  },
]

function clearAudioElement(audio: HTMLAudioElement | null) {
  if (!audio) return
  audio.pause()
  try {
    audio.currentTime = 0
  } catch {
    // Some browsers can reject seeking while the element is detaching.
  }
  audio.removeAttribute('src')
  audio.load()
}

export default function VoiceClone() {
  const navigate = useNavigate()
  const [searchParams, setSearchParams] = useSearchParams()
  const workflowReturnTo = getWorkflowReturnTo(searchParams)
  const { showError, showInfo, showSuccess } = useToast()
  const fileInputRef = useRef<HTMLInputElement | null>(null)
  const emotionFileInputRef = useRef<HTMLInputElement | null>(null)
  const previewAudioRef = useRef<HTMLAudioElement | null>(null)
  const emotionPreviewAudioRef = useRef<HTMLAudioElement | null>(null)
  const listAudioRef = useRef<HTMLAudioElement | null>(null)
  const [section, setSection] = useState<VoiceSection>(() => parseVoiceSection(searchParams.get('section')))
  const [items, setItems] = useState<VoiceLibraryItem[]>([])
  const [itemsLoading, setItemsLoading] = useState(true)
  const [emotionItems, setEmotionItems] = useState<EmotionReferenceItem[]>([])
  const [emotionItemsLoading, setEmotionItemsLoading] = useState(false)
  const [banner, setBanner] = useState<BannerMessage>(null)
  const [addModalOpen, setAddModalOpen] = useState(false)
  const [modalBanner, setModalBanner] = useState<BannerMessage>(null)
  const [voiceName, setVoiceName] = useState('')
  const [referenceText, setReferenceText] = useState('')
  const [purificationEnabled, setPurificationEnabled] = useState(true)
  const [recognitionEnabled, setRecognitionEnabled] = useState(true)
  const [selectedFile, setSelectedFile] = useState<File | null>(null)
  const [selectedFileName, setSelectedFileName] = useState('')
  const [tempAudioId, setTempAudioId] = useState('')
  const [previewAudioUrl, setPreviewAudioUrl] = useState('')
  const [previewDurationSeconds, setPreviewDurationSeconds] = useState(0)
  const [previewCurrentTimeSeconds, setPreviewCurrentTimeSeconds] = useState(0)
  const [processStatus, setProcessStatus] = useState<ProcessStatus>('idle')
  const [processingTaskId, setProcessingTaskId] = useState<string | null>(null)
  const [processingTaskMessage, setProcessingTaskMessage] = useState('')
  const [processingTaskNextMessage, setProcessingTaskNextMessage] = useState('')
  const [processingTaskProgress, setProcessingTaskProgress] = useState<number | null>(null)
  const [processingTaskProgressVisible, setProcessingTaskProgressVisible] = useState(false)
  const [voiceUploadProgress, setVoiceUploadProgress] = useState<UploadProgressView | null>(null)
  const [dragActive, setDragActive] = useState(false)
  const [deleteTarget, setDeleteTarget] = useState<VoiceLibraryItem | null>(null)
  const [deleteBusy, setDeleteBusy] = useState(false)
  const [clearVoiceOpen, setClearVoiceOpen] = useState(false)
  const [clearVoiceBusy, setClearVoiceBusy] = useState(false)
  const [playingAudioId, setPlayingAudioId] = useState<string | null>(null)
  const [audioDurations, setAudioDurations] = useState<Record<string, string>>({})
  const [emotionAudioDurations, setEmotionAudioDurations] = useState<Record<string, string>>({})
  const [emotionModalOpen, setEmotionModalOpen] = useState(false)
  const [emotionUploadStep, setEmotionUploadStep] = useState<EmotionUploadStep>('idle')
  const [emotionModalBanner, setEmotionModalBanner] = useState<BannerMessage>(null)
  const [emotionPurifyEnabled, setEmotionPurifyEnabled] = useState(true)
  const [emotionDragActive, setEmotionDragActive] = useState(false)
  const [emotionPresetLabel, setEmotionPresetLabel] = useState('预设情绪...')
  const [emotionCustomLabel, setEmotionCustomLabel] = useState('')
  const [emotionDescription, setEmotionDescription] = useState('')
  const [emotionSelectedFile, setEmotionSelectedFile] = useState<File | null>(null)
  const [emotionSelectedFileName, setEmotionSelectedFileName] = useState('')
  const [emotionTempAudioId, setEmotionTempAudioId] = useState('')
  const [emotionPreviewAudioUrl, setEmotionPreviewAudioUrl] = useState('')
  const [emotionPreviewDurationSeconds, setEmotionPreviewDurationSeconds] = useState(0)
  const [emotionPreviewCurrentTimeSeconds, setEmotionPreviewCurrentTimeSeconds] = useState(0)
  const [emotionProcessingTaskId, setEmotionProcessingTaskId] = useState<string | null>(null)
  const [emotionUploadProgress, setEmotionUploadProgress] = useState<UploadProgressView | null>(null)
  const [emotionSaving, setEmotionSaving] = useState(false)
  const [emotionDeleteTarget, setEmotionDeleteTarget] = useState<EmotionReferenceItem | null>(null)
  const [emotionDeleteBusy, setEmotionDeleteBusy] = useState(false)
  const [emotionClearOpen, setEmotionClearOpen] = useState(false)
  const [emotionClearBusy, setEmotionClearBusy] = useState(false)
  const [emotionDetailTarget, setEmotionDetailTarget] = useState<EmotionReferenceItem | null>(null)
  const [emotionDetailName, setEmotionDetailName] = useState('')
  const [emotionDetailDescription, setEmotionDetailDescription] = useState('')
  const [emotionDetailSaving, setEmotionDetailSaving] = useState(false)
  const emotionDetailAudioRef = useRef<HTMLAudioElement | null>(null)
  const [emotionDetailAudioPlaying, setEmotionDetailAudioPlaying] = useState(false)
  const [emotionDetailAudioDurationSeconds, setEmotionDetailAudioDurationSeconds] = useState(0)
  const [emotionDetailAudioCurrentTimeSeconds, setEmotionDetailAudioCurrentTimeSeconds] = useState(0)
  const [detailTarget, setDetailTarget] = useState<VoiceLibraryItem | null>(null)
  const [detailVoiceName, setDetailVoiceName] = useState('')
  const [detailReferenceText, setDetailReferenceText] = useState('')
  const [detailSaving, setDetailSaving] = useState(false)
  const detailAudioRef = useRef<HTMLAudioElement | null>(null)
  const [detailAudioPlaying, setDetailAudioPlaying] = useState(false)
  const [detailAudioDurationSeconds, setDetailAudioDurationSeconds] = useState(0)
  const [detailAudioCurrentTimeSeconds, setDetailAudioCurrentTimeSeconds] = useState(0)

  const ttsVoicePreviewAudioRef = useRef<HTMLAudioElement | null>(null)
  const ttsEmotionPreviewAudioRef = useRef<HTMLAudioElement | null>(null)
  const ttsResultAudioRef = useRef<HTMLAudioElement | null>(null)
  const initialTtsSession = (() => {
    try {
      const raw = window.sessionStorage.getItem(`kb_ai_voice_tts_workbench_v1:${getApiUserId() || 'anonymous'}`)
      if (!raw) return null
      return JSON.parse(raw) as {
        script?: string
        engine?: 'indextts2' | 'cosyvoice3'
        voiceId?: string
        audioUrl?: string
        generatedAt?: number | null
        duration?: number | null
      }
    } catch {
      return null
    }
  })()
  const [ttsScript, setTtsScript] = useState(() => initialTtsSession?.script ?? '')
  const [polyphoneHelpOpen, setPolyphoneHelpOpen] = useState(false)
  const [selectedTtsEngine, setSelectedTtsEngine] = useState<'indextts2' | 'cosyvoice3'>(() =>
    initialTtsSession?.engine === 'indextts2' ? 'indextts2' : 'cosyvoice3',
  )
  const [selectedTtsVoiceId, setSelectedTtsVoiceId] = useState(() => initialTtsSession?.voiceId ?? '')
  const [ttsVoiceSearch, setTtsVoiceSearch] = useState('')
  const [ttsV3Language, setTtsV3Language] = useState('')
  const [ttsLanguagePanelOpen, setTtsLanguagePanelOpen] = useState(false)
  const [ttsLanguageOptions, setTtsLanguageOptions] = useState<TTSLanguageOption[]>([])
  const [ttsEmotionAlpha, setTtsEmotionAlpha] = useState(0.5)
  const [ttsSpeakingSpeed, setTtsSpeakingSpeed] = useState(1)
  const [ttsVolume, setTtsVolume] = useState(1)
  const [ttsEmotionControlMode, setTtsEmotionControlMode] = useState<TtsEmotionControlMode>('same_as_voice')
  const [selectedTtsEmotionId, setSelectedTtsEmotionId] = useState('')
  const [ttsEmotionParams, setTtsEmotionParams] = useState({
    joy: 0,
    anger: 0,
    sorrow: 0,
    fear: 0,
    disgust: 0,
    sadness: 0,
    surprise: 0,
    calm: 0,
  })
  const [ttsGenerating, setTtsGenerating] = useState(false)
  const [ttsTaskId, setTtsTaskId] = useState<string | null>(null)
  const [ttsTaskProgress, setTtsTaskProgress] = useState<number | null>(null)
  const [ttsTaskMessage, setTtsTaskMessage] = useState('')
  const [ttsTaskNextMessage, setTtsTaskNextMessage] = useState('')
  const [ttsTaskProgressVisible, setTtsTaskProgressVisible] = useState(false)
  const [ttsGeneratedAudioUrl, setTtsGeneratedAudioUrl] = useState(() => initialTtsSession?.audioUrl ?? '')
  const [ttsGeneratedAt, setTtsGeneratedAt] = useState<number | null>(() =>
    typeof initialTtsSession?.generatedAt === 'number' ? initialTtsSession.generatedAt : null,
  )
  const [ttsGeneratedDuration, setTtsGeneratedDuration] = useState<number | null>(() =>
    typeof initialTtsSession?.duration === 'number' ? initialTtsSession.duration : null,
  )

  useEffect(() => {
    try {
      const storageKey = `kb_ai_voice_tts_workbench_v1:${getApiUserId() || 'anonymous'}`
      window.sessionStorage.setItem(storageKey, JSON.stringify({
        script: ttsScript,
        engine: selectedTtsEngine,
        voiceId: selectedTtsVoiceId,
        audioUrl: ttsGeneratedAudioUrl,
        generatedAt: ttsGeneratedAt,
        duration: ttsGeneratedDuration,
      }))
    } catch {
      // Ignore storage quota or privacy-mode errors.
    }
  }, [selectedTtsEngine, selectedTtsVoiceId, ttsGeneratedAt, ttsGeneratedAudioUrl, ttsGeneratedDuration, ttsScript])
  const [ttsVoicePreviewPlaying, setTtsVoicePreviewPlaying] = useState(false)
  const [pendingTtsPreviewVoiceId, setPendingTtsPreviewVoiceId] = useState<string | null>(null)
  const [ttsEmotionPreviewPlaying, setTtsEmotionPreviewPlaying] = useState(false)
  const [pendingTtsEmotionPreviewId, setPendingTtsEmotionPreviewId] = useState<string | null>(null)

  const selectedTtsPlan = ttsEnginePlans.find((plan) => plan.key === selectedTtsEngine) ?? ttsEnginePlans[0]
  const ttsEngineVoiceItems = items.filter((item) => item.supportedEngines.includes(selectedTtsEngine))
  const normalizedTtsVoiceSearch = ttsVoiceSearch.trim().toLowerCase()
  const filteredTtsVoiceItems = ttsEngineVoiceItems.filter((item) => {
    if (!normalizedTtsVoiceSearch) return true
    const searchSource = [item.name, item.referenceText, item.sourceAudioFilename].filter(Boolean).join(' ').toLowerCase()
    return searchSource.includes(normalizedTtsVoiceSearch)
  })
  const selectedTtsVoice = items.find((item) => item.id === selectedTtsVoiceId) ?? null
  const selectedTtsEmotion = emotionItems.find((item) => item.id === selectedTtsEmotionId) ?? null
  const selectedTtsPromptText = selectedTtsVoice?.referenceText?.trim() || ''
  const ttsScriptLength = ttsScript.trim().length
  const ttsV3ModeEffective: TtsV3Mode = 'zero_shot'
  const ttsV3NeedsVoice = selectedTtsEngine === 'cosyvoice3'
  const normalizedTtsV3Language = ttsV3Language.trim().toLowerCase()
  const selectedTtsV3LanguageOption = normalizedTtsV3Language
    ? ttsLanguageOptions.find((option) =>
      [option.code, option.id, option.name, option.english_name]
        .filter(Boolean)
        .some((value) => String(value).trim().toLowerCase() === normalizedTtsV3Language)
    ) ?? null
    : null
  const selectedTtsV3LanguageLabel = normalizedTtsV3Language
    ? ttsV3LanguageLabelMap[normalizedTtsV3Language] || selectedTtsV3LanguageOption?.name || selectedTtsV3LanguageOption?.english_name || ttsV3Language
    : '自动识别'
  const ttsCanGenerate =
    !ttsGenerating &&
    ttsScriptLength > 0 &&
    (selectedTtsEngine === 'indextts2' ? !!selectedTtsVoice : (!ttsV3NeedsVoice || !!selectedTtsVoice)) &&
    (selectedTtsEngine === 'indextts2'
      ? ttsEmotionControlMode !== 'emotion_audio' || !!selectedTtsEmotionId
      : true)

  useEffect(() => {
    const nextSection = parseVoiceSection(searchParams.get('section'))
    setSection((current) => (current === nextSection ? current : nextSection))
  }, [searchParams])

  function pauseOtherVoiceAudios(except?: 'tts-voice' | 'tts-emotion' | 'tts-result' | 'list' | 'detail' | 'emotion-detail' | 'modal-preview' | 'emotion-modal-preview') {
    if (except !== 'tts-voice' && ttsVoicePreviewAudioRef.current && !ttsVoicePreviewAudioRef.current.paused) {
      ttsVoicePreviewAudioRef.current.pause()
      setTtsVoicePreviewPlaying(false)
      setPendingTtsPreviewVoiceId(null)
    }
    if (except !== 'tts-emotion' && ttsEmotionPreviewAudioRef.current && !ttsEmotionPreviewAudioRef.current.paused) {
      ttsEmotionPreviewAudioRef.current.pause()
      setTtsEmotionPreviewPlaying(false)
      setPendingTtsEmotionPreviewId(null)
    }
    if (except !== 'tts-result' && ttsResultAudioRef.current && !ttsResultAudioRef.current.paused) {
      ttsResultAudioRef.current.pause()
    }
    if (except !== 'list' && listAudioRef.current && !listAudioRef.current.paused) {
      listAudioRef.current.pause()
      listAudioRef.current.currentTime = 0
      setPlayingAudioId((current) => (current && current !== 'modal-preview' && current !== 'emotion-modal-preview' ? null : current))
    }
    if (except !== 'detail' && detailAudioRef.current && !detailAudioRef.current.paused) {
      detailAudioRef.current.pause()
      detailAudioRef.current.currentTime = 0
      setDetailAudioPlaying(false)
      setDetailAudioCurrentTimeSeconds(0)
    }
    if (except !== 'emotion-detail' && emotionDetailAudioRef.current && !emotionDetailAudioRef.current.paused) {
      emotionDetailAudioRef.current.pause()
      emotionDetailAudioRef.current.currentTime = 0
      setEmotionDetailAudioPlaying(false)
      setEmotionDetailAudioCurrentTimeSeconds(0)
    }
    if (except !== 'modal-preview' && previewAudioRef.current && !previewAudioRef.current.paused) {
      previewAudioRef.current.pause()
      previewAudioRef.current.currentTime = 0
      setPreviewCurrentTimeSeconds(0)
      setPlayingAudioId((current) => (current === 'modal-preview' ? null : current))
    }
    if (except !== 'emotion-modal-preview' && emotionPreviewAudioRef.current && !emotionPreviewAudioRef.current.paused) {
      emotionPreviewAudioRef.current.pause()
      emotionPreviewAudioRef.current.currentTime = 0
      setEmotionPreviewCurrentTimeSeconds(0)
      setPlayingAudioId((current) => (current === 'emotion-modal-preview' ? null : current))
    }
  }

  function updateSectionSearchParams(nextSection: VoiceSection) {
    pauseOtherVoiceAudios()
    setSection(nextSection)
    const next = new URLSearchParams(searchParams)
    if (nextSection === 'tts-tuning') {
      next.delete('section')
    } else {
      next.set('section', nextSection)
    }
    setSearchParams(next)
  }

  useEffect(() => {
    if (section !== 'voice-library' && section !== 'tts-tuning') return
    void loadVoiceLibraryItems()
  }, [section])

  useEffect(() => {
    if (!banner) return
    if (banner.tone === 'success') {
      showSuccess(banner.text)
    } else if (banner.tone === 'error') {
      showError(banner.text)
    } else {
      showInfo(banner.text)
    }
    setBanner(null)
  }, [banner, showError, showInfo, showSuccess])

  useEffect(() => {
    if (section !== 'emotion-reference' && section !== 'tts-tuning') return
    void loadEmotionReferenceItems()
  }, [section])

  useEffect(() => {
    if (section !== 'tts-tuning') return
    let cancelled = false
    void getSupportedLanguages()
      .then((languages) => {
        if (!cancelled) setTtsLanguageOptions(languages)
      })
      .catch(() => {
        if (!cancelled) setTtsLanguageOptions([])
      })
    return () => {
      cancelled = true
    }
  }, [section])

  useEffect(() => {
    if (itemsLoading) return
    const firstAvailable = ttsEngineVoiceItems[0]?.id || ''
    if (!selectedTtsVoiceId) {
      if (firstAvailable) setSelectedTtsVoiceId(firstAvailable)
      return
    }
    const stillAvailable = ttsEngineVoiceItems.some((item) => item.id === selectedTtsVoiceId)
    if (!stillAvailable) setSelectedTtsVoiceId(firstAvailable)
  }, [itemsLoading, selectedTtsEngine, items])

  useEffect(() => {
    if (selectedTtsEmotionId) return
    const firstEmotion = emotionItems[0]?.id || ''
    if (firstEmotion) setSelectedTtsEmotionId(firstEmotion)
  }, [emotionItems])

  useTaskPolling<{
    audio_url: string
    engine?: string
    duration?: number | null
    project_audio_path?: string | null
  }>({
    taskId: ttsTaskId,
    intervalMs: 1500,
    onTask: async (task) => {
        const nextProgress = typeof task.progress === 'number' ? task.progress : null
        const nextMessage = String(task.message || '')
        const nextTaskMessage = String(task.next_message || '')
        const nextProgressVisible = Boolean(task.progress_visible)
        if (task.status === 'pending' || task.status === 'running') {
          setTtsTaskProgress(nextProgress)
          setTtsTaskMessage(nextMessage)
          setTtsTaskNextMessage(nextTaskMessage)
          setTtsTaskProgressVisible(nextProgressVisible)
          setTtsGenerating(true)
          return
        }
        if (task.status === 'completed' && task.result) {
          const generatedAt = Date.now()
          const resolvedUrl = resolveAudioUrl(task.result.audio_url)
          const nextAudioUrl = resolvedUrl.includes('?')
            ? `${resolvedUrl}&t=${generatedAt}`
            : `${resolvedUrl}?t=${generatedAt}`
          setTtsTaskProgress(1)
          setTtsTaskMessage(task.message || '配音生成完成')
          setTtsTaskNextMessage('')
          setTtsTaskProgressVisible(nextProgressVisible)
          setTtsTaskId(null)
          setTtsGenerating(false)
          setTtsGeneratedAudioUrl(nextAudioUrl)
          setTtsGeneratedAt(generatedAt)
          setTtsGeneratedDuration(typeof task.result.duration === 'number' ? task.result.duration : null)
          showSuccess('配音生成完成，可以直接试听。')
          return
        }
        if (task.status === 'completed') {
          setTtsTaskProgress(null)
          setTtsTaskMessage('')
          setTtsTaskNextMessage('')
          setTtsTaskProgressVisible(false)
          setTtsTaskId(null)
          setTtsGenerating(false)
          showError('配音任务已结束，但没有返回可试听的音频，请重新生成。')
          return
        }
        if (task.status === 'failed' || task.status === 'cancelled') {
          setTtsTaskProgress(null)
          setTtsTaskMessage('')
          setTtsTaskNextMessage('')
          setTtsTaskProgressVisible(false)
          setTtsTaskId(null)
          setTtsGenerating(false)
          showError(friendlyTtsTaskError(task.error, task.error_code))
        }
    },
    onNoticeablePollError: () => {
      showError('配音任务状态暂时无法查询，系统正在重试。')
    },
  })

  async function handleGenerateTts() {
    const sourceText = ttsScript.trim()
    if (!sourceText) {
      showInfo('请先输入要生成的配音文案。')
      return
    }
    if (selectedTtsEngine === 'indextts2' && !selectedTtsVoice) {
      showInfo('TTS方案一需要先选择一个音色。')
      return
    }
    if (selectedTtsEngine === 'cosyvoice3' && ttsV3NeedsVoice && !selectedTtsVoice) {
      showInfo('当前全球语言模式需要先选择一个参考音色。')
      return
    }
    setTtsGenerating(true)
    setTtsTaskProgress(null)
    setTtsTaskMessage('任务已提交')
    setTtsTaskNextMessage('等待后端开始处理')
    setTtsTaskProgressVisible(false)
    setTtsGeneratedAudioUrl('')
    setTtsGeneratedAt(null)
    setTtsGeneratedDuration(null)
    try {
      const task = selectedTtsEngine === 'indextts2'
        ? await cloneVoiceV2FromLibrary({
            voice_id: selectedTtsVoiceId,
            text: sourceText,
            speaking_speed: ttsSpeakingSpeed,
            volume: ttsVolume,
            emo_vector: ttsEmotionControlMode === 'emotion_params'
              ? ttsEmotionVectorFields.map((field) => ttsEmotionParams[field.key])
              : undefined,
            emotion_reference_id: ttsEmotionControlMode === 'emotion_audio' ? selectedTtsEmotionId : undefined,
            emo_alpha: ttsEmotionAlpha,
            low_vram: true,
        })
        : await cloneVoiceV3FromLibrary({
            voice_id: selectedTtsVoiceId || undefined,
            text: sourceText,
            prompt_text: '',
            speed: ttsSpeakingSpeed,
            volume: ttsVolume,
            mode: ttsV3ModeEffective,
            language: ttsV3Language || undefined,
          })
      setTtsTaskId(task.task_id)
      showInfo('已提交配音生成任务，正在处理中。')
    } catch (error) {
      setTtsGenerating(false)
      setTtsTaskProgress(null)
      setTtsTaskMessage('')
      setTtsTaskNextMessage('')
      setTtsTaskProgressVisible(false)
      setTtsTaskId(null)
      showError(friendlyTtsTaskError(error))
    }
  }

  function toggleTtsVoicePreview(voiceId: string, audioUrl: string) {
    const audio = ttsVoicePreviewAudioRef.current
    if (!audio) return
    const playingSame = audio && !audio.paused && pendingTtsPreviewVoiceId === voiceId
    if (playingSame) {
      audio.pause()
      setTtsVoicePreviewPlaying(false)
      setPendingTtsPreviewVoiceId(null)
      return
    }
    pauseOtherVoiceAudios('tts-voice')
    audio.src = audioUrl
    audio.currentTime = 0
    audio.play().then(() => {
      setTtsVoicePreviewPlaying(true)
      setPendingTtsPreviewVoiceId(voiceId)
    }).catch(() => {
      setTtsVoicePreviewPlaying(false)
      setPendingTtsPreviewVoiceId(null)
    })
  }

  function toggleTtsEmotionPreview(emotionId: string, audioUrl: string) {
    const audio = ttsEmotionPreviewAudioRef.current
    if (!audio) return
    const playingSame = audio && !audio.paused && pendingTtsEmotionPreviewId === emotionId
    if (playingSame) {
      audio.pause()
      setTtsEmotionPreviewPlaying(false)
      setPendingTtsEmotionPreviewId(null)
      return
    }
    pauseOtherVoiceAudios('tts-emotion')
    audio.src = audioUrl
    audio.currentTime = 0
    audio.play().then(() => {
      setTtsEmotionPreviewPlaying(true)
      setPendingTtsEmotionPreviewId(emotionId)
    }).catch(() => {
      setTtsEmotionPreviewPlaying(false)
      setPendingTtsEmotionPreviewId(null)
    })
  }

  function applyTtsEmotionPreset(presetKey: (typeof ttsEmotionPresets)[number]['key']) {
    const preset = ttsEmotionPresets.find((item) => item.key === presetKey)
    if (!preset) return
    setTtsEmotionParams({ ...preset.values })
  }

  useEffect(() => {
    if (!items.length) return
    let cancelled = false
    items.forEach((item) => {
      if (audioDurations[item.id]) return
      const audio = new Audio(resolveVoiceLibraryAudioUrl(item.audioUrl))
      audio.preload = 'metadata'
      audio.onloadedmetadata = () => {
        if (cancelled) return
        setAudioDurations((current) => ({
          ...current,
          [item.id]: formatDuration(audio.duration),
        }))
      }
    })
    return () => {
      cancelled = true
    }
  }, [items, audioDurations])

  useEffect(() => {
    if (!emotionItems.length) return
    let cancelled = false
    emotionItems.forEach((item) => {
      if (emotionAudioDurations[item.id]) return
      const audio = new Audio(resolveEmotionReferenceAudioUrl(item.audioUrl))
      audio.preload = 'metadata'
      audio.onloadedmetadata = () => {
        if (cancelled) return
        setEmotionAudioDurations((current) => ({
          ...current,
          [item.id]: formatDuration(audio.duration),
        }))
      }
    })
    return () => {
      cancelled = true
    }
  }, [emotionItems, emotionAudioDurations])

  useTaskPolling<ProcessVoiceReferenceResult>({
    taskId: processingTaskId,
    intervalMs: 1500,
    onTask: async (task) => {
        if (task.status === 'pending' || task.status === 'running') {
          setProcessingTaskMessage(String(task.message || '正在处理音色参考音频'))
          setProcessingTaskNextMessage(String(task.next_message || '完成音色处理'))
          setProcessingTaskProgress(typeof task.progress === 'number' ? task.progress : null)
          setProcessingTaskProgressVisible(Boolean(task.progress_visible))
          return
        }

        if (task.status === 'completed' && task.result) {
          setProcessingTaskId(null)
          setVoiceUploadProgress(null)
          setProcessStatus('ready')
          setTempAudioId(task.result.tempAudioId)
          setPreviewAudioUrl(resolveVoiceLibraryAudioUrl(task.result.audioUrl))
          if (recognitionEnabled) {
            setReferenceText(task.result.recognizedText ?? '')
          }
          const sourceDuration = Number(task.result.sourceDurationSeconds)
          const preparedDuration = Number(task.result.preparedDurationSeconds)
          setModalBanner(
            task.result.referenceOptimized
            && Number.isFinite(sourceDuration)
            && Number.isFinite(preparedDuration)
              ? {
                  tone: 'info',
                  text: optimizedVoiceReferenceMessage(sourceDuration, preparedDuration),
                }
              : null,
          )
          return
        }
        if (task.status === 'completed') {
          setProcessingTaskId(null)
          setVoiceUploadProgress(null)
          setProcessStatus('error')
          setModalBanner({ tone: 'error', text: '参考音频处理已结束，但没有返回处理结果，请重新上传。' })
          return
        }

        if (task.status === 'failed' || task.status === 'cancelled') {
          setProcessingTaskId(null)
          setVoiceUploadProgress(null)
          setProcessStatus('error')
          setModalBanner({
            tone: 'error',
            text: friendlyAudioProcessingTaskError(task.error, task.error_code, 'voice'),
          })
        }
    },
    onNoticeablePollError: (error) => {
      setModalBanner({ tone: 'error', text: `处理任务状态查询失败，正在重试中${formatTaskPollErrorDetail(error)}` })
    },
  })

  useTaskPolling<ProcessEmotionReferenceResult>({
    taskId: emotionProcessingTaskId,
    intervalMs: 1500,
    onTask: async (task) => {
        if (task.status === 'completed' && task.result) {
          setEmotionProcessingTaskId(null)
          setEmotionUploadProgress(null)
          setEmotionUploadStep('success')
          setEmotionTempAudioId(task.result.tempAudioId)
          setEmotionPreviewAudioUrl(resolveEmotionReferenceAudioUrl(task.result.audioUrl))
          setEmotionModalBanner(null)
          return
        }
        if (task.status === 'completed') {
          setEmotionProcessingTaskId(null)
          setEmotionUploadProgress(null)
          setEmotionUploadStep('idle')
          setEmotionModalBanner({ tone: 'error', text: '情感参考处理已结束，但没有返回处理结果，请重新上传。' })
          return
        }

        if (task.status === 'failed' || task.status === 'cancelled') {
          setEmotionProcessingTaskId(null)
          setEmotionUploadProgress(null)
          setEmotionUploadStep('idle')
          setEmotionModalBanner({
            tone: 'error',
            text: friendlyAudioProcessingTaskError(task.error, task.error_code, 'emotion'),
          })
        }
    },
    onNoticeablePollError: (error) => {
      setEmotionModalBanner({ tone: 'error', text: `情感处理任务状态查询失败，正在重试中${formatTaskPollErrorDetail(error)}` })
    },
  })

  useEffect(() => {
    const audio = previewAudioRef.current
    if (!audio || !previewAudioUrl) return

    const handleLoadedMetadata = () => {
      setPreviewDurationSeconds(audio.duration || 0)
    }
    const handleTimeUpdate = () => {
      setPreviewCurrentTimeSeconds(audio.currentTime || 0)
    }
    const handleEnded = () => {
      setPlayingAudioId(null)
      setPreviewCurrentTimeSeconds(0)
      audio.currentTime = 0
    }

    audio.addEventListener('loadedmetadata', handleLoadedMetadata)
    audio.addEventListener('timeupdate', handleTimeUpdate)
    audio.addEventListener('ended', handleEnded)

    if (audio.readyState >= 1) {
      handleLoadedMetadata()
    }

    return () => {
      audio.removeEventListener('loadedmetadata', handleLoadedMetadata)
      audio.removeEventListener('timeupdate', handleTimeUpdate)
      audio.removeEventListener('ended', handleEnded)
    }
  }, [previewAudioUrl])

  useEffect(() => {
    const audio = emotionPreviewAudioRef.current
    if (!audio || !emotionPreviewAudioUrl) return

    const handleLoadedMetadata = () => {
      setEmotionPreviewDurationSeconds(audio.duration || 0)
    }
    const handleTimeUpdate = () => {
      setEmotionPreviewCurrentTimeSeconds(audio.currentTime || 0)
    }
    const handleEnded = () => {
      setPlayingAudioId(null)
      setEmotionPreviewCurrentTimeSeconds(0)
      audio.currentTime = 0
    }

    audio.addEventListener('loadedmetadata', handleLoadedMetadata)
    audio.addEventListener('timeupdate', handleTimeUpdate)
    audio.addEventListener('ended', handleEnded)

    if (audio.readyState >= 1) {
      handleLoadedMetadata()
    }

    return () => {
      audio.removeEventListener('loadedmetadata', handleLoadedMetadata)
      audio.removeEventListener('timeupdate', handleTimeUpdate)
      audio.removeEventListener('ended', handleEnded)
    }
  }, [emotionPreviewAudioUrl])

  useEffect(() => {
    const audio = emotionDetailAudioRef.current
    if (!audio || !emotionDetailTarget) return

    const handleLoadedMetadata = () => {
      setEmotionDetailAudioDurationSeconds(audio.duration || 0)
    }
    const handleTimeUpdate = () => {
      setEmotionDetailAudioCurrentTimeSeconds(audio.currentTime || 0)
    }
    const handleEnded = () => {
      setEmotionDetailAudioPlaying(false)
      setEmotionDetailAudioCurrentTimeSeconds(0)
      audio.currentTime = 0
    }

    audio.addEventListener('loadedmetadata', handleLoadedMetadata)
    audio.addEventListener('timeupdate', handleTimeUpdate)
    audio.addEventListener('ended', handleEnded)

    if (audio.readyState >= 1) {
      handleLoadedMetadata()
    }

    return () => {
      audio.removeEventListener('loadedmetadata', handleLoadedMetadata)
      audio.removeEventListener('timeupdate', handleTimeUpdate)
      audio.removeEventListener('ended', handleEnded)
    }
  }, [emotionDetailTarget])

  async function loadVoiceLibraryItems() {
    setItemsLoading(true)
    try {
      const result = await listVoiceLibraryItems()
      setItems(result)
    } catch (error) {
      console.error(error)
      setItems([])
    } finally {
      setItemsLoading(false)
    }
  }

  async function loadEmotionReferenceItems() {
    setEmotionItemsLoading(true)
    try {
      const result = await listEmotionReferenceItems()
      setEmotionItems(result)
    } catch (error) {
      console.error(error)
      setEmotionItems([])
    } finally {
      setEmotionItemsLoading(false)
    }
  }

  function resetAddModalState() {
    setModalBanner(null)
    setVoiceName('')
    setReferenceText('')
    setPurificationEnabled(true)
    setRecognitionEnabled(true)
    setSelectedFile(null)
    setSelectedFileName('')
    setTempAudioId('')
    setPreviewAudioUrl('')
    setPreviewDurationSeconds(0)
    setPreviewCurrentTimeSeconds(0)
    setProcessStatus('idle')
    setProcessingTaskId(null)
    setProcessingTaskMessage('')
    setProcessingTaskNextMessage('')
    setProcessingTaskProgress(null)
    setProcessingTaskProgressVisible(false)
    setVoiceUploadProgress(null)
    setDragActive(false)
  }

  function openAddModal() {
    resetAddModalState()
    setAddModalOpen(true)
  }

  function closeAddModal(saved = false) {
    if (processStatus === 'processing' || processStatus === 'saving') return
    if (!saved && tempAudioId) {
      void discardTempVoiceAudio(tempAudioId)
    }
    clearAudioElement(previewAudioRef.current)
    if (playingAudioId === 'modal-preview') setPlayingAudioId(null)
    setPreviewCurrentTimeSeconds(0)
    setAddModalOpen(false)
    resetAddModalState()
  }

  async function startProcessingFile(file: File) {
    clearAudioElement(previewAudioRef.current)
    if (playingAudioId === 'modal-preview') setPlayingAudioId(null)
    setModalBanner(null)
    const validation = validateAudioUploadFile(file, UPLOAD_LIMIT_BYTES.audio)
    if (validation) {
      setProcessStatus('idle')
      setModalBanner({ tone: 'error', text: validation })
      return
    }
    setProcessStatus('processing')
    setProcessingTaskMessage('正在检测参考音频时长')
    setProcessingTaskNextMessage('上传音色参考音频')
    const duration = await readAudioFileDuration(file)
    const durationMessage = voiceReferenceDurationMessage(duration)
    if (durationMessage?.tone === 'error') {
      setSelectedFile(null)
      setSelectedFileName('')
      setProcessStatus('idle')
      setModalBanner(durationMessage)
      return
    }

    if (tempAudioId) {
      void discardTempVoiceAudio(tempAudioId)
    }
    setSelectedFile(file)
    setSelectedFileName(file.name)
    setTempAudioId('')
    setPreviewAudioUrl('')
    setPreviewDurationSeconds(0)
    setPreviewCurrentTimeSeconds(0)
    setProcessStatus('processing')
    setProcessingTaskMessage('正在上传音色参考音频')
    setProcessingTaskNextMessage('处理音色参考音频')
    setProcessingTaskProgress(null)
    setProcessingTaskProgressVisible(false)
    setVoiceUploadProgress(createInitialUploadProgressFromSize(file.size))
    setModalBanner(durationMessage)

    try {
      const task = await processVoiceReferenceAudio({
        file,
        enhanceAudio: purificationEnabled,
        recognizeText: recognitionEnabled,
      }, {
        onUploadProgress: (progress) => setVoiceUploadProgress(toUploadProgressView(progress)),
      })
      // The browser upload is complete; switch from the transfer modal to the
      // shared task overlay so the user can open this task's live log.
      setVoiceUploadProgress(null)
      setProcessingTaskId(task.task_id)
      setProcessingTaskMessage('已提交任务，正在排队等待')
      setProcessingTaskProgress(0.02)
      setProcessingTaskProgressVisible(true)
      if (!recognitionEnabled) {
        setReferenceText('')
      }
    } catch (error) {
      setVoiceUploadProgress(null)
      setProcessStatus('error')
      setModalBanner({ tone: 'error', text: error instanceof Error ? error.message : '上传参考音频失败' })
    }
  }

  function resetEmotionModalState() {
    setEmotionModalBanner(null)
    setEmotionUploadStep('idle')
    setEmotionPurifyEnabled(true)
    setEmotionDragActive(false)
    setEmotionPresetLabel('预设情绪...')
    setEmotionCustomLabel('')
    setEmotionDescription('')
    setEmotionSelectedFile(null)
    setEmotionSelectedFileName('')
    setEmotionTempAudioId('')
    setEmotionPreviewAudioUrl('')
    setEmotionPreviewDurationSeconds(0)
    setEmotionPreviewCurrentTimeSeconds(0)
    setEmotionProcessingTaskId(null)
    setEmotionUploadProgress(null)
    setEmotionSaving(false)
  }

  function openEmotionModal() {
    resetEmotionModalState()
    setEmotionModalOpen(true)
  }

  function closeEmotionModal(saved = false) {
    if (emotionUploadStep === 'processing' || emotionSaving) return
    if (!saved && emotionTempAudioId) {
      void discardTempEmotionAudio(emotionTempAudioId)
    }
    clearAudioElement(emotionPreviewAudioRef.current)
    if (playingAudioId === 'emotion-modal-preview') setPlayingAudioId(null)
    setEmotionModalOpen(false)
    resetEmotionModalState()
  }

  async function startEmotionProcessingFile(file: File) {
    clearAudioElement(emotionPreviewAudioRef.current)
    if (playingAudioId === 'emotion-modal-preview') setPlayingAudioId(null)
    const validation = validateAudioUploadFile(file, UPLOAD_LIMIT_BYTES.audio)
    if (validation) {
      setEmotionUploadStep('idle')
      setEmotionModalBanner({ tone: 'error', text: validation })
      return
    }
    if (emotionTempAudioId) {
      void discardTempEmotionAudio(emotionTempAudioId)
    }
    setEmotionSelectedFile(file)
    setEmotionSelectedFileName(file.name)
    setEmotionTempAudioId('')
    setEmotionPreviewAudioUrl('')
    setEmotionPreviewDurationSeconds(0)
    setEmotionPreviewCurrentTimeSeconds(0)
    setEmotionUploadStep('processing')
    setEmotionUploadProgress(createInitialUploadProgressFromSize(file.size))
    setEmotionModalBanner(null)

    try {
      const task = await processEmotionReferenceAudio({
        file,
        enhanceAudio: emotionPurifyEnabled,
      }, {
        onUploadProgress: (progress) => setEmotionUploadProgress(toUploadProgressView(progress)),
      })
      setEmotionUploadProgress((current) => toUploadProcessingProgress(current, [file]))
      setEmotionProcessingTaskId(task.task_id)
    } catch (error) {
      setEmotionUploadProgress(null)
      setEmotionUploadStep('idle')
      setEmotionModalBanner({ tone: 'error', text: error instanceof Error ? error.message : '上传情感参考音频失败' })
    }
  }

  async function handleEmotionFileInputChange(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0]
    if (!file) return
    await startEmotionProcessingFile(file)
    event.target.value = ''
  }

  async function handleEmotionDrop(event: DragEvent<HTMLDivElement>) {
    event.preventDefault()
    setEmotionDragActive(false)
    const file = event.dataTransfer.files?.[0]
    if (!file) return
    await startEmotionProcessingFile(file)
  }

  function toggleEmotionPreviewAudio() {
    if (!emotionPreviewAudioRef.current) return
    if (playingAudioId === 'emotion-modal-preview') {
      emotionPreviewAudioRef.current.pause()
      emotionPreviewAudioRef.current.currentTime = 0
      setEmotionPreviewCurrentTimeSeconds(0)
      setPlayingAudioId(null)
      return
    }
    pauseOtherVoiceAudios('emotion-modal-preview')
    void emotionPreviewAudioRef.current.play()
    setPlayingAudioId('emotion-modal-preview')
  }

  async function handleSaveEmotionReference() {
    const selectedPreset = emotionPresetLabel === EMOTION_PRESET_PLACEHOLDER ? '' : emotionPresetLabel
    const targetName = emotionCustomLabel.trim() || selectedPreset

    if (!emotionTempAudioId) {
      setEmotionModalBanner({ tone: 'error', text: '请先上传并处理情感参考音频。' })
      return
    }
    if (!targetName.trim()) {
      setEmotionModalBanner({ tone: 'error', text: '请选择预设情绪或输入自定义标签。' })
      return
    }

    setEmotionSaving(true)
    try {
      const response = await createEmotionReferenceItem({
        name: targetName.trim(),
        description: emotionDescription.trim(),
        tempAudioId: emotionTempAudioId,
      })
      setBanner({ tone: 'success', text: response.message || '情感参考已保存。' })
      closeEmotionModal(true)
      await loadEmotionReferenceItems()
    } catch (error) {
      setEmotionModalBanner({ tone: 'error', text: error instanceof Error ? error.message : '保存情感参考失败' })
    } finally {
      setEmotionSaving(false)
    }
  }

  async function confirmDeleteEmotion() {
    if (!emotionDeleteTarget) return
    setEmotionDeleteBusy(true)
    try {
      await deleteEmotionReferenceItem(emotionDeleteTarget.id)
      setBanner({ tone: 'success', text: `情感参考“${emotionDeleteTarget.name}”已删除。` })
      setEmotionDeleteTarget(null)
      await loadEmotionReferenceItems()
    } catch (error) {
      setBanner({ tone: 'error', text: error instanceof Error ? error.message : '删除情感参考失败' })
    } finally {
      setEmotionDeleteBusy(false)
    }
  }

  async function confirmClearEmotion() {
    setEmotionClearBusy(true)
    try {
      const response = await clearEmotionReferenceItems()
      setEmotionItems([])
      setEmotionAudioDurations({})
      setEmotionDeleteTarget(null)
      setEmotionDetailTarget(null)
      setEmotionClearOpen(false)
      emotionDetailAudioRef.current?.pause()
      if (playingAudioId?.startsWith('emotion-')) {
        listAudioRef.current?.pause()
        setPlayingAudioId(null)
      }
      setBanner({ tone: 'success', text: response.message || '情感参考库已全部清空。' })
    } catch (error) {
      setBanner({ tone: 'error', text: error instanceof Error ? error.message : '全部清空情感参考失败' })
    } finally {
      setEmotionClearBusy(false)
    }
  }

  function openEmotionDetailModal(item: EmotionReferenceItem) {
    setEmotionDetailTarget(item)
    setEmotionDetailName(item.name)
    setEmotionDetailDescription(item.description)
    setEmotionDetailAudioPlaying(false)
    setEmotionDetailAudioDurationSeconds(0)
    setEmotionDetailAudioCurrentTimeSeconds(0)
  }

  function closeEmotionDetailModal() {
    if (emotionDetailSaving) return
    if (emotionDetailAudioRef.current) {
      emotionDetailAudioRef.current.pause()
      emotionDetailAudioRef.current.currentTime = 0
    }
    setEmotionDetailAudioPlaying(false)
    setEmotionDetailAudioDurationSeconds(0)
    setEmotionDetailAudioCurrentTimeSeconds(0)
    setEmotionDetailTarget(null)
    setEmotionDetailName('')
    setEmotionDetailDescription('')
  }

  function toggleEmotionDetailAudio() {
    if (!emotionDetailAudioRef.current) return
    if (emotionDetailAudioPlaying) {
      emotionDetailAudioRef.current.pause()
      emotionDetailAudioRef.current.currentTime = 0
      setEmotionDetailAudioPlaying(false)
      setEmotionDetailAudioCurrentTimeSeconds(0)
      return
    }
    pauseOtherVoiceAudios('emotion-detail')
    void emotionDetailAudioRef.current.play()
    setEmotionDetailAudioPlaying(true)
  }

  async function handleSaveEmotionDetail() {
    if (!emotionDetailTarget) return
    if (!emotionDetailName.trim()) {
      setBanner({ tone: 'error', text: '情感参考名称不能为空。' })
      return
    }

    setEmotionDetailSaving(true)
    try {
      const response = await updateEmotionReferenceItem(emotionDetailTarget.id, {
        name: emotionDetailName.trim(),
        description: emotionDetailDescription.trim(),
      })
      setEmotionItems((current) => current.map((item) => (item.id === emotionDetailTarget.id ? response.item : item)))
      setBanner({ tone: 'success', text: response.message || '情感参考信息已更新。' })
      closeEmotionDetailModal()
    } catch (error) {
      setBanner({ tone: 'error', text: error instanceof Error ? error.message : '更新情感参考失败' })
    } finally {
      setEmotionDetailSaving(false)
    }
  }

  function openDetailModal(item: VoiceLibraryItem) {
    setDetailTarget(item)
    setDetailVoiceName(item.name)
    setDetailReferenceText(item.referenceText)
    setDetailAudioPlaying(false)
    setDetailAudioDurationSeconds(0)
    setDetailAudioCurrentTimeSeconds(0)
  }

  function closeDetailModal() {
    if (detailSaving) return
    if (detailAudioRef.current) {
      detailAudioRef.current.pause()
      detailAudioRef.current.currentTime = 0
    }
    setDetailAudioPlaying(false)
    setDetailAudioDurationSeconds(0)
    setDetailAudioCurrentTimeSeconds(0)
    setDetailTarget(null)
    setDetailVoiceName('')
    setDetailReferenceText('')
  }

  function toggleDetailAudio() {
    if (!detailAudioRef.current) return
    if (detailAudioPlaying) {
      detailAudioRef.current.pause()
      detailAudioRef.current.currentTime = 0
      setDetailAudioPlaying(false)
      setDetailAudioCurrentTimeSeconds(0)
      return
    }
    pauseOtherVoiceAudios('detail')
    void detailAudioRef.current.play()
    setDetailAudioPlaying(true)
  }

  useEffect(() => {
    const audio = detailAudioRef.current
    if (!audio || !detailTarget) return

    const handleLoadedMetadata = () => {
      setDetailAudioDurationSeconds(audio.duration || 0)
    }
    const handleTimeUpdate = () => {
      setDetailAudioCurrentTimeSeconds(audio.currentTime || 0)
    }
    const handleEnded = () => {
      setDetailAudioPlaying(false)
      setDetailAudioCurrentTimeSeconds(0)
      audio.currentTime = 0
    }

    audio.addEventListener('loadedmetadata', handleLoadedMetadata)
    audio.addEventListener('timeupdate', handleTimeUpdate)
    audio.addEventListener('ended', handleEnded)

    if (audio.readyState >= 1) {
      handleLoadedMetadata()
    }

    return () => {
      audio.removeEventListener('loadedmetadata', handleLoadedMetadata)
      audio.removeEventListener('timeupdate', handleTimeUpdate)
      audio.removeEventListener('ended', handleEnded)
    }
  }, [detailTarget])

  async function handleSaveDetail() {
    if (!detailTarget) return
    if (!detailVoiceName.trim()) {
      setBanner({ tone: 'error', text: '音色名称不能为空。' })
      return
    }
    setDetailSaving(true)
    try {
      const response = await updateVoiceLibraryItem(detailTarget.id, {
        name: detailVoiceName.trim(),
        referenceText: detailReferenceText.trim(),
      })
      setItems((current) => current.map((item) => (item.id === detailTarget.id ? response.item : item)))
      setBanner({ tone: 'success', text: response.message || '音色信息已更新。' })
      closeDetailModal()
    } catch (error) {
      setBanner({ tone: 'error', text: error instanceof Error ? error.message : '更新音色失败' })
    } finally {
      setDetailSaving(false)
    }
  }

  async function handleFileInputChange(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0]
    if (!file) return
    await startProcessingFile(file)
    event.target.value = ''
  }

  async function handleDrop(event: DragEvent<HTMLDivElement>) {
    event.preventDefault()
    setDragActive(false)
    const file = event.dataTransfer.files?.[0]
    if (!file) return
    await startProcessingFile(file)
  }

  async function handleReprocess() {
    if (!selectedFile) {
      setModalBanner({ tone: 'error', text: '请先上传参考音频。' })
      return
    }
    await startProcessingFile(selectedFile)
  }

  async function handleSaveVoice() {
    if (!tempAudioId) {
      setModalBanner({ tone: 'error', text: '请先上传并处理参考音频。' })
      return
    }
    if (!voiceName.trim()) {
      setModalBanner({ tone: 'error', text: '请输入音色命名。' })
      return
    }

    setProcessStatus('saving')
    try {
      const response = await createVoiceLibraryItem({
        name: voiceName.trim(),
        referenceText: referenceText.trim(),
        tempAudioId,
      })
      setBanner({ tone: 'success', text: response.message || '音色已添加到音色库。' })
      closeAddModal(true)
      await loadVoiceLibraryItems()
    } catch (error) {
      setProcessStatus('error')
      setModalBanner({ tone: 'error', text: error instanceof Error ? error.message : '保存音色失败' })
    }
  }

  async function confirmDeleteVoice() {
    if (!deleteTarget) return
    setDeleteBusy(true)
    try {
      await deleteVoiceLibraryItem(deleteTarget.id)
      setBanner({ tone: 'success', text: `音色“${deleteTarget.name}”已删除。` })
      setDeleteTarget(null)
      await loadVoiceLibraryItems()
    } catch (error) {
      setBanner({ tone: 'error', text: error instanceof Error ? error.message : '删除音色失败' })
    } finally {
      setDeleteBusy(false)
    }
  }

  async function confirmClearVoice() {
    setClearVoiceBusy(true)
    try {
      const response = await clearVoiceLibraryItems()
      setItems([])
      setAudioDurations({})
      setDeleteTarget(null)
      setDetailTarget(null)
      setClearVoiceOpen(false)
      detailAudioRef.current?.pause()
      listAudioRef.current?.pause()
      setPlayingAudioId(null)
      setBanner({ tone: 'success', text: response.message || '音色库已全部清空。' })
    } catch (error) {
      setBanner({ tone: 'error', text: error instanceof Error ? error.message : '全部清空音色库失败' })
    } finally {
      setClearVoiceBusy(false)
    }
  }

  function toggleListAudio(audioId: string, audioUrl: string) {
    if (!listAudioRef.current || listAudioRef.current.src !== audioUrl) {
      if (listAudioRef.current) {
        listAudioRef.current.pause()
      }
      const audio = new Audio(audioUrl)
      audio.onended = () => setPlayingAudioId((current) => (current === audioId ? null : current))
      listAudioRef.current = audio
    }

    if (playingAudioId === audioId) {
      listAudioRef.current.pause()
      listAudioRef.current.currentTime = 0
      setPlayingAudioId(null)
      return
    }

    pauseOtherVoiceAudios('list')
    void listAudioRef.current.play()
    setPlayingAudioId(audioId)
  }

  function togglePreviewAudio() {
    if (!previewAudioRef.current) return
    if (playingAudioId === 'modal-preview') {
      previewAudioRef.current.pause()
      previewAudioRef.current.currentTime = 0
      setPreviewCurrentTimeSeconds(0)
      setPlayingAudioId(null)
      return
    }
    pauseOtherVoiceAudios('modal-preview')
    void previewAudioRef.current.play()
    setPlayingAudioId('modal-preview')
  }

  const ttsBusy = ttsGenerating || Boolean(ttsTaskId)
  const voiceProcessingBusy = processStatus === 'processing' && !voiceUploadProgress
  const layoutBusy =
    voiceProcessingBusy ||
    processStatus === 'saving' ||
    (emotionUploadStep === 'processing' && !emotionUploadProgress) ||
    emotionSaving ||
    detailSaving ||
    emotionDetailSaving ||
    deleteBusy ||
    clearVoiceBusy ||
    emotionDeleteBusy ||
    emotionClearBusy ||
    ttsBusy

  const layoutBusyDetail =
    processStatus === 'processing'
      ? '正在处理音色参考音频，请稍候...'
      : emotionUploadStep === 'processing'
        ? '正在处理情感参考音频，请稍候...'
        : processStatus === 'saving' || emotionSaving
          ? '正在保存音频资产，请稍候...'
          : detailSaving || emotionDetailSaving
            ? '正在保存修改，请稍候...'
            : deleteBusy || clearVoiceBusy || emotionDeleteBusy || emotionClearBusy
              ? '正在处理删除操作，请稍候...'
              : ttsBusy
                ? '正在根据当前文案和音色生成配音，请稍候...'
                : '正在处理中，请稍候...'
  const layoutBusyMessage = ttsBusy
    ? ttsTaskMessage
    : voiceProcessingBusy
      ? processingTaskMessage
      : undefined
  const layoutBusyNextMessage = ttsBusy
    ? ttsTaskNextMessage
    : voiceProcessingBusy
      ? processingTaskNextMessage
      : undefined
  const layoutBusyProgress = ttsBusy
    ? ttsTaskProgress
    : voiceProcessingBusy
      ? processingTaskProgress
      : null
  const layoutBusyProgressVisible = ttsBusy
    ? ttsTaskProgressVisible
    : voiceProcessingBusy
      ? processingTaskProgressVisible
      : false

  useEffect(() => {
    const handleWorkflowReturnRequest = (event: Event) => {
      if (!workflowReturnTo) return
      event.preventDefault()
      if (layoutBusy) return
      navigate(workflowReturnTo)
    }
    window.addEventListener('workflow-return-request', handleWorkflowReturnRequest)
    return () => window.removeEventListener('workflow-return-request', handleWorkflowReturnRequest)
  }, [layoutBusy, navigate, workflowReturnTo])

  return (
    <ControlCenterLayout
      title="声音中心"
      subtitle="TTS 配音、音色与情感参考管理"
      menuTitle="音频资产管理"
      navItems={navItems}
      activeKey={section}
      onBack={() => navigate(workflowReturnTo || '/')}
      onSelect={(key) => {
        updateSectionSearchParams(key as VoiceSection)
      }}
      busy={layoutBusy}
      busyTitle={ttsBusy ? '正在生成配音' : voiceProcessingBusy ? '正在处理音色参考' : '处理中'}
      busyDetail={layoutBusyDetail}
      busyMessage={layoutBusyMessage}
      busyNextMessage={layoutBusyNextMessage}
      busyProgress={layoutBusyProgress}
      busyProgressVisible={layoutBusyProgressVisible}
      busyLogMode={ttsBusy || voiceProcessingBusy ? 'current' : 'recent'}
      busyTaskId={ttsBusy ? ttsTaskId : voiceProcessingBusy ? processingTaskId : null}
      busyFullScreen
      showHeader={false}
    >
      <style>{`
        .btn-primary {
          background: linear-gradient(135deg, #8b5cf6, #d946ef);
          transition: all 0.3s ease;
        }
        .sound-wave { display: flex; align-items: center; gap: 4px; height: 24px; justify-content: center; }
        .sound-wave .bar {
          width: 3px; border-radius: 999px; background-color: currentColor;
          animation: wave-anim 1s ease-in-out infinite alternate;
          animation-play-state: paused; opacity: 0.3; transition: opacity 0.3s;
          transform: scaleY(0.3);
        }
        .group:hover .sound-wave:not(.active) .bar { opacity: 0.6; }
        .sound-wave.active .bar { animation-play-state: running; opacity: 1 !important; }
        .sound-wave .bar:nth-child(1) { animation-delay: 0.1s; height: 12px; }
        .sound-wave .bar:nth-child(2) { animation-delay: 0.4s; height: 24px; }
        .sound-wave .bar:nth-child(3) { animation-delay: 0.2s; height: 16px; }
        .sound-wave .bar:nth-child(4) { animation-delay: 0.5s; height: 20px; }
        .sound-wave .bar:nth-child(5) { animation-delay: 0.3s; height: 10px; }
        @keyframes wave-anim { 0% { transform: scaleY(0.3); } 100% { transform: scaleY(1); } }
        .play-pulse { animation: playPulse 1.5s infinite; }
        @keyframes playPulse {
          0% { box-shadow: 0 0 0 0 rgba(168, 85, 247, 0.4); }
          70% { box-shadow: 0 0 0 10px rgba(168, 85, 247, 0); }
          100% { box-shadow: 0 0 0 0 rgba(168, 85, 247, 0); }
        }
        .play-pulse-blue { animation: playPulseBlue 1.5s infinite; }
        @keyframes playPulseBlue {
          0% { box-shadow: 0 0 0 0 rgba(59, 130, 246, 0.4); }
          70% { box-shadow: 0 0 0 10px rgba(59, 130, 246, 0); }
          100% { box-shadow: 0 0 0 0 rgba(59, 130, 246, 0); }
        }
        .play-pulse-pink { animation: playPulsePink 1.5s infinite; }
        @keyframes playPulsePink {
          0% { box-shadow: 0 0 0 0 rgba(239, 68, 68, 0.4); }
          70% { box-shadow: 0 0 0 10px rgba(239, 68, 68, 0); }
          100% { box-shadow: 0 0 0 0 rgba(239, 68, 68, 0); }
        }
        .light-card {
          background: #ffffff;
          border: 1px solid #e2e8f0;
          border-radius: 1rem;
          box-shadow: 0 1px 3px 0 rgba(0,0,0,0.1), 0 1px 2px -1px rgba(0,0,0,0.1);
          transition: all 0.3s ease;
        }
        .light-card:hover {
          box-shadow: 0 10px 15px -3px rgba(0,0,0,0.05), 0 4px 6px -4px rgba(0,0,0,0.05);
        }
      `}</style>
      {section === 'tts-tuning' ? (
        <div className="animate-fade-in flex h-full flex-col overflow-hidden">
          <audio ref={ttsVoicePreviewAudioRef} onEnded={() => { setTtsVoicePreviewPlaying(false); setPendingTtsPreviewVoiceId(null) }} className="hidden" />
          <audio ref={ttsEmotionPreviewAudioRef} onEnded={() => { setTtsEmotionPreviewPlaying(false); setPendingTtsEmotionPreviewId(null) }} className="hidden" />

          {/* ① Hero 头部：title + 方案 segmented control */}
          <div className="flex items-center justify-between mb-5 pb-4 border-b border-slate-100">
            <div>
              <h3 className="text-xl font-extrabold text-slate-800 tracking-tight flex items-center">
                <i className="fa-solid fa-wand-magic-sparkles mr-2.5 text-violet-600"></i> TTS 配音
              </h3>
              <p className="text-xs font-medium text-slate-500 mt-1.5 ml-7 leading-relaxed">
                独立测试音色与生成配音素材 · {selectedTtsPlan.subtitle} · {selectedTtsPlan.languageSupport}
              </p>
            </div>
            <div className="flex items-center bg-slate-100 rounded-xl p-1 shrink-0">
              {ttsEnginePlans.map((plan) => {
                const active = selectedTtsEngine === plan.key
                return (
                  <button
                    key={plan.key}
                    type="button"
                    onClick={() => setSelectedTtsEngine(plan.key)}
                    className={`px-4 py-2 rounded-lg text-left transition ${
                      active ? 'bg-white shadow' : 'hover:bg-white/60'
                    }`}
                  >
                    <div className={`text-[11px] font-bold leading-tight ${active ? 'text-gray-800' : 'text-gray-500'}`}>
                      {plan.planLabel} · {plan.navLabel}
                    </div>
                  </button>
                )
              })}
            </div>
          </div>

          {/* ② 主体：左大文案 + 右音色台 */}
          <div className="flex-1 min-h-0 grid grid-cols-1 xl:grid-cols-[minmax(0,1fr)_340px] gap-5">

            {/* 左列 — 内容超出容器时整列滚动，保 hero textarea 地板高度 */}
            <div className="flex flex-col gap-4 min-h-0 overflow-y-auto custom-scrollbar pr-1">

              {/* 配音文案 HERO — flex-1 撑高时尽量大，但有 min-h 防止情绪参数模式被压扁 */}
              <div className="flex-1 min-h-[260px] relative bg-white border border-slate-200 rounded-2xl shadow-inner flex flex-col">
                <div className="absolute top-3 left-4 right-4 flex items-center justify-between pointer-events-none">
                  <div className="flex items-center gap-2 text-xs font-bold text-slate-500">
                    <i className="fa-solid fa-pen text-violet-500"></i>
                    配音文案
                    <button
                      type="button"
                      onClick={() => setPolyphoneHelpOpen(true)}
                      className="pointer-events-auto rounded-md border border-violet-100 bg-violet-50 px-2 py-0.5 text-[10px] font-bold text-violet-600 transition hover:border-violet-200 hover:bg-violet-100"
                    >
                      多音字用法
                    </button>
                  </div>
                  <div className="flex items-center gap-2">
                    <span className="text-[10px] font-bold text-slate-400 bg-slate-50 border border-slate-200 px-2 py-0.5 rounded-md">
                      {selectedTtsPlan.languageSupport}
                    </span>
                    <span className="text-[10px] font-bold text-slate-400">{ttsScriptLength} 字</span>
                  </div>
                </div>
                <textarea
                  value={ttsScript}
                  onChange={(event) => setTtsScript(event.target.value)}
                  placeholder="输入要生成的口播文案...&#10;&#10;· 适合独立试音或生成一段可复用的配音素材&#10;· 正式项目可在创作流程里继续使用同一套音色库"
                  className="flex-1 w-full resize-none bg-transparent rounded-2xl pt-10 px-4 pb-4 text-sm text-slate-800 leading-7 outline-none focus:ring-2 focus:ring-violet-200 transition custom-scrollbar"
                />
              </div>

              {/* 工具条：语速 / 音量 / 情感模式 单行 */}
              <div className="bg-white/80 border border-slate-200 rounded-2xl px-5 py-3 flex flex-wrap items-center gap-x-6 gap-y-3">
                <div className="flex items-center gap-3 flex-1 min-w-[180px]">
                  <span className="text-[11px] font-bold text-slate-500 shrink-0">语速</span>
                  <input
                    type="range"
                    min={0.5}
                    max={1.5}
                    step={0.05}
                    value={ttsSpeakingSpeed}
                    onChange={(event) => setTtsSpeakingSpeed(Number(event.target.value))}
                    className="flex-1 accent-violet-500"
                  />
                  <span className="text-[11px] font-extrabold text-violet-600 w-12 text-right shrink-0">
                    {ttsSpeakingSpeed.toFixed(2)}x
                  </span>
                </div>

                <div className="w-px h-6 bg-slate-200"></div>

                <div className="flex items-center gap-3 flex-1 min-w-[180px]">
                  <span className="text-[11px] font-bold text-slate-500 shrink-0">音量</span>
                  <input
                    type="range"
                    min={0.2}
                    max={1.5}
                    step={0.05}
                    value={ttsVolume}
                    onChange={(event) => setTtsVolume(Number(event.target.value))}
                    className="flex-1 accent-violet-500"
                  />
                  <span className="text-[11px] font-extrabold text-violet-600 w-12 text-right shrink-0">
                    {Math.round(ttsVolume * 100)}%
                  </span>
                </div>

                {selectedTtsEngine === 'indextts2' ? (
                  <>
                    <div className="w-px h-6 bg-slate-200 hidden md:block"></div>
                    <div className="flex items-center gap-1 bg-slate-100 rounded-lg p-0.5">
                      {([
                        { value: 'same_as_voice', label: '跟随音色' },
                        { value: 'emotion_audio', label: '情感参考' },
                        { value: 'emotion_params', label: '情绪参数' },
                      ] as const).map((opt) => {
                        const active = ttsEmotionControlMode === opt.value
                        return (
                          <button
                            key={opt.value}
                            type="button"
                            onClick={() => setTtsEmotionControlMode(opt.value)}
                            className={`px-3 py-1 rounded-md text-[11px] font-bold transition ${
                              active ? 'bg-white shadow text-violet-700' : 'text-slate-500 hover:text-slate-700'
                            }`}
                          >
                            {opt.label}
                          </button>
                        )
                      })}
                    </div>
                  </>
                ) : (
                  <>
                    <div className="w-px h-6 bg-slate-200 hidden md:block"></div>
                    <div className="flex items-center gap-1 bg-slate-100 rounded-lg p-0.5">
                      <span className="px-3 py-1 rounded-md bg-white shadow text-[11px] font-bold text-pink-600">
                        参考克隆
                      </span>
                    </div>
                  </>
                )}
              </div>

              {selectedTtsEngine === 'cosyvoice3' ? (
                <div className={`overflow-hidden rounded-xl border transition ${
                  ttsLanguagePanelOpen ? 'border-pink-200 bg-pink-50/60' : 'border-slate-200 bg-white/85'
                }`}>
                  <button
                    type="button"
                    aria-expanded={ttsLanguagePanelOpen}
                    onClick={() => setTtsLanguagePanelOpen((open) => !open)}
                    className="flex w-full items-center justify-between gap-3 px-4 py-3 text-left transition hover:bg-pink-50/60"
                  >
                    <span className="flex min-w-0 items-center gap-2">
                      <span className="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg bg-pink-100 text-pink-600">
                        <i className="fa-solid fa-language text-xs"></i>
                      </span>
                      <span className="min-w-0">
                        <span className="block text-xs font-extrabold text-slate-800">朗读语种</span>
                        <span className="block truncate text-[10px] font-medium leading-4 text-slate-400">
                          跨语言朗读设置，默认自动识别
                        </span>
                      </span>
                    </span>
                    <span className="flex shrink-0 items-center gap-2">
                      <span className="rounded-full border border-pink-100 bg-white px-2.5 py-1 text-[10px] font-extrabold text-pink-600">
                        {selectedTtsV3LanguageLabel}
                      </span>
                      <i className={`fa-solid ${ttsLanguagePanelOpen ? 'fa-chevron-up' : 'fa-chevron-down'} text-[10px] text-slate-400`}></i>
                    </span>
                  </button>

                  {ttsLanguagePanelOpen ? (
                    <div className="border-t border-pink-100 px-4 pb-3 pt-3 text-[11px] font-medium leading-relaxed text-slate-600">
                      <div className="mb-3">
                        <i className="fa-solid fa-circle-info mr-1.5 text-pink-500"></i>
                        {ttsV3ReferenceCloneHint}
                      </div>
                      <OmniVoiceLanguagePicker
                        value={ttsV3Language}
                        languages={ttsLanguageOptions}
                        disabled={ttsGenerating}
                        accent="pink"
                        onChange={setTtsV3Language}
                      />
                    </div>
                  ) : null}
                </div>
              ) : null}

              {/* 情感强度：跨模式共用参数（同时作用于情感参考 / 情绪参数） */}
              {selectedTtsEngine === 'indextts2' && ttsEmotionControlMode !== 'same_as_voice' ? (
                <div className="bg-white/80 border border-slate-200 rounded-2xl px-5 py-3">
                  <RangeSliderField
                    label="情感强度"
                    value={ttsEmotionAlpha}
                    min={0}
                    max={1}
                    step={0.05}
                    defaultValue={0.5}
                    onChange={setTtsEmotionAlpha}
                    formatValue={(value) => value.toFixed(2)}
                    helperText="同时作用于情感参考与情绪参数"
                    accentClassName="accent-violet-500"
                    valueClassName="text-violet-600"
                  />
                </div>
              ) : null}

              {/* 情感模式展开面板（仅方案一 + 情感参考/情绪参数 时显示） */}
              {selectedTtsEngine === 'indextts2' && ttsEmotionControlMode === 'emotion_audio' ? (
                <div className="bg-white/80 border border-slate-200 rounded-2xl p-4">
                  <div className="text-xs font-bold text-slate-700 mb-3">情感参考音频</div>
                  {emotionItemsLoading ? (
                    <div className="text-xs text-slate-400 py-3">情感参考加载中...</div>
                  ) : emotionItems.length === 0 ? (
                    <div className="text-xs text-slate-400 py-3">
                      暂无情感参考，请到「情感参考」面板添加。
                    </div>
                  ) : (
                    <div className="grid grid-cols-2 lg:grid-cols-3 gap-2 max-h-40 overflow-y-auto custom-scrollbar pr-1">
                      {emotionItems.map((emo) => {
                        const active = selectedTtsEmotionId === emo.id
                        const previewing = pendingTtsEmotionPreviewId === emo.id && ttsEmotionPreviewPlaying
                        return (
                          <button
                            key={emo.id}
                            type="button"
                            onClick={() => setSelectedTtsEmotionId(emo.id)}
                            className={`flex items-center gap-2 p-2 rounded-lg border text-left transition ${
                              active ? 'border-violet-300 bg-violet-50' : 'border-slate-200 bg-white hover:border-slate-300'
                            }`}
                          >
                            <span
                              role="button"
                              tabIndex={0}
                              onClick={(event) => {
                                event.stopPropagation()
                                toggleTtsEmotionPreview(emo.id, resolveEmotionReferenceAudioUrl(emo.audioUrl))
                              }}
                              className="w-7 h-7 rounded-full bg-pink-100 text-pink-600 flex items-center justify-center text-[10px] shrink-0"
                            >
                              <i className={`fa-solid ${previewing ? 'fa-pause' : 'fa-play'}`}></i>
                            </span>
                            <div className="min-w-0">
                              <div className="text-[12px] font-bold text-slate-800 truncate">{emo.name}</div>
                              <div className="text-[10px] text-slate-500 truncate">{emo.description || '无描述'}</div>
                            </div>
                          </button>
                        )
                      })}
                    </div>
                  )}
                </div>
              ) : null}

              {selectedTtsEngine === 'indextts2' && ttsEmotionControlMode === 'emotion_params' ? (
                <div className="bg-white/80 border border-slate-200 rounded-2xl p-4">
                  <div className="flex items-center justify-between mb-3">
                    <div className="text-xs font-bold text-slate-700">8 维情绪参数</div>
                    <div className="flex items-center gap-1">
                      {ttsEmotionPresets.map((preset) => (
                        <button
                          key={preset.key}
                          type="button"
                          onClick={() => applyTtsEmotionPreset(preset.key)}
                          className="px-2 py-1 rounded-md text-[10px] font-bold text-slate-600 bg-slate-100 hover:bg-violet-100 hover:text-violet-700 transition"
                        >
                          {preset.label}
                        </button>
                      ))}
                    </div>
                  </div>
                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-x-8 gap-y-4">
                    {ttsEmotionVectorFields.map((field) => (
                      <RangeSliderField
                        key={field.key}
                        label={field.label}
                        value={ttsEmotionParams[field.key]}
                        min={0}
                        max={1}
                        step={0.05}
                        defaultValue={0}
                        onChange={(value) => setTtsEmotionParams({
                          ...ttsEmotionParams,
                          [field.key]: value,
                        })}
                        formatValue={(value) => value.toFixed(2)}
                        accentClassName="accent-violet-500"
                        valueClassName="text-violet-600"
                      />
                    ))}
                  </div>
                </div>
              ) : null}

              {/* 生成结果 折叠 / 展开 */}
              {ttsGeneratedAudioUrl ? (
                <div className="bg-white border border-violet-100 rounded-2xl p-4">
                  <div className="flex items-center justify-between gap-3 mb-2">
                    <div className="text-xs font-bold text-slate-700 flex items-center gap-2">
                      <i className="fa-solid fa-headphones text-violet-500"></i>
                      生成结果
                      {typeof ttsGeneratedDuration === 'number' ? (
                        <span className="text-[10px] font-bold text-slate-400">
                          {ttsGeneratedDuration.toFixed(1)}s
                        </span>
                      ) : null}
                    </div>
                    <div className="flex items-center gap-2.5">
                      <span className="hidden sm:inline text-[10px] text-slate-400">
                        结果仅用于当前工作台试听，不会自动写入项目
                      </span>
                      <a
                        href={ttsGeneratedAudioUrl}
                        download={`tts_${(selectedTtsVoice?.name || selectedTtsEngine).replace(/[\\/:*?"<>|\s]+/g, '_')}.wav`}
                        className="inline-flex h-7 shrink-0 items-center gap-1.5 rounded-lg border border-violet-200 bg-violet-50/70 px-2.5 text-[11px] font-bold text-violet-700 transition hover:border-violet-300 hover:bg-violet-100"
                      >
                        <i className="fa-solid fa-download text-[10px]"></i>
                        下载
                      </a>
                    </div>
                  </div>
                  <audio
                    ref={ttsResultAudioRef}
                    controls
                    src={ttsGeneratedAudioUrl}
                    preload="metadata"
                    className="w-full"
                    key={ttsGeneratedAt ?? undefined}
                    onPlay={() => pauseOtherVoiceAudios('tts-result')}
                  />
                </div>
              ) : (
                <div className="bg-white/40 border border-dashed border-slate-300 rounded-xl px-4 py-2 flex items-center justify-between text-[11px] font-bold text-slate-400">
                  <span>生成结果 · 暂无（生成后会在这里展开试听）</span>
                  <i className="fa-solid fa-chevron-down text-slate-300"></i>
                </div>
              )}
            </div>

            {/* 右列：音色台 + sticky 主操作 */}
            <div className="bg-white/60 border border-slate-200 rounded-2xl flex flex-col min-h-0 overflow-hidden">
              {/* 选音色 head */}
              <div className="px-5 py-4 flex items-center justify-between border-b border-slate-200/60 shrink-0">
                <div className="min-w-0">
                  <div className="text-sm font-extrabold text-slate-800">选择音色</div>
                  <div className="text-[10px] text-slate-500 mt-0.5 truncate">
                    {selectedTtsEngine === 'cosyvoice3'
                      ? `当前方案可用 ${ttsEngineVoiceItems.length} 个参考音色`
                      : `当前方案可用 ${ttsEngineVoiceItems.length} 个 / 全部 ${items.length} 个`}
                  </div>
                </div>
                <button
                  type="button"
                  onClick={() => {
                    updateSectionSearchParams('voice-library')
                  }}
                  className="text-[11px] font-bold text-white px-3 py-1.5 rounded-lg bg-gradient-to-r from-violet-500 to-purple-500 shadow shadow-violet-500/30 hover:-translate-y-0.5 transition shrink-0"
                >
                  <i className="fa-solid fa-plus mr-1"></i>添加音色
                </button>
              </div>

              {/* 搜索 */}
              {ttsEngineVoiceItems.length > 0 ? (
                <div className="px-4 pt-3 pb-1 shrink-0">
                  <div className="relative">
                    <i className="fa-solid fa-magnifying-glass absolute left-3 top-1/2 -translate-y-1/2 text-slate-300 text-xs"></i>
                    <input
                      value={ttsVoiceSearch}
                      onChange={(event) => setTtsVoiceSearch(event.target.value)}
                      placeholder="搜索音色名称 / 参考文案"
                      className="w-full bg-white border border-slate-200 rounded-lg pl-8 pr-3 py-1.5 text-[12px] outline-none focus:border-violet-300 transition"
                    />
                  </div>
                </div>
              ) : null}

              {/* 列表 */}
              <div className="flex-1 overflow-y-auto custom-scrollbar p-4 space-y-2 min-h-0">
                {itemsLoading ? (
                  <div className="text-center text-xs text-slate-400 py-8">音色加载中...</div>
                ) : ttsEngineVoiceItems.length === 0 ? (
                  <div className="bg-white border border-dashed border-slate-300 rounded-xl py-10 flex flex-col items-center justify-center text-center px-4">
                    <div className="w-12 h-12 rounded-full bg-violet-100 text-violet-500 flex items-center justify-center mb-3">
                      <i className="fa-solid fa-microphone-lines text-lg"></i>
                    </div>
                    <div className="text-[12px] font-bold text-slate-700">没有可用音色</div>
                    <div className="text-[10px] text-slate-500 mt-1">
                      先添加参考音色，再回来生成当前方案配音
                    </div>
                  </div>
                ) : filteredTtsVoiceItems.length === 0 ? (
                  <div className="text-center text-xs text-slate-400 py-8">没有匹配的音色</div>
                ) : (
                  <>
                    {filteredTtsVoiceItems.map((voice) => {
                    const active = selectedTtsVoiceId === voice.id
                    const previewing = pendingTtsPreviewVoiceId === voice.id && ttsVoicePreviewPlaying
                    return (
                      <button
                        key={voice.id}
                        type="button"
                        onClick={() => {
                          setSelectedTtsVoiceId(voice.id)
                        }}
                        className={`w-full text-left bg-white border rounded-xl p-3 flex items-center gap-3 transition ${
                          active
                            ? 'border-violet-300 ring-2 ring-violet-100 shadow-sm'
                            : 'border-slate-200 hover:border-slate-300'
                        }`}
                      >
                        <span
                          role="button"
                          tabIndex={0}
                          onClick={(event) => {
                            event.stopPropagation()
                            toggleTtsVoicePreview(voice.id, resolveVoiceLibraryAudioUrl(voice.audioUrl))
                          }}
                          className="w-9 h-9 rounded-full bg-violet-100 text-violet-600 flex items-center justify-center text-xs shrink-0 hover:bg-violet-200 transition"
                        >
                          <i className={`fa-solid ${previewing ? 'fa-pause' : 'fa-play'}`}></i>
                        </span>
                        <div className="flex-1 min-w-0">
                          <div className="text-[12px] font-bold text-slate-800 truncate">{voice.name}</div>
                          <div className="text-[10px] text-slate-500 truncate">
                            {voice.referenceText || voice.sourceAudioFilename || '无参考文案'}
                          </div>
                        </div>
                        {active ? (
                          <i className="fa-solid fa-circle-check text-violet-500 shrink-0"></i>
                        ) : null}
                      </button>
                    )
                  })}
                  </>
                )}
              </div>

              {/* sticky 底部主操作 */}
              <div className="border-t border-slate-200/60 bg-white/70 p-4 shrink-0">
                <button
                  type="button"
                  onClick={() => void handleGenerateTts()}
                  disabled={!ttsCanGenerate}
                  className={`w-full font-extrabold py-3.5 rounded-xl text-sm flex items-center justify-center gap-2 transition ${
                    ttsCanGenerate
                      ? 'bg-gradient-to-r from-violet-500 to-purple-500 text-white shadow-lg shadow-violet-500/30 hover:-translate-y-0.5'
                      : 'bg-slate-200 text-slate-400 cursor-not-allowed'
                  }`}
                >
                  {ttsGenerating ? (
                    <>
                      <i className="fa-solid fa-spinner fa-spin"></i>
                      生成中...
                    </>
                  ) : (
                    <>
                      <i className="fa-solid fa-wand-magic-sparkles"></i>
                      生成配音
                    </>
                  )}
                </button>
                <div className="text-[10px] text-slate-400 text-center mt-2 leading-relaxed">
                  {selectedTtsEngine === 'indextts2' && !selectedTtsVoice
                    ? '请先选择一个音色'
                    : selectedTtsEngine === 'cosyvoice3' && ttsV3NeedsVoice && !selectedTtsVoice
                      ? '当前模式需要选择参考音色'
                    : ttsScriptLength === 0
                      ? '请先输入配音文案'
                      : '结果仅用于当前工作台试听，不会自动写入项目'}
                </div>
              </div>
            </div>
          </div>
        </div>
      ) : null}

      {section === 'voice-library' ? (
        <div className="animate-fade-in flex h-full flex-col">
          <div className="mb-7 border-b border-slate-100 pb-5">
            <div className="flex items-start justify-between gap-5">
              <div className="min-w-0">
                <h3 className="text-xl font-extrabold text-slate-800 tracking-tight flex items-center">
                  <i className="fa-solid fa-microphone-lines mr-2.5 text-violet-600"></i>
                  我的全局音色库
                  <span className="ml-2 inline-flex items-center rounded-full bg-slate-100 px-2 py-0.5 text-xs font-bold text-slate-600">
                    {items.length}
                  </span>
                </h3>
                <p className="text-xs font-medium text-slate-500 mt-1.5 ml-7">管理您克隆的专属音色与官方预设音色</p>
              </div>
              <div className="flex shrink-0 items-center gap-2">
                {items.length > 0 ? (
                  <button
                    type="button"
                    onClick={() => setClearVoiceOpen(true)}
                    disabled={itemsLoading || clearVoiceBusy}
                    className="inline-flex items-center gap-2 rounded-xl border border-rose-100 bg-rose-50 px-3.5 py-2 text-xs font-bold text-rose-500 transition hover:border-rose-200 hover:bg-rose-100 disabled:cursor-not-allowed disabled:opacity-50"
                  >
                    <i className="fa-regular fa-trash-can text-[11px]"></i>
                    清空
                  </button>
                ) : null}
                <button
                  type="button"
                  onClick={openAddModal}
                  className="inline-flex items-center gap-2 rounded-xl bg-gradient-to-br from-purple-500 to-violet-500 px-4 py-2 text-xs font-bold text-white shadow-[0_8px_18px_rgba(139,92,246,0.22)] transition hover:opacity-90"
                >
                  <i className="fa-solid fa-plus text-[11px]"></i>
                  添加新音色
                </button>
              </div>
            </div>
          </div>

          {itemsLoading ? (
            <LibraryLoadingState />
          ) : items.length === 0 ? (
            <LibraryEmptyState onAdd={openAddModal} />
          ) : (
            <div className="flex flex-col gap-3 pb-6">
              {items.map((item) => (
                <VoiceLibraryRow
                  key={item.id}
                  item={item}
                  accent="purple"
                  duration={audioDurations[item.id] || '--:--'}
                  playing={playingAudioId === item.id}
                  onPlay={() => toggleListAudio(item.id, resolveVoiceLibraryAudioUrl(item.audioUrl))}
                  onEdit={() => openDetailModal(item)}
                  onDelete={() => setDeleteTarget(item)}
                />
              ))}
            </div>
          )}
        </div>
      ) : null}

      {section === 'emotion-reference' ? (
        <div className="animate-fade-in flex h-full flex-col">
          <div className="mb-7 border-b border-slate-100 pb-5">
            <div className="flex items-start justify-between gap-5">
              <div className="min-w-0">
                <h3 className="text-xl font-extrabold text-slate-800 tracking-tight flex items-center">
                  <i className="fa-solid fa-face-smile-beam mr-2.5 text-violet-600"></i>
                  我的情感参考库
                  <span className="ml-2 inline-flex items-center rounded-full bg-slate-100 px-2 py-0.5 text-xs font-bold text-slate-600">
                    {emotionItems.length}
                  </span>
                </h3>
                <p className="text-xs font-medium text-slate-500 mt-1.5 ml-7">管理您创建的强情绪表现音频模板</p>
              </div>
              <div className="flex shrink-0 items-center gap-2">
                <button
                  type="button"
                  onClick={() => setEmotionClearOpen(true)}
                  disabled={emotionItems.length === 0 || emotionItemsLoading || emotionClearBusy}
                  className="inline-flex items-center gap-2 rounded-xl border border-rose-100 bg-rose-50 px-3.5 py-2 text-xs font-bold text-rose-500 transition hover:border-rose-200 hover:bg-rose-100 disabled:cursor-not-allowed disabled:opacity-50"
                >
                  <i className="fa-regular fa-trash-can text-[11px]"></i>
                  清空
                </button>
                <button
                  type="button"
                  onClick={openEmotionModal}
                  className="inline-flex items-center gap-2 rounded-xl bg-gradient-to-br from-pink-500 to-rose-500 px-4 py-2 text-xs font-bold text-white shadow-[0_8px_18px_rgba(244,114,182,0.22)] transition hover:opacity-90"
                >
                  <i className="fa-solid fa-plus text-[11px]"></i>
                  添加新情感
                </button>
              </div>
            </div>
          </div>

          {emotionItemsLoading ? (
            <EmotionLibraryLoadingState />
          ) : emotionItems.length === 0 ? (
            <EmotionLibraryEmptyState onAdd={openEmotionModal} />
          ) : (
            <div className="flex flex-col gap-3 pb-6">
              {emotionItems.map((item) => {
                const audioId = `emotion-${item.id}`
                return (
                  <EmotionReferenceRow
                    key={item.id}
                    id={item.id}
                    title={item.name}
                    description={item.description}
                    duration={emotionAudioDurations[item.id] || '--:--'}
                    accent="red"
                    playing={playingAudioId === audioId}
                    onPlay={() => toggleListAudio(audioId, resolveEmotionReferenceAudioUrl(item.audioUrl))}
                    onEdit={() => openEmotionDetailModal(item)}
                    onDelete={() => setEmotionDeleteTarget(item)}
                  />
                )
              })}
            </div>
          )}
        </div>
      ) : null}

      {section === 'bgm-library' ? <BgmLibraryPanel /> : null}

      {(addModalOpen || emotionModalOpen) ? (
        <ModalPortal>
          {addModalOpen ? (
            <AddVoiceModal
              fileInputRef={fileInputRef}
              modalBanner={modalBanner}
              selectedFileName={selectedFileName}
              voiceName={voiceName}
              referenceText={referenceText}
              previewAudioUrl={previewAudioUrl}
              previewAudioRef={previewAudioRef}
              purificationEnabled={purificationEnabled}
              recognitionEnabled={recognitionEnabled}
              processStatus={processStatus}
              processingMessage={processingTaskMessage}
              dragActive={dragActive}
              previewPlaying={playingAudioId === 'modal-preview'}
              previewDurationLabel={formatDuration(previewDurationSeconds)}
              previewProgressPercent={previewDurationSeconds > 0 ? Math.min((previewCurrentTimeSeconds / previewDurationSeconds) * 100, 100) : 0}
              canSave={!!tempAudioId && !!voiceName.trim() && processStatus !== 'processing' && processStatus !== 'saving'}
              onClose={() => closeAddModal()}
              onNameChange={setVoiceName}
              onReferenceTextChange={setReferenceText}
              onPurificationChange={setPurificationEnabled}
              onRecognitionChange={setRecognitionEnabled}
              onChooseFile={() => fileInputRef.current?.click()}
              onFileChange={(event) => void handleFileInputChange(event)}
              onDragEnter={() => setDragActive(true)}
              onDragLeave={() => setDragActive(false)}
              onDrop={(event) => void handleDrop(event)}
              onReprocess={() => void handleReprocess()}
              onTogglePreview={togglePreviewAudio}
              onSave={() => void handleSaveVoice()}
            />
          ) : null}

          {emotionModalOpen ? (
            <AddEmotionModal
              fileInputRef={emotionFileInputRef}
              uploadStep={emotionUploadStep}
              modalBanner={emotionModalBanner}
              purifyEnabled={emotionPurifyEnabled}
              dragActive={emotionDragActive}
              selectedFileName={emotionSelectedFileName}
              presetLabel={emotionPresetLabel}
              customLabel={emotionCustomLabel}
              description={emotionDescription}
              previewAudioUrl={emotionPreviewAudioUrl}
              previewAudioRef={emotionPreviewAudioRef}
              previewPlaying={playingAudioId === 'emotion-modal-preview'}
              previewDurationLabel={formatDuration(emotionPreviewDurationSeconds)}
              previewProgressPercent={emotionPreviewDurationSeconds > 0 ? Math.min((emotionPreviewCurrentTimeSeconds / emotionPreviewDurationSeconds) * 100, 100) : 0}
              saveBusy={emotionSaving}
              onClose={() => closeEmotionModal()}
              onChooseFile={() => emotionFileInputRef.current?.click()}
              onFileChange={(event) => void handleEmotionFileInputChange(event)}
              onDragEnter={() => setEmotionDragActive(true)}
              onDragLeave={() => setEmotionDragActive(false)}
              onDrop={(event) => void handleEmotionDrop(event)}
              onPurifyChange={setEmotionPurifyEnabled}
              onPresetChange={setEmotionPresetLabel}
              onCustomLabelChange={setEmotionCustomLabel}
              onDescriptionChange={setEmotionDescription}
              onTogglePreview={toggleEmotionPreviewAudio}
              onConfirm={() => void handleSaveEmotionReference()}
            />
          ) : null}
        </ModalPortal>
      ) : null}

      <UploadProgressModal
        open={Boolean(voiceUploadProgress)}
        progress={voiceUploadProgress}
        title="音色参考音频上传中"
        description="文件正在传输到服务器，请保持页面打开"
        processingTitle="上传完成，正在处理音色参考"
        processingDescription="后端正在处理音频，请稍候"
      />

      <UploadProgressModal
        open={Boolean(emotionUploadProgress)}
        progress={emotionUploadProgress}
        title="情感参考音频上传中"
        description="文件正在传输到服务器，请保持页面打开"
        processingTitle="上传完成，正在处理情感参考"
        processingDescription="后端正在处理音频，请稍候"
        accent="pink"
      />

      {deleteTarget ? (
        <ConfirmDialog
          title="删除音色"
          description={`确定删除音色“${deleteTarget.name}”吗？删除后该音色将不能再用于后续 TTS 选择。`}
          busy={deleteBusy}
          onClose={() => !deleteBusy && setDeleteTarget(null)}
          onConfirm={() => void confirmDeleteVoice()}
        />
      ) : null}

      {emotionDeleteTarget ? (
        <ConfirmDialog
          title="删除情感参考"
          description={`确定删除情感参考“${emotionDeleteTarget.name}”吗？删除后该模板将无法继续用于情绪控制。`}
          busy={emotionDeleteBusy}
          onClose={() => !emotionDeleteBusy && setEmotionDeleteTarget(null)}
          onConfirm={() => void confirmDeleteEmotion()}
        />
      ) : null}

      {clearVoiceOpen ? (
        <ConfirmDialog
          title="全部清空音色库"
          description="确定清空当前全部音色吗？这会同时删除音色记录和相关参考音频文件，且无法恢复。"
          busy={clearVoiceBusy}
          confirmLabel="确认清空"
          busyLabel="清空中..."
          onClose={() => !clearVoiceBusy && setClearVoiceOpen(false)}
          onConfirm={() => void confirmClearVoice()}
        />
      ) : null}

      {emotionClearOpen ? (
        <ConfirmDialog
          title="全部清空情感参考"
          description="确定清空当前全部情感参考吗？这会同时删除情感参考记录和相关音频文件，且无法恢复。"
          busy={emotionClearBusy}
          confirmLabel="确认清空"
          busyLabel="清空中..."
          onClose={() => !emotionClearBusy && setEmotionClearOpen(false)}
          onConfirm={() => void confirmClearEmotion()}
        />
      ) : null}

      {emotionDetailTarget ? (
        <EmotionDetailModal
          item={emotionDetailTarget}
          audioRef={emotionDetailAudioRef}
          playing={emotionDetailAudioPlaying}
          durationLabel={formatDuration(emotionDetailAudioDurationSeconds)}
          progressPercent={emotionDetailAudioDurationSeconds > 0 ? Math.min((emotionDetailAudioCurrentTimeSeconds / emotionDetailAudioDurationSeconds) * 100, 100) : 0}
          busy={emotionDetailSaving}
          name={emotionDetailName}
          description={emotionDetailDescription}
          onClose={closeEmotionDetailModal}
          onToggleAudio={toggleEmotionDetailAudio}
          onNameChange={setEmotionDetailName}
          onDescriptionChange={setEmotionDetailDescription}
          onSave={() => void handleSaveEmotionDetail()}
        />
      ) : null}

      {detailTarget ? (
        <DetailModal
          item={detailTarget}
          audioRef={detailAudioRef}
          playing={detailAudioPlaying}
          durationLabel={formatDuration(detailAudioDurationSeconds)}
          progressPercent={detailAudioDurationSeconds > 0 ? Math.min((detailAudioCurrentTimeSeconds / detailAudioDurationSeconds) * 100, 100) : 0}
          busy={detailSaving}
          name={detailVoiceName}
          referenceText={detailReferenceText}
          onClose={closeDetailModal}
          onToggleAudio={toggleDetailAudio}
          onNameChange={setDetailVoiceName}
          onReferenceTextChange={setDetailReferenceText}
          onSave={() => void handleSaveDetail()}
        />
      ) : null}
      <PolyphoneHelpModal open={polyphoneHelpOpen} onClose={() => setPolyphoneHelpOpen(false)} />
    </ControlCenterLayout>
  )
}
function AddVoiceModal({
  fileInputRef,
  modalBanner,
  selectedFileName,
  voiceName,
  referenceText,
  previewAudioUrl,
  previewAudioRef,
  purificationEnabled,
  recognitionEnabled,
  processStatus,
  processingMessage,
  dragActive,
  previewPlaying,
  previewDurationLabel,
  previewProgressPercent,
  canSave,
  onClose,
  onNameChange,
  onReferenceTextChange,
  onPurificationChange,
  onRecognitionChange,
  onChooseFile,
  onFileChange,
  onDragEnter,
  onDragLeave,
  onDrop,
  onReprocess,
  onTogglePreview,
  onSave,
}: {
  fileInputRef: React.RefObject<HTMLInputElement | null>
  modalBanner: BannerMessage
  selectedFileName: string
  voiceName: string
  referenceText: string
  previewAudioUrl: string
  previewAudioRef: React.RefObject<HTMLAudioElement | null>
  purificationEnabled: boolean
  recognitionEnabled: boolean
  processStatus: ProcessStatus
  processingMessage: string
  dragActive: boolean
  previewPlaying: boolean
  previewDurationLabel: string
  previewProgressPercent: number
  canSave: boolean
  onClose: () => void
  onNameChange: (value: string) => void
  onReferenceTextChange: (value: string) => void
  onPurificationChange: (value: boolean) => void
  onRecognitionChange: (value: boolean) => void
  onChooseFile: () => void
  onFileChange: (event: ChangeEvent<HTMLInputElement>) => void
  onDragEnter: () => void
  onDragLeave: () => void
  onDrop: (event: DragEvent<HTMLDivElement>) => void
  onReprocess: () => void
  onTogglePreview: () => void
  onSave: () => void
}) {
  const busy = processStatus === 'processing' || processStatus === 'saving'

  return (
    <div className="fixed inset-0 z-[96] flex items-center justify-center bg-slate-900/45 px-4 py-6 backdrop-blur-[6px]">
      <div className="bg-white rounded-2xl shadow-2xl w-full max-w-[720px] overflow-hidden flex flex-col">
        <div className="px-6 py-4 border-b border-gray-100 flex justify-between items-center bg-gray-50/50">
          <h3 className="text-lg font-black text-gray-800 flex items-center gap-2">
            <i className="fa-solid fa-wand-magic-sparkles text-purple-500"></i> 添加新音色
          </h3>
          <button onClick={onClose} disabled={busy} className="text-gray-400 hover:text-gray-700 transition w-8 h-8 rounded-full hover:bg-gray-200 flex items-center justify-center disabled:opacity-50">
            <i className="fa-solid fa-xmark"></i>
          </button>
        </div>

        <div className="max-h-[78vh] space-y-5 overflow-y-auto custom-scrollbar px-6 py-5">
          {modalBanner ? <MessageBanner tone={modalBanner.tone} text={modalBanner.text} /> : null}

          {(processStatus === 'idle' || processStatus === 'error') && (
            <>
              <div
                onDragOver={(event) => {
                  event.preventDefault()
                  onDragEnter()
                }}
                onDragLeave={(event) => {
                  event.preventDefault()
                  onDragLeave()
                }}
                onDrop={(event) => {
                  event.preventDefault()
                  onDrop(event)
                }}
                className={`border-2 border-dashed rounded-xl flex flex-col items-center justify-center h-48 transition cursor-pointer group ${
                  dragActive ? 'border-purple-400 bg-purple-50' : 'border-gray-300 bg-gray-50 hover:border-purple-400 hover:bg-purple-50'
                }`}
                onClick={onChooseFile}
              >
                <i className="fa-solid fa-cloud-arrow-up text-4xl mb-3 text-gray-400 group-hover:text-purple-500 transition-colors"></i>
                <span className="text-sm font-bold text-gray-600 group-hover:text-purple-600 transition-colors">点击或将音频拖拽至此处</span>
                <span className="text-xs mt-2 text-gray-400">支持 {SUPPORTED_REFERENCE_AUDIO_FORMATS_TEXT}</span>
                <span className="mt-1 max-w-[440px] rounded bg-gray-200 px-2 py-1 text-center text-[10px] leading-4 text-gray-500">{VOICE_REFERENCE_GUIDANCE}</span>
              </div>

                <div className="bg-gray-50 rounded-xl p-4 border border-gray-100 space-y-4">
                  <h4 className="text-xs font-black text-gray-500 uppercase tracking-widest mb-2">辅助处理功能</h4>
                  <div className="flex items-center justify-between">
                  <div>
                    <div className="text-sm font-bold text-gray-800">音频智能提纯 (降噪)</div>
                    <div className="text-xs text-gray-500">自动去除背景杂音、回声，提升音色复刻质量</div>
                  </div>
                    <Switch checked={purificationEnabled} onChange={onPurificationChange} disabled={busy} />
                  </div>
                  <div className="flex items-center justify-between pt-4 border-t border-gray-200">
                  <div>
                    <div className="text-sm font-bold text-gray-800">智能文本识别 (ASR)</div>
                    <div className="text-xs text-gray-500">自动提取音频中的文字，用于大模型精准对齐发音特征</div>
                  </div>
                    <Switch checked={recognitionEnabled} onChange={onRecognitionChange} disabled={busy} />
                  </div>
                </div>
            </>
          )}

          {processStatus === 'processing' && (
            <div className="p-12 flex flex-col items-center justify-center space-y-6">
              <div className="w-16 h-16 border-4 border-purple-200 border-t-purple-600 rounded-full animate-spin"></div>
              <div className="text-center">
                <h3 className="text-lg font-bold text-gray-800 mb-1">正在处理音频...</h3>
                <p className="text-sm text-gray-500">{processingMessage || '正在执行智能提纯与文本识别，请稍候'}</p>
              </div>
            </div>
          )}

          {(processStatus === 'ready' || processStatus === 'saving') && (
            <div className="p-6 space-y-6 animate-fade-in">
              <div>
                <div className="mb-2 flex items-center justify-between">
                  <label className="block text-sm font-bold text-gray-700">音频预览</label>
                  <button
                    type="button"
                    onClick={onChooseFile}
                    disabled={busy}
                    className="inline-flex items-center gap-1.5 rounded-lg border border-purple-200 bg-white px-2.5 py-1 text-xs font-bold text-purple-600 transition hover:bg-purple-50 disabled:cursor-not-allowed disabled:opacity-50"
                  >
                    <i className="fa-solid fa-rotate-left text-[11px]"></i>
                    重新选择
                  </button>
                </div>
                  <div className="flex items-center gap-4 bg-purple-50 p-4 rounded-xl border border-purple-100">
                    <button type="button" onClick={onTogglePreview} className={`w-10 h-10 rounded-full bg-purple-500 text-white flex items-center justify-center shadow-md transition ${previewPlaying ? 'hover:bg-purple-600' : 'hover:bg-purple-600'}`}>
                      <i className={`fa-solid ${previewPlaying ? 'fa-stop text-xs' : 'fa-play ml-1'}`}></i>
                    </button>
                    <div className="flex-1">
                      <div className="flex justify-between text-xs font-bold text-purple-700 mb-1.5">
                        <span>{selectedFileName || 'demo_audio_processed.wav'}</span>
                        <span>{previewAudioUrl ? previewDurationLabel : '--:--'}</span>
                      </div>
                      <div className="h-1.5 bg-purple-200 rounded-full overflow-hidden">
                        <div className="h-full bg-purple-500 transition-[width] duration-150" style={{ width: `${previewProgressPercent}%` }}></div>
                      </div>
                    </div>
                    {previewAudioUrl ? (
                      <audio
                        ref={previewAudioRef}
                        src={previewAudioUrl}
                        className="hidden"
                      />
                    ) : null}
                  </div>
                </div>

              <div>
                <label className="block text-sm font-bold text-gray-700 mb-2 flex justify-between items-center">
                  <span>参考文本 (ASR识别结果) <span className="text-xs font-normal text-gray-400">(选填)</span></span>
                  <span className="text-[10px] text-gray-400 font-normal">请核对并修正识别错误</span>
                </label>
                <textarea
                  value={referenceText}
                  onChange={(event) => onReferenceTextChange(event.target.value)}
                  rows={3}
                  className="w-full bg-white border border-gray-300 rounded-lg px-4 py-3 text-sm text-gray-800 focus:outline-none focus:border-purple-500 focus:ring-1 focus:ring-purple-500 transition resize-none shadow-sm"
                ></textarea>
              </div>

              <div>
                <label className="block text-sm font-bold text-gray-700 mb-2">音色命名 <span className="text-red-500">*</span></label>
                <input
                  type="text"
                  value={voiceName}
                  onChange={(event) => onNameChange(event.target.value)}
                  placeholder="给这个音色起个名字，如：沉稳商业男声"
                  className="w-full bg-white border border-gray-300 rounded-lg px-4 py-2.5 text-gray-900 focus:outline-none focus:border-purple-500 focus:ring-1 focus:ring-purple-500 transition shadow-sm font-bold"
                />
              </div>
            </div>
          )}

          <input ref={fileInputRef} type="file" accept={REFERENCE_AUDIO_UPLOAD_ACCEPT} className="hidden" onChange={onFileChange} />
        </div>

        <div className="px-6 py-4 border-t border-gray-100 bg-gray-50 flex justify-end gap-3">
          <button onClick={onClose} disabled={busy} className="px-5 py-2 rounded-full font-bold text-gray-600 hover:bg-gray-200 transition disabled:opacity-50">
            取消
          </button>
          <button onClick={onSave} disabled={!canSave || busy} className={`px-8 py-2 rounded-full font-bold transition flex items-center gap-2 ${canSave ? 'btn-primary text-white shadow-lg shadow-purple-500/30 transform hover:-translate-y-0.5 disabled:transform-none disabled:opacity-70' : 'bg-purple-300 text-white cursor-not-allowed'}`}>
            {processStatus === 'saving'
              ? <><i className="fa-solid fa-spinner fa-spin mr-1"></i>添加中...</>
              : processStatus === 'ready'
                ? <><i className="fa-solid fa-check"></i> 确认添加</>
                : '请先上传音频'}
          </button>
        </div>
      </div>
    </div>
  )
}

function VoiceLibraryRow({
  item,
  accent,
  duration,
  playing,
  onPlay,
  onEdit,
  onDelete,
}: {
  item: VoiceLibraryItem
  accent: 'purple' | 'blue'
  duration: string
  playing: boolean
  onPlay: () => void
  onEdit: () => void
  onDelete: () => void
}) {
  const accentClass = accent === 'purple'
    ? {
        button: playing ? 'bg-purple-500 text-white border-purple-500 play-pulse' : 'bg-purple-50 text-purple-600 hover:bg-purple-100 border-purple-100',
        wave: 'text-purple-500',
        hover: 'hover:border-purple-400',
      }
    : {
        button: playing ? 'bg-blue-500 text-white border-blue-500 play-pulse' : 'bg-blue-50 text-blue-600 hover:bg-blue-100 border-blue-100',
        wave: 'text-blue-500',
        hover: 'hover:border-blue-400',
      }

  return (
    <div className={`light-card p-4 transition-all group flex items-center justify-between bg-white w-full ${accentClass.hover}`}>
      <div className="flex items-center gap-4 flex-1 min-w-0">
        <button type="button" onClick={onPlay} className={`w-10 h-10 shrink-0 rounded-full flex items-center justify-center transition shadow-sm border ${accentClass.button}`}>
          <i className={`fa-solid ${playing ? 'fa-stop text-xs' : 'fa-play text-sm ml-0.5'}`}></i>
        </button>
        <div className="flex-1 min-w-0 pr-4">
          <div className="flex items-center gap-2 mb-1">
            <h4 className="font-bold text-gray-900 text-base truncate">{item.name}</h4>
          </div>
          <p className="text-xs text-gray-500 truncate">
            <span className="font-bold text-gray-400 mr-1">参考文本：</span>
            “{item.referenceText || '未填写参考文本'}”
          </p>
        </div>
      </div>
      <div className="flex items-center gap-6 shrink-0 pl-4 border-l border-gray-100">
        <div className="flex items-center gap-3 w-20 justify-end">
          <span className="text-xs text-gray-400 font-mono mt-0.5">{duration}</span>
          <div className={`sound-wave ${accentClass.wave} scale-75 origin-right ${playing ? 'active' : ''}`}>
            <div className="bar"></div><div className="bar"></div><div className="bar"></div><div className="bar"></div><div className="bar"></div>
          </div>
        </div>
        <button type="button" onClick={onEdit} className="text-gray-400 hover:text-purple-600 transition-colors w-8 h-8 rounded-full hover:bg-purple-50 flex items-center justify-center" title="查看详情并编辑">
          <i className="fa-regular fa-pen-to-square"></i>
        </button>
        <button type="button" onClick={onDelete} className="text-gray-400 hover:text-red-500 transition-colors w-8 h-8 rounded-full hover:bg-red-50 flex items-center justify-center" title="删除音色">
          <i className="fa-regular fa-trash-can"></i>
        </button>
      </div>
    </div>
  )
}

function DetailModal({
  item,
  audioRef,
  playing,
  durationLabel,
  progressPercent,
  busy,
  name,
  referenceText,
  onClose,
  onToggleAudio,
  onNameChange,
  onReferenceTextChange,
  onSave,
}: {
  item: VoiceLibraryItem
  audioRef: React.RefObject<HTMLAudioElement | null>
  playing: boolean
  durationLabel: string
  progressPercent: number
  busy: boolean
  name: string
  referenceText: string
  onClose: () => void
  onToggleAudio: () => void
  onNameChange: (value: string) => void
  onReferenceTextChange: (value: string) => void
  onSave: () => void
}) {
  return (
    <div className="fixed inset-0 z-[96] flex items-center justify-center bg-black/45 px-4 backdrop-blur-sm">
      <div className="bg-white rounded-2xl shadow-2xl w-full max-w-[720px] overflow-hidden flex flex-col">
        <div className="px-6 py-4 border-b border-gray-100 flex justify-between items-center bg-gray-50/50">
          <h3 className="text-lg font-black text-gray-800 flex items-center gap-2">
            <i className="fa-solid fa-pen-to-square text-purple-500"></i> 音色详情
          </h3>
          <button onClick={onClose} disabled={busy} className="text-gray-400 hover:text-gray-700 transition w-8 h-8 rounded-full hover:bg-gray-200 flex items-center justify-center disabled:opacity-50">
            <i className="fa-solid fa-xmark"></i>
          </button>
        </div>

        <div className="p-6 space-y-6">
          <div>
            <label className="block text-sm font-bold text-gray-700 mb-2">音频预览</label>
            <div className="flex items-center gap-4 bg-purple-50 p-4 rounded-xl border border-purple-100">
              <button type="button" onClick={onToggleAudio} className="w-10 h-10 rounded-full bg-purple-500 text-white flex items-center justify-center shadow-md hover:bg-purple-600 transition">
                <i className={`fa-solid ${playing ? 'fa-stop text-xs' : 'fa-play ml-1'}`}></i>
              </button>
              <div className="flex-1">
                <div className="flex justify-between text-xs font-bold text-purple-700 mb-1.5">
                  <span>{item.sourceAudioFilename || item.name}</span>
                  <span>{durationLabel}</span>
                </div>
                <div className="h-1.5 bg-purple-200 rounded-full overflow-hidden">
                  <div className="h-full bg-purple-500 transition-[width] duration-150" style={{ width: `${progressPercent}%` }}></div>
                </div>
              </div>
              <audio ref={audioRef} src={resolveVoiceLibraryAudioUrl(item.audioUrl)} className="hidden" />
            </div>
          </div>

          <div>
            <label className="block text-sm font-bold text-gray-700 mb-2 flex justify-between items-center">
              <span>参考文本 <span className="text-xs font-normal text-gray-400">(选填)</span></span>
              <span className="text-[10px] text-gray-400 font-normal">这里可以修改后续 TTS 对齐所用文本</span>
            </label>
            <textarea
              value={referenceText}
              onChange={(event) => onReferenceTextChange(event.target.value)}
              rows={4}
              className="w-full bg-white border border-gray-300 rounded-lg px-4 py-3 text-sm text-gray-800 focus:outline-none focus:border-purple-500 focus:ring-1 focus:ring-purple-500 transition resize-none shadow-sm"
            ></textarea>
          </div>

          <div>
            <label className="block text-sm font-bold text-gray-700 mb-2">音色命名 <span className="text-red-500">*</span></label>
            <input
              type="text"
              value={name}
              onChange={(event) => onNameChange(event.target.value)}
              placeholder="给这个音色起个名字"
              className="w-full bg-white border border-gray-300 rounded-lg px-4 py-2.5 text-gray-900 focus:outline-none focus:border-purple-500 focus:ring-1 focus:ring-purple-500 transition shadow-sm font-bold"
            />
          </div>
        </div>

        <div className="px-6 py-4 border-t border-gray-100 bg-gray-50 flex justify-end gap-3">
          <button onClick={onClose} disabled={busy} className="px-5 py-2 rounded-full font-bold text-gray-600 hover:bg-gray-200 transition disabled:opacity-50">
            取消
          </button>
          <button onClick={onSave} disabled={busy || !name.trim()} className={`px-8 py-2 rounded-full font-bold transition flex items-center gap-2 ${busy || !name.trim() ? 'bg-purple-300 text-white cursor-not-allowed' : 'btn-primary text-white shadow-lg shadow-purple-500/30 transform hover:-translate-y-0.5'}`}>
            {busy ? <><i className="fa-solid fa-spinner fa-spin mr-1"></i>保存中...</> : <><i className="fa-solid fa-check"></i> 保存修改</>}
          </button>
        </div>
      </div>
    </div>
  )
}

function EmotionDetailModal({
  item,
  audioRef,
  playing,
  durationLabel,
  progressPercent,
  busy,
  name,
  description,
  onClose,
  onToggleAudio,
  onNameChange,
  onDescriptionChange,
  onSave,
}: {
  item: EmotionReferenceItem
  audioRef: React.RefObject<HTMLAudioElement | null>
  playing: boolean
  durationLabel: string
  progressPercent: number
  busy: boolean
  name: string
  description: string
  onClose: () => void
  onToggleAudio: () => void
  onNameChange: (value: string) => void
  onDescriptionChange: (value: string) => void
  onSave: () => void
}) {
  return (
    <div className="fixed inset-0 z-[96] flex items-center justify-center bg-black/45 px-4 backdrop-blur-sm">
      <div className="bg-white rounded-2xl shadow-2xl w-full max-w-[720px] overflow-hidden flex flex-col">
        <div className="px-6 py-4 border-b border-gray-100 flex justify-between items-center bg-gray-50/50">
          <h3 className="text-lg font-black text-gray-800 flex items-center gap-2">
            <i className="fa-solid fa-face-smile-beam text-pink-500"></i> 情感参考详情
          </h3>
          <button onClick={onClose} disabled={busy} className="text-gray-400 hover:text-gray-700 transition w-8 h-8 rounded-full hover:bg-gray-200 flex items-center justify-center disabled:opacity-50">
            <i className="fa-solid fa-xmark"></i>
          </button>
        </div>

        <div className="p-6 space-y-6">
          <div>
            <label className="block text-sm font-bold text-gray-700 mb-2">音频预览</label>
            <div className="flex items-center gap-4 bg-pink-50 p-4 rounded-xl border border-pink-100">
              <button type="button" onClick={onToggleAudio} className="w-10 h-10 rounded-full bg-pink-500 text-white flex items-center justify-center shadow-md hover:bg-pink-600 transition">
                <i className={`fa-solid ${playing ? 'fa-stop text-xs' : 'fa-play ml-1'}`}></i>
              </button>
              <div className="flex-1">
                <div className="flex justify-between text-xs font-bold text-pink-700 mb-1.5">
                  <span>{item.sourceAudioFilename || item.name}</span>
                  <span>{durationLabel}</span>
                </div>
                <div className="h-1.5 bg-pink-200 rounded-full overflow-hidden">
                  <div className="h-full bg-pink-500 transition-[width] duration-150" style={{ width: `${progressPercent}%` }}></div>
                </div>
              </div>
              <audio ref={audioRef} src={resolveEmotionReferenceAudioUrl(item.audioUrl)} className="hidden" />
            </div>
          </div>

          <div>
            <label className="block text-sm font-bold text-gray-700 mb-2 flex justify-between items-center">
              <span>情感说明 <span className="text-xs font-normal text-gray-400">(选填)</span></span>
              <span className="text-[10px] text-gray-400 font-normal">这里可以修改模板标签与后续选用提示</span>
            </label>
            <textarea
              value={description}
              onChange={(event) => onDescriptionChange(event.target.value)}
              rows={4}
              className="w-full bg-white border border-gray-300 rounded-lg px-4 py-3 text-sm text-gray-800 focus:outline-none focus:border-pink-500 focus:ring-1 focus:ring-pink-500 transition resize-none shadow-sm"
            ></textarea>
          </div>

          <div>
            <label className="block text-sm font-bold text-gray-700 mb-2">情感命名 <span className="text-red-500">*</span></label>
            <input
              type="text"
              value={name}
              onChange={(event) => onNameChange(event.target.value)}
              placeholder="给这个情感参考起个名字"
              className="w-full bg-white border border-gray-300 rounded-lg px-4 py-2.5 text-gray-900 focus:outline-none focus:border-pink-500 focus:ring-1 focus:ring-pink-500 transition shadow-sm font-bold"
            />
          </div>
        </div>

        <div className="px-6 py-4 border-t border-gray-100 bg-gray-50 flex justify-end gap-3">
          <button onClick={onClose} disabled={busy} className="px-5 py-2 rounded-full font-bold text-gray-600 hover:bg-gray-200 transition disabled:opacity-50">
            取消
          </button>
          <button onClick={onSave} disabled={busy || !name.trim()} className={`px-8 py-2 rounded-full font-bold transition flex items-center gap-2 ${busy || !name.trim() ? 'bg-pink-300 text-white cursor-not-allowed' : 'bg-gradient-to-r from-pink-500 to-rose-500 text-white shadow-lg shadow-pink-500/30 transform hover:-translate-y-0.5'}`}>
            {busy ? <><i className="fa-solid fa-spinner fa-spin mr-1"></i>保存中...</> : <><i className="fa-solid fa-check"></i> 保存修改</>}
          </button>
        </div>
      </div>
    </div>
  )
}

function AddEmotionModal({
  fileInputRef,
  uploadStep,
  modalBanner,
  purifyEnabled,
  dragActive,
  selectedFileName,
  presetLabel,
  customLabel,
  description,
  previewAudioUrl,
  previewAudioRef,
  previewPlaying,
  previewDurationLabel,
  previewProgressPercent,
  saveBusy,
  onClose,
  onChooseFile,
  onFileChange,
  onDragEnter,
  onDragLeave,
  onDrop,
  onPurifyChange,
  onPresetChange,
  onCustomLabelChange,
  onDescriptionChange,
  onTogglePreview,
  onConfirm,
}: {
  fileInputRef: React.RefObject<HTMLInputElement | null>
  uploadStep: EmotionUploadStep
  modalBanner: BannerMessage
  purifyEnabled: boolean
  dragActive: boolean
  selectedFileName: string
  presetLabel: string
  customLabel: string
  description: string
  previewAudioUrl: string
  previewAudioRef: React.RefObject<HTMLAudioElement | null>
  previewPlaying: boolean
  previewDurationLabel: string
  previewProgressPercent: number
  saveBusy: boolean
  onClose: () => void
  onChooseFile: () => void
  onFileChange: (event: ChangeEvent<HTMLInputElement>) => void
  onDragEnter: () => void
  onDragLeave: () => void
  onDrop: (event: DragEvent<HTMLDivElement>) => void
  onPurifyChange: (value: boolean) => void
  onPresetChange: (value: string) => void
  onCustomLabelChange: (value: string) => void
  onDescriptionChange: (value: string) => void
  onTogglePreview: () => void
  onConfirm: () => void
}) {
  return (
    <div className="fixed inset-0 z-[96] flex items-center justify-center bg-slate-900/45 px-4 py-6 backdrop-blur-[6px]">
      <div className="bg-white rounded-2xl shadow-2xl w-full max-w-[720px] overflow-hidden flex flex-col">
        <div className="px-6 py-4 border-b border-gray-100 flex justify-between items-center bg-gray-50/50">
          <h3 className="text-lg font-black text-gray-800 flex items-center gap-2">
            <i className="fa-solid fa-face-smile-beam text-pink-500"></i> 添加情感参考
          </h3>
          <button onClick={onClose} disabled={uploadStep === 'processing'} className="text-gray-400 hover:text-gray-700 transition w-8 h-8 rounded-full hover:bg-gray-200 flex items-center justify-center disabled:opacity-50">
            <i className="fa-solid fa-xmark"></i>
          </button>
        </div>

        <input ref={fileInputRef} type="file" accept={REFERENCE_AUDIO_UPLOAD_ACCEPT} className="hidden" onChange={onFileChange} />

        {modalBanner ? (
          <div className="px-6 pt-5">
            <MessageBanner tone={modalBanner.tone} text={modalBanner.text} />
          </div>
        ) : null}

        {uploadStep === 'idle' && (
          <div className="p-6 space-y-6">
            <div>
              <label className="block text-sm font-bold text-gray-700 mb-2">上传情绪音频 <span className="text-red-500">*</span></label>
              <div
                onClick={onChooseFile}
                onDragOver={(event) => {
                  event.preventDefault()
                  onDragEnter()
                }}
                onDragLeave={(event) => {
                  event.preventDefault()
                  onDragLeave()
                }}
                onDrop={(event) => {
                  event.preventDefault()
                  onDrop(event)
                }}
                className={`border-2 border-dashed bg-gray-50 rounded-xl flex flex-col items-center justify-center h-48 transition cursor-pointer group ${
                  dragActive ? 'border-pink-400 bg-pink-50' : 'border-gray-300 hover:border-pink-400 hover:bg-pink-50'
                }`}
              >
                <i className="fa-solid fa-cloud-arrow-up text-4xl mb-3 text-gray-400 group-hover:text-pink-500 transition-colors"></i>
                <span className="text-sm font-bold text-gray-600 group-hover:text-pink-600 transition-colors">点击或拖拽上传</span>
                <span className="text-xs mt-2 text-gray-400">支持 {SUPPORTED_REFERENCE_AUDIO_FORMATS_TEXT}</span>
                <span className="text-[10px] mt-1 bg-gray-200 text-gray-500 px-2 py-0.5 rounded">仅包含强情绪表现的声音段落</span>
              </div>
            </div>

            <div className="bg-gray-50 rounded-xl p-4 border border-gray-100 space-y-4">
              <h4 className="text-xs font-black text-gray-500 uppercase tracking-widest mb-2">辅助处理功能</h4>
              <div className="flex items-center justify-between">
                <div>
                  <div className="text-sm font-bold text-gray-800">音频智能提纯 (降噪)</div>
                  <div className="text-xs text-gray-500">自动去除背景杂音，提升情绪克隆纯净度</div>
                </div>
                <Switch checked={purifyEnabled} onChange={onPurifyChange} tone="pink" />
              </div>
            </div>
          </div>
        )}

        {uploadStep === 'processing' && (
          <div className="p-12 flex flex-col items-center justify-center space-y-6">
            <div className="w-16 h-16 border-4 border-pink-200 border-t-pink-600 rounded-full animate-spin"></div>
            <div className="text-center">
              <h3 className="text-lg font-bold text-gray-800 mb-1">正在处理音频...</h3>
              <p className="text-sm text-gray-500">正在执行音频智能提纯，请稍候</p>
            </div>
          </div>
        )}

        {uploadStep === 'success' && (
          <div className="p-6 space-y-6 animate-fade-in">
            <div>
              <div className="mb-2 flex items-center justify-between">
                <label className="block text-sm font-bold text-gray-700">音频预览</label>
                <button
                  type="button"
                  onClick={onChooseFile}
                  disabled={saveBusy}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-pink-200 bg-white px-2.5 py-1 text-xs font-bold text-pink-600 transition hover:bg-pink-50 disabled:cursor-not-allowed disabled:opacity-50"
                >
                  <i className="fa-solid fa-rotate-left text-[11px]"></i>
                  重新选择
                </button>
              </div>
              <div className="flex items-center gap-4 bg-pink-50 p-4 rounded-xl border border-pink-100">
                <button type="button" onClick={onTogglePreview} className={`w-10 h-10 rounded-full text-white flex items-center justify-center shadow-md transition ${previewPlaying ? 'bg-pink-500' : 'bg-pink-500 hover:bg-pink-600'}`}>
                  <i className={`fa-solid ${previewPlaying ? 'fa-stop text-xs' : 'fa-play ml-1'}`}></i>
                </button>
                <div className="flex-1">
                  <div className="flex justify-between text-xs font-bold text-pink-700 mb-1.5">
                    <span>{selectedFileName || 'emotion_audio_purified.wav'}</span>
                    <span>{previewAudioUrl ? previewDurationLabel : '--:--'}</span>
                  </div>
                  <div className="h-1.5 bg-pink-200 rounded-full overflow-hidden">
                    <div className="h-full bg-pink-500 transition-[width] duration-150" style={{ width: `${previewProgressPercent}%` }}></div>
                  </div>
                </div>
                {previewAudioUrl ? <audio ref={previewAudioRef} src={previewAudioUrl} className="hidden" /> : null}
              </div>
            </div>

            <div>
              <label className="block text-sm font-bold text-gray-700 mb-2">情感命名标签 <span className="text-red-500">*</span></label>
              <div className="flex gap-3">
                <select
                  value={presetLabel}
                  onChange={(event) => onPresetChange(event.target.value)}
                  className="w-1/3 bg-white border border-gray-300 rounded-lg px-4 py-2.5 text-gray-900 focus:outline-none focus:border-pink-500 focus:ring-1 focus:ring-pink-500 transition shadow-sm font-medium"
                >
                  <option>预设情绪...</option>
                  <option>愤怒咆哮</option>
                  <option>悲伤哽咽</option>
                  <option>激动狂喜</option>
                </select>
                <input
                  type="text"
                  value={customLabel}
                  onChange={(event) => onCustomLabelChange(event.target.value)}
                  placeholder="或自定义标签"
                  className="flex-1 bg-white border border-gray-300 rounded-lg px-4 py-2.5 text-gray-900 focus:outline-none focus:border-pink-500 focus:ring-1 focus:ring-pink-500 transition shadow-sm font-bold"
                />
              </div>
            </div>

            <div>
              <label className="block text-sm font-bold text-gray-700 mb-2">补充说明描述 (可选)</label>
              <textarea
                rows={2}
                value={description}
                onChange={(event) => onDescriptionChange(event.target.value)}
                placeholder="简要描述特征，方便选用时参考..."
                className="w-full bg-white border border-gray-300 rounded-lg px-4 py-3 text-sm text-gray-800 focus:outline-none focus:border-pink-500 focus:ring-1 focus:ring-pink-500 transition resize-none shadow-sm"
              ></textarea>
            </div>
          </div>
        )}

        <div className="px-6 py-4 border-t border-gray-100 bg-gray-50 flex justify-end gap-3">
          <button onClick={onClose} disabled={uploadStep === 'processing' || saveBusy} className="px-5 py-2 rounded-full font-bold text-gray-600 hover:bg-gray-200 transition disabled:opacity-50">
            取消
          </button>
          <button
            disabled={uploadStep === 'processing' || saveBusy || uploadStep !== 'success'}
            onClick={onConfirm}
            className={`px-8 py-2 rounded-full font-bold transition flex items-center gap-2 ${uploadStep === 'success' && !saveBusy ? 'bg-gradient-to-r from-pink-500 to-rose-500 text-white shadow-lg shadow-pink-500/30 transform hover:-translate-y-0.5' : 'bg-pink-300 text-white cursor-not-allowed'}`}
          >
            {saveBusy ? <><i className="fa-solid fa-spinner fa-spin"></i> 保存中...</> : uploadStep === 'success' ? <><i className="fa-solid fa-check"></i> 确认添加</> : '请先上传音频'}
          </button>
        </div>
      </div>
    </div>
  )
}

function EmotionReferenceRow({
  id,
  title,
  description,
  duration,
  accent,
  playing,
  onPlay,
  onEdit,
  onDelete,
}: {
  id: string
  title: string
  description: string
  duration: string
  accent: 'red' | 'blue'
  playing: boolean
  onPlay: () => void
  onEdit: () => void
  onDelete: () => void
}) {
  const accentClass = accent === 'red'
    ? {
        row: 'border-l-4 border-l-red-500',
        button: playing ? 'bg-red-500 text-white border-red-500 play-pulse-pink' : 'bg-red-50 text-red-600 hover:bg-red-100 border-red-100',
        wave: 'text-red-500',
      }
    : {
        row: 'border-l-4 border-l-blue-400',
        button: playing ? 'bg-blue-500 text-white border-blue-500 play-pulse-blue' : 'bg-blue-50 text-blue-600 hover:bg-blue-100 border-blue-100',
        wave: 'text-blue-500',
      }

  return (
    <div className={`light-card p-4 hover:border-pink-400 transition-all group flex items-center justify-between bg-white w-full ${accentClass.row}`}>
      <div className="flex items-center gap-4 flex-1 min-w-0 pl-1">
        <button type="button" onClick={onPlay} className={`w-10 h-10 shrink-0 rounded-full flex items-center justify-center transition shadow-sm border ${accentClass.button}`}>
          <i className={`fa-solid ${playing ? 'fa-stop text-xs' : 'fa-play text-sm ml-0.5'}`}></i>
        </button>
        <div className="flex-1 min-w-0 pr-4">
          <div className="flex items-center gap-2 mb-1">
            <h4 className="font-bold text-gray-900 text-base truncate">{title}</h4>
          </div>
          <p className="text-xs text-gray-500 truncate">
            <span className="font-bold text-gray-400 mr-1">模板说明：</span>
            {description}
          </p>
        </div>
      </div>
      <div className="flex items-center gap-6 shrink-0 pl-4 border-l border-gray-100">
        <div className="flex items-center gap-3 w-20 justify-end">
          <span className="text-xs text-gray-400 font-mono mt-0.5">{duration}</span>
          <div className={`sound-wave ${accentClass.wave} scale-75 origin-right ${playing ? 'active' : ''}`}>
            <div className="bar"></div><div className="bar"></div><div className="bar"></div><div className="bar"></div><div className="bar"></div>
          </div>
        </div>
        <button type="button" onClick={onEdit} className="text-gray-400 hover:text-pink-600 transition-colors w-8 h-8 rounded-full hover:bg-pink-50 flex items-center justify-center" title="查看详情并编辑">
          <i className="fa-regular fa-pen-to-square"></i>
        </button>
        <button type="button" onClick={onDelete} className="text-gray-400 hover:text-red-500 transition-colors w-8 h-8 rounded-full hover:bg-red-50 flex items-center justify-center" title="删除情感参考">
          <i className="fa-regular fa-trash-can"></i>
        </button>
      </div>
    </div>
  )
}

function formatDuration(durationSeconds: number) {
  if (!Number.isFinite(durationSeconds) || durationSeconds <= 0) return '--:--'
  const mins = Math.floor(durationSeconds / 60)
  const secs = Math.floor(durationSeconds % 60)
  return `${String(mins).padStart(2, '0')}:${String(secs).padStart(2, '0')}`
}

function LibraryLoadingState() {
  return (
    <div className="rounded-2xl border border-dashed border-gray-300 bg-gray-50 py-16 text-center text-sm font-bold text-gray-500">
      <i className="fa-solid fa-spinner fa-spin mr-2"></i>
      正在加载音色库...
    </div>
  )
}

function LibraryEmptyState({ onAdd }: { onAdd: () => void }) {
  return (
    <div className="rounded-2xl border border-dashed border-gray-300 bg-gray-50 py-16 text-center">
      <div className="mx-auto mb-4 flex h-14 w-14 items-center justify-center rounded-2xl bg-purple-100 text-purple-600">
        <i className="fa-solid fa-compact-disc text-xl"></i>
      </div>
      <h5 className="text-lg font-black text-gray-900">还没有保存的音色</h5>
      <p className="mt-2 text-sm text-gray-500">点击下方按钮添加第一条音色资产。</p>
      <button type="button" onClick={onAdd} className="mt-5 rounded-lg bg-purple-600 px-4 py-2.5 text-sm font-bold text-white hover:bg-purple-700 transition">
        <i className="fa-solid fa-plus mr-2"></i>
        添加音色
      </button>
    </div>
  )
}

function EmotionLibraryLoadingState() {
  return (
    <div className="rounded-2xl border border-dashed border-pink-200 bg-pink-50/60 py-16 text-center text-sm font-bold text-pink-600">
      <i className="fa-solid fa-spinner fa-spin mr-2"></i>
      正在加载情感参考...
    </div>
  )
}

function EmotionLibraryEmptyState({ onAdd }: { onAdd: () => void }) {
  return (
    <div className="rounded-2xl border border-dashed border-pink-200 bg-pink-50/50 py-16 text-center">
      <div className="mx-auto mb-4 flex h-14 w-14 items-center justify-center rounded-2xl bg-pink-100 text-pink-500">
        <i className="fa-solid fa-face-smile-beam text-xl"></i>
      </div>
      <h5 className="text-lg font-black text-gray-900">还没有保存的情感参考</h5>
      <p className="mt-2 text-sm text-gray-500">点击下方按钮添加第一条情感参考模板。</p>
      <button type="button" onClick={onAdd} className="mt-5 rounded-lg bg-pink-500 px-4 py-2.5 text-sm font-bold text-white hover:bg-pink-600 transition">
        <i className="fa-solid fa-plus mr-2"></i>
        添加情感
      </button>
    </div>
  )
}

function ToggleCard({
  title,
  description,
  checked,
  onChange,
  disabled,
}: {
  title: string
  description: string
  checked: boolean
  onChange: (value: boolean) => void
  disabled?: boolean
}) {
  return (
    <div className="rounded-2xl border border-gray-200 bg-gray-50 px-4 py-4">
      <div className="flex items-start justify-between gap-4">
        <div>
          <div className="text-sm font-bold text-gray-900">{title}</div>
          <p className="mt-1 text-xs leading-5 text-gray-500">{description}</p>
        </div>
        <button
          type="button"
          onClick={() => onChange(!checked)}
          disabled={disabled}
          className={`relative h-6 w-11 rounded-full transition ${checked ? 'bg-purple-600' : 'bg-gray-300'} disabled:opacity-50 disabled:cursor-not-allowed`}
        >
          <span className={`absolute top-0.5 h-5 w-5 rounded-full bg-white shadow transition ${checked ? 'left-[22px]' : 'left-0.5'}`}></span>
        </button>
      </div>
    </div>
  )
}

function Switch({
  checked,
  onChange,
  disabled,
  tone = 'purple',
}: {
  checked: boolean
  onChange: (value: boolean) => void
  disabled?: boolean
  tone?: 'purple' | 'pink'
}) {
  return (
    <label className="relative inline-flex items-center cursor-pointer">
      <input type="checkbox" className="sr-only peer" checked={checked} onChange={() => onChange(!checked)} disabled={disabled} />
      <div className={`w-11 h-6 bg-gray-300 peer-focus:outline-none rounded-full peer peer-checked:after:translate-x-full peer-checked:after:border-white after:content-[''] after:absolute after:top-[2px] after:left-[2px] after:bg-white after:border-gray-300 after:border after:rounded-full after:h-5 after:w-5 after:transition-all shadow-inner disabled:opacity-50 ${tone === 'pink' ? 'peer-checked:bg-pink-500' : 'peer-checked:bg-purple-500'}`}></div>
    </label>
  )
}

function Input({ value, onChange, placeholder, type = 'text' }: { value: string; onChange: (value: string) => void; placeholder?: string; type?: string }) {
  return <input type={type} value={value} onChange={(event) => onChange(event.target.value)} placeholder={placeholder} className="w-full rounded-lg border border-gray-300 bg-gray-50 px-4 py-2.5 text-gray-900 focus:outline-none focus:ring-2 focus:ring-purple-500/50 focus:bg-white transition" />
}

function MessageBanner({ tone, text }: { tone: 'success' | 'error' | 'info'; text: string }) {
  const className =
    tone === 'success'
      ? 'border-emerald-200 bg-emerald-50 text-emerald-700'
      : tone === 'error'
        ? 'border-red-200 bg-red-50 text-red-600'
        : 'border-blue-200 bg-blue-50 text-blue-700'

  return <div className={`rounded-xl border px-4 py-3 text-sm font-bold ${className}`}>{text}</div>
}

function ConfirmDialog({
  title,
  description,
  busy,
  confirmLabel = '确认删除',
  busyLabel = '删除中...',
  onClose,
  onConfirm,
}: {
  title: string
  description: string
  busy: boolean
  confirmLabel?: string
  busyLabel?: string
  onClose: () => void
  onConfirm: () => void
}) {
  return (
    <div className="fixed inset-0 z-[96] flex items-center justify-center bg-black/45 px-4 backdrop-blur-sm">
      <div className="w-full max-w-md rounded-2xl border border-white/10 bg-white text-gray-900 shadow-[0_24px_80px_rgba(0,0,0,0.35)]">
        <div className="flex items-center justify-between border-b border-gray-100 px-6 py-5">
          <div>
            <h3 className="text-lg font-black">{title}</h3>
            <p className="mt-1 text-xs text-gray-500">{description}</p>
          </div>
          <button onClick={onClose} disabled={busy} className="h-9 w-9 rounded-full border border-gray-200 text-gray-400 transition hover:bg-gray-50 hover:text-gray-700 disabled:opacity-50">
            <i className="fa-solid fa-xmark"></i>
          </button>
        </div>
        <div className="flex items-center justify-end gap-2 px-6 py-5">
          <button onClick={onClose} disabled={busy} className="rounded-lg border border-gray-200 px-4 py-2 text-sm font-bold text-gray-600 transition hover:bg-gray-50 disabled:opacity-50">
            取消
          </button>
          <button onClick={onConfirm} disabled={busy} className="rounded-lg bg-red-500 px-4 py-2 text-sm font-bold text-white transition hover:bg-red-600 disabled:opacity-50">
            {busy ? <><i className="fa-solid fa-spinner fa-spin mr-1"></i>{busyLabel}</> : confirmLabel}
          </button>
        </div>
      </div>
    </div>
  )
}

function PlaceholderPanel({
  icon,
  tone,
  title,
  description,
}: {
  icon: string
  tone: 'blue' | 'pink'
  title: string
  description: string
}) {
  return (
    <div className="rounded-2xl border border-gray-200 bg-white p-7 shadow-sm">
      <div className="mb-6 flex items-center gap-3">
        <div className={`flex h-11 w-11 items-center justify-center rounded-2xl ${tone === 'blue' ? 'bg-blue-100 text-blue-600' : 'bg-pink-100 text-pink-600'}`}>
          <i className={`fa-solid ${icon}`}></i>
        </div>
        <div>
          <h4 className="text-xl font-black text-gray-900">{title}</h4>
          <p className="mt-1 text-sm text-gray-500">{description}</p>
        </div>
      </div>

      <div className="flex min-h-[320px] items-center justify-center rounded-xl border border-dashed border-gray-300 bg-gray-50 px-6 text-center">
        <div>
          <div className="text-sm font-bold text-gray-700">模板已套用</div>
          <div className="mt-2 text-sm text-gray-500">这里暂时不填业务内容，等你下一步决定。</div>
        </div>
      </div>
    </div>
  )
}
