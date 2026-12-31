import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  ArrowRight,
  Check,
  ChevronDown,
  Download,
  FileAudio,
  Heart,
  Info,
  Loader2,
  Pause,
  Play,
  RotateCw,
  Search,
  StopCircle,
  Volume2,
  Wand2,
  Plus,
  Smile,
  X,
} from 'lucide-react';
import { cloneVoiceV2FromLibrary, cloneVoiceV3FromLibrary, getSupportedLanguages, resolveAudioUrl, type TTSEngine, type TTSLanguageOption, type TTSModeV3 } from '../../../../api/tts';
import { getProject, updateProjectStep } from '../../../../api/project';
import { listVoiceLibraryItems, resolveVoiceLibraryAudioUrl, type VoiceLibraryItem } from '../../../../api/voiceLibrary';
import { listEmotionReferenceItems, resolveEmotionReferenceAudioUrl, type EmotionReferenceItem } from '../../../../api/emotionReference';
import { RangeSliderField } from '../../../controls/RangeSliderField';
import ModalPortal from '../../../feedback/ModalPortal';
import { useToast } from '../../../feedback/ToastContext';
import { useCreation } from '../../CreationContext';
import { addWorkflowReturnTo, buildWorkflowReturnTo } from '../../../navigation/workflowReturn';
import { formatTaskPollErrorDetail, useTaskPolling } from '../../../tasks/useTaskPolling';
import { friendlyTtsTaskError } from '../../../tasks/friendlyTtsError';
import OmniVoiceLanguagePicker from '../../../voice/OmniVoiceLanguagePicker';
import PolyphoneHelpModal from '../../../voice/PolyphoneHelpModal';
import {
  createWorkflowStepInitialSettings,
  normalizeWorkflowTtsEngine,
} from '../../../../config/workflowStepDefaults';

type Props = {
  onBusyChange?: (busy: boolean, message?: { title: string; detail: string; message?: string; nextMessage?: string; progress?: number | null; progressVisible?: boolean }) => void;
  onTaskIdChange?: (taskId: string | null) => void;
  onSaveStateChange?: (state: Step2SaveState) => void;
  engine: TTSEngine;
  onEngineChange: (engine: TTSEngine) => void;
};

type TtsTaskResult = {
  audio_url: string;
  engine?: string;
  duration?: number | string | null;
  project_audio_path?: string | null;
};

type EmotionControlMode = 'same_as_voice' | 'emotion_audio' | 'emotion_params';
type EmotionKey = 'joy' | 'anger' | 'sorrow' | 'fear' | 'disgust' | 'sadness' | 'surprise' | 'calm';
export type Step2SaveState = 'idle' | 'saving' | 'saved' | 'error';

const STEP_KEY = 'step2_tts';
const SAVE_DEBOUNCE_MS = 1200;
const STEP_DEFAULTS = createWorkflowStepInitialSettings('step2_tts');

const ENGINE_PLANS: Array<{
  key: TTSEngine;
  planLabel: string;
  navLabel: string;
  title: string;
  description: string;
}> = [
    {
      key: 'cosyvoice3',
      planLabel: 'TTS方案二',
      navLabel: '全球语言',
      title: 'TTS方案二 · 全球语言',
      description: '适合多语种、跨语言参考克隆口播。',
    },
    {
      key: 'indextts2',
      planLabel: 'TTS方案一',
      navLabel: '情感控制',
      title: 'TTS方案一 · 情感控制',
      description: '适合中文口播，支持情感参考和 8 维情绪参数。',
    },
  ];

const EMOTION_CONTROL_OPTIONS: Array<{ value: EmotionControlMode; label: string; desc: string }> = [
  { value: 'same_as_voice', label: '跟随音色', desc: '直接沿用音色原始表达' },
  { value: 'emotion_audio', label: '情感参考', desc: '选择一段情绪音频作参考' },
  { value: 'emotion_params', label: '情绪参数', desc: '手动控制 8 维情绪' },
];

const EMOTION_FIELDS: Array<{ key: EmotionKey; label: string }> = [
  { key: 'joy', label: '喜悦' },
  { key: 'anger', label: '愤怒' },
  { key: 'sorrow', label: '哀伤' },
  { key: 'fear', label: '恐惧' },
  { key: 'disgust', label: '厌恶' },
  { key: 'sadness', label: '低落' },
  { key: 'surprise', label: '惊喜' },
  { key: 'calm', label: '平静' },
];

const EMOTION_PRESETS: Array<{ key: string; label: string; values: Record<EmotionKey, number> }> = [
  { key: 'neutral', label: '中性', values: { joy: 0, anger: 0, sorrow: 0, fear: 0, disgust: 0, sadness: 0, surprise: 0, calm: 0 } },
  { key: 'happy', label: '开心', values: { joy: 0.8, anger: 0, sorrow: 0, fear: 0, disgust: 0, sadness: 0, surprise: 0.1, calm: 0.1 } },
  { key: 'sad', label: '悲伤', values: { joy: 0, anger: 0, sorrow: 0.7, fear: 0, disgust: 0, sadness: 0.3, surprise: 0, calm: 0 } },
  { key: 'angry', label: '愤怒', values: { joy: 0, anger: 0.8, sorrow: 0, fear: 0, disgust: 0.1, sadness: 0, surprise: 0, calm: 0 } },
  { key: 'gentle', label: '温柔', values: { joy: 0.3, anger: 0, sorrow: 0, fear: 0, disgust: 0, sadness: 0, surprise: 0, calm: 0.7 } },
  { key: 'excited', label: '兴奋', values: { joy: 0.5, anger: 0, sorrow: 0, fear: 0, disgust: 0, sadness: 0, surprise: 0.5, calm: 0 } },
];

const V3_REFERENCE_CLONE_HINT = '使用所选参考音色朗读文案；跨语言效果由文案语言和参考音频共同决定。';

const EMPTY_EMOTION_PARAMS = Object.fromEntries(
  EMOTION_FIELDS.map(({ key }, index) => [key, Number(STEP_DEFAULTS.emotion_vector[index] ?? 0)]),
) as Record<EmotionKey, number>;

const COPY_PREVIEW_COLLAPSE_THRESHOLD = 96;
const INLINE_EMOTION_CARD_HEIGHT = 58;
const INLINE_EMOTION_MORE_HEIGHT = 32;
const INLINE_EMOTION_GAP = 8;
const STEP2_SLIDER_DENSITY_CLASS = '[&_button]:!h-5 [&_button]:!w-5 [&_input]:!h-1 [&_label]:!mb-1';

const WAVEFORM_HEIGHTS = [35, 55, 40, 65, 80, 50, 45, 60, 75, 50, 35, 55, 70, 45, 60, 40, 50, 65, 40, 30];

function formatVoiceDuration(seconds: number) {
  if (!Number.isFinite(seconds) || seconds <= 0) return '';
  const totalSeconds = Math.max(1, Math.round(seconds));
  const minutes = Math.floor(totalSeconds / 60);
  const restSeconds = totalSeconds % 60;
  return `${minutes}:${String(restSeconds).padStart(2, '0')}`;
}

function normalizeSourceSignatureText(value: string) {
  return value.replace(/\s+/g, ' ').trim();
}

export default function Step2Tts({ onBusyChange, onTaskIdChange, onSaveStateChange, engine, onEngineChange }: Props) {
  const navigate = useNavigate();
  const { projectName, goToNextStep, registerActiveDraftFlush } = useCreation();
  const { showError, showSuccess, showInfo } = useToast();
  const voiceAudioRef = useRef<HTMLAudioElement | null>(null);
  const emotionAudioRef = useRef<HTMLAudioElement | null>(null);
  const resultAudioRef = useRef<HTMLAudioElement | null>(null);
  const emotionAudioPanelRef = useRef<HTMLDivElement | null>(null);
  const emotionWeightRef = useRef<HTMLDivElement | null>(null);
  const restoringRef = useRef(false);
  const baselineRef = useRef('');
  const persistAfterRestoreRef = useRef(false);
  const hydratingEngineRef = useRef<TTSEngine | null>(null);

  const [sourceText, setSourceText] = useState('');
  const [voiceItems, setVoiceItems] = useState<VoiceLibraryItem[]>([]);
  const [emotionItems, setEmotionItems] = useState<EmotionReferenceItem[]>([]);
  const [assetsLoading, setAssetsLoading] = useState(false);
  const [projectHydrated, setProjectHydrated] = useState(false);
  const [voiceSearch, setVoiceSearch] = useState('');
  const [emotionSearch, setEmotionSearch] = useState('');
  const [selectedVoiceId, setSelectedVoiceId] = useState(STEP_DEFAULTS.voice_id);
  const [selectedEmotionId, setSelectedEmotionId] = useState(STEP_DEFAULTS.emotion_reference_id);
  const [v3Language, setV3Language] = useState(STEP_DEFAULTS.v3_language);
  const [v3LanguageOptions, setV3LanguageOptions] = useState<TTSLanguageOption[]>([]);
  const [emotionPickerOpen, setEmotionPickerOpen] = useState(false);
  const [emotionPickerDraftId, setEmotionPickerDraftId] = useState('');
  const [polyphoneHelpOpen, setPolyphoneHelpOpen] = useState(false);
  const [emotionControlMode, setEmotionControlMode] = useState<EmotionControlMode>(STEP_DEFAULTS.emotion_control_mode as EmotionControlMode);
  const [emotionAlpha, setEmotionAlpha] = useState(STEP_DEFAULTS.emotion_alpha);
  const [emotionParams, setEmotionParams] = useState<Record<EmotionKey, number>>({ ...EMPTY_EMOTION_PARAMS });
  const [speakingSpeed, setSpeakingSpeed] = useState(STEP_DEFAULTS.speaking_speed);
  const [volume, setVolume] = useState(STEP_DEFAULTS.volume);
  const [taskId, setTaskId] = useState<string | null>(null);
  const [generating, setGenerating] = useState(false);
  const [taskProgress, setTaskProgress] = useState<number | null>(null);
  const [taskMessage, setTaskMessage] = useState('');
  const [taskNextMessage, setTaskNextMessage] = useState('');
  const [taskProgressVisible, setTaskProgressVisible] = useState(false);
  const [generatedAudioPath, setGeneratedAudioPath] = useState('');
  const [generatedAt, setGeneratedAt] = useState<number | null>(null);
  const [generatedEngine, setGeneratedEngine] = useState('');
  const [generatedDuration, setGeneratedDuration] = useState<number | null>(null);
  const [projectAudioPath, setProjectAudioPath] = useState('');
  const [generatedSignature, setGeneratedSignature] = useState('');
  const [playingVoiceId, setPlayingVoiceId] = useState<string | null>(null);
  const [playingEmotionId, setPlayingEmotionId] = useState<string | null>(null);
  const [playingResult, setPlayingResult] = useState(false);
  const [saveState, setSaveState] = useState<Step2SaveState>('idle');
  const [copyExpanded, setCopyExpanded] = useState(false);
  const [autoEngineNotice, setAutoEngineNotice] = useState(false);
  const [voiceDurationLabels, setVoiceDurationLabels] = useState<Record<string, string>>({});
  const [resultDurationLabel, setResultDurationLabel] = useState('');
  const [resultDurationSeconds, setResultDurationSeconds] = useState(0);
  const [resultCurrentTime, setResultCurrentTime] = useState(0);
  const [inlineEmotionReferenceLimit, setInlineEmotionReferenceLimit] = useState(1);

  const selectedPlan = ENGINE_PLANS.find(item => item.key === engine) ?? ENGINE_PLANS[0];
  const engineVoiceItems = useMemo(
    () => voiceItems.filter(item => item.supportedEngines.includes(engine)),
    [engine, voiceItems],
  );
  const selectedVoice = voiceItems.find(item => item.id === selectedVoiceId) ?? null;
  const selectedEmotion = emotionItems.find(item => item.id === selectedEmotionId) ?? null;
  const selectedVoicePreviewUrl = selectedVoice ? resolveVoiceLibraryAudioUrl(selectedVoice.audioUrl) : '';
  const selectedEmotionPreviewUrl = selectedEmotion ? resolveEmotionReferenceAudioUrl(selectedEmotion.audioUrl) : '';
  const generatedPreviewUrl = generatedAudioPath ? `${resolveAudioUrl(generatedAudioPath)}${generatedAt ? `?t=${generatedAt}` : ''}` : '';
  const generatedDurationLabel = resultDurationLabel || formatVoiceDuration(resultDurationSeconds || generatedDuration || 0);
  const resultCurrentLabel = resultCurrentTime > 0 ? formatVoiceDuration(resultCurrentTime) : '0:00';
  const resultProgressPercent = resultDurationSeconds > 0 ? Math.min(100, Math.max(0, (resultCurrentTime / resultDurationSeconds) * 100)) : 0;
  const v3ModeEffective = STEP_DEFAULTS.v3_mode as TTSModeV3;
  const v3NeedsVoice = engine === 'cosyvoice3';
  const voiceReady = engine === 'indextts2' ? Boolean(selectedVoice) : (!v3NeedsVoice || Boolean(selectedVoice));

  const filteredVoices = useMemo(() => {
    const query = voiceSearch.trim().toLowerCase();
    return engineVoiceItems.filter(item => {
      if (!query) return true;
      return [item.name, item.referenceText, item.sourceAudioFilename].some(value =>
        String(value || '').toLowerCase().includes(query),
      );
    });
  }, [engineVoiceItems, voiceSearch]);

  const filteredEmotionItems = useMemo(() => {
    const query = emotionSearch.trim().toLowerCase();
    if (!query) return emotionItems;
    return emotionItems.filter(item =>
      [item.name, item.description, item.sourceAudioFilename].some(value =>
        String(value || '').toLowerCase().includes(query),
      ),
    );
  }, [emotionItems, emotionSearch]);

  const inlineEmotionItems = useMemo(() => {
    if (!selectedEmotionId) return emotionItems;
    return [...emotionItems].sort((left, right) => {
      if (left.id === selectedEmotionId) return -1;
      if (right.id === selectedEmotionId) return 1;
      return 0;
    });
  }, [emotionItems, selectedEmotionId]);

  useEffect(() => {
    let cancelled = false;
    const cleanups: Array<() => void> = [];

    engineVoiceItems.forEach(voice => {
      if (!voice.audioUrl || voiceDurationLabels[voice.id]) return;
      const audio = new Audio();
      const cleanup = () => {
        audio.removeEventListener('loadedmetadata', handleLoadedMetadata);
        audio.removeEventListener('error', cleanup);
        audio.src = '';
      };
      const handleLoadedMetadata = () => {
        if (!cancelled) {
          const label = formatVoiceDuration(audio.duration);
          if (label) {
            setVoiceDurationLabels(current => current[voice.id] ? current : { ...current, [voice.id]: label });
          }
        }
        cleanup();
      };
      audio.preload = 'metadata';
      audio.addEventListener('loadedmetadata', handleLoadedMetadata);
      audio.addEventListener('error', cleanup);
      audio.src = resolveVoiceLibraryAudioUrl(voice.audioUrl);
      cleanups.push(cleanup);
    });

    return () => {
      cancelled = true;
      cleanups.forEach(cleanup => cleanup());
    };
  }, [engineVoiceItems, voiceDurationLabels]);

  useEffect(() => {
    setResultDurationLabel(formatVoiceDuration(generatedDuration || 0));
    setResultDurationSeconds(generatedDuration || 0);
    setResultCurrentTime(0);
  }, [generatedDuration, generatedPreviewUrl]);

  useEffect(() => {
    const panel = emotionAudioPanelRef.current;
    if (!panel || emotionControlMode !== 'emotion_audio' || emotionItems.length === 0) return;

    const updateLimit = () => {
      const weightHeight = emotionWeightRef.current?.offsetHeight || 0;
      const availableHeight = Math.max(0, panel.clientHeight - weightHeight - INLINE_EMOTION_GAP);
      const rowCapacity = Math.max(
        1,
        Math.floor((availableHeight + INLINE_EMOTION_GAP) / (INLINE_EMOTION_CARD_HEIGHT + INLINE_EMOTION_GAP)),
      );
      const nextLimit = emotionItems.length > rowCapacity
        ? Math.max(1, Math.floor((availableHeight - INLINE_EMOTION_MORE_HEIGHT - INLINE_EMOTION_GAP) / (INLINE_EMOTION_CARD_HEIGHT + INLINE_EMOTION_GAP)))
        : rowCapacity;
      setInlineEmotionReferenceLimit(Math.max(1, Math.min(emotionItems.length, nextLimit)));
    };

    updateLimit();
    const frame = window.requestAnimationFrame(updateLimit);
    const timer = window.setTimeout(updateLimit, 120);
    if (typeof ResizeObserver === 'undefined') {
      return () => {
        window.cancelAnimationFrame(frame);
        window.clearTimeout(timer);
      };
    }
    const observer = new ResizeObserver(updateLimit);
    observer.observe(panel);
    if (emotionWeightRef.current) observer.observe(emotionWeightRef.current);
    return () => {
      window.cancelAnimationFrame(frame);
      window.clearTimeout(timer);
      observer.disconnect();
    };
  }, [emotionControlMode, emotionItems.length, selectedEmotion, engine]);

  const emotionVector = useMemo(
    () => EMOTION_FIELDS.map(field => Number(emotionParams[field.key] || 0)),
    [emotionParams],
  );
  const sourceLooksNonChinese = useMemo(() => isLikelyNonChineseText(sourceText), [sourceText]);
  const copyLineCount = useMemo(
    () => sourceText.trim() ? sourceText.split(/\r\n|\r|\n/).length : 0,
    [sourceText],
  );
  const copyCanExpand = sourceText.trim().length > COPY_PREVIEW_COLLAPSE_THRESHOLD || copyLineCount > 2;
  const copyPreviewExpanded = copyExpanded && copyCanExpand;

  useEffect(() => {
    if (!copyCanExpand && copyExpanded) {
      setCopyExpanded(false);
    }
  }, [copyCanExpand, copyExpanded]);

  const currentSignature = useMemo(() => JSON.stringify({
    sourceText: normalizeSourceSignatureText(sourceText),
    engine,
    selectedVoiceId,
    speakingSpeed,
    volume,
    emotionControlMode: engine === 'indextts2' ? emotionControlMode : '',
    emotionAlpha: engine === 'indextts2' && emotionControlMode !== 'same_as_voice' ? emotionAlpha : STEP_DEFAULTS.emotion_alpha,
    selectedEmotionId: engine === 'indextts2' && emotionControlMode === 'emotion_audio' ? selectedEmotionId : '',
    emotionVector: engine === 'indextts2' && emotionControlMode === 'emotion_params' ? emotionVector : [],
    selectedPromptText: STEP_DEFAULTS.prompt_text,
    v3Mode: engine === 'cosyvoice3' ? v3ModeEffective : '',
    v3Language: engine === 'cosyvoice3' ? v3Language : '',
    dialect: STEP_DEFAULTS.dialect,
    instructText: STEP_DEFAULTS.instruct_text,
  }), [emotionAlpha, emotionControlMode, emotionVector, engine, selectedEmotionId, selectedVoiceId, sourceText, speakingSpeed, v3Language, v3ModeEffective, volume]);

  const canGenerate = Boolean(projectName && sourceText.trim() && voiceReady && !generating);
  const canContinue = Boolean(!generating && generatedAudioPath);

  const invalidateGeneratedTts = useCallback(() => {
    if (resultAudioRef.current && !resultAudioRef.current.paused) {
      resultAudioRef.current.pause();
      resultAudioRef.current.currentTime = 0;
      setPlayingResult(false);
      setResultCurrentTime(0);
    }
    if (generatedAudioPath || projectAudioPath || generatedAt !== null || generatedSignature) {
      setGeneratedAudioPath('');
      setGeneratedAt(null);
      setGeneratedEngine('');
      setGeneratedDuration(null);
      setProjectAudioPath('');
      setGeneratedSignature('');
    }
  }, [generatedAt, generatedAudioPath, generatedSignature, projectAudioPath]);

  useEffect(() => {
    return () => {
      if (voiceAudioRef.current) {
        voiceAudioRef.current.pause();
        voiceAudioRef.current.currentTime = 0;
      }
      if (emotionAudioRef.current) {
        emotionAudioRef.current.pause();
        emotionAudioRef.current.currentTime = 0;
      }
      if (resultAudioRef.current) {
        resultAudioRef.current.pause();
        resultAudioRef.current.currentTime = 0;
      }
    };
  }, []);

  const buildPayload = useCallback((overrides?: Record<string, unknown>) => {
    const hasGeneratedResult = Boolean(generatedAudioPath);
    const hasDraftContent = Boolean(
      sourceText.trim() ||
      selectedVoiceId ||
      selectedEmotionId ||
      v3Language ||
      speakingSpeed !== STEP_DEFAULTS.speaking_speed ||
      volume !== STEP_DEFAULTS.volume ||
      emotionControlMode !== STEP_DEFAULTS.emotion_control_mode ||
      emotionAlpha !== STEP_DEFAULTS.emotion_alpha ||
      emotionVector.some(value => value !== 0),
    );

    return {
      completed: hasGeneratedResult,
      status: hasGeneratedResult ? 'completed' : hasDraftContent ? 'draft' : 'pending',
      engine,
      source_text: sourceText,
      voice_id: selectedVoiceId,
      voice_name: selectedVoice?.name || '',
      speaking_speed: speakingSpeed,
      volume,
      emotion_control_mode: emotionControlMode,
      emotion_alpha: emotionAlpha,
      emotion_reference_id: selectedEmotionId,
      emotion_vector: emotionVector,
      prompt_text: STEP_DEFAULTS.prompt_text,
      v3_mode: v3ModeEffective,
      v3_language: v3Language,
      instruct_text: STEP_DEFAULTS.instruct_text,
      dialect: STEP_DEFAULTS.dialect,
      generated_audio_url: hasGeneratedResult ? generatedAudioPath : '',
      generated_engine: hasGeneratedResult ? (generatedEngine || engine) : '',
      generated_duration: hasGeneratedResult ? generatedDuration : null,
      project_audio_path: hasGeneratedResult ? projectAudioPath : '',
      generated_at: hasGeneratedResult ? generatedAt : null,
      generated_signature: hasGeneratedResult ? generatedSignature : '',
      generated_stale: false,
      task_id: taskId || '',
      ...overrides,
    };
  }, [emotionAlpha, emotionControlMode, emotionVector, engine, generatedAt, generatedAudioPath, generatedDuration, generatedEngine, generatedSignature, projectAudioPath, selectedEmotionId, selectedVoice?.name, selectedVoiceId, sourceText, speakingSpeed, taskId, v3Language, v3ModeEffective, volume]);

  const serializedDraft = useMemo(() => JSON.stringify(buildPayload()), [buildPayload]);

  const flushDraft = useCallback(async () => {
    if (!projectName) return;
    if (restoringRef.current) throw new Error('配音设置正在恢复，请稍后重试');
    const payload = buildPayload();
    setSaveState('saving');
    try {
      await updateProjectStep(projectName, { step_key: STEP_KEY, updates: payload });
      baselineRef.current = JSON.stringify(payload);
      setSaveState('saved');
    } catch (error) {
      setSaveState('error');
      throw error;
    }
  }, [buildPayload, projectName]);

  useEffect(() => {
    registerActiveDraftFlush(flushDraft);
    return () => registerActiveDraftFlush(null);
  }, [flushDraft, registerActiveDraftFlush]);

  useEffect(() => {
    onBusyChange?.(generating, generating ? {
      title: '正在生成配音',
      detail: 'TTS 正在根据当前文案和音色生成配音，完成前请不要切换项目或修改关键参数。',
      message: taskMessage,
      nextMessage: taskNextMessage,
      progress: taskProgress,
      progressVisible: taskProgressVisible,
    } : undefined);
  }, [generating, onBusyChange, taskMessage, taskNextMessage, taskProgress, taskProgressVisible]);

  useEffect(() => {
    onTaskIdChange?.(generating ? taskId : null);
    return () => onTaskIdChange?.(null);
  }, [generating, onTaskIdChange, taskId]);

  useEffect(() => {
    onSaveStateChange?.(saveState);
    return () => onSaveStateChange?.('idle');
  }, [onSaveStateChange, saveState]);

  useEffect(() => {
    let cancelled = false;
    setAssetsLoading(true);
    Promise.all([
      listVoiceLibraryItems(),
      listEmotionReferenceItems().catch(() => [] as EmotionReferenceItem[]),
      getSupportedLanguages().catch(() => [] as TTSLanguageOption[]),
    ])
      .then(([voices, emotions, languages]) => {
        if (cancelled) return;
        setVoiceItems(voices);
        setEmotionItems(emotions);
        setV3LanguageOptions(languages);
      })
      .catch(error => {
        if (!cancelled) showError(error instanceof Error ? error.message : '加载 TTS 资源失败');
      })
      .finally(() => {
        if (!cancelled) setAssetsLoading(false);
      });
    return () => { cancelled = true; };
  }, [showError]);

  useEffect(() => {
    if (!projectName) {
      restoringRef.current = false;
      setProjectHydrated(true);
      setSourceText('');
      baselineRef.current = '';
      setTaskProgress(null);
      setTaskMessage('');
      setTaskNextMessage('');
      setTaskProgressVisible(false);
      return;
    }

    let cancelled = false;
    restoringRef.current = true;
    setProjectHydrated(false);
    setSaveState('idle');

    getProject(projectName)
      .then(project => {
        if (cancelled) return;
        const step1 = project.steps?.step1_copywriting as Record<string, unknown> | undefined;
        const step2 = project.steps?.[STEP_KEY] as Record<string, unknown> | undefined;
        const finalText = String(step1?.final_copy_text || step1?.rewrite_text || step1?.original_text || '');
        const savedSourceText = String(step2?.source_text || '');
        const sourceChanged = Boolean(
          normalizeSourceSignatureText(finalText)
          && normalizeSourceSignatureText(savedSourceText)
          && normalizeSourceSignatureText(finalText) !== normalizeSourceSignatureText(savedSourceText),
        );
        const nextSourceText = finalText || savedSourceText;
        const hasSavedEngine = typeof step2?.engine === 'string' && Boolean(String(step2.engine).trim());
        const shouldAutoSwitchToV3 = isLikelyNonChineseText(nextSourceText) && (!hasSavedEngine || sourceChanged);
        const nextEngine = shouldAutoSwitchToV3 ? 'cosyvoice3' : normalizeEngine(step2?.engine);
        const nextVolume = normalizeVolume(step2?.volume);
        const nextEmotionVector = normalizeEmotionVector(step2?.emotion_vector);
        const nextGeneratedAt = typeof step2?.generated_at === 'number' ? step2.generated_at : null;
        const nextGeneratedAudioPath = sourceChanged ? '' : String(step2?.generated_audio_url || '');
        const nextProjectAudioPath = sourceChanged ? '' : String(step2?.project_audio_path || '');
        const nextTaskId = sourceChanged ? '' : String(step2?.task_id || '');
        const nextGeneratedSignature = sourceChanged ? '' : String(step2?.generated_signature || '');
        const shouldNormalizeStaleResult = Boolean(
          nextGeneratedAudioPath
          && (step2?.status === 'stale' || step2?.generated_stale === true || step2?.completed !== true),
        );
        persistAfterRestoreRef.current = sourceChanged || shouldNormalizeStaleResult;

        setSourceText(nextSourceText);
        setAutoEngineNotice(shouldAutoSwitchToV3);
        hydratingEngineRef.current = nextEngine;
        onEngineChange(nextEngine);
        setSelectedVoiceId(String(step2?.voice_id ?? STEP_DEFAULTS.voice_id));
        setV3Language(String(step2?.v3_language ?? step2?.language ?? STEP_DEFAULTS.v3_language));
        setSpeakingSpeed(Number(step2?.speaking_speed ?? STEP_DEFAULTS.speaking_speed));
        setVolume(nextVolume);
        setEmotionControlMode(normalizeEmotionControlMode(step2?.emotion_control_mode));
        setEmotionAlpha(Number(step2?.emotion_alpha ?? STEP_DEFAULTS.emotion_alpha));
        setSelectedEmotionId(String(step2?.emotion_reference_id ?? STEP_DEFAULTS.emotion_reference_id));
        setEmotionParams(nextEmotionVector);
        setGeneratedAt(sourceChanged ? null : nextGeneratedAt);
        setGeneratedAudioPath(nextGeneratedAudioPath);
        setGeneratedEngine(sourceChanged ? '' : String(step2?.generated_engine || ''));
        setGeneratedDuration(sourceChanged ? null : parseDurationSeconds(step2?.generated_duration));
        setProjectAudioPath(nextProjectAudioPath);
        setGeneratedSignature(nextGeneratedAudioPath ? nextGeneratedSignature : '');
        setTaskId(nextTaskId || null);
        setGenerating(Boolean(nextTaskId));
        setTaskProgress(null);
        setTaskMessage(nextTaskId ? '正在恢复配音生成任务' : '');
        setTaskNextMessage(nextTaskId ? '查询任务阶段' : '');
        setTaskProgressVisible(false);
      })
      .catch(error => showError(error instanceof Error ? error.message : '加载项目 TTS 配置失败'))
      .finally(() => {
        if (!cancelled) {
          restoringRef.current = false;
          setProjectHydrated(true);
        }
      });

    return () => {
      cancelled = true;
    };
  }, [projectName]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    if (restoringRef.current || !projectHydrated) return;
    if (hydratingEngineRef.current === engine) {
      hydratingEngineRef.current = null;
      return;
    }
    hydratingEngineRef.current = null;
    if (generatedAudioPath) {
      invalidateGeneratedTts();
    }
  }, [engine, projectHydrated]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    if (assetsLoading || restoringRef.current || !projectHydrated) return;
    if (selectedVoiceId) {
      if (!engineVoiceItems.some(item => item.id === selectedVoiceId)) {
        setSelectedVoiceId(engineVoiceItems[0]?.id || '');
      }
      return;
    }
    if (engineVoiceItems.length > 0) {
      setSelectedVoiceId(engineVoiceItems[0].id);
    }
  }, [assetsLoading, engineVoiceItems, projectHydrated, selectedVoiceId]);

  useEffect(() => {
    if (assetsLoading || restoringRef.current || !projectHydrated) return;
    if (emotionControlMode !== 'emotion_audio') return;
    if (selectedEmotionId) {
      if (!emotionItems.some(item => item.id === selectedEmotionId)) {
        setSelectedEmotionId(emotionItems[0]?.id || '');
      }
      return;
    }
    if (emotionItems.length > 0) {
      setSelectedEmotionId(emotionItems[0].id);
    }
  }, [assetsLoading, emotionControlMode, emotionItems, projectHydrated, selectedEmotionId]);

  useEffect(() => {
    if (!projectName || restoringRef.current || generating) return;
    if (!baselineRef.current) {
      if (persistAfterRestoreRef.current) {
        baselineRef.current = '__restore_needs_save__';
        persistAfterRestoreRef.current = false;
      } else {
        baselineRef.current = serializedDraft;
        return;
      }
    }
    if (baselineRef.current === '__restore_needs_save__') {
      setSaveState('saving');
    } else if (baselineRef.current === serializedDraft) {
      if (saveState === 'saving') setSaveState('saved');
      baselineRef.current = serializedDraft;
      return;
    }

    setSaveState('saving');
    const timer = window.setTimeout(() => {
      void flushDraft().catch(() => undefined);
    }, SAVE_DEBOUNCE_MS);
    return () => window.clearTimeout(timer);
  }, [flushDraft, generating, projectName, saveState, serializedDraft]);

  useTaskPolling<TtsTaskResult>({
    taskId,
    enabled: Boolean(projectName),
    intervalMs: 1500,
    onTask: async (task) => {
        const nextProgress = typeof task.progress === 'number' ? task.progress : null;
        const nextMessage = String(task.message || '');
        const nextTaskMessage = String(task.next_message || '');
        const nextProgressVisible = Boolean(task.progress_visible);
        if (task.status === 'pending' || task.status === 'running') {
          setTaskProgress(nextProgress);
          setTaskMessage(nextMessage);
          setTaskNextMessage(nextTaskMessage);
          setTaskProgressVisible(nextProgressVisible);
          setGenerating(true);
          return;
        }

        if (task.status === 'completed' && task.result) {
          if (!projectName) return;
          const nextGeneratedAt = Date.now();
          const nextSignature = currentSignature;
          setTaskProgress(1);
          setTaskMessage(task.message || '配音生成完成');
          setTaskNextMessage('');
          setTaskProgressVisible(Boolean(task.progress_visible));
          setTaskId(null);
          setGenerating(false);
          setGeneratedAudioPath(task.result.audio_url);
          setGeneratedAt(nextGeneratedAt);
          setGeneratedEngine(task.result.engine || engine);
          setGeneratedDuration(parseDurationSeconds(task.result.duration));
          setProjectAudioPath(task.result.project_audio_path || '');
          setGeneratedSignature(nextSignature);

          const payload = buildPayload({
            completed: true,
            status: 'completed',
            task_id: '',
            generated_audio_url: task.result.audio_url,
            generated_at: nextGeneratedAt,
            generated_engine: task.result.engine || engine,
            generated_duration: parseDurationSeconds(task.result.duration),
            project_audio_path: task.result.project_audio_path || '',
            generated_signature: nextSignature,
            error_message: '',
          });
          await updateProjectStep(projectName, { step_key: STEP_KEY, updates: payload });
          baselineRef.current = JSON.stringify(payload);
          setSaveState('saved');
          showSuccess('配音生成完成，可以直接试听。');
          return;
        }

        if (task.status === 'failed') {
          if (!projectName) return;
          const message = friendlyTtsTaskError(task.error, task.error_code);
          setTaskProgress(null);
          setTaskMessage('');
          setTaskNextMessage('');
          setTaskProgressVisible(false);
          setTaskId(null);
          setGenerating(false);
          const payload = buildPayload({ completed: false, status: 'error', task_id: '', error_message: message });
          await updateProjectStep(projectName, { step_key: STEP_KEY, updates: payload }).catch(() => null);
          baselineRef.current = JSON.stringify(payload);
          setSaveState('error');
          showError(message);
        }
    },
    onNoticeablePollError: (error) => {
      showError(`配音任务状态查询失败，正在重试中${formatTaskPollErrorDetail(error)}`);
    },
  });

  async function handleGenerate() {
    if (!projectName) {
      showInfo('请先新建或选择项目。');
      return;
    }
    if (!sourceText.trim()) {
      showInfo('请先在创意文案里准备好要配音的文案。');
      return;
    }
    if (engine === 'indextts2' && (!selectedVoice || !selectedVoicePreviewUrl)) {
      showInfo('TTS方案一需要先选择一个音色。');
      return;
    }
    if (engine === 'cosyvoice3' && v3NeedsVoice && (!selectedVoice || !selectedVoicePreviewUrl)) {
      showInfo('当前全球语言模式需要先选择一个参考音色。');
      return;
    }
    if (engine === 'indextts2' && emotionControlMode === 'emotion_audio' && !selectedEmotionId) {
      showInfo('情感参考模式需要先选择一段情感音频。');
      return;
    }
    setGenerating(true);
    setTaskProgress(null);
    setTaskMessage('任务已提交');
    setTaskNextMessage('等待后端开始处理');
    setTaskProgressVisible(false);
    try {
      const task = engine === 'indextts2'
        ? await cloneVoiceV2FromLibrary({
          voice_id: selectedVoiceId,
          project_name: projectName,
          text: sourceText,
          speaking_speed: speakingSpeed,
          volume,
          emo_vector: emotionControlMode === 'emotion_params' ? emotionVector : undefined,
          emotion_reference_id: emotionControlMode === 'emotion_audio' ? selectedEmotionId : undefined,
          emo_alpha: emotionAlpha,
          low_vram: true,
        })
        : await cloneVoiceV3FromLibrary({
          voice_id: selectedVoiceId || undefined,
          project_name: projectName,
          text: sourceText,
          prompt_text: STEP_DEFAULTS.prompt_text,
          speed: speakingSpeed,
          volume,
          mode: v3ModeEffective,
          language: v3Language || undefined,
        });

      setTaskId(task.task_id);
      setGeneratedAudioPath('');
      setGeneratedAt(null);
      setGeneratedEngine('');
      setGeneratedDuration(null);
      setProjectAudioPath('');
      setGeneratedSignature(currentSignature);
      const payload = buildPayload({
        completed: false,
        status: 'processing',
        task_id: task.task_id,
        generated_audio_url: '',
        generated_at: null,
        generated_engine: '',
        generated_duration: null,
        project_audio_path: '',
        generated_signature: currentSignature,
        error_message: '',
      });
      await updateProjectStep(projectName, { step_key: STEP_KEY, updates: payload });
      baselineRef.current = JSON.stringify(payload);
      setSaveState('saved');
      showInfo('已提交配音生成任务，正在处理中。');
    } catch (error) {
      setGenerating(false);
      setTaskProgress(null);
      setTaskMessage('');
      setTaskNextMessage('');
      setTaskProgressVisible(false);
      setTaskId(null);
      showError(friendlyTtsTaskError(error));
    }
  }

  async function handleNext() {
    if (!projectName) return;
    if (generating) {
      showInfo('配音任务还在生成中，请稍候。');
      return;
    }
    if (!generatedAudioPath) {
      showInfo('请先生成配音。');
      return;
    }
    const payload = buildPayload({ completed: true, status: 'completed' });
    await updateProjectStep(projectName, { step_key: STEP_KEY, updates: payload });
    baselineRef.current = JSON.stringify(payload);
    setSaveState('saved');
    goToNextStep();
  }

  function pauseStep2Audios(except?: 'voice' | 'emotion' | 'result') {
    if (except !== 'voice' && voiceAudioRef.current && !voiceAudioRef.current.paused) {
      voiceAudioRef.current.pause();
      voiceAudioRef.current.currentTime = 0;
      setPlayingVoiceId(null);
    }
    if (except !== 'emotion' && emotionAudioRef.current && !emotionAudioRef.current.paused) {
      emotionAudioRef.current.pause();
      emotionAudioRef.current.currentTime = 0;
      setPlayingEmotionId(null);
    }
    if (except !== 'result' && resultAudioRef.current && !resultAudioRef.current.paused) {
      resultAudioRef.current.pause();
      resultAudioRef.current.currentTime = 0;
      setPlayingResult(false);
      setResultCurrentTime(0);
    }
  }

  async function toggleVoicePreview(voice?: VoiceLibraryItem | null) {
    const nextVoice = voice ?? selectedVoice;
    if (!nextVoice || !voiceAudioRef.current) return;
    const url = resolveVoiceLibraryAudioUrl(nextVoice.audioUrl);
    const audio = voiceAudioRef.current;
    if (playingVoiceId === nextVoice.id) {
      audio.pause();
      audio.currentTime = 0;
      setPlayingVoiceId(null);
      return;
    }
    pauseStep2Audios('voice');
    if (audio.src !== url) audio.src = url;
    audio.currentTime = 0;
    setPlayingVoiceId(nextVoice.id);
    await audio.play().catch(() => setPlayingVoiceId(null));
  }

  async function toggleEmotionPreview(emotion?: EmotionReferenceItem | null) {
    const nextEmotion = emotion ?? selectedEmotion;
    if (!nextEmotion || !emotionAudioRef.current) return;
    const url = resolveEmotionReferenceAudioUrl(nextEmotion.audioUrl);
    const audio = emotionAudioRef.current;
    if (playingEmotionId === nextEmotion.id) {
      audio.pause();
      audio.currentTime = 0;
      setPlayingEmotionId(null);
      return;
    }
    pauseStep2Audios('emotion');
    if (audio.src !== url) audio.src = url;
    audio.currentTime = 0;
    setPlayingEmotionId(nextEmotion.id);
    await audio.play().catch(() => setPlayingEmotionId(null));
  }

  async function toggleResultPreview() {
    const audio = resultAudioRef.current;
    if (!audio || !generatedPreviewUrl) return;
    if (playingResult) {
      audio.pause();
      audio.currentTime = 0;
      setPlayingResult(false);
      return;
    }
    pauseStep2Audios('result');
    if (audio.src !== generatedPreviewUrl) audio.src = generatedPreviewUrl;
    audio.currentTime = 0;
    setPlayingResult(true);
    await audio.play().catch(() => setPlayingResult(false));
  }

  function handleSeek(event: React.MouseEvent<HTMLDivElement>) {
    const rect = event.currentTarget.getBoundingClientRect();
    const clickX = event.clientX - rect.left;
    const percentage = clickX / rect.width;
    if (resultAudioRef.current && resultDurationSeconds > 0) {
      resultAudioRef.current.currentTime = percentage * resultDurationSeconds;
    }
  }

  async function openVoiceCenter(section: 'voice-library' | 'emotion-reference') {
    pauseStep2Audios();
    await flushDraft().catch(() => undefined);
    navigate(addWorkflowReturnTo(`/voices?section=${section}`, buildWorkflowReturnTo(projectName, 2)));
  }

  function openEmotionPicker() {
    setEmotionPickerDraftId(selectedEmotionId);
    setEmotionSearch('');
    setEmotionPickerOpen(true);
  }

  function closeEmotionPicker() {
    setEmotionPickerOpen(false);
    setEmotionSearch('');
  }

  function confirmEmotionPicker() {
    if (!emotionPickerDraftId) return;
    if (emotionPickerDraftId !== selectedEmotionId) {
      invalidateGeneratedTts();
    }
    setSelectedEmotionId(emotionPickerDraftId);
    closeEmotionPicker();
  }

  const generateButton = (
    <button
      type="button"
      onClick={() => void handleGenerate()}
      disabled={!canGenerate}
      className={`flex h-10 shrink-0 items-center justify-center gap-2 rounded-xl px-5 text-[13px] font-bold transition disabled:cursor-not-allowed disabled:translate-y-0 disabled:opacity-60 ${generatedPreviewUrl && !generating
        ? 'border border-violet-100 bg-violet-50 text-violet-700 hover:border-violet-200 hover:bg-violet-100'
        : 'bg-gradient-to-r from-violet-500 to-purple-500 text-white shadow-[0_10px_24px_rgba(139,92,246,0.30)] hover:-translate-y-0.5'
        }`}
    >
      {generating ? <Loader2 size={14} className="animate-spin" /> : generatedPreviewUrl ? <RotateCw size={14} /> : <Wand2 size={14} />}
      {generating ? '正在生成配音...' : generatedPreviewUrl ? '重新生成配音' : '生成配音'}
    </button>
  );

  return (
    <>
    <div className="flex min-h-0 flex-1 flex-col overflow-hidden">
      <audio
        ref={voiceAudioRef}
        className="hidden"
        preload="none"
        onEnded={() => setPlayingVoiceId(null)}
        onPause={(event) => {
          if (event.currentTarget.currentTime === 0 || event.currentTarget.ended) setPlayingVoiceId(null);
        }}
      />
      <audio
        ref={emotionAudioRef}
        className="hidden"
        preload="none"
        onEnded={() => setPlayingEmotionId(null)}
        onPause={(event) => {
          if (event.currentTarget.currentTime === 0 || event.currentTarget.ended) setPlayingEmotionId(null);
        }}
      />
      <audio
        ref={resultAudioRef}
        className="hidden"
        src={generatedPreviewUrl || undefined}
        preload="metadata"
        onLoadedMetadata={(event) => {
          setResultDurationSeconds(event.currentTarget.duration || 0);
          setResultDurationLabel(formatVoiceDuration(event.currentTarget.duration));
        }}
        onTimeUpdate={(event) => setResultCurrentTime(event.currentTarget.currentTime || 0)}
        onEnded={() => {
          setPlayingResult(false);
          setResultCurrentTime(0);
        }}
        onPause={(event) => {
          if (event.currentTarget.currentTime === 0 || event.currentTarget.ended) setPlayingResult(false);
        }}
      />
      {emotionPickerOpen && (
        <EmotionReferencePickerModal
          items={filteredEmotionItems}
          totalCount={emotionItems.length}
          search={emotionSearch}
          selectedId={emotionPickerDraftId}
          playingId={playingEmotionId}
          onSearchChange={setEmotionSearch}
          onSelect={setEmotionPickerDraftId}
          onPreview={(item) => void toggleEmotionPreview(item)}
          onAdd={() => openVoiceCenter('emotion-reference')}
          onClose={closeEmotionPicker}
          onConfirm={confirmEmotionPicker}
        />
      )}

      <div className="grid min-h-0 flex-1 grid-cols-[minmax(0,1.25fr)_minmax(340px,0.9fr)] gap-4 px-7 py-4">
        <div className="flex min-h-0 flex-col gap-3">
          <section className="shrink-0 rounded-2xl border border-slate-200 bg-slate-50/50 px-4 py-3">
            <div className="flex items-center justify-between gap-3">
              <span className="flex min-w-0 items-center gap-2 text-[13px] font-bold text-slate-700">
                <FileAudio size={13} className="text-violet-500" />
                配音文案 · 来自创意文案
                <button
                  type="button"
                  onClick={() => setPolyphoneHelpOpen(true)}
                  className="rounded-md border border-violet-100 bg-violet-50 px-2 py-0.5 text-[10px] font-bold text-violet-600 transition hover:border-violet-200 hover:bg-violet-100"
                >
                  多音字用法
                </button>
              </span>
              <span className="flex shrink-0 items-center gap-2">
                <span className="rounded-md border border-slate-200 bg-white px-2 py-0.5 text-[11px] font-bold text-slate-500">
                  {sourceText.length} 字
                </span>
                {copyCanExpand ? (
                  <button
                    type="button"
                    onClick={() => setCopyExpanded(value => !value)}
                    className="inline-flex items-center gap-0.5 text-[11px] font-bold text-slate-400 transition hover:text-violet-600"
                  >
                    <ChevronDown size={11} className={`transition ${copyPreviewExpanded ? 'rotate-180' : ''}`} />
                    {copyPreviewExpanded ? '收起' : '展开'}
                  </button>
                ) : null}
              </span>
            </div>
            <div
              className={`custom-scrollbar mt-1.5 whitespace-pre-wrap text-[12px] leading-5 text-slate-500 ${copyPreviewExpanded ? 'max-h-32 overflow-y-auto' : 'line-clamp-2'
                }`}
            >
              {sourceText || '请先完成第 1 步创意文案。'}
            </div>
          </section>

          <section className="flex min-h-0 flex-1 flex-col overflow-hidden rounded-2xl border border-slate-200 bg-white">
            <div className="flex shrink-0 items-center justify-between gap-2 border-b border-slate-100 px-4 py-2.5">
              <span className="text-[13px] font-bold text-slate-700">
                选择音色
                <span className={`ml-1 text-[11px] font-medium ${selectedVoice ? 'text-slate-400' : 'text-violet-500'}`}>
                  {selectedVoice
                    ? `当前引擎可用 ${engineVoiceItems.length}`
                    : engine === 'cosyvoice3' ? '先选一个参考音色' : '先选一个出镜音色'}
                </span>
              </span>
              <div className="flex items-center gap-2">
                <div className="relative">
                  <Search size={11} className="pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2 text-slate-300" />
                  <input
                    value={voiceSearch}
                    onChange={event => setVoiceSearch(event.target.value)}
                    placeholder="搜索音色"
                    className="h-8 w-32 rounded-lg border border-slate-200 bg-slate-50/70 pl-7 pr-2 text-[12px] text-slate-700 outline-none focus:border-violet-300"
                  />
                </div>
                <button
                  type="button"
                  onClick={() => openVoiceCenter('voice-library')}
                  className="flex h-8 items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 text-[12px] font-bold text-slate-600 transition hover:border-violet-200 hover:bg-violet-50/40 hover:text-violet-700"
                >
                  <Plus size={12} className="text-violet-500" /> 添加音色
                </button>
              </div>
            </div>
            <div className="custom-scrollbar min-h-0 flex-1 overflow-y-auto p-3">
              {assetsLoading ? (
                <LoadingBlock text="正在加载音色库..." />
              ) : filteredVoices.length || engine === 'cosyvoice3' ? (
                <div className="grid grid-cols-2 gap-2.5">
                  {filteredVoices.map(voice => (
                    <VoiceCard
                      key={voice.id}
                      voice={voice}
                      active={voice.id === selectedVoiceId}
                      playing={playingVoiceId === voice.id}
                      disabled={generating}
                      durationLabel={voiceDurationLabels[voice.id] || ''}
                      onSelect={() => {
                        if (voice.id !== selectedVoiceId) {
                          invalidateGeneratedTts();
                        }
                        setSelectedVoiceId(voice.id);
                      }}
                      onPreview={() => void toggleVoicePreview(voice)}
                    />
                  ))}
                </div>
              ) : (
                <EmptyBlock
                  title="当前引擎还没有可用音色"
                  subtitle="去声音中心添加参考音色，再回来生成配音"
                  action="去添加音色"
                  onAction={() => openVoiceCenter('voice-library')}
                />
              )}
            </div>
          </section>
        </div>

        <aside className="flex min-h-0 flex-col gap-3">
          <section className="custom-scrollbar flex min-h-0 flex-1 flex-col overflow-y-auto rounded-2xl border border-slate-200 bg-white px-4 py-3">
            {engine === 'indextts2' ? (
              <div className="flex min-h-0 flex-1 flex-col">
                <div className="mb-2.5 shrink-0 text-[13px] font-bold text-slate-700">情感控制</div>
                <div className="inline-flex shrink-0 items-center gap-0.5 rounded-lg bg-slate-100 p-0.5">
                  {EMOTION_CONTROL_OPTIONS.map(option => (
                    <button
                      key={option.value}
                      type="button"
                      disabled={generating}
                      onClick={() => {
                        if (option.value !== emotionControlMode) {
                          invalidateGeneratedTts();
                        }
                        setEmotionControlMode(option.value);
                      }}
                      className={`rounded-md px-3 py-1.5 text-[12px] font-bold transition disabled:cursor-not-allowed disabled:opacity-60 ${emotionControlMode === option.value ? 'bg-white text-violet-700 shadow-sm' : 'text-slate-500 hover:text-violet-700'
                        }`}
                    >
                      {option.label}
                    </button>
                  ))}
                </div>
                {emotionControlMode === 'same_as_voice' && (
                  <div className="mt-3 flex min-h-0 flex-1 items-center justify-center rounded-xl border border-dashed border-slate-200 bg-slate-50/40 px-4 text-center">
                    <p className="text-[12px] leading-5 text-slate-400">直接使用所选音色本身的情感表达，<br />无需额外配置。</p>
                  </div>
                )}
                {emotionControlMode === 'emotion_audio' && (
                  <div ref={emotionAudioPanelRef} className="mt-3 flex min-h-0 flex-1 flex-col gap-3">
                    {emotionItems.length > 0 ? (
                      <div className="min-h-0 space-y-2 overflow-hidden">
                        {inlineEmotionItems.slice(0, inlineEmotionReferenceLimit).map(emotion => (
                          <EmotionReferenceInlineCard
                            key={emotion.id}
                            emotion={emotion}
                            active={emotion.id === selectedEmotionId}
                            playing={playingEmotionId === emotion.id}
                            onSelect={() => {
                              if (emotion.id !== selectedEmotionId) {
                                invalidateGeneratedTts();
                              }
                              setSelectedEmotionId(emotion.id);
                            }}
                            onPreview={() => void toggleEmotionPreview(emotion)}
                          />
                        ))}
                        {inlineEmotionItems.length > inlineEmotionReferenceLimit && (
                          <div className="flex justify-center pt-0.5">
                            <button
                              type="button"
                              onClick={openEmotionPicker}
                              className="inline-flex h-7 items-center justify-center gap-1.5 rounded-full border border-violet-100 bg-white px-3.5 text-[11px] font-bold text-violet-600 shadow-sm transition hover:border-violet-200 hover:bg-violet-50 hover:shadow"
                            >
                              <Plus size={11} /> 更多情感参考
                            </button>
                          </div>
                        )}
                      </div>
                    ) : (
                      <div className="flex flex-col items-center justify-center rounded-xl border border-dashed border-slate-200 bg-slate-50/40 px-4 py-5 text-center">
                        <Smile size={20} className="mb-1.5 text-slate-300" />
                        <div className="text-[12px] font-bold text-slate-500">还没选情感参考</div>
                        <button
                          type="button"
                          onClick={openEmotionPicker}
                          className="mt-2 inline-flex h-8 items-center gap-1.5 rounded-lg bg-gradient-to-r from-violet-500 to-purple-500 px-3 text-[11px] font-bold text-white shadow-[0_10px_24px_rgba(139,92,246,0.30)]"
                        >
                          <Plus size={11} /> 选择情感参考
                        </button>
                      </div>
                    )}
                    <div ref={emotionWeightRef} className={`mt-auto shrink-0 ${STEP2_SLIDER_DENSITY_CLASS}`}>
                      <RangeSliderField
                        label="情感权重"
                        value={emotionAlpha}
                        min={0}
                        max={1}
                        step={0.05}
                        defaultValue={STEP_DEFAULTS.emotion_alpha}
                        disabled={generating}
                        onChange={(val) => {
                          if (val !== emotionAlpha) invalidateGeneratedTts();
                          setEmotionAlpha(val);
                        }}
                        formatValue={(value) => value.toFixed(2)}
                        accentClassName="accent-violet-500"
                        valueClassName="text-violet-600"
                        inputClassName="bg-violet-100 h-1 rounded-lg"
                        showFilledTrack
                        trackFillColor="#8b5cf6"
                      />
                    </div>
                  </div>
                )}
                {emotionControlMode === 'emotion_params' && (
                  <div className="mt-3 space-y-3">
                    <div className="flex flex-wrap gap-1.5">
                      {EMOTION_PRESETS.map(preset => {
                        const presetActive = EMOTION_FIELDS.every(field => preset.values[field.key] === emotionParams[field.key]);
                        return (
                          <button
                            key={preset.key}
                            type="button"
                            disabled={generating}
                            onClick={() => {
                              if (!presetActive) invalidateGeneratedTts();
                              setEmotionParams({ ...preset.values });
                            }}
                            className={`rounded-lg px-2.5 py-1 text-[11px] font-bold transition disabled:cursor-not-allowed disabled:opacity-60 ${presetActive ? 'bg-violet-100 text-violet-700' : 'border border-slate-200 bg-white text-slate-600 hover:border-violet-300 hover:text-violet-700'
                              }`}
                          >
                            {preset.label}
                          </button>
                        );
                      })}
                    </div>
                    <div className={`grid grid-cols-2 gap-x-4 gap-y-2.5 ${STEP2_SLIDER_DENSITY_CLASS}`}>
                      {EMOTION_FIELDS.map((field, index) => (
                        <RangeSliderField
                          key={field.key}
                          label={field.label}
                          value={emotionParams[field.key]}
                          min={0}
                          max={1}
                          step={0.01}
                          defaultValue={Number(STEP_DEFAULTS.emotion_vector[index] ?? 0)}
                          disabled={generating}
                          onChange={(value) => {
                            if (value !== emotionParams[field.key]) invalidateGeneratedTts();
                            setEmotionParams(current => ({ ...current, [field.key]: value }));
                          }}
                          formatValue={(value) => value.toFixed(2)}
                          accentClassName="accent-violet-500"
                          valueClassName="text-violet-600"
                          inputClassName="bg-violet-100 h-1 rounded-lg"
                          showFilledTrack
                          trackFillColor="#8b5cf6"
                        />
                      ))}
                    </div>
                    <div className={STEP2_SLIDER_DENSITY_CLASS}>
                      <RangeSliderField
                        label="情感权重"
                        value={emotionAlpha}
                        min={0}
                        max={1}
                        step={0.05}
                        defaultValue={STEP_DEFAULTS.emotion_alpha}
                        disabled={generating}
                        onChange={(val) => {
                          if (val !== emotionAlpha) invalidateGeneratedTts();
                          setEmotionAlpha(val);
                        }}
                        formatValue={(value) => value.toFixed(2)}
                        accentClassName="accent-violet-500"
                        valueClassName="text-violet-600"
                        inputClassName="bg-violet-100 h-1 rounded-lg"
                        showFilledTrack
                        trackFillColor="#8b5cf6"
                      />
                    </div>
                  </div>
                )}
              </div>
            ) : (
              <div className="flex min-h-0 flex-1 flex-col gap-3">
                <div className="shrink-0 text-[13px] font-bold text-slate-700">生成方式</div>
                <div className="rounded-lg border border-violet-300 bg-white px-3 py-2 text-violet-700">
                  <div className="flex items-center gap-2.5">
                    <span className="h-2.5 w-2.5 rounded-full border border-violet-500 bg-violet-500" />
                    <span className="min-w-0 flex-1">
                      <span className="text-[12px] font-bold text-slate-700">参考克隆</span>
                      <span className="ml-1.5 text-[10px] text-slate-400">跟随参考音色</span>
                    </span>
                  </div>
                </div>
                <div className="rounded-xl border border-dashed border-slate-200 bg-slate-50/40 px-3 py-3">
                  <div className="mb-2 flex items-start gap-1.5 text-[11px] leading-4 text-slate-500">
                    <Info size={12} className="mt-0.5 shrink-0 text-violet-400" />
                    <span>{V3_REFERENCE_CLONE_HINT}</span>
                  </div>
                  <div className="mb-3">
                    <OmniVoiceLanguagePicker
                      value={v3Language}
                      languages={v3LanguageOptions}
                      disabled={generating}
                      accent="violet"
                      compact
                      onChange={(val) => {
                        if (val !== v3Language) invalidateGeneratedTts();
                        setV3Language(val);
                      }}
                    />
                  </div>
                </div>
              </div>
            )}
          </section>

          {autoEngineNotice && sourceLooksNonChinese && engine === 'cosyvoice3' && (
            <div className="flex items-start gap-2.5 rounded-xl border border-violet-200 bg-violet-50/60 px-4 py-3">
              <Info size={14} className="mt-0.5 shrink-0 text-violet-500" />
              <div className="min-w-0 flex-1">
                <div className="text-[12px] font-bold text-violet-700">已自动切换到TTS方案二 · 全球语言</div>
                <div className="mt-0.5 text-[11px] leading-4 text-slate-500">
                  检测到最终文案为非中文，已切到支持多语言的引擎。需要时仍可在顶部手动切回。
                </div>
              </div>
              <button
                type="button"
                onClick={() => setAutoEngineNotice(false)}
                className="shrink-0 rounded-md p-0.5 text-slate-300 transition hover:bg-white/70 hover:text-slate-500"
                aria-label="关闭自动切换提示"
              >
                <X size={12} />
              </button>
            </div>
          )}

          <section className="shrink-0 rounded-2xl border border-slate-200 bg-white px-4 py-2">
            <div className="mb-1 text-[12px] font-bold text-slate-700">音频调节</div>
            <div className={`grid grid-cols-2 gap-4 ${STEP2_SLIDER_DENSITY_CLASS}`}>
              <RangeSliderField
                label="语速"
                value={speakingSpeed}
                min={0.1}
                max={2}
                step={0.1}
                defaultValue={STEP_DEFAULTS.speaking_speed}
                disabled={generating}
                onChange={(val) => {
                  if (val !== speakingSpeed) invalidateGeneratedTts();
                  setSpeakingSpeed(val);
                }}
                formatValue={(value) => `${value.toFixed(1)}x`}
                accentClassName="accent-violet-500"
                valueClassName="text-violet-600"
                inputClassName="bg-slate-200 h-1 rounded-lg"
                showFilledTrack
                trackFillColor="#8b5cf6"
              />
              <RangeSliderField
                label="音量"
                value={volume}
                min={0}
                max={5}
                step={0.1}
                defaultValue={STEP_DEFAULTS.volume}
                disabled={generating}
                onChange={(val) => {
                  if (val !== volume) invalidateGeneratedTts();
                  setVolume(val);
                }}
                formatValue={(value) => `${Math.round(value * 100)}%`}
                accentClassName="accent-violet-500"
                valueClassName="text-violet-600"
                inputClassName="bg-slate-200 h-1 rounded-lg"
                showFilledTrack
                trackFillColor="#8b5cf6"
              />
            </div>
          </section>
        </aside>
      </div>

      <div className="shrink-0 border-t border-slate-200/70 bg-white px-7 py-3.5">
        {generatedPreviewUrl ? (
          <div className="flex items-center gap-4">
            <Volume2 size={16} className="shrink-0 text-violet-500" />
            <div className="flex min-w-0 flex-[0_1_330px] items-center gap-2">
              <span className="shrink-0 text-sm font-bold text-slate-800">最终配音</span>
              <span className="relative h-3 w-3 shrink-0 rounded-full bg-emerald-500">
                <Check size={8} strokeWidth={3} className="absolute left-1/2 top-1/2 -translate-x-1/2 -translate-y-1/2 text-white" />
              </span>
              <span className="truncate text-[12px] font-medium text-slate-400">
                {selectedPlan.title} · {selectedVoice?.name || '已选音色'}{generatedDurationLabel ? ` · ${generatedDurationLabel}` : ''}
              </span>
            </div>
            <div className="flex h-10 min-w-[360px] max-w-[520px] flex-1 items-center gap-3 rounded-2xl border border-violet-100/70 bg-slate-50/35 px-3 shadow-[0_8px_32px_rgba(15,23,42,0.03)] backdrop-blur-md">
              <button
                type="button"
                onClick={() => void toggleResultPreview()}
                className="flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-gradient-to-r from-violet-500 to-purple-600 text-white shadow-md shadow-violet-500/25 transition-all duration-300 hover:scale-105 hover:from-violet-600 hover:to-purple-700 active:scale-95"
                aria-label={playingResult ? '停止试听' : '试听配音'}
              >
                {playingResult ? <Pause size={12} strokeWidth={2.5} /> : <Play size={11} className="ml-0.5" strokeWidth={2.5} />}
              </button>
              <div
                onClick={handleSeek}
                className="flex h-6 flex-1 min-w-0 cursor-pointer select-none items-center gap-[3px] py-1"
                title="点击调整播放进度"
              >
                {WAVEFORM_HEIGHTS.map((heightPercent, idx) => {
                  const barProgress = (idx / WAVEFORM_HEIGHTS.length) * 100;
                  const isActive = barProgress <= resultProgressPercent;
                  return (
                    <div
                      key={idx}
                      className="w-[3px] rounded-full transition-all duration-300"
                      style={{
                        height: `${heightPercent}%`,
                        backgroundColor: isActive
                          ? '#8b5cf6'
                          : '#e2e8f0'
                      }}
                    />
                  );
                })}
              </div>
              <span className="shrink-0 text-[11px] font-extrabold tabular-nums text-slate-400 select-none">
                {resultCurrentLabel} / {generatedDurationLabel || '--:--'}
              </span>
              <a
                href={generatedPreviewUrl}
                download
                className="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg text-slate-400 hover:bg-slate-100 hover:text-slate-600 transition"
                title="下载"
              >
                <Download size={13} />
              </a>
            </div>
            <div className="flex-1" />
            {generateButton}
            <button
              type="button"
              onClick={() => void handleNext()}
              disabled={!canContinue}
              className={`flex h-10 shrink-0 items-center gap-2 rounded-xl px-5 text-[13px] font-bold transition ${canContinue
                ? 'bg-gradient-to-r from-violet-500 to-purple-500 text-white shadow-[0_10px_24px_rgba(139,92,246,0.30)] hover:-translate-y-0.5'
                : 'cursor-not-allowed bg-slate-100 text-slate-400'
                }`}
            >
              下一步：生成口播 <ArrowRight size={14} />
            </button>
          </div>
        ) : (
          <div className="flex items-center gap-4">
            <span className="flex h-8 w-8 shrink-0 items-center justify-center text-slate-300">
              {generating ? <Loader2 size={16} className="animate-spin" /> : <Volume2 size={16} />}
            </span>
            <div className="flex min-w-0 items-baseline gap-2">
              <span className="shrink-0 text-sm font-bold text-slate-400">
                {generating ? '正在生成配音...' : '最终配音 · 待生成'}
              </span>
            </div>
            <div className="flex-1" />
            {generateButton}
            <button
              type="button"
              onClick={() => void handleNext()}
              disabled={!canContinue}
              className="flex h-10 shrink-0 cursor-not-allowed items-center gap-2 rounded-xl bg-slate-100 px-5 text-[13px] font-bold text-slate-400"
            >
              下一步：生成口播 <ArrowRight size={14} />
            </button>
          </div>
        )}
      </div>
    </div>
    <PolyphoneHelpModal open={polyphoneHelpOpen} onClose={() => setPolyphoneHelpOpen(false)} />
    </>
  );
}

function VoiceCard({
  voice,
  active,
  playing,
  disabled,
  durationLabel,
  onSelect,
  onPreview,
}: {
  voice: VoiceLibraryItem;
  active: boolean;
  playing: boolean;
  disabled: boolean;
  durationLabel: string;
  onSelect: () => void;
  onPreview: () => void;
}) {
  const activeClass = 'border-violet-400 bg-violet-50 shadow-[0_6px_18px_rgba(168,85,247,0.10)]';
  const idleClass = 'border-slate-200 bg-white hover:border-violet-300';
  const iconClass = playing
    ? 'bg-violet-100 text-violet-600'
    : active
      ? 'bg-violet-100 text-violet-600'
      : 'bg-slate-100 text-slate-500';
  const titleClass = active
    ? 'text-violet-700'
    : 'text-slate-800';
  const subtitle = voice.referenceText || voice.sourceAudioFilename || '参考音色';

  return (
    <button
      type="button"
      onClick={onSelect}
      disabled={disabled}
      className={`rounded-xl border p-3 text-left transition disabled:cursor-not-allowed disabled:opacity-60 ${active ? activeClass : idleClass}`}
    >
      <div className="flex items-center gap-2.5">
        <span
          role="button"
          tabIndex={disabled ? -1 : 0}
          onClick={(event) => {
            event.stopPropagation();
            if (disabled) return;
            onPreview();
          }}
          onKeyDown={(event) => {
            if (event.key !== 'Enter' && event.key !== ' ') return;
            event.preventDefault();
            event.stopPropagation();
            if (disabled) return;
            onPreview();
          }}
          className={`flex h-9 w-9 shrink-0 items-center justify-center rounded-full transition ${iconClass}`}
          aria-label={playing ? '暂停试听' : '试听音色'}
        >
          {playing ? <Pause size={12} /> : <Play size={12} />}
        </span>
        <div className="min-w-0 flex-1">
          <div className={`truncate text-[13px] font-bold ${titleClass}`}>{voice.name}</div>
          <div className="flex min-w-0 items-center gap-2 text-[11px] text-slate-500">
            <span className="min-w-0 flex-1 truncate">{subtitle}</span>
            {durationLabel ? (
              <span className="shrink-0 font-medium tabular-nums text-slate-400" title={`音频时长 ${durationLabel}`}>
                {durationLabel}
              </span>
            ) : null}
          </div>
        </div>
        {active && <Check size={15} className="shrink-0 text-violet-500" />}
      </div>
    </button>
  );
}

function EmotionReferenceInlineCard({
  emotion,
  active,
  playing,
  onSelect,
  onPreview,
}: {
  emotion: EmotionReferenceItem;
  active: boolean;
  playing: boolean;
  onSelect: () => void;
  onPreview: () => void;
}) {
  return (
    <button
      type="button"
      onClick={onSelect}
      className={`flex w-full items-center gap-2.5 rounded-xl border px-3 py-2.5 text-left transition ${active ? 'border-violet-300 bg-violet-50/70 shadow-[0_6px_18px_rgba(168,85,247,0.10)]' : 'border-slate-200 bg-white hover:border-violet-300 hover:bg-violet-50/30'
        }`}
    >
      <span
        role="button"
        tabIndex={0}
        onClick={(event) => {
          event.stopPropagation();
          onPreview();
        }}
        onKeyDown={(event) => {
          if (event.key !== 'Enter' && event.key !== ' ') return;
          event.preventDefault();
          event.stopPropagation();
          onPreview();
        }}
        className={`flex h-9 w-9 shrink-0 items-center justify-center rounded-full ${playing ? 'bg-violet-500 text-white' : active ? 'bg-violet-100 text-violet-600' : 'bg-slate-100 text-slate-500'}`}
        aria-label={playing ? '停止试听' : '试听情感参考'}
      >
        {playing ? <StopCircle size={15} /> : <Play size={13} />}
      </span>
      <span className="min-w-0 flex-1">
        <span className={`block truncate text-[13px] font-bold ${active ? 'text-violet-700' : 'text-slate-800'}`}>{emotion.name}</span>
        <span className="block truncate text-[11px] text-slate-500">{emotion.description || emotion.sourceAudioFilename || '情感参考音频'}</span>
      </span>
      {active ? <Check size={15} className="shrink-0 text-violet-500" /> : <span className="shrink-0 text-[11px] font-bold text-violet-500">选择</span>}
    </button>
  );
}

function EmotionReferencePickerModal({
  items,
  totalCount,
  search,
  selectedId,
  playingId,
  onSearchChange,
  onSelect,
  onPreview,
  onAdd,
  onClose,
  onConfirm,
}: {
  items: EmotionReferenceItem[];
  totalCount: number;
  search: string;
  selectedId: string;
  playingId: string | null;
  onSearchChange: (value: string) => void;
  onSelect: (id: string) => void;
  onPreview: (item: EmotionReferenceItem) => void;
  onAdd: () => void;
  onClose: () => void;
  onConfirm: () => void;
}) {
  return (
    <ModalPortal>
      <div className="fixed inset-0 z-[96] flex items-center justify-center bg-slate-950/35 px-4 backdrop-blur-sm">
        <div className="flex max-h-[82vh] w-full max-w-[760px] flex-col overflow-hidden rounded-2xl bg-white shadow-[0_30px_80px_rgba(15,23,42,0.25)]">
          <div className="flex items-center justify-between border-b border-slate-100 px-6 py-4">
            <div className="flex min-w-0 items-center gap-2">
              <Heart size={18} className="shrink-0 text-violet-500" />
              <h3 className="text-lg font-black text-slate-900">选择情感参考</h3>
              <span className="ml-2 shrink-0 text-xs text-slate-400">库内 {totalCount} 个</span>
            </div>
            <button
              type="button"
              onClick={onClose}
              className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full text-slate-400 transition hover:bg-slate-100 hover:text-slate-700"
              aria-label="关闭"
            >
              <X size={18} />
            </button>
          </div>

          <div className="flex items-center gap-2 border-b border-slate-100 px-6 py-3">
            <div className="relative flex-1">
              <Search size={12} className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-slate-300" />
              <input
                value={search}
                onChange={(event) => onSearchChange(event.target.value)}
                placeholder="搜索情感名称或说明"
                className="h-9 w-full rounded-lg border border-slate-200 bg-slate-50/70 pl-9 pr-3 text-[13px] text-slate-700 outline-none transition focus:border-violet-300"
              />
            </div>
            <button
              type="button"
              onClick={onAdd}
              className="flex h-9 shrink-0 items-center gap-1.5 rounded-lg bg-gradient-to-r from-violet-500 to-purple-500 px-4 text-[12px] font-bold text-white shadow-[0_10px_24px_rgba(139,92,246,0.30)]"
            >
              <Plus size={11} /> 新增情感参考
            </button>
          </div>

          <div className="custom-scrollbar max-h-[340px] space-y-2.5 overflow-y-auto px-6 py-4">
            {totalCount === 0 ? (
              <div className="flex min-h-[190px] flex-col items-center justify-center rounded-2xl border border-dashed border-amber-200 bg-amber-50/50 px-5 text-center">
                <Smile size={22} className="mb-2 text-amber-400" />
                <p className="text-sm font-bold text-amber-700">情感库里还没有可选的情感参考音频</p>
                <button
                  type="button"
                  onClick={onAdd}
                  className="mt-4 inline-flex items-center gap-2 rounded-xl border border-amber-300 bg-white px-4 py-2 text-sm font-bold text-amber-700 transition hover:border-amber-400 hover:bg-amber-50"
                >
                  <Plus size={11} /> 去声音中心添加情感参考
                </button>
              </div>
            ) : items.length === 0 ? (
              <div className="flex min-h-[190px] items-center justify-center rounded-2xl border border-dashed border-slate-200 bg-slate-50/50 px-5 text-center text-sm font-bold text-slate-500">
                没有匹配的情感参考
              </div>
            ) : (
              items.map(item => {
                const active = item.id === selectedId;
                const playing = item.id === playingId;
                return (
                  <button
                    key={item.id}
                    type="button"
                    onClick={() => onSelect(item.id)}
                    className={`flex w-full items-center gap-3 rounded-xl border p-3.5 text-left transition ${active ? 'border-violet-400 bg-violet-50' : 'border-slate-200 bg-white hover:border-violet-300'
                      }`}
                  >
                    <span
                      role="button"
                      tabIndex={0}
                      onClick={(event) => {
                        event.stopPropagation();
                        onPreview(item);
                      }}
                      onKeyDown={(event) => {
                        if (event.key !== 'Enter' && event.key !== ' ') return;
                        event.preventDefault();
                        event.stopPropagation();
                        onPreview(item);
                      }}
                      className={`flex h-10 w-10 shrink-0 items-center justify-center rounded-full ${active || playing ? 'bg-violet-100 text-violet-600' : 'bg-slate-100 text-slate-500'
                        }`}
                      aria-label={playing ? '停止试听' : '试听情感参考'}
                    >
                      {playing ? <StopCircle size={15} /> : <Play size={13} />}
                    </span>
                    <div className="min-w-0 flex-1">
                      <div className={`truncate text-[13px] font-bold ${active ? 'text-violet-700' : 'text-slate-800'}`}>{item.name}</div>
                      <div className="truncate text-[11px] text-slate-500">{item.description || item.sourceAudioFilename || '情感参考音频'}</div>
                    </div>
                    {active ? <Check size={16} className="shrink-0 text-violet-500" /> : null}
                  </button>
                );
              })
            )}
          </div>

          <div className="flex items-center justify-end gap-2 border-t border-slate-100 px-6 py-4">
            <button
              type="button"
              onClick={onClose}
              className="rounded-lg border border-slate-200 px-4 py-2 text-sm font-bold text-slate-600 transition hover:bg-slate-50"
            >
              取消
            </button>
            <button
              type="button"
              onClick={onConfirm}
              disabled={!selectedId}
              className={`rounded-lg px-5 py-2 text-sm font-bold transition ${selectedId
                ? 'bg-gradient-to-r from-violet-500 to-purple-500 text-white shadow-[0_10px_24px_rgba(139,92,246,0.30)] hover:-translate-y-0.5'
                : 'cursor-not-allowed bg-slate-100 text-slate-400'
                }`}
            >
              使用该情感
            </button>
          </div>
        </div>
      </div>
    </ModalPortal>
  );
}

function LoadingBlock({ text }: { text: string }) {
  return (
    <div className="flex h-52 flex-col items-center justify-center text-center">
      <Loader2 size={24} className="mb-3 animate-spin text-violet-500" />
      <div className="text-[13px] font-bold text-slate-700">{text}</div>
    </div>
  );
}

function EmptyBlock({ title, subtitle, action, onAction }: { title: string; subtitle?: string; action: string; onAction: () => void }) {
  return (
    <div className="flex h-[200px] flex-col items-center justify-center rounded-2xl border border-slate-200 bg-white px-6 text-center">
      <div className="mb-3 flex h-14 w-14 items-center justify-center rounded-2xl border border-slate-200 bg-slate-50 text-slate-300">
        <FileAudio size={22} />
      </div>
      <div className="text-[13px] font-bold text-slate-600">{title}</div>
      {subtitle && <div className="mt-1 text-[12px] text-slate-400">{subtitle}</div>}
      <button
        type="button"
        onClick={onAction}
        className="mt-4 flex h-9 items-center gap-2 rounded-xl bg-gradient-to-r from-violet-500 to-purple-500 px-5 text-[12px] font-bold text-white shadow-[0_10px_24px_rgba(139,92,246,0.30)] transition hover:-translate-y-0.5"
      >
        <Plus size={13} /> {action}
      </button>
    </div>
  );
}

function isLikelyNonChineseText(value: string) {
  const text = value.replace(/\s/g, '');
  if (!text) return false;
  if (/[\u3040-\u30ff\uac00-\ud7af]/.test(text)) return true;
  const chineseCount = (text.match(/[\u4e00-\u9fff]/g) ?? []).length;
  const latinOrCyrillicCount = (text.match(/[A-Za-zÀ-žА-яЁё]/g) ?? []).length;
  if (latinOrCyrillicCount < 8) return false;
  return chineseCount / text.length < 0.15;
}

function normalizeEngine(value: unknown): TTSEngine {
  return normalizeWorkflowTtsEngine(value);
}

function normalizeEmotionControlMode(value: unknown): EmotionControlMode {
  return value === 'emotion_audio' || value === 'emotion_params'
    ? value
    : STEP_DEFAULTS.emotion_control_mode as EmotionControlMode;
}

function normalizeVolume(value: unknown): number {
  const raw = Number(value ?? STEP_DEFAULTS.volume);
  if (!Number.isFinite(raw) || raw <= 0) return STEP_DEFAULTS.volume;
  return raw > 5 ? raw / 100 : raw;
}

function normalizeEmotionVector(value: unknown): Record<EmotionKey, number> {
  if (!Array.isArray(value) || value.length !== EMOTION_FIELDS.length) return { ...EMPTY_EMOTION_PARAMS };
  return EMOTION_FIELDS.reduce<Record<EmotionKey, number>>((acc, field, index) => {
    const next = Number(value[index]);
    acc[field.key] = Number.isFinite(next) ? next : Number(STEP_DEFAULTS.emotion_vector[index] ?? 0);
    return acc;
  }, { ...EMPTY_EMOTION_PARAMS });
}

function parseDurationSeconds(value: unknown): number | null {
  if (typeof value === 'number' && Number.isFinite(value)) return value;
  if (typeof value !== 'string') return null;
  const trimmed = value.trim();
  if (!trimmed) return null;
  if (/^\d+(\.\d+)?$/.test(trimmed)) {
    const parsed = Number(trimmed);
    return Number.isFinite(parsed) ? parsed : null;
  }
  const parts = trimmed.split(':').map(part => Number(part));
  if (parts.some(part => !Number.isFinite(part))) return null;
  if (parts.length === 3) return parts[0] * 3600 + parts[1] * 60 + parts[2];
  if (parts.length === 2) return parts[0] * 60 + parts[1];
  return null;
}
