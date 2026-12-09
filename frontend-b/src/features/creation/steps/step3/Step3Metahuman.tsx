import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  ArrowRight,
  ChevronDown,
  Check,
  Clapperboard,
  Download,
  Layers,
  Loader2,
  Maximize2,
  Repeat,
  RotateCw,
  Search,
  Shuffle,
  Sparkles,
  User,
  UserPlus,
  Video,
  X,
} from 'lucide-react';
import { getProject, updateProjectStep } from '../../../../api/project';
import { listDigitalHumans, resolveDigitalHumanThumbnailUrl, type DigitalHumanItem } from '../../../../api/digitalHuman';
import { listVideoGroups, resolveVideoGroupThumbnailUrl, type VideoGroupItem } from '../../../../api/videoGroup';
import { generateMetahumanVideoTask, resolveGeneratedVideoUrl, type MetahumanCutTempo, type MetahumanMode } from '../../../../api/videoGeneration';
import ModalPortal from '../../../feedback/ModalPortal';
import { useToast } from '../../../feedback/ToastContext';
import LazyThumb from '../../../../components/common/LazyThumb';
import { addWorkflowReturnTo, buildWorkflowReturnTo } from '../../../navigation/workflowReturn';
import { useCreation } from '../../CreationContext';
import { isStep2TtsUsable } from '../../stepChainValidity';
import { formatTaskPollErrorDetail, useTaskPolling } from '../../../tasks/useTaskPolling';
import { WORKFLOW_STEP_DEFAULTS } from '../../../../config/workflowStepDefaults';
import { ApiResponseError } from '../../../../api/client';
import { getProjectActiveTask, getTaskResult, type TaskResult } from '../../../../api/tasks';
import {
  isActiveStep3Task,
  isActiveTask,
  isMetahumanTaskActiveConflict,
  selectStep3RecoveryTask,
} from './step3TaskRecovery';

export type Step3MetahumanMode = 'single-camera' | 'multi-camera';
export type Step3SaveState = 'idle' | 'saving' | 'saved' | 'error' | 'generating' | 'generation-error';

type PasteMethod = 'direct' | 'seamless' | 'mask' | 'mask_nose';

type Props = {
  mode: Step3MetahumanMode;
  onModeChange: (mode: Step3MetahumanMode) => void;
  onBusyChange?: (busy: boolean, message?: { title: string; detail: string; message?: string; nextMessage?: string; progress?: number | null; progressVisible?: boolean }) => void;
  onTaskIdChange?: (taskId: string | null) => void;
  onSaveStateChange?: (state: Step3SaveState) => void;
};

type MetahumanTaskResult = {
  video_url: string;
  duration?: number | string | null;
  asset_name?: string | null;
  mode?: MetahumanMode | null;
  project_video_path?: string | null;
};

async function readProjectActiveTask(projectName: string): Promise<TaskResult<MetahumanTaskResult> | null> {
  try {
    return await getProjectActiveTask<MetahumanTaskResult>(projectName, { silentError: true });
  } catch {
    return null;
  }
}

async function readExactTask(
  taskId: string,
): Promise<TaskResult<MetahumanTaskResult> | null | undefined> {
  try {
    return await getTaskResult<MetahumanTaskResult>(taskId, { silentError: true });
  } catch (error) {
    // null means the durable task no longer exists; undefined means the
    // verification request itself was temporarily unavailable.
    if (error instanceof ApiResponseError && error.status === 404) return null;
    return undefined;
  }
}

const STEP_KEY = 'step3_metahuman';
const SAVE_DEBOUNCE_MS = 1200;
const STEP_DEFAULTS = WORKFLOW_STEP_DEFAULTS.step3_metahuman;
const CUT_TEMPOS: Array<{ value: MetahumanCutTempo; label: string; range: string }> = [
  { value: 'fast_sales', label: '快切节奏', range: '1.2-4s' },
  { value: 'knowledge', label: '均衡节奏', range: '1.5-6s' },
  { value: 'story', label: '叙事节奏', range: '2.0-8s' },
  { value: 'news', label: '稳重节奏', range: '2.5-10s' },
];
const BATCH_SIZE_OPTIONS = [4, 8, 12, 16, 24, 32];
const PASTE_METHOD_OPTIONS: Array<{ value: PasteMethod; label: string }> = [
  { value: 'direct', label: '直接贴回' },
  { value: 'seamless', label: '无缝融合' },
  { value: 'mask', label: '遮罩贴回' },
  { value: 'mask_nose', label: '鼻部遮罩' },
];

function parseDurationSeconds(value: unknown) {
  if (typeof value === 'number' && Number.isFinite(value) && value > 0) return value;
  const raw = String(value ?? '').trim();
  if (!raw) return null;

  const directSeconds = Number(raw);
  if (Number.isFinite(directSeconds) && directSeconds > 0) return directSeconds;

  const parts = raw.split(':').map(part => Number(part));
  if (parts.length < 2 || parts.length > 3 || parts.some(part => !Number.isFinite(part) || part < 0)) return null;
  const [hours, minutes, seconds] = parts.length === 3 ? parts : [0, parts[0], parts[1]];
  const totalSeconds = hours * 3600 + minutes * 60 + seconds;
  return totalSeconds > 0 ? totalSeconds : null;
}

function formatDuration(value: unknown) {
  const seconds = parseDurationSeconds(value);
  if (seconds === null || seconds <= 0) return '';
  const totalSeconds = Math.max(1, Math.round(seconds));
  const minutes = Math.floor(totalSeconds / 60);
  const rest = totalSeconds % 60;
  return `${minutes}:${String(rest).padStart(2, '0')}`;
}

function appendCacheKey(url: string, cacheKey: number | null) {
  if (!url || !cacheKey) return url;
  return `${url}${url.includes('?') ? '&' : '?'}t=${cacheKey}`;
}

function normalizeAudioPathForCompare(value: string) {
  return String(value || '').trim().replace(/\\/g, '/').replace(/^https?:\/\/[^/]+/i, '').toLowerCase();
}

export default function Step3Metahuman({ mode, onModeChange, onBusyChange, onTaskIdChange, onSaveStateChange }: Props) {
  const navigate = useNavigate();
  const { projectName, goToNextStep, registerActiveDraftFlush } = useCreation();
  const { showError, showInfo, showSuccess } = useToast();

  const [singleItems, setSingleItems] = useState<DigitalHumanItem[]>([]);
  const [multiItems, setMultiItems] = useState<VideoGroupItem[]>([]);
  const [assetsLoading, setAssetsLoading] = useState(false);
  const [projectHydrated, setProjectHydrated] = useState(false);
  const [searchQuery, setSearchQuery] = useState('');
  const [assetPickerOpen, setAssetPickerOpen] = useState(false);
  const [assetPickerMode, setAssetPickerMode] = useState<Step3MetahumanMode>('single-camera');
  const [assetPickerSearch, setAssetPickerSearch] = useState('');
  const [assetPickerSingleId, setAssetPickerSingleId] = useState('');
  const [assetPickerGroupId, setAssetPickerGroupId] = useState('');
  const [selectedSingleId, setSelectedSingleId] = useState(STEP_DEFAULTS.digital_human_id);
  const [selectedGroupId, setSelectedGroupId] = useState(STEP_DEFAULTS.video_group_name);
  const [hasProjectAudio, setHasProjectAudio] = useState(false);
  const [cutTempo, setCutTempo] = useState<MetahumanCutTempo>(STEP_DEFAULTS.cut_tempo as MetahumanCutTempo);
  const [enableGfpgan, setEnableGfpgan] = useState(STEP_DEFAULTS.enable_gfpgan);
  const [enableMotion, setEnableMotion] = useState(STEP_DEFAULTS.enable_motion);
  const [randomTrim, setRandomTrim] = useState(STEP_DEFAULTS.random_trim);
  const [pingpongLoop, setPingpongLoop] = useState(STEP_DEFAULTS.pingpong_loop);
  const [batchSize, setBatchSize] = useState(STEP_DEFAULTS.batch_size);
  const [pasteMethod, setPasteMethod] = useState<PasteMethod>(STEP_DEFAULTS.paste_method as PasteMethod);
  const [taskId, setTaskId] = useState('');
  const [generating, setGenerating] = useState(false);
  const [taskProgress, setTaskProgress] = useState<number | null>(null);
  const [taskMessage, setTaskMessage] = useState('');
  const [taskNextMessage, setTaskNextMessage] = useState('');
  const [taskProgressVisible, setTaskProgressVisible] = useState(false);
  const [generatedVideoUrl, setGeneratedVideoUrl] = useState('');
  const [generatedAssetName, setGeneratedAssetName] = useState('');
  const [generatedAssetId, setGeneratedAssetId] = useState('');
  const [generatedAssetMode, setGeneratedAssetMode] = useState<MetahumanMode | ''>('');
  const [projectVideoPath, setProjectVideoPath] = useState('');
  const [generatedDuration, setGeneratedDuration] = useState<number | null>(null);
  const [generatedAt, setGeneratedAt] = useState<number | null>(null);
  const [generatedStale, setGeneratedStale] = useState(false);
  const [sourceAudioPath, setSourceAudioPath] = useState('');
  const [sourceGeneratedAt, setSourceGeneratedAt] = useState<number | null>(null);
  const [saveState, setSaveState] = useState<Step3SaveState>('idle');
  const [restoreRevision, setRestoreRevision] = useState(0);
  const restoringRef = useRef(false);
  const baselineRef = useRef('');
  const persistAfterRestoreRef = useRef(false);
  const hydratingModeRef = useRef<Step3MetahumanMode | null>(null);
  const pendingGeneratedAssetRef = useRef<{ mode: MetahumanMode; id: string; name: string } | null>(null);
  const generationRequestInFlightRef = useRef(false);
  const taskTerminalStateRef = useRef(false);
  const generationSessionRef = useRef(0);
  const missingTaskRecoveryInFlightRef = useRef(false);
  const generationTaskIdRef = useRef('');

  const assets = mode === 'single-camera' ? singleItems : multiItems;
  const selectedAssetId = mode === 'single-camera' ? selectedSingleId : selectedGroupId;
  const selectedSingle = mode === 'single-camera'
    ? singleItems.find(item => item.id === selectedSingleId) ?? null
    : null;
  const selectedGroup = mode === 'multi-camera'
    ? multiItems.find(item => item.id === selectedGroupId) ?? null
    : null;
  const selectedAsset = selectedSingle ?? selectedGroup;
  const generatedPreviewUrl = appendCacheKey(generatedVideoUrl ? resolveGeneratedVideoUrl(generatedVideoUrl) : '', generatedAt);
  const generatedDurationLabel = formatDuration(generatedDuration);
  const generatedModeDisplayName = generatedAssetMode === 'multi'
    ? '多镜头数字人'
    : generatedAssetMode === 'single'
      ? '单镜头数字人'
      : '模式读取中';
  const generatedAssetLookupName = (generatedAssetMode === 'single' ? singleItems.find(item => item.id === generatedAssetId)?.name : '')
    || (generatedAssetMode === 'multi' ? multiItems.find(item => item.name === generatedAssetId || item.id === generatedAssetId)?.name : '');
  const generatedAssetDisplayName = generatedAssetName
    || generatedAssetLookupName
    || (generatedAssetMode === 'multi' ? generatedAssetId : '')
    || '数字人信息读取中';
  const footerVideoMeta = [
    generatedModeDisplayName,
    generatedAssetDisplayName,
    generatedDurationLabel || '时长读取中',
  ].filter(Boolean).join(' · ');
  const normalizedSearch = searchQuery.trim().toLowerCase();

  const visibleAssets = useMemo(() => {
    const list = mode === 'single-camera' ? singleItems : multiItems;
    if (!normalizedSearch) return list;
    return list.filter(item => {
      const source = mode === 'single-camera'
        ? [item.name, (item as DigitalHumanItem).description, (item as DigitalHumanItem).original_filename].filter(Boolean).join(' ')
        : [item.name].join(' ');
      return source.toLowerCase().includes(normalizedSearch);
    });
  }, [mode, multiItems, normalizedSearch, singleItems]);

  const previewGroupVideos = selectedGroup?.videos.slice(0, 4) ?? [];
  const canGenerate = Boolean(projectName && selectedAsset && hasProjectAudio && !generating);
  const canContinue = Boolean(!generating && generatedVideoUrl);

  const invalidateGeneratedMetahuman = useCallback(() => {
    if (generatedVideoUrl || projectVideoPath || generatedAt !== null) {
      setGeneratedVideoUrl('');
      setGeneratedAssetName('');
      setGeneratedAssetId('');
      setGeneratedAssetMode('');
      setProjectVideoPath('');
      setGeneratedDuration(null);
      setGeneratedAt(null);
      setGeneratedStale(true);
    }
  }, [generatedAt, generatedVideoUrl, projectVideoPath]);

  const buildPayload = useCallback((overrides?: Record<string, unknown>) => {
    const apiMode: MetahumanMode = mode === 'multi-camera' ? 'multi' : 'single';
    const hasGeneratedResult = Boolean(generatedVideoUrl) && !generatedStale;
    const activeSingleId = apiMode === 'single' ? selectedSingleId : '';
    const activeGroupName = apiMode === 'multi' ? (selectedGroup?.name || selectedGroupId) : '';
    const hasDraftContent = Boolean(
      activeSingleId
      || activeGroupName
      || apiMode !== STEP_DEFAULTS.mode
      || cutTempo !== STEP_DEFAULTS.cut_tempo
      || enableGfpgan !== STEP_DEFAULTS.enable_gfpgan
      || enableMotion !== STEP_DEFAULTS.enable_motion
      || randomTrim !== STEP_DEFAULTS.random_trim
      || pingpongLoop !== STEP_DEFAULTS.pingpong_loop
      || batchSize !== STEP_DEFAULTS.batch_size
      || pasteMethod !== STEP_DEFAULTS.paste_method,
    );

    return {
      completed: hasGeneratedResult,
      status: hasGeneratedResult ? 'completed' : generatedStale ? 'stale' : taskId || generating ? 'processing' : hasDraftContent ? 'draft' : 'pending',
      task_id: taskId || '',
      task_type: 'metahuman_generate',
      mode: apiMode,
      source_audio_path: sourceAudioPath,
      source_generated_at: sourceGeneratedAt,
      digital_human_id: activeSingleId,
      digital_human_name: apiMode === 'single' ? (selectedSingle?.name || generatedAssetName || '') : '',
      video_group_name: activeGroupName,
      cut_tempo: cutTempo,
      enable_gfpgan: enableGfpgan,
      enable_motion: enableMotion,
      random_trim: randomTrim,
      pingpong_loop: pingpongLoop,
      batch_size: batchSize,
      paste_method: pasteMethod,
      generated_video_url: hasGeneratedResult ? generatedVideoUrl : '',
      project_video_path: hasGeneratedResult ? projectVideoPath : '',
      generated_duration: hasGeneratedResult ? generatedDuration : null,
      generated_at: hasGeneratedResult ? generatedAt : null,
      generated_stale: generatedStale,
      error_message: '',
      expected_task_id: generationTaskIdRef.current,
      ...overrides,
    };
  }, [
    batchSize,
    cutTempo,
    enableGfpgan,
    enableMotion,
    generatedAssetName,
    generatedAt,
    generatedDuration,
    generatedStale,
    generatedVideoUrl,
    generating,
    mode,
    pasteMethod,
    pingpongLoop,
    projectVideoPath,
    randomTrim,
    selectedGroup?.name,
    selectedGroupId,
    selectedSingle?.name,
    selectedSingleId,
    sourceAudioPath,
    sourceGeneratedAt,
    taskId,
  ]);

  const serializedDraft = useMemo(() => JSON.stringify(buildPayload()), [buildPayload]);

  const loadAssets = useCallback(async () => {
    setAssetsLoading(true);
    try {
      const [singles, groups] = await Promise.all([listDigitalHumans(), listVideoGroups()]);
      setSingleItems(singles);
      setMultiItems(groups);
    } catch (error) {
      showError(error instanceof Error ? error.message : '加载数字人资产失败');
    } finally {
      setAssetsLoading(false);
    }
  }, [showError]);

  useEffect(() => {
    void loadAssets();
  }, [loadAssets]);

  useEffect(() => {
    onSaveStateChange?.(saveState);
    return () => onSaveStateChange?.('idle');
  }, [onSaveStateChange, saveState]);

  useEffect(() => {
    if (!projectName) {
      generationSessionRef.current += 1;
      generationTaskIdRef.current = '';
      baselineRef.current = '';
      setHasProjectAudio(false);
      setGeneratedVideoUrl('');
      setGeneratedAssetName('');
      setGeneratedAssetId('');
      setGeneratedAssetMode('');
      setProjectVideoPath('');
      setGeneratedDuration(null);
      setGeneratedAt(null);
      setGeneratedStale(false);
      setSourceAudioPath('');
      setSourceGeneratedAt(null);
      setTaskId('');
      setGenerating(false);
      setTaskProgress(null);
      setTaskMessage('');
      setTaskNextMessage('');
      setTaskProgressVisible(false);
      setSaveState('idle');
      restoringRef.current = false;
      setProjectHydrated(true);
      return;
    }

    let cancelled = false;
    const restoreSession = ++generationSessionRef.current;
    restoringRef.current = true;
    setProjectHydrated(false);
    baselineRef.current = '';
    setSaveState('idle');
    getProject(projectName)
      .then(async initialProject => {
        if (cancelled || generationSessionRef.current !== restoreSession) return;
        let project = initialProject;
        let step3 = project.steps?.[STEP_KEY] ?? {};
        const initialPersistedTaskId = String(step3.task_id || '').trim();
        const initialHasProcessingTask = Boolean(
          String(step3.status || '').trim().toLowerCase() === 'processing'
          && initialPersistedTaskId,
        );
        let exactTask = initialHasProcessingTask
          ? await readExactTask(initialPersistedTaskId)
          : null;
        if (cancelled || generationSessionRef.current !== restoreSession) return;

        // A terminal/deleted task cannot own a processing project step. Refetch
        // once before hydrating the UI because the terminal reconciler may have
        // already repaired the project after the first project response.
        if (
          initialHasProcessingTask
          && exactTask !== undefined
          && !selectStep3RecoveryTask({
            persistedTaskId: initialPersistedTaskId,
            persistedStatus: String(step3.status || ''),
            exactTask,
          })
        ) {
          project = await getProject(projectName);
          if (cancelled || generationSessionRef.current !== restoreSession) return;
          step3 = project.steps?.[STEP_KEY] ?? {};
          const refreshedTaskId = String(step3.task_id || '').trim();
          const refreshedHasProcessingTask = Boolean(
            String(step3.status || '').trim().toLowerCase() === 'processing'
            && refreshedTaskId,
          );
          exactTask = refreshedHasProcessingTask
            ? refreshedTaskId === initialPersistedTaskId
              ? exactTask
              : await readExactTask(refreshedTaskId)
            : null;
          if (cancelled || generationSessionRef.current !== restoreSession) return;
        }

        const step2 = project.steps?.step2_tts ?? {};
        const step2Usable = isStep2TtsUsable(project.steps as Record<string, Record<string, unknown>>);
        const currentSourceAudioPath = step2Usable
          ? String(step2.project_audio_path || step2.generated_audio_url || '')
          : '';
        const currentSourceGeneratedAt = step2Usable && typeof step2.generated_at === 'number'
          ? step2.generated_at
          : null;
        setHasProjectAudio(Boolean(currentSourceAudioPath));
        setSourceAudioPath(currentSourceAudioPath);
        setSourceGeneratedAt(currentSourceGeneratedAt);

        const restoredGeneratedVideoUrl = String(step3.generated_video_url || '');
        const restoredProjectVideoPath = String(step3.project_video_path || '');
        const restoredGeneratedAt = typeof step3.generated_at === 'number' ? step3.generated_at : null;
        const restoredSourceAudioPath = String(step3.source_audio_path || '');
        const restoredSourceGeneratedAt = typeof step3.source_generated_at === 'number' ? step3.source_generated_at : null;
        const upstreamAudioMissing = !currentSourceAudioPath && Boolean(restoredGeneratedVideoUrl);
        const sourcePathChanged = Boolean(currentSourceAudioPath)
          && Boolean(restoredSourceAudioPath)
          && normalizeAudioPathForCompare(restoredSourceAudioPath) !== normalizeAudioPathForCompare(currentSourceAudioPath);
        const sourceVersionChanged = Boolean(currentSourceAudioPath)
          && Boolean(restoredGeneratedVideoUrl)
          && currentSourceGeneratedAt !== null
          && (
            restoredSourceGeneratedAt !== null
              ? restoredSourceGeneratedAt !== currentSourceGeneratedAt
              : restoredGeneratedAt === null || restoredGeneratedAt < currentSourceGeneratedAt
          );
        const sourceChanged = Boolean(restoredGeneratedVideoUrl) && (upstreamAudioMissing || sourcePathChanged || sourceVersionChanged);
        const shouldNormalizeStaleResult = Boolean(
          restoredGeneratedVideoUrl
          && (step3.status === 'stale' || step3.generated_stale === true || step3.completed !== true),
        );
        const shouldKeepGeneratedResult = Boolean(restoredGeneratedVideoUrl) && !sourceChanged && !shouldNormalizeStaleResult;
        const shouldMarkStale = sourceChanged || shouldNormalizeStaleResult || Boolean(step3.generated_stale === true && !restoredGeneratedVideoUrl);
        persistAfterRestoreRef.current = sourceChanged || shouldNormalizeStaleResult;

        const restoredMode = String(step3.mode || STEP_DEFAULTS.mode) === 'multi' ? 'multi-camera' : 'single-camera';
        hydratingModeRef.current = restoredMode;
        onModeChange(restoredMode);
        setSelectedSingleId(String(step3.digital_human_id || ''));
        setSelectedGroupId(String(step3.video_group_name || ''));
        setCutTempo(String(step3.cut_tempo || STEP_DEFAULTS.cut_tempo) as MetahumanCutTempo);
        setEnableGfpgan(step3.enable_gfpgan === undefined ? STEP_DEFAULTS.enable_gfpgan : Boolean(step3.enable_gfpgan));
        setEnableMotion(step3.enable_motion === undefined ? STEP_DEFAULTS.enable_motion : Boolean(step3.enable_motion));
        setRandomTrim(step3.random_trim === undefined ? STEP_DEFAULTS.random_trim : Boolean(step3.random_trim));
        setPingpongLoop(step3.pingpong_loop === undefined ? STEP_DEFAULTS.pingpong_loop : Boolean(step3.pingpong_loop));
        setBatchSize(Number(step3.batch_size ?? STEP_DEFAULTS.batch_size));
        setPasteMethod(String(step3.paste_method || STEP_DEFAULTS.paste_method) as PasteMethod);
        setGeneratedVideoUrl(shouldKeepGeneratedResult ? restoredGeneratedVideoUrl : '');
        const restoredGeneratedMode: MetahumanMode = restoredMode === 'multi-camera' ? 'multi' : 'single';
        const restoredGeneratedAssetId = restoredGeneratedMode === 'single'
          ? String(step3.digital_human_id || '')
          : String(step3.video_group_name || '');
        setGeneratedAssetMode(shouldKeepGeneratedResult ? restoredGeneratedMode : '');
        setGeneratedAssetId(shouldKeepGeneratedResult ? restoredGeneratedAssetId : '');
        setGeneratedAssetName(shouldKeepGeneratedResult
          ? String(step3.digital_human_name || step3.asset_name || step3.video_group_name || '')
          : '');
        setProjectVideoPath(shouldKeepGeneratedResult ? restoredProjectVideoPath : '');
        setGeneratedDuration(shouldKeepGeneratedResult ? parseDurationSeconds(step3.generated_duration) : null);
        setGeneratedAt(shouldKeepGeneratedResult ? restoredGeneratedAt : null);
        setGeneratedStale(shouldMarkStale);

        const restoredTaskId = String(step3.task_id || '');
        generationTaskIdRef.current = restoredTaskId;
        const hasPersistedProcessingTask = Boolean(
          String(step3.status || '') === 'processing'
          && restoredTaskId
          && !sourceChanged
          && !shouldNormalizeStaleResult,
        );
        const exactTaskMatchesPersisted = Boolean(
          exactTask
          && exactTask.task_id === restoredTaskId,
        );
        if (hasPersistedProcessingTask && !exactTaskMatchesPersisted && exactTask !== undefined) {
          exactTask = await readExactTask(restoredTaskId);
        }
        const verifiedExactTask = exactTask === undefined ? null : exactTask;
        const activeTask = (
          !hasPersistedProcessingTask
          || (exactTask !== undefined && !isActiveStep3Task(verifiedExactTask))
        )
          ? await readProjectActiveTask(projectName)
          : null;
        if (cancelled || generationSessionRef.current !== restoreSession) return;
        const recoveryTask = selectStep3RecoveryTask({
          persistedTaskId: restoredTaskId,
          persistedStatus: String(step3.status || ''),
          exactTask: verifiedExactTask,
          activeTask,
        });
        // If only the verification request failed, keep polling the persisted
        // task. A confirmed terminal/missing task is never resumed.
        const resumedTaskId = recoveryTask?.task_id
          || (hasPersistedProcessingTask && exactTask === undefined ? restoredTaskId : '');
        const isProcessing = Boolean(resumedTaskId);
        if (resumedTaskId) generationTaskIdRef.current = resumedTaskId;
        const restoredGenerationFailed = !isProcessing
          && !shouldKeepGeneratedResult
          && ['error', 'failed'].includes(String(step3.status || '').trim().toLowerCase());
        setTaskId(resumedTaskId);
        setGenerating(isProcessing);
        setTaskProgress(null);
        setTaskMessage(isProcessing ? '正在恢复口播生成任务' : '');
        setTaskNextMessage(isProcessing ? '查询任务阶段' : '');
        setTaskProgressVisible(false);
        setSaveState(
          isProcessing
            ? 'generating'
            : restoredGenerationFailed
              ? 'generation-error'
              : persistAfterRestoreRef.current
                ? 'saving'
                : shouldKeepGeneratedResult && step3.completed
                  ? 'saved'
                  : 'idle',
        );
      })
      .catch(error => {
        if (cancelled) return;
        showError(error instanceof Error ? error.message : '加载项目第三步状态失败');
        setSaveState('error');
      })
      .finally(() => {
        if (!cancelled && generationSessionRef.current === restoreSession) {
          restoringRef.current = false;
          setProjectHydrated(true);
        }
      });

    return () => {
      cancelled = true;
    };
  }, [onModeChange, projectName, restoreRevision, showError]);

  useEffect(() => {
    if (restoringRef.current || !projectHydrated) return;
    if (hydratingModeRef.current === mode) {
      hydratingModeRef.current = null;
      return;
    }
    hydratingModeRef.current = null;
    if (generatedVideoUrl) {
      invalidateGeneratedMetahuman();
    }
  }, [mode, projectHydrated]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    if (assetsLoading || restoringRef.current || !projectHydrated) return;
    if (!singleItems.length) {
      if (selectedSingleId) setSelectedSingleId('');
      return;
    }
    if (selectedSingleId && !singleItems.some(item => item.id === selectedSingleId)) {
      setSelectedSingleId(singleItems[0].id);
      return;
    }
    if (!selectedSingleId) {
      setSelectedSingleId(singleItems[0].id);
    }
  }, [assetsLoading, projectHydrated, selectedSingleId, singleItems]);

  useEffect(() => {
    if (assetsLoading || restoringRef.current || !projectHydrated) return;
    if (!multiItems.length) {
      if (selectedGroupId) setSelectedGroupId('');
      return;
    }
    if (selectedGroupId && !multiItems.some(item => item.id === selectedGroupId)) {
      const byName = multiItems.find(item => item.name === selectedGroupId);
      if (byName) {
        setSelectedGroupId(byName.id);
        return;
      }
      setSelectedGroupId(multiItems[0].id);
      return;
    }
    if (!selectedGroupId) {
      setSelectedGroupId(multiItems[0].id);
    }
  }, [assetsLoading, multiItems, projectHydrated, selectedGroupId]);

  useEffect(() => {
    onBusyChange?.(
      Boolean(generating || taskId),
      generating || taskId
        ? {
          title: '正在生成口播视频',
          detail: '系统正在用第二步配音驱动数字人生成竖屏口播视频，请稍候。',
          message: taskMessage,
          nextMessage: taskNextMessage,
          progress: taskProgress,
          progressVisible: taskProgressVisible,
        }
        : undefined,
    );
  }, [generating, onBusyChange, taskId, taskMessage, taskNextMessage, taskProgress, taskProgressVisible]);

  useEffect(() => {
    onTaskIdChange?.(generating || taskId ? taskId || null : null);
    return () => onTaskIdChange?.(null);
  }, [generating, onTaskIdChange, taskId]);

  const recoverMissingTask = useCallback(async (missingTaskId: string) => {
    if (!projectName || missingTaskRecoveryInFlightRef.current) return;
    missingTaskRecoveryInFlightRef.current = true;
    try {
      const activeTask = await readProjectActiveTask(projectName);
      if (
        isActiveStep3Task(activeTask)
        && String(activeTask.task_id || '') !== String(missingTaskId || '')
      ) {
        setTaskId(activeTask.task_id);
        generationTaskIdRef.current = activeTask.task_id;
        setGenerating(true);
        setSaveState('generating');
        setTaskProgress(typeof activeTask.progress === 'number' ? activeTask.progress : null);
        setTaskMessage(activeTask.message || '正在恢复口播生成任务');
        setTaskNextMessage(activeTask.next_message || '查询任务阶段');
        setTaskProgressVisible(Boolean(activeTask.progress_visible));
        return;
      }

      // Stop polling the missing id immediately, then rehydrate from the
      // durable project step. This is the escape hatch for task-history cleanup
      // and older server crashes that left step3 marked as processing.
      taskTerminalStateRef.current = true;
      setTaskId('');
      setGenerating(false);
      setTaskProgress(null);
      setTaskMessage('');
      setTaskNextMessage('');
      setTaskProgressVisible(false);
      pendingGeneratedAssetRef.current = null;
      setSaveState('idle');
      setRestoreRevision(value => value + 1);
    } finally {
      missingTaskRecoveryInFlightRef.current = false;
    }
  }, [projectName]);

  useTaskPolling<MetahumanTaskResult>({
    taskId,
    intervalMs: 1500,
    onTask: async (task) => {
        const nextProgress = typeof task.progress === 'number' ? task.progress : null;
        const nextMessage = String(task.message || '');
        const nextTaskMessage = String(task.next_message || '');
        const nextProgressVisible = Boolean(task.progress_visible);
        if (isActiveTask(task)) {
          setTaskProgress(nextProgress);
          setTaskMessage(nextMessage);
          setTaskNextMessage(nextTaskMessage);
          setTaskProgressVisible(nextProgressVisible);
          setGenerating(true);
          setSaveState('generating');
          return;
        }

        taskTerminalStateRef.current = true;
        generationTaskIdRef.current = task.task_id;
        setTaskId('');
        setGenerating(false);

        if (task.status === 'completed' && task.result?.video_url) {
          setTaskProgress(1);
          setTaskMessage(task.message || '口播生成完成');
          setTaskNextMessage('');
          setTaskProgressVisible(Boolean(task.progress_visible));
          const pendingAsset = pendingGeneratedAssetRef.current;
          setGeneratedVideoUrl(task.result.video_url);
          setGeneratedAssetName(String(task.result.asset_name || pendingAsset?.name || ''));
          setGeneratedAssetId(pendingAsset?.id || '');
          setGeneratedAssetMode(task.result.mode === 'multi' || task.result.mode === 'single' ? task.result.mode : pendingAsset?.mode || '');
          setProjectVideoPath(task.result.project_video_path || '');
          setGeneratedDuration(parseDurationSeconds(task.result.duration));
          setGeneratedAt(Date.now());
          setGeneratedStale(false);
          pendingGeneratedAssetRef.current = null;
          setSaveState('saved');
          showSuccess('口播视频生成完成');
          return;
        }

        setTaskProgress(null);
        setTaskMessage('');
        setTaskNextMessage('');
        setTaskProgressVisible(false);
        pendingGeneratedAssetRef.current = null;
        setSaveState('generation-error');
        showError(task.error || '口播视频生成失败');
    },
    onPollError: (error) => {
      if (error instanceof ApiResponseError && error.status === 404 && taskId) {
        void recoverMissingTask(taskId);
      }
    },
    onNoticeablePollError: (error) => {
      showError(`口播视频任务状态查询失败，正在重试中${formatTaskPollErrorDetail(error)}`);
    },
  });

  const persistDraft = useCallback(async (options?: { showToast?: boolean; successMessage?: string }) => {
    if (!projectName) return;
    if (restoringRef.current) throw new Error('口播设置正在恢复，请稍后重试');
    // The task worker owns step3 while generation is active. A page auto-save or
    // project switch must never erase its task_id/status or compete for its lease.
    if (generating || taskId) return;
    const payload = buildPayload();
    setSaveState('saving');
    try {
      await updateProjectStep(
        projectName,
        { step_key: STEP_KEY, updates: payload },
        { silentError: true },
      );
    } catch (error) {
      if (isMetahumanTaskActiveConflict(error)) {
        // An older queued autosave can legitimately arrive after the durable
        // task/processing state. Rehydrate that task instead of reporting a
        // false save failure or attempting to overwrite its ownership token.
        setSaveState('generating');
        setRestoreRevision(value => value + 1);
        return;
      }
      throw error;
    }
    baselineRef.current = JSON.stringify(payload);
    setSaveState('saved');
    if (options?.showToast) {
      showSuccess(options.successMessage ?? '草稿已保存');
    }
  }, [buildPayload, generating, projectName, showSuccess, taskId]);

  useEffect(() => {
    registerActiveDraftFlush(persistDraft);
    return () => registerActiveDraftFlush(null);
  }, [persistDraft, registerActiveDraftFlush]);

  useEffect(() => {
    if (!projectName || restoringRef.current || generating || taskId) return;
    if (taskTerminalStateRef.current) {
      taskTerminalStateRef.current = false;
      baselineRef.current = serializedDraft;
      return;
    }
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
      return;
    }

    setSaveState('saving');
    const timer = window.setTimeout(() => {
      void persistDraft().catch(() => setSaveState('error'));
    }, SAVE_DEBOUNCE_MS);
    return () => window.clearTimeout(timer);
  }, [generating, persistDraft, projectName, saveState, serializedDraft, taskId]);

  async function openDigitalHumanCenter(section?: Step3MetahumanMode) {
    const nextSection = section ?? mode;
    if (projectName) {
      try {
        await persistDraft({
          showToast: true,
          successMessage: '当前口播设置已保存，正在前往数字分身',
        });
      } catch (error) {
        setSaveState('error');
        showError(error instanceof Error ? error.message : '保存当前口播设置失败，请保存成功后再前往数字分身');
        return;
      }
    }
    navigate(addWorkflowReturnTo(`/avatars?section=${nextSection}`, buildWorkflowReturnTo(projectName, 3)));
  }

  function openAssetPicker() {
    setAssetPickerMode(mode);
    setAssetPickerSearch('');
    setAssetPickerSingleId(selectedSingleId || singleItems[0]?.id || '');
    setAssetPickerGroupId(selectedGroupId || multiItems[0]?.id || '');
    setAssetPickerOpen(true);
  }

  function confirmAssetPicker() {
    const modeChanged = assetPickerMode !== mode;
    const assetChanged = assetPickerMode === 'single-camera'
      ? assetPickerSingleId !== selectedSingleId
      : assetPickerGroupId !== selectedGroupId;
    if (modeChanged || assetChanged) {
      invalidateGeneratedMetahuman();
    }
    onModeChange(assetPickerMode);
    if (assetPickerMode === 'single-camera') {
      setSelectedSingleId(assetPickerSingleId);
    } else {
      setSelectedGroupId(assetPickerGroupId);
    }
    setAssetPickerOpen(false);
  }

  async function handleGenerate() {
    if (!projectName) {
      showError('请先选择或新建项目');
      return;
    }
    if (!hasProjectAudio) {
      showInfo('请先在第二步生成 TTS 配音');
      return;
    }
    if (!selectedAsset) {
      showError(mode === 'single-camera' ? '请先选择出镜数字人' : '请先选择多镜头数字人');
      return;
    }
    if (generating || taskId || generationRequestInFlightRef.current) {
      showInfo('该项目的口播视频正在生成，请勿重复提交');
      return;
    }

    const apiMode: MetahumanMode = mode === 'multi-camera' ? 'multi' : 'single';
    const clearCurrentResult = () => {
      setGeneratedVideoUrl('');
      setGeneratedAssetName('');
      setGeneratedAssetId('');
      setGeneratedAssetMode('');
      setGeneratedDuration(null);
      setGeneratedAt(null);
      setGeneratedStale(false);
    };
    generationSessionRef.current += 1;
    generationRequestInFlightRef.current = true;
    setGenerating(true);
    setTaskProgress(null);
    setTaskMessage('任务已提交');
    setTaskNextMessage('等待后端开始处理');
    setTaskProgressVisible(false);
    setSaveState('generating');

    try {
      const activeTask = await readProjectActiveTask(projectName);
      if (activeTask && isActiveTask(activeTask)) {
        if (isActiveStep3Task(activeTask)) {
          clearCurrentResult();
          setTaskId(activeTask.task_id);
          generationTaskIdRef.current = activeTask.task_id;
          setTaskMessage(activeTask.message || '正在恢复已有口播生成任务');
          setTaskNextMessage(activeTask.next_message || '继续查询任务阶段');
          setTaskProgress(typeof activeTask.progress === 'number' ? activeTask.progress : null);
          setTaskProgressVisible(Boolean(activeTask.progress_visible));
          showInfo('检测到该项目已有口播任务，已恢复任务进度');
        } else {
          setGenerating(false);
          setSaveState('idle');
          showInfo('该项目正在执行其他后台任务，请完成后再生成口播');
        }
        return;
      }
      pendingGeneratedAssetRef.current = {
        mode: apiMode,
        id: apiMode === 'single' ? selectedAsset.id : selectedAsset.name,
        name: selectedAsset.name,
      };
      const task = await generateMetahumanVideoTask({
        project_name: projectName,
        mode: apiMode,
        digital_human_id: apiMode === 'single' ? selectedAsset.id : undefined,
        video_group_name: apiMode === 'multi' ? selectedAsset.name : undefined,
        cut_tempo: cutTempo,
        enable_gfpgan: enableGfpgan,
        enable_motion: enableMotion,
        random_trim: randomTrim,
        pingpong_loop: pingpongLoop,
        batch_size: batchSize,
        paste_method: pasteMethod,
      });
      clearCurrentResult();
      setTaskId(task.task_id);
      generationTaskIdRef.current = task.task_id;
      showInfo('已开始生成口播视频');
    } catch (error) {
      const recoveredTask = await readProjectActiveTask(projectName);
      if (isActiveStep3Task(recoveredTask)) {
        clearCurrentResult();
        setTaskId(recoveredTask.task_id);
        generationTaskIdRef.current = recoveredTask.task_id;
        setGenerating(true);
        setSaveState('generating');
        setTaskMessage(recoveredTask.message || '正在恢复已有口播生成任务');
        setTaskNextMessage(recoveredTask.next_message || '继续查询任务阶段');
        setTaskProgress(typeof recoveredTask.progress === 'number' ? recoveredTask.progress : null);
        setTaskProgressVisible(Boolean(recoveredTask.progress_visible));
        showInfo('已有口播任务正在执行，已自动恢复进度');
        return;
      }
      setGenerating(false);
      setTaskProgress(null);
      setTaskMessage('');
      setTaskNextMessage('');
      setTaskProgressVisible(false);
      pendingGeneratedAssetRef.current = null;
      setSaveState('generation-error');
      showError(error instanceof Error ? error.message : '口播生成任务创建失败');
    } finally {
      generationRequestInFlightRef.current = false;
    }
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
      {generating ? <Loader2 size={14} className="animate-spin" /> : generatedPreviewUrl ? <RotateCw size={14} /> : <Video size={14} />}
      {generating ? '生成中...' : generatedVideoUrl ? '重新生成口播' : '生成口播'}
    </button>
  );

  return (
    <div className="flex min-h-0 flex-1 flex-col overflow-hidden">
      {assetPickerOpen && (
        <AssetPickerModal
          mode={assetPickerMode}
          search={assetPickerSearch}
          singleItems={singleItems}
          multiItems={multiItems}
          selectedSingleId={assetPickerSingleId}
          selectedGroupId={assetPickerGroupId}
          onModeChange={setAssetPickerMode}
          onSearchChange={setAssetPickerSearch}
          onSelectSingle={setAssetPickerSingleId}
          onSelectGroup={setAssetPickerGroupId}
          onManage={() => openDigitalHumanCenter(assetPickerMode)}
          onClose={() => setAssetPickerOpen(false)}
          onConfirm={confirmAssetPicker}
        />
      )}
      <div className="grid min-h-0 flex-1 grid-cols-[1fr_360px] gap-4 px-7 py-4">
        <div className="flex min-h-0 flex-col gap-3">
          <section className="flex min-h-0 flex-1 flex-col overflow-hidden rounded-2xl border border-slate-200 bg-white">
            <div className="flex shrink-0 items-center justify-between gap-2 border-b border-slate-100 px-4 py-2.5">
              <span className="min-w-0 text-[13px] font-bold text-slate-700">
                {mode === 'single-camera' ? '选择出镜数字人' : '选择多镜头数字人'}
                <span className={`ml-1 text-[11px] font-medium ${assets.length ? 'text-slate-400' : 'text-violet-500'}`}>
                  {assets.length ? `共 ${assets.length} 个` : '先添加可用素材'}
                </span>
              </span>
              <div className="flex shrink-0 items-center gap-2">
                <div className="relative">
                  <Search size={11} className="pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2 text-slate-300" />
                  <input
                    value={searchQuery}
                    onChange={(event) => setSearchQuery(event.target.value)}
                    placeholder="搜索数字人"
                    className="h-8 w-36 rounded-lg border border-slate-200 bg-slate-50/70 pl-7 pr-2 text-[12px] text-slate-700 outline-none transition placeholder:text-slate-300 focus:border-violet-300"
                  />
                </div>
                <button
                  type="button"
                  onClick={openAssetPicker}
                  className="flex h-8 items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 text-[12px] font-bold text-slate-600 transition hover:border-violet-200 hover:bg-violet-50/40 hover:text-violet-700"
                >
                  <Maximize2 size={12} className="text-violet-500" />
                  展开选择
                </button>
                <button
                  type="button"
                  onClick={() => openDigitalHumanCenter(mode)}
                  className="flex h-8 items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 text-[12px] font-bold text-slate-600 transition hover:border-violet-200 hover:bg-violet-50/40 hover:text-violet-700"
                >
                  <UserPlus size={12} className="text-violet-500" />
                  添加数字人
                </button>
              </div>
            </div>

            <div className="custom-scrollbar min-h-0 flex-1 overflow-y-auto p-3">
              {assetsLoading ? (
                <div className="flex h-full items-center justify-center gap-2 text-xs font-bold text-slate-400">
                  <Loader2 size={14} className="animate-spin text-violet-500" />
                  正在加载数字人资产...
                </div>
              ) : visibleAssets.length ? (
                <div
                  className={mode === 'multi-camera' ? 'grid content-start justify-start gap-4' : 'grid grid-cols-4 gap-3'}
                  style={mode === 'multi-camera' ? { gridTemplateColumns: 'repeat(auto-fill, minmax(116px, 124px))' } : undefined}
                >
                  {visibleAssets.map(item => {
                    if (mode === 'multi-camera') {
                      return (
                        <MultiCameraCard
                          key={item.id}
                          item={item as VideoGroupItem}
                          active={item.id === selectedGroupId}
                          onClick={() => {
                            if (item.id !== selectedGroupId) invalidateGeneratedMetahuman();
                            setSelectedGroupId(item.id);
                          }}
                        />
                      );
                    }
                    return (
                      <SingleCameraCard
                        key={item.id}
                        item={item as DigitalHumanItem}
                        active={item.id === selectedSingleId}
                        onClick={() => {
                          if (item.id !== selectedSingleId) invalidateGeneratedMetahuman();
                          setSelectedSingleId(item.id);
                        }}
                      />
                    );
                  })}
                </div>
              ) : (
                <button
                  type="button"
                  onClick={() => openDigitalHumanCenter(mode)}
                  className="flex h-full min-h-[260px] w-full flex-col items-center justify-center rounded-xl border border-dashed border-slate-300 bg-slate-50/40 text-center text-slate-400 transition hover:border-violet-300 hover:bg-violet-50/40 hover:text-violet-500"
                >
                  <UserPlus size={34} className="mb-3" />
                  <span className="text-sm font-black text-slate-700">暂无可用数字人</span>
                  <span className="mt-1 text-xs font-bold text-slate-400">先去数字分身管理添加素材</span>
                </button>
              )}
            </div>
          </section>

          <section className="shrink-0 rounded-2xl border border-slate-200 bg-white px-4 py-3">
            <div className="mb-2.5 text-[13px] font-bold text-slate-700">高级能力设置</div>
            {mode === 'multi-camera' && (
              <div className="mb-2.5 grid grid-cols-4 gap-2">
                {CUT_TEMPOS.map(option => {
                  const active = cutTempo === option.value;
                  return (
                    <button
                      key={option.value}
                      type="button"
                      disabled={generating}
                      onClick={() => {
                        if (option.value !== cutTempo) invalidateGeneratedMetahuman();
                        setCutTempo(option.value);
                      }}
                      className={`rounded-lg border px-2.5 py-1.5 text-left transition disabled:cursor-not-allowed disabled:opacity-60 ${active ? 'border-violet-300 bg-violet-50 text-violet-700' : 'border-slate-200 bg-white text-slate-600 hover:border-violet-200'}`}
                    >
                      <span className="block truncate text-[11px] font-bold">{option.label}</span>
                      <span className="block text-[10px] font-medium text-slate-400">{option.range}</span>
                    </button>
                  );
                })}
              </div>
            )}
            <div className="grid grid-cols-2 gap-2.5">
              <ToggleButton icon={<Sparkles size={11} />} label="超清人像" active={enableGfpgan} disabled={generating} onClick={() => { invalidateGeneratedMetahuman(); setEnableGfpgan(!enableGfpgan); }} />
              <ToggleButton icon={<Video size={11} />} label="动作衍生" active={enableMotion} disabled={generating} onClick={() => { invalidateGeneratedMetahuman(); setEnableMotion(!enableMotion); }} />
              <ToggleButton icon={<Shuffle size={11} />} label="随机起始" active={randomTrim} disabled={generating} onClick={() => { invalidateGeneratedMetahuman(); setRandomTrim(!randomTrim); }} />
              <ToggleButton icon={<Repeat size={11} />} label="正序循环" active={pingpongLoop} disabled={generating} onClick={() => { invalidateGeneratedMetahuman(); setPingpongLoop(!pingpongLoop); }} />
            </div>
            <div className="mt-2.5 grid grid-cols-2 gap-2.5">
              <InlineSelect
                label="Batch Size"
                value={String(batchSize)}
                disabled={generating}
                onChange={(value) => setBatchSize(Number(value))}
                options={BATCH_SIZE_OPTIONS.map(value => ({ value: String(value), label: String(value) }))}
              />
              <InlineSelect
                label="贴回方式"
                value={pasteMethod}
                disabled={generating}
                onChange={(value) => {
                  if (value !== pasteMethod) invalidateGeneratedMetahuman();
                  setPasteMethod(value as PasteMethod);
                }}
                options={PASTE_METHOD_OPTIONS}
              />
            </div>
          </section>
        </div>

        <div className="flex min-h-0 flex-col gap-3">
          <section className="flex min-h-0 flex-1 flex-col overflow-hidden rounded-2xl border border-slate-200 bg-white">
            <div className="flex shrink-0 items-center justify-between border-b border-slate-100 px-4 py-2.5">
              <span className="text-[13px] font-bold text-slate-700">预览</span>
              <div className="flex items-center gap-2">
                {generatedPreviewUrl && (
                  <a
                    href={generatedPreviewUrl}
                    download
                    className="flex h-7 items-center gap-1 rounded-lg border border-slate-200 bg-white px-2.5 text-[11px] font-bold text-slate-600 transition hover:border-violet-200 hover:bg-violet-50 hover:text-violet-700"
                  >
                    <Download size={12} />
                    下载
                  </a>
                )}
              </div>
            </div>
            <div className="flex min-h-0 flex-1 items-center justify-center bg-zinc-950 p-4">
              <div className="relative flex aspect-[9/16] h-full max-h-[420px] items-center justify-center overflow-hidden rounded-xl bg-zinc-900">
                {generatedPreviewUrl ? (
                  <video
                    controls
                    src={generatedPreviewUrl}
                    preload="metadata"
                    className="h-full w-full bg-black object-contain"
                    onLoadedMetadata={(event) => {
                      const nextDuration = Number(event.currentTarget.duration);
                      if (!generatedDuration && Number.isFinite(nextDuration) && nextDuration > 0) {
                        setGeneratedDuration(nextDuration);
                      }
                    }}
                  />
                ) : selectedSingle ? (
                  <>
                    <LazyThumb src={resolveDigitalHumanThumbnailUrl(selectedSingle.id)} alt={selectedSingle.name} className="h-full w-full object-cover object-top opacity-90" />
                    <span className="absolute bottom-2 left-2 rounded bg-black/55 px-2 py-0.5 text-[10px] font-bold text-white/90">{selectedSingle.name} · 预览</span>
                  </>
                ) : previewGroupVideos.length ? (
                  <>
                    <div className="grid h-full w-full grid-cols-2 gap-1 bg-zinc-900 p-1">
                      {previewGroupVideos.map((video, index) => (
                        <div key={`${video.filename}_${index}_preview`} className="relative overflow-hidden rounded-lg bg-zinc-800">
                          {resolveVideoGroupThumbnailUrl(video.thumbnail_url) ? (
                            <LazyThumb src={resolveVideoGroupThumbnailUrl(video.thumbnail_url)} alt={video.filename} className="h-full w-full object-cover object-top opacity-90" />
                          ) : null}
                          <span className="absolute bottom-1 left-1 rounded bg-black/65 px-1.5 py-0.5 text-[9px] font-bold text-white">机位 {String.fromCharCode(65 + index)}</span>
                        </div>
                      ))}
                    </div>
                    {selectedGroup ? (
                      <span className="pointer-events-none absolute left-2 top-2 max-w-[calc(100%-16px)] truncate rounded bg-black/65 px-2 py-0.5 text-[10px] font-bold text-white/95">
                        {selectedGroup.name} · {selectedGroup.videos.length} 机位预览
                      </span>
                    ) : null}
                  </>
                ) : (
                  <div className="flex h-full w-full flex-col items-center justify-center border border-dashed border-white/15 px-6 text-center">
                    <UserPlus size={34} className="mb-3 text-white/25" />
                    <div className="text-[12px] font-bold text-white/60">选择数字人后在这里预览</div>
                  </div>
                )}
                {generating && (
                  <div className="absolute inset-0 flex flex-col items-center justify-center bg-black/65 text-white backdrop-blur-sm">
                    <Loader2 size={28} className="mb-3 animate-spin text-violet-300" />
                    <span className="text-sm font-bold">正在生成口播</span>
                  </div>
                )}
              </div>
            </div>
          </section>
        </div>
      </div>

      <div className="flex shrink-0 items-center gap-4 border-t border-slate-200/70 px-7 py-3.5">
        <Clapperboard size={16} className={generatedVideoUrl ? 'text-violet-500' : 'text-slate-300'} />
        {generatedVideoUrl ? (
          <div className="flex min-w-0 items-center gap-2">
            <span className="shrink-0 text-sm font-bold text-slate-800">口播视频</span>
            <span className="relative h-3 w-3 shrink-0 rounded-full bg-emerald-500">
              <Check size={8} strokeWidth={3} className="absolute left-1/2 top-1/2 -translate-x-1/2 -translate-y-1/2 text-white" />
            </span>
            <span className="truncate text-[12px] font-medium text-slate-400">{footerVideoMeta}</span>
          </div>
        ) : (
          <span className="text-sm font-bold text-slate-400">口播视频 · 待生成</span>
        )}
        <div className="flex-1" />
        {generateButton}
        <button
          type="button"
          disabled={!canContinue}
          onClick={goToNextStep}
          className={`flex h-10 items-center gap-2 rounded-xl px-5 text-[13px] font-bold transition ${canContinue
            ? 'bg-gradient-to-r from-violet-500 to-purple-500 text-white shadow-[0_10px_24px_rgba(139,92,246,0.30)] hover:-translate-y-0.5'
            : 'cursor-not-allowed bg-slate-100 text-slate-400'
            }`}
        >
          下一步：智能剪辑 <ArrowRight size={14} />
        </button>
      </div>
    </div>
  );
}

function SingleCameraCard({ item, active, onClick }: { item: DigitalHumanItem; active: boolean; onClick: () => void }) {
  const thumbnailUrl = resolveDigitalHumanThumbnailUrl(item.id);
  return (
    <button
      type="button"
      onClick={onClick}
      className={`overflow-hidden rounded-xl border bg-white text-left transition ${active ? 'border-violet-400 shadow-[0_6px_18px_rgba(168,85,247,0.12)]' : 'border-slate-200 hover:border-violet-300'}`}
    >
      <div className="relative aspect-[3/4] bg-gradient-to-b from-violet-100 to-slate-100">
        {thumbnailUrl ? <LazyThumb src={thumbnailUrl} alt={item.name} className="h-full w-full object-cover object-top" /> : <User size={38} className="absolute left-1/2 top-1/2 -translate-x-1/2 -translate-y-1/2 text-slate-300" />}
        {active && (
          <span className="absolute right-1.5 top-1.5 flex h-5 w-5 items-center justify-center rounded-full bg-violet-500 text-white">
            <Check size={11} strokeWidth={3} />
          </span>
        )}
      </div>
      <div className="px-2 py-1.5">
        <div className={`truncate text-[12px] font-bold ${active ? 'text-violet-700' : 'text-slate-800'}`}>{item.name}</div>
        <div className="truncate text-[10px] text-slate-400">
          {formatDuration(item.duration) || '--'}{item.resolution ? ` · ${item.resolution}` : ''}
        </div>
      </div>
    </button>
  );
}

function MultiCameraCard({ item, active, onClick }: { item: VideoGroupItem; active: boolean; onClick: () => void }) {
  const previewVideos = item.videos.slice(0, 4);
  const sideVideos = previewVideos.slice(1);
  const hiddenVideoCount = Math.max(0, item.video_count - previewVideos.length);

  const renderPreviewTile = (video: VideoGroupItem['videos'][number], index: number, className = '', showMore = false) => {
    const thumbnail = resolveVideoGroupThumbnailUrl(video.thumbnail_url);
    const labelIndex = Number.isFinite(video.index) && video.index > 0 ? video.index : index + 1;

    return (
      <div key={`${item.id}_${video.index}_${index}_step3`} className={`relative min-h-0 overflow-hidden bg-slate-800 ${className}`}>
        {thumbnail ? (
          <LazyThumb src={thumbnail} alt={video.filename || item.name} className="h-full w-full object-cover object-top transition-transform duration-500 group-hover:scale-[1.035]" />
        ) : (
          <div className="flex h-full w-full items-center justify-center text-slate-500">
            <Video size={13} />
          </div>
        )}
        <div className="absolute inset-0 bg-gradient-to-t from-black/45 via-transparent to-black/15" />
        <span className="absolute left-1.5 top-1.5 rounded bg-black/55 px-1.5 py-0.5 text-[9px] font-black text-white shadow-sm backdrop-blur-sm">
          {String.fromCharCode(64 + labelIndex)}
        </span>
        {showMore && hiddenVideoCount > 0 ? (
          <div className="absolute inset-0 flex items-center justify-center bg-black/50 text-sm font-black text-white backdrop-blur-[1px]">
            +{hiddenVideoCount}
          </div>
        ) : null}
      </div>
    );
  };

  return (
    <button
      type="button"
      onClick={onClick}
      className={`group relative isolate aspect-[3/4] w-full overflow-hidden rounded-[18px] border bg-slate-950 text-left shadow-[0_8px_20px_rgba(15,23,42,0.05)] transition duration-200 ${active ? 'border-violet-400 ring-4 ring-violet-500/15' : 'border-slate-200 hover:border-violet-200 hover:ring-4 hover:ring-violet-500/10'}`}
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
                {sideVideos.map((video, index) => renderPreviewTile(video, index + 1, 'rounded-xl', index === sideVideos.length - 1))}
              </div>
            </div>
          )}
        </div>
      ) : (
        <div className="absolute inset-0 flex items-center justify-center bg-slate-100 text-slate-300">
          <Layers size={30} />
        </div>
      )}
      <div className="absolute inset-0 bg-gradient-to-t from-black/12 via-transparent to-black/10" />
      {active ? (
        <span className="absolute right-2 top-2 flex h-6 w-6 items-center justify-center rounded-full bg-violet-500 text-white shadow-lg shadow-violet-500/25">
          <Check size={13} strokeWidth={3} />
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
  );
}

function AssetPickerModal({
  mode,
  search,
  singleItems,
  multiItems,
  selectedSingleId,
  selectedGroupId,
  onModeChange,
  onSearchChange,
  onSelectSingle,
  onSelectGroup,
  onManage,
  onClose,
  onConfirm,
}: {
  mode: Step3MetahumanMode;
  search: string;
  singleItems: DigitalHumanItem[];
  multiItems: VideoGroupItem[];
  selectedSingleId: string;
  selectedGroupId: string;
  onModeChange: (mode: Step3MetahumanMode) => void;
  onSearchChange: (value: string) => void;
  onSelectSingle: (id: string) => void;
  onSelectGroup: (id: string) => void;
  onManage: () => void;
  onClose: () => void;
  onConfirm: () => void;
}) {
  const normalizedSearch = search.trim().toLowerCase();
  const filteredSingleItems = normalizedSearch
    ? singleItems.filter(item => [item.name, item.description, item.original_filename, item.resolution].filter(Boolean).join(' ').toLowerCase().includes(normalizedSearch))
    : singleItems;
  const filteredMultiItems = normalizedSearch
    ? multiItems.filter(item => [item.name, String(item.video_count), formatDuration(item.total_duration)].filter(Boolean).join(' ').toLowerCase().includes(normalizedSearch))
    : multiItems;
  const activeItems = mode === 'single-camera' ? filteredSingleItems : filteredMultiItems;
  const totalCount = mode === 'single-camera' ? singleItems.length : multiItems.length;
  const confirmDisabled = mode === 'single-camera' ? !selectedSingleId : !selectedGroupId;

  return (
    <ModalPortal>
      <div className="fixed inset-0 z-[120] flex items-center justify-center bg-slate-950/35 px-4 backdrop-blur-sm" onClick={onClose}>
        <div
          className="flex max-h-[86vh] w-full max-w-[860px] flex-col overflow-hidden rounded-2xl bg-white shadow-[0_30px_80px_rgba(15,23,42,0.25)]"
          onClick={event => event.stopPropagation()}
        >
          <div className="flex items-center justify-between border-b border-slate-100 px-6 py-4">
            <div className="flex min-w-0 items-center gap-2">
              <Clapperboard size={18} className="shrink-0 text-violet-500" />
              <h3 className="text-lg font-black text-slate-900">展开选择数字人</h3>
              <span className="ml-2 shrink-0 text-xs text-slate-400">
                {mode === 'single-camera' ? '单镜头' : '多镜头'} · 共 {totalCount} 个
              </span>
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

          <div className="flex items-center gap-3 border-b border-slate-100 px-6 py-3">
            <div className="inline-flex items-center gap-0.5 rounded-lg bg-slate-100 p-0.5">
              <button
                type="button"
                onClick={() => onModeChange('single-camera')}
                className={`rounded-md px-3 py-1.5 text-[12px] font-bold transition ${mode === 'single-camera' ? 'bg-white text-violet-700 shadow-sm' : 'text-slate-500 hover:bg-white/70'}`}
              >
                单镜头
              </button>
              <button
                type="button"
                onClick={() => onModeChange('multi-camera')}
                className={`rounded-md px-3 py-1.5 text-[12px] font-bold transition ${mode === 'multi-camera' ? 'bg-white text-violet-700 shadow-sm' : 'text-slate-500 hover:bg-white/70'}`}
              >
                多镜头
              </button>
            </div>
            <div className="relative flex-1">
              <Search size={13} className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-slate-300" />
              <input
                value={search}
                onChange={event => onSearchChange(event.target.value)}
                placeholder={mode === 'single-camera' ? '搜索数字人名称 / 分辨率' : '搜索多镜头资产'}
                className="h-9 w-full rounded-lg border border-slate-200 bg-slate-50/70 pl-9 pr-3 text-[13px] text-slate-700 outline-none transition placeholder:text-slate-300 focus:border-violet-300"
              />
            </div>
            <button
              type="button"
              onClick={onManage}
              className="flex h-9 items-center gap-1.5 rounded-lg bg-gradient-to-r from-violet-500 to-purple-500 px-4 text-[12px] font-bold text-white shadow-[0_10px_24px_rgba(139,92,246,0.25)] transition hover:-translate-y-0.5"
            >
              <Clapperboard size={12} />
              去管理
            </button>
          </div>

          <div className="custom-scrollbar min-h-[280px] overflow-y-auto px-6 py-4">
            {activeItems.length ? (
              <div
                className={mode === 'multi-camera' ? 'grid content-start justify-start gap-4' : 'grid grid-cols-5 gap-3'}
                style={mode === 'multi-camera' ? { gridTemplateColumns: 'repeat(auto-fill, minmax(128px, 144px))' } : undefined}
              >
                {mode === 'single-camera'
                  ? filteredSingleItems.map(item => (
                    <SingleCameraCard
                      key={item.id}
                      item={item}
                      active={item.id === selectedSingleId}
                      onClick={() => onSelectSingle(item.id)}
                    />
                  ))
                  : filteredMultiItems.map(item => (
                    <MultiCameraCard
                      key={item.id}
                      item={item}
                      active={item.id === selectedGroupId}
                      onClick={() => onSelectGroup(item.id)}
                    />
                  ))}
              </div>
            ) : (
              <div className="flex min-h-[280px] flex-col items-center justify-center rounded-xl border border-dashed border-slate-200 bg-slate-50/50 text-center">
                <UserPlus size={34} className="mb-3 text-slate-300" />
                <div className="text-[13px] font-bold text-slate-600">没有匹配的数字人</div>
                <div className="mt-1 text-[12px] text-slate-400">可以换个关键词，或去管理页添加素材。</div>
              </div>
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
              disabled={confirmDisabled}
              className="rounded-lg bg-gradient-to-r from-violet-500 to-purple-500 px-5 py-2 text-sm font-bold text-white shadow-[0_10px_24px_rgba(139,92,246,0.30)] transition hover:-translate-y-0.5 disabled:cursor-not-allowed disabled:translate-y-0 disabled:opacity-50"
            >
              使用该数字人
            </button>
          </div>
        </div>
      </div>
    </ModalPortal>
  );
}

function ToggleButton({
  icon,
  label,
  active,
  disabled,
  onClick,
}: {
  icon: React.ReactNode;
  label: string;
  active: boolean;
  disabled?: boolean;
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      disabled={disabled}
      onClick={onClick}
      className={`flex items-center justify-between rounded-lg border px-3 py-2 text-[12px] font-bold transition disabled:cursor-not-allowed disabled:opacity-60 ${active ? 'border-violet-300 bg-violet-50 text-violet-700' : 'border-slate-200 bg-white text-slate-600 hover:border-violet-200'}`}
    >
      <span className="flex min-w-0 items-center gap-1.5">
        <span className={active ? 'text-violet-500' : 'text-slate-400'}>{icon}</span>
        <span className="truncate">{label}</span>
      </span>
      <span className={`flex h-4 w-7 shrink-0 items-center rounded-full px-0.5 ${active ? 'bg-violet-500' : 'bg-slate-200'}`}>
        <span className={`h-3 w-3 rounded-full bg-white transition ${active ? 'ml-auto' : ''}`} />
      </span>
    </button>
  );
}

function InlineSelect({
  label,
  value,
  options,
  disabled,
  onChange,
}: {
  label: string;
  value: string;
  options: Array<{ value: string; label: string }>;
  disabled?: boolean;
  onChange: (value: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const wrapperRef = useRef<HTMLDivElement | null>(null);
  const selectedOption = options.find(option => option.value === value) ?? options[0];

  useEffect(() => {
    if (!open) return;
    function handlePointerDown(event: MouseEvent) {
      if (!wrapperRef.current?.contains(event.target as Node)) setOpen(false);
    }
    window.addEventListener('mousedown', handlePointerDown);
    return () => window.removeEventListener('mousedown', handlePointerDown);
  }, [open]);

  return (
    <div ref={wrapperRef} className="relative">
      <button
        type="button"
        disabled={disabled}
        onClick={() => setOpen(current => !current)}
        className={`flex w-full items-center justify-between rounded-lg border bg-white px-3 py-2 text-[12px] font-bold transition disabled:cursor-not-allowed disabled:opacity-60 ${open ? 'border-violet-300 text-violet-700 shadow-[0_0_0_3px_rgba(139,92,246,0.08)]' : 'border-slate-200 text-slate-600 hover:border-violet-200'}`}
      >
        <span>{label}</span>
        <span className="flex min-w-0 items-center gap-1.5 pl-2 text-right text-slate-700">
          <span className="truncate">{selectedOption?.label ?? value}</span>
          <ChevronDown size={11} className={`shrink-0 text-slate-300 transition ${open ? 'rotate-180 text-violet-400' : ''}`} />
        </span>
      </button>
      {open && (
        <div className="absolute bottom-full left-0 right-0 z-30 mb-1 overflow-hidden rounded-lg border border-slate-200 bg-white py-1 shadow-[0_12px_30px_rgba(15,23,42,0.12)]">
          {options.map(option => {
            const active = option.value === value;
            return (
              <button
                key={option.value}
                type="button"
                onClick={() => {
                  onChange(option.value);
                  setOpen(false);
                }}
                className={`flex h-8 w-full items-center justify-between px-3 text-left text-[12px] font-bold transition ${active ? 'bg-violet-50 text-violet-700' : 'text-slate-600 hover:bg-slate-50'}`}
              >
                <span className="truncate">{option.label}</span>
                {active && <Check size={13} className="shrink-0 text-violet-500" />}
              </button>
            );
          })}
        </div>
      )}
    </div>
  );
}

export function Step3ModeTabs({
  value,
  onChange,
  disabled,
}: {
  value: Step3MetahumanMode;
  onChange: (mode: Step3MetahumanMode) => void;
  disabled?: boolean;
}) {
  return (
    <div className="inline-flex items-center gap-1 rounded-lg border border-slate-100 bg-slate-50/70 p-1">
      <button
        type="button"
        disabled={disabled}
        onClick={() => onChange('single-camera')}
        className={`flex h-8 items-center gap-1.5 rounded-md px-3 text-[12px] transition disabled:cursor-not-allowed disabled:opacity-60 ${value === 'single-camera' ? 'bg-white font-bold text-slate-800 shadow-sm' : 'font-semibold text-slate-500 hover:bg-white/60'}`}
      >
        <i className={`fa-solid fa-user text-[11px] ${value === 'single-camera' ? 'text-violet-600' : 'text-slate-400'}`} />
        单镜头数字人
      </button>
      <button
        type="button"
        disabled={disabled}
        onClick={() => onChange('multi-camera')}
        className={`flex h-8 items-center gap-1.5 rounded-md px-3 text-[12px] transition disabled:cursor-not-allowed disabled:opacity-60 ${value === 'multi-camera' ? 'bg-white font-bold text-slate-800 shadow-sm' : 'font-semibold text-slate-500 hover:bg-white/60'}`}
      >
        <i className={`fa-solid fa-users text-[11px] ${value === 'multi-camera' ? 'text-pink-500' : 'text-slate-400'}`} />
        多镜头数字人
      </button>
    </div>
  );
}
