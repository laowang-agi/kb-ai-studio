import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { useNavigate } from 'react-router-dom';
import { ArrowRight, Check, Download, Loader2, Music, Pause, Play, Plus, RotateCw, Shuffle, Wand2 } from 'lucide-react';
import {
  listBgmLibraryItems,
  generateBgmTask,
  resolveBgmLibraryAudioUrl,
  resolveBgmVideoUrl,
  type BgmLibraryItem,
  type GenerateBgmTaskResult,
} from '../../../../api/bgmLibrary';
import { getProject, updateProjectStep } from '../../../../api/project';
import { useToast } from '../../../feedback/ToastContext';
import { useCreation } from '../../CreationContext';
import { RangeSliderField } from '../../../controls/RangeSliderField';
import { addWorkflowReturnTo, buildWorkflowReturnTo } from '../../../navigation/workflowReturn';
import { formatTaskPollErrorDetail, useTaskPolling } from '../../../tasks/useTaskPolling';
import StepPreviewEmptyState, { PREVIEW_EMPTY_COPY } from '../StepPreviewEmptyState';
import { WORKFLOW_STEP_DEFAULTS } from '../../../../config/workflowStepDefaults';
import {
  isStep2TtsUsable,
  isStep3MetahumanUsable,
  readGeneratedAt,
  readSourceGeneratedAt,
  sourceVersionMatches,
  videoPathMatchesSource,
} from '../../stepChainValidity';
import { resolveBgmDraftSelection } from './step6BgmDraft';

export type Step6SaveState = 'idle' | 'saving' | 'saved' | 'error';
type StepStatus = 'idle' | 'processing' | 'completed' | 'error' | string;
type Step6PreviewMode = 'preview' | 'result';

type Props = {
  onBusyChange?: (busy: boolean, message?: { title: string; detail: string }) => void;
  onSaveStateChange?: (state: Step6SaveState) => void;
  onTopControlsChange?: (node: ReactNode | null) => void;
};

const STEP_KEY = 'step6_bgm';
const SAVE_DEBOUNCE_MS = 1200;
const POLL_MS = 1500;
const STEP_DEFAULTS = WORKFLOW_STEP_DEFAULTS.step6_bgm;
const DEFAULT_BGM_VOLUME = STEP_DEFAULTS.bgm_volume;
const ORIGINAL_VOLUME = 1.0;

function formatClock(seconds: number): string {
  const total = Math.max(0, Math.round(seconds || 0));
  return `${String(Math.floor(total / 60)).padStart(2, '0')}:${String(total % 60).padStart(2, '0')}`;
}

function normalizeVideoPathForCompare(value: string) {
  return value.replace(/\\/g, '/').replace(/[?#].*$/, '').trim();
}

export default function Step6Bgm({ onBusyChange, onSaveStateChange, onTopControlsChange }: Props) {
  const { projectName, goToNextStep, setCurrentStep, flushActiveDraft, registerActiveDraftFlush } = useCreation();
  const navigate = useNavigate();
  const { showError, showInfo, showSuccess } = useToast();

  const [missingUpstreamStep, setMissingUpstreamStep] = useState<2 | 3>(3);

  const bgmAudioRef = useRef<HTMLAudioElement | null>(null);
  const restoringRef = useRef(false);
  const baselineRef = useRef('');
  const persistAfterRestoreRef = useRef(false);

  const [bgmLibraryItems, setBgmLibraryItems] = useState<BgmLibraryItem[]>([]);
  const [bgmLibraryLoading, setBgmLibraryLoading] = useState(false);
  const [bgmUseRandom, setBgmUseRandom] = useState(STEP_DEFAULTS.use_random_bgm);
  const [selectedBgmLibraryItemId, setSelectedBgmLibraryItemId] = useState(STEP_DEFAULTS.bgm_library_entry_id);
  const [bgmName, setBgmName] = useState(STEP_DEFAULTS.bgm_name);
  const [bgmAudioPath, setBgmAudioPath] = useState('');
  const [bgmMusicVolume, setBgmMusicVolume] = useState(DEFAULT_BGM_VOLUME);
  const [bgmSkip, setBgmSkip] = useState(STEP_DEFAULTS.skip_bgm);
  const [bgmPlayingItemId, setBgmPlayingItemId] = useState<string | null>(null);

  const [bgmTaskId, setBgmTaskId] = useState<string | null>(null);
  const [bgmGenerating, setBgmGenerating] = useState(false);
  const [bgmStatus, setBgmStatus] = useState<StepStatus>('idle');
  const [bgmError, setBgmError] = useState('');
  const [bgmGeneratedVideoUrl, setBgmGeneratedVideoUrl] = useState('');
  const [bgmGeneratedAt, setBgmGeneratedAt] = useState<number | null>(null);
  const [bgmProjectVideoPath, setBgmProjectVideoPath] = useState('');
  const [bgmViewMode, setBgmViewMode] = useState<Step6PreviewMode>('preview');

  const [bgmSourceVideoPath, setBgmSourceVideoPath] = useState('');
  const [bgmSourceVideoLabel, setBgmSourceVideoLabel] = useState('');
  const [bgmSourceGeneratedAt, setBgmSourceGeneratedAt] = useState<number | null>(null);

  const [saveState, setSaveState] = useState<Step6SaveState>('idle');

  const selectedBgmItem = useMemo(
    () => bgmLibraryItems.find(item => item.id === selectedBgmLibraryItemId) || null,
    [bgmLibraryItems, selectedBgmLibraryItemId],
  );
  const sourcePreviewUrl = useMemo(() => (bgmSourceVideoPath ? resolveBgmVideoUrl(bgmSourceVideoPath, projectName) : ''), [bgmSourceVideoPath, projectName]);
  const generatedPreviewUrl = useMemo(() => (bgmGeneratedVideoUrl ? resolveBgmVideoUrl(bgmGeneratedVideoUrl, projectName) : ''), [bgmGeneratedVideoUrl, projectName]);
  const canShowResultPreview = Boolean(!bgmSkip && generatedPreviewUrl);
  const canSwitchPreview = Boolean(canShowResultPreview && sourcePreviewUrl);
  const activePreviewMode: Step6PreviewMode = canShowResultPreview && (!sourcePreviewUrl || bgmViewMode === 'result') ? 'result' : 'preview';
  const activePreviewUrl = activePreviewMode === 'result' ? generatedPreviewUrl : sourcePreviewUrl;
  const isResultPreview = activePreviewMode === 'result';

  const buildPayload = useCallback((overrides?: Record<string, unknown>) => {
    const completed = Boolean(bgmSourceVideoPath) && (bgmSkip || Boolean(bgmGeneratedVideoUrl));
    return {
      completed,
      status: bgmSkip && bgmSourceVideoPath ? 'completed' : completed ? 'completed' : bgmGenerating ? 'processing' : 'draft',
      skip_bgm: bgmSkip,
      use_random_bgm: bgmUseRandom,
      bgm_library_entry_id: bgmUseRandom ? '' : selectedBgmLibraryItemId,
      bgm_name: bgmUseRandom ? '' : bgmName,
      bgm_audio_path: bgmUseRandom ? '' : bgmAudioPath,
      bgm_volume: bgmMusicVolume,
      task_id: bgmTaskId || '',
      source_video_path: bgmSourceVideoPath,
      source_video_label: bgmSourceVideoLabel,
      source_generated_at: bgmSourceGeneratedAt,
      generated_video_url: bgmGeneratedVideoUrl,
      project_video_path: bgmProjectVideoPath,
      generated_at: bgmGeneratedAt,
      error_message: bgmError,
      ...overrides,
    };
  }, [bgmSkip, bgmGeneratedVideoUrl, bgmGenerating, bgmUseRandom, selectedBgmLibraryItemId, bgmName, bgmAudioPath, bgmMusicVolume, bgmTaskId, bgmSourceVideoPath, bgmSourceVideoLabel, bgmSourceGeneratedAt, bgmProjectVideoPath, bgmGeneratedAt, bgmError]);

  const serializedDraft = useMemo(() => JSON.stringify(buildPayload()), [buildPayload]);

  const flushDraft = useCallback(async () => {
    if (!projectName) return;
    if (restoringRef.current) throw new Error('背景音乐设置正在恢复，请稍后重试');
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
    onBusyChange?.(bgmGenerating, { title: '背景音乐合成中', detail: '完成前请不要切换项目或修改关键参数。' });
  }, [bgmGenerating, onBusyChange]);

  useEffect(() => {
    onSaveStateChange?.(saveState);
    return () => onSaveStateChange?.('idle');
  }, [onSaveStateChange, saveState]);

  useEffect(() => {
    return () => {
      if (bgmAudioRef.current) {
        bgmAudioRef.current.pause();
        bgmAudioRef.current.currentTime = 0;
      }
    };
  }, []);

  const invalidateGeneratedBgm = useCallback(() => {
    if (bgmGeneratedVideoUrl || bgmProjectVideoPath || bgmGeneratedAt !== null) {
      setBgmGeneratedVideoUrl('');
      setBgmProjectVideoPath('');
      setBgmGeneratedAt(null);
      setBgmViewMode('preview');
      setBgmStatus('idle');
    }
  }, [bgmGeneratedAt, bgmGeneratedVideoUrl, bgmProjectVideoPath]);

  // 加载音乐库
  useEffect(() => {
    let cancelled = false;
    setBgmLibraryLoading(true);
    void listBgmLibraryItems()
      .then(items => { if (!cancelled) setBgmLibraryItems(items); })
      .catch(() => undefined)
      .finally(() => { if (!cancelled) setBgmLibraryLoading(false); });
    return () => { cancelled = true; };
  }, []);

  // 项目恢复
  useEffect(() => {
    if (!projectName) {
      baselineRef.current = '';
      persistAfterRestoreRef.current = false;
      setBgmSourceVideoPath(''); setBgmSourceVideoLabel(''); setBgmSourceGeneratedAt(null);
      setBgmTaskId(null); setBgmGenerating(false); setBgmStatus('idle');
      setBgmGeneratedVideoUrl(''); setBgmGeneratedAt(null); setBgmSkip(STEP_DEFAULTS.skip_bgm);
      setBgmProjectVideoPath(''); setBgmViewMode('preview');
      setBgmUseRandom(STEP_DEFAULTS.use_random_bgm); setSelectedBgmLibraryItemId(STEP_DEFAULTS.bgm_library_entry_id); setBgmMusicVolume(DEFAULT_BGM_VOLUME);
      return;
    }
    let cancelled = false;
    restoringRef.current = true;
    baselineRef.current = '';
    persistAfterRestoreRef.current = false;
    setSaveState('idle');

    getProject(projectName)
      .then(project => {
        if (cancelled) return;
        const step3 = (project.steps?.step3_metahuman ?? {}) as Record<string, unknown>;
        const step4 = (project.steps?.step4_smart_edit ?? {}) as Record<string, unknown>;
        const step5 = (project.steps?.step5_subtitle ?? {}) as Record<string, unknown>;
        const step6 = (project.steps?.[STEP_KEY] ?? {}) as Record<string, unknown>;

        const ttsUsable = isStep2TtsUsable(project.steps as Record<string, Record<string, unknown>>);
        const metahumanUsable = isStep3MetahumanUsable(project.steps as Record<string, Record<string, unknown>>);
        setMissingUpstreamStep(ttsUsable ? 3 : 2);
        const subtitleSkip = Boolean(step5.skip_subtitle);
        const smartEditSkip = Boolean(step4.skip_smart_edit);
        const subtitlePath = String(step5.project_video_path || step5.generated_video_url || '');
        const smartEditPath = String(step4.project_video_path || step4.generated_video_url || '');
        const metahumanPath = metahumanUsable ? String(step3.project_video_path || step3.generated_video_url || '') : '';
        const metahumanGeneratedAt = metahumanUsable ? readGeneratedAt(step3) : null;
        const smartEditGeneratedAt = readGeneratedAt(step4);
        const subtitleGeneratedAt = readGeneratedAt(step5);

        const smartEditUsable = metahumanUsable
          && !smartEditSkip
          && Boolean(smartEditPath)
          && videoPathMatchesSource(String(step4.source_video_path || ''), metahumanPath)
          && sourceVersionMatches(step4, metahumanGeneratedAt);
        const subtitleExpectedSourcePath = smartEditUsable ? smartEditPath : metahumanPath;
        const subtitleExpectedSourceGeneratedAt = smartEditUsable ? smartEditGeneratedAt : metahumanGeneratedAt;
        const subtitleUsable = metahumanUsable
          && !subtitleSkip
          && Boolean(subtitlePath)
          && videoPathMatchesSource(String(step5.source_video_path || ''), subtitleExpectedSourcePath)
          && sourceVersionMatches(step5, subtitleExpectedSourceGeneratedAt);

        let sourcePath = '';
        let sourceLabel = '';
        let sourceGeneratedAt: number | null = null;
        if (subtitleUsable) { sourcePath = subtitlePath; sourceLabel = '字幕成片'; sourceGeneratedAt = subtitleGeneratedAt; }
        else if (smartEditUsable) { sourcePath = smartEditPath; sourceLabel = '智能剪辑'; sourceGeneratedAt = smartEditGeneratedAt; }
        else if (metahumanPath) { sourcePath = metahumanPath; sourceLabel = '生成口播'; sourceGeneratedAt = metahumanGeneratedAt; }

        const restoredSkip = Boolean(step6.skip_bgm);
        const restoredGeneratedVideoUrl = String(step6.generated_video_url || '');
        const restoredGeneratedAt = readGeneratedAt(step6);
        const restoredSourceVideoPath = String(step6.source_video_path || '');
        const restoredSourceVideoLabel = String(step6.source_video_label || '');
        const restoredSourceGeneratedAt = readSourceGeneratedAt(step6);
        const upstreamMissing = !sourcePath && Boolean(restoredGeneratedVideoUrl || restoredSourceVideoPath || restoredSkip);
        const sourcePathChanged = Boolean(sourcePath)
          && Boolean(restoredSourceVideoPath)
          && normalizeVideoPathForCompare(restoredSourceVideoPath) !== normalizeVideoPathForCompare(sourcePath);
        const sourceVersionChanged = Boolean(sourcePath)
          && sourceGeneratedAt !== null
          && Boolean(restoredSourceVideoPath || restoredGeneratedVideoUrl)
          && (
            restoredSourceGeneratedAt !== null
              ? restoredSourceGeneratedAt !== sourceGeneratedAt
              : restoredGeneratedAt === null || restoredGeneratedAt < sourceGeneratedAt
          );
        const legacySourceVersionChanged = Boolean(sourcePath)
          && !restoredSourceVideoPath
          && Boolean(restoredGeneratedVideoUrl)
          && sourceGeneratedAt !== null
          && restoredGeneratedAt !== null
          && restoredGeneratedAt < sourceGeneratedAt;
        const sourceChanged = upstreamMissing || sourcePathChanged || sourceVersionChanged || legacySourceVersionChanged;
        persistAfterRestoreRef.current = sourceChanged;
        const nextSkip = upstreamMissing ? false : restoredSkip;
        const shouldKeepGeneratedResult = Boolean(restoredGeneratedVideoUrl) && !nextSkip && !sourceChanged;
        const shouldRestoreTask = Boolean(step6.task_id) && !nextSkip && !sourceChanged && !restoredGeneratedVideoUrl;
        const shouldUseRestoredSource = Boolean(restoredSourceVideoPath) && shouldKeepGeneratedResult;
        const restoredBgmSelection = resolveBgmDraftSelection(step6);

        setBgmSourceVideoPath(shouldUseRestoredSource ? restoredSourceVideoPath : sourcePath);
        setBgmSourceVideoLabel(shouldUseRestoredSource ? restoredSourceVideoLabel : sourceLabel);
        setBgmSourceGeneratedAt(sourceGeneratedAt);
        setBgmSkip(nextSkip);
        setBgmUseRandom(restoredBgmSelection.useRandom);
        setSelectedBgmLibraryItemId(restoredBgmSelection.entryId);
        setBgmName(restoredBgmSelection.name);
        setBgmAudioPath(restoredBgmSelection.audioPath);
        setBgmMusicVolume(typeof step6.bgm_volume === 'number' ? (step6.bgm_volume as number) : DEFAULT_BGM_VOLUME);
        setBgmTaskId(shouldRestoreTask ? String(step6.task_id) : null);
        setBgmGeneratedVideoUrl(shouldKeepGeneratedResult ? restoredGeneratedVideoUrl : '');
        setBgmGeneratedAt(shouldKeepGeneratedResult ? restoredGeneratedAt : null);
        setBgmProjectVideoPath(shouldKeepGeneratedResult ? String(step6.project_video_path || '') : '');
        setBgmViewMode(shouldKeepGeneratedResult ? 'result' : 'preview');
        setBgmError(sourceChanged ? '' : String(step6.error_message || ''));
        setBgmGenerating(shouldRestoreTask);
        setBgmStatus(shouldKeepGeneratedResult ? String(step6.status || 'idle') : 'idle');
      })
      .catch(error => { if (!cancelled) showError(error instanceof Error ? error.message : '加载背景音乐配置失败'); })
      .finally(() => { if (!cancelled) restoringRef.current = false; });

    return () => { cancelled = true; };
  }, [projectName, showError]);

  // 轮询合成结果
  useTaskPolling<GenerateBgmTaskResult>({
    taskId: bgmTaskId,
    intervalMs: POLL_MS,
    onTask: async (task) => {
        if (task.status === 'pending' || task.status === 'running') return;
        if (task.status === 'completed' && task.result) {
          setBgmTaskId(null);
          setBgmGenerating(false);
          const nextAt = Date.now();
          setBgmGeneratedVideoUrl(task.result.video_url || '');
          setBgmProjectVideoPath(task.result.project_video_path || '');
          setBgmGeneratedAt(nextAt);
          setBgmViewMode('result');
          if (task.result.bgm_name) setBgmName(task.result.bgm_name);
          if (task.result.bgm_audio_path) setBgmAudioPath(task.result.bgm_audio_path);
          if (task.result.bgm_library_entry_id) setSelectedBgmLibraryItemId(task.result.bgm_library_entry_id);
          setBgmStatus('completed');
          setBgmError('');
          setSaveState('saved');
          showSuccess('背景音乐添加完成');
          if (projectName) {
            await updateProjectStep(projectName, {
              step_key: STEP_KEY,
              updates: buildPayload({ generated_video_url: task.result.video_url, project_video_path: task.result.project_video_path, generated_at: nextAt, task_id: '', status: 'completed', bgm_name: task.result.bgm_name, bgm_audio_path: task.result.bgm_audio_path }),
            });
          }
          return;
        }
        setBgmTaskId(null);
        setBgmGenerating(false);
        setBgmStatus('error');
        setBgmError(task.error || '背景音乐合成失败');
        setSaveState('error');
        showError(task.error || '背景音乐合成失败');
    },
    onNoticeablePollError: (error) => {
      showError(`背景音乐任务状态查询失败，正在重试中${formatTaskPollErrorDetail(error)}`);
    },
  });

  // 防抖保存
  useEffect(() => {
    if (!projectName || restoringRef.current || bgmGenerating || bgmTaskId) return;
    if (!baselineRef.current) {
      if (persistAfterRestoreRef.current) {
        baselineRef.current = '__restore_needs_save__';
        persistAfterRestoreRef.current = false;
      } else {
        baselineRef.current = serializedDraft;
        return;
      }
    }
    if (baselineRef.current === serializedDraft) { if (saveState === 'saving') setSaveState('saved'); return; }
    setSaveState('saving');
    const timer = window.setTimeout(() => {
      void flushDraft().catch(() => undefined);
    }, SAVE_DEBOUNCE_MS);
    return () => window.clearTimeout(timer);
  }, [flushDraft, projectName, saveState, serializedDraft, bgmGenerating, bgmTaskId]);

  async function toggleBgmPreview(item: BgmLibraryItem) {
    if (bgmSkip) return;
    const audio = bgmAudioRef.current;
    if (!audio) return;
    const url = resolveBgmLibraryAudioUrl(item.audioUrl);
    if (bgmPlayingItemId === item.id) {
      audio.pause(); audio.currentTime = 0; setBgmPlayingItemId(null);
      return;
    }
    if (audio.src !== url) audio.src = url;
    audio.currentTime = 0;
    setBgmPlayingItemId(item.id);
    await audio.play().catch(() => setBgmPlayingItemId(null));
  }

  function selectBgmItem(item: BgmLibraryItem) {
    if (bgmSkip) return;
    if (bgmUseRandom || item.id !== selectedBgmLibraryItemId) {
      invalidateGeneratedBgm();
    }
    setBgmUseRandom(false);
    setSelectedBgmLibraryItemId(item.id);
    setBgmName(item.name);
    setBgmAudioPath(item.audioUrl);
  }

  async function openBgmLibraryCenter() {
    if (bgmSkip) return;
    try {
      await flushDraft();
    } catch (error) {
      showError(error instanceof Error ? error.message : '保存当前背景音乐设置失败');
      return;
    }
    navigate(addWorkflowReturnTo('/voices?section=bgm-library', buildWorkflowReturnTo(projectName, 6)));
  }

  async function persistDraft() {
    await flushDraft();
  }

  async function handleGenerateBgm() {
    if (!projectName) return;
    if (!bgmSourceVideoPath) { showInfo('请先准备源视频'); return; }
    if (!bgmLibraryLoading && bgmLibraryItems.length === 0) {
      showInfo('背景音乐库为空，请先去声音中心上传背景音乐，或开启「跳过背景音乐」');
      return;
    }
    if (!bgmUseRandom && !selectedBgmLibraryItemId) { showInfo('请选择一首背景音乐，或开启随机'); return; }
    setBgmGenerating(true);
    setBgmStatus('processing');
    setBgmError('');
    setBgmGeneratedVideoUrl('');
    setBgmProjectVideoPath('');
    setBgmGeneratedAt(null);
    setBgmViewMode('preview');
    try {
      const task = await generateBgmTask({
        project_name: projectName,
        video_path: bgmSourceVideoPath,
        source_generated_at: bgmSourceGeneratedAt,
        random_bgm: bgmUseRandom,
        bgm_library_entry_id: bgmUseRandom ? undefined : selectedBgmLibraryItemId,
        bgm_volume: bgmMusicVolume,
        original_volume: ORIGINAL_VOLUME,
      });
      setBgmTaskId(task.task_id);
      setSaveState('saving');
      await updateProjectStep(projectName, { step_key: STEP_KEY, updates: buildPayload({ task_id: task.task_id, status: 'processing', generated_video_url: '', project_video_path: '', generated_at: null }) });
    } catch (error) {
      setBgmGenerating(false);
      setBgmStatus('error');
      const msg = error instanceof Error ? error.message : '背景音乐合成启动失败';
      setBgmError(msg);
      setSaveState('error');
      showError(msg);
    }
  }

  async function handleNext() {
    try { await persistDraft(); goToNextStep(); }
    catch (error) { showError(error instanceof Error ? error.message : '保存失败'); }
  }

  const playingItem = bgmPlayingItemId ? bgmLibraryItems.find(item => item.id === bgmPlayingItemId) : null;
  const bgmEditingLocked = bgmSkip;
  const canContinue = !bgmGenerating && (bgmSkip || Boolean(bgmGeneratedVideoUrl));
  const topControls = useMemo(() => (
    <div className="flex min-w-0 items-center gap-2">
      <button
        type="button"
        disabled={bgmGenerating}
        onClick={() => setBgmSkip(v => !v)}
        className={`flex h-9 items-center gap-2 rounded-lg border px-3 text-[12px] font-bold transition disabled:cursor-not-allowed disabled:opacity-60 ${bgmSkip ? 'border-violet-200 bg-violet-50 text-violet-700' : 'border-slate-200 bg-white text-slate-600 hover:border-violet-200'}`}
      >
        <span className={`flex h-5 w-9 items-center rounded-full p-0.5 transition ${bgmSkip ? 'bg-violet-500 justify-end' : 'bg-slate-300 justify-start'}`}>
          <span className="h-4 w-4 rounded-full bg-white shadow-sm" />
        </span>
        跳过背景音乐
      </button>
    </div>
  ), [bgmGenerating, bgmSkip]);

  useEffect(() => {
    onTopControlsChange?.(topControls);
    return () => onTopControlsChange?.(null);
  }, [onTopControlsChange, topControls]);

  useEffect(() => {
    if (!bgmSkip) return;
    bgmAudioRef.current?.pause();
    if (bgmAudioRef.current) bgmAudioRef.current.currentTime = 0;
    setBgmPlayingItemId(null);
    setBgmViewMode('preview');
  }, [bgmSkip]);

  useEffect(() => {
    if (!bgmGeneratedVideoUrl) setBgmViewMode('preview');
  }, [bgmGeneratedVideoUrl]);

  return (
    <div className="flex min-h-0 flex-1 flex-col overflow-hidden">
      <audio ref={bgmAudioRef} className="hidden" preload="none" onEnded={() => setBgmPlayingItemId(null)} onPause={e => { if (e.currentTarget.currentTime === 0 || e.currentTarget.ended) setBgmPlayingItemId(null); }} />

      <div className="flex min-h-0 flex-1 gap-5 bg-slate-50/35 px-7 py-5">
        {/* 左：源视频预览 + 试听条 */}
        <div className="flex min-w-0 flex-1 flex-col overflow-hidden rounded-2xl border border-slate-200 bg-white">
          <div className="flex shrink-0 items-center justify-between border-b border-slate-100 px-5 py-3">
            <div className="flex min-w-0 items-center gap-2">
              <span className="text-[13px] font-bold text-slate-700">{isResultPreview ? '背景音乐结果' : '预览'}</span>
              <span className="rounded-md bg-slate-100 px-2.5 py-1 text-[11px] font-bold text-slate-500">
                {isResultPreview ? 'BGM 成片' : bgmSourceVideoLabel ? `源视频 · ${bgmSourceVideoLabel}` : '等待源视频'}
              </span>
            </div>
            <div className="flex shrink-0 items-center gap-2">
              {canShowResultPreview && generatedPreviewUrl ? (
                <a
                  href={generatedPreviewUrl}
                  download
                  className="flex h-7 items-center gap-1 rounded-lg border border-slate-200 bg-white px-2.5 text-[11px] font-bold text-slate-600 transition hover:border-violet-200 hover:bg-violet-50 hover:text-violet-700"
                >
                  <Download size={12} />
                  下载
                </a>
              ) : null}
              {canSwitchPreview ? (
                <div className="flex h-8 shrink-0 items-center rounded-lg bg-slate-100 p-0.5">
                  <button
                    type="button"
                    onClick={() => setBgmViewMode('preview')}
                    className={`flex h-7 items-center rounded-md px-3 text-[11px] font-black transition ${
                      activePreviewMode === 'preview' ? 'bg-white text-violet-600 shadow-sm' : 'text-slate-500 hover:text-slate-700'
                    }`}
                  >
                    预览
                  </button>
                  <button
                    type="button"
                    onClick={() => setBgmViewMode('result')}
                    className={`flex h-7 items-center rounded-md px-3 text-[11px] font-black transition ${
                      activePreviewMode === 'result' ? 'bg-white text-violet-600 shadow-sm' : 'text-slate-500 hover:text-slate-700'
                    }`}
                  >
                    结果
                  </button>
                </div>
              ) : null}
            </div>
          </div>
          <div className="flex min-h-0 flex-1 items-center justify-center bg-zinc-950 p-6">
            <div className="relative flex aspect-[9/16] h-full max-h-[420px] items-center justify-center overflow-hidden rounded-2xl bg-gradient-to-b from-violet-300/15 to-zinc-800 shadow-2xl ring-1 ring-white/10">
              {activePreviewUrl ? (
                <video key={activePreviewUrl} controls src={activePreviewUrl} preload="metadata" className="h-full w-full object-contain" />
              ) : (
                <StepPreviewEmptyState
                  icon={<i className="fa-solid fa-film text-2xl" />}
                  title={PREVIEW_EMPTY_COPY.title}
                  detail={missingUpstreamStep === 2 ? '请先完成第 2 步配音与第 3 步口播生成。' : '请先完成第 3 步数字人口播视频生成。'}
                  actionLabel={missingUpstreamStep === 2 ? '去第 2 步生成配音' : '去第 3 步生成口播'}
                  onAction={() => {
                    void flushActiveDraft().catch(() => undefined).finally(() => setCurrentStep(missingUpstreamStep));
                  }}
                />
              )}
            </div>
          </div>
          {/* 试听条 */}
          {!bgmSkip && playingItem && (
            <div className="shrink-0 border-t border-white/10 bg-zinc-950 px-5 py-3">
              <div className="flex items-center gap-3 rounded-lg bg-white/[0.08] px-3 py-2">
                <button onClick={() => void toggleBgmPreview(playingItem)} className="flex h-8 w-8 items-center justify-center rounded-full bg-violet-500 text-white"><Pause size={13} /></button>
                <div className="min-w-0 flex-1"><div className="truncate text-[12px] font-bold text-white/85">{playingItem.name}</div><div className="text-[10px] font-medium text-white/40">试听中 · 不影响成片，仅预览音乐</div></div>
                <span className="inline-flex items-end gap-0.5"><span className="h-1.5 w-0.5 rounded bg-violet-300" /><span className="h-3 w-0.5 rounded bg-violet-400" /><span className="h-2 w-0.5 rounded bg-violet-300" /><span className="h-3.5 w-0.5 rounded bg-violet-400" /></span>
              </div>
            </div>
          )}
        </div>

        {/* 右：音乐面板 */}
        <div className="flex w-[392px] shrink-0 flex-col overflow-hidden rounded-2xl border border-slate-200 bg-white">
          <div className="shrink-0 flex items-center justify-between border-b border-slate-100 px-4 py-2.5">
            <span className="flex items-center gap-2 text-[13px] font-bold text-slate-700"><Music size={14} className="text-violet-500" />背景音乐库</span>
            <button disabled={bgmEditingLocked} onClick={openBgmLibraryCenter} className="flex h-8 items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-2.5 text-[12px] font-bold text-slate-700 transition hover:border-violet-200 disabled:cursor-not-allowed disabled:opacity-50 disabled:hover:border-slate-200"><Plus size={11} className="text-violet-500" />添加音乐</button>
          </div>
          {/* 随机选择 */}
          <div className={`shrink-0 px-4 pt-3 transition ${bgmEditingLocked ? 'pointer-events-none opacity-50' : ''}`}>
            <button disabled={bgmEditingLocked} onClick={() => { invalidateGeneratedBgm(); setBgmUseRandom(v => !v); }} className={`flex w-full items-center justify-between rounded-xl border px-3 py-2.5 transition disabled:cursor-not-allowed ${bgmUseRandom ? 'border-violet-300 bg-violet-50' : 'border-slate-200 bg-white hover:border-violet-200'}`}>
              <span className="flex items-center gap-2.5"><span className={`flex h-8 w-8 items-center justify-center rounded-lg ${bgmUseRandom ? 'bg-violet-500 text-white' : 'bg-violet-50 text-violet-600'}`}><Shuffle size={14} /></span><span className="text-left"><span className={`block text-[13px] font-bold ${bgmUseRandom ? 'text-violet-900' : 'text-slate-800'}`}>随机选择一首</span><span className={`block text-[10px] font-medium ${bgmUseRandom ? 'text-violet-500' : 'text-slate-400'}`}>{bgmUseRandom ? '已开启 · 合成时随机' : '合成时自动随机，省心'}</span></span></span>
              <span className={`flex h-5 w-9 items-center rounded-full p-0.5 transition ${bgmUseRandom ? 'bg-violet-500 justify-end' : 'bg-slate-300 justify-start'}`}><span className="h-4 w-4 rounded-full bg-white" /></span>
            </button>
          </div>
          {/* 列表 */}
          <div className={`custom-scrollbar min-h-0 flex-1 overflow-y-auto px-4 py-3 space-y-2 transition ${bgmEditingLocked ? 'pointer-events-none opacity-50' : ''}`}>
            {bgmLibraryLoading ? (
              <div className="flex items-center justify-center gap-2 py-8 text-[12px] font-bold text-slate-400"><Loader2 size={14} className="animate-spin text-violet-400" />正在加载背景音乐…</div>
            ) : bgmLibraryItems.length === 0 ? (
              <div className="flex flex-col items-center justify-center rounded-2xl border border-slate-200 bg-white px-6 py-8 text-center">
                <div className="mb-3 flex h-12 w-12 items-center justify-center rounded-2xl bg-violet-50 text-violet-400"><Music size={20} /></div>
                <div className="text-[13px] font-bold text-slate-700">还没有可用的背景音乐</div>
                <div className="mt-1 text-[11px] text-slate-400">先去声音中心上传几首背景音乐，或开启上方「跳过背景音乐」直接进入下一步</div>
                <button disabled={bgmEditingLocked} onClick={openBgmLibraryCenter} className="mt-3 flex h-9 items-center gap-2 rounded-xl border border-violet-200 bg-white px-4 text-[12px] font-bold text-violet-700 transition hover:bg-violet-50 disabled:cursor-not-allowed disabled:opacity-50"><Plus size={11} />去声音中心上传</button>
              </div>
            ) : (
              <div className={`space-y-2 ${bgmUseRandom ? 'opacity-50' : ''}`}>
                {bgmLibraryItems.map(item => {
                  const active = !bgmUseRandom && item.id === selectedBgmLibraryItemId;
                  const playing = bgmPlayingItemId === item.id;
                  return (
                    <button key={item.id} disabled={bgmEditingLocked} onClick={() => selectBgmItem(item)} className={`flex w-full items-center gap-3 rounded-xl border px-3 py-2.5 text-left transition disabled:cursor-not-allowed disabled:opacity-60 ${active ? 'border-violet-300 bg-violet-50' : 'border-slate-200 bg-white hover:border-violet-200'}`}>
                      <span role="button" tabIndex={bgmEditingLocked ? -1 : 0} onClick={e => { e.stopPropagation(); void toggleBgmPreview(item); }} onKeyDown={e => { if (bgmEditingLocked) return; if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); e.stopPropagation(); void toggleBgmPreview(item); } }} className={`flex h-9 w-9 shrink-0 items-center justify-center rounded-full transition ${playing ? 'bg-violet-500 text-white' : active ? 'bg-violet-100 text-violet-600' : 'bg-slate-100 text-slate-500'}`}>
                        {playing ? <Pause size={12} /> : <Play size={12} />}
                      </span>
                      <span className="min-w-0 flex-1">
                        <span className={`block truncate text-[13px] font-bold ${active ? 'text-violet-900' : 'text-slate-800'}`}>{item.name}</span>
                        <span className="block truncate text-[11px] text-slate-400">{item.description || item.sourceAudioFilename || '背景音乐'}</span>
                      </span>
                      {active && <span className="flex h-5 shrink-0 items-center gap-1 rounded-full bg-violet-500 px-2 text-[10px] font-bold text-white"><Check size={8} />已选</span>}
                    </button>
                  );
                })}
              </div>
            )}
          </div>
          {/* 音量 */}
          <div className={`shrink-0 border-t border-slate-100 px-4 py-3 transition ${bgmEditingLocked ? 'pointer-events-none opacity-50' : ''}`}>
            <RangeSliderField
              label="背景音量"
              showReset={false}
              value={bgmMusicVolume}
              min={0}
              max={5}
              step={0.1}
              defaultValue={DEFAULT_BGM_VOLUME}
              disabled={bgmGenerating || bgmSkip}
              onChange={(val) => {
                if (val !== bgmMusicVolume) invalidateGeneratedBgm();
                setBgmMusicVolume(val);
              }}
              formatValue={value => `${value.toFixed(1)}x`}
              helperText="1 = 原音量；>1 会盖过人声"
              accentClassName="accent-violet-500"
              valueClassName="text-violet-600"
              inputClassName="bg-slate-200 h-1.5 rounded-lg"
            />
          </div>
        </div>
      </div>

      {/* 底栏 */}
      <div className="shrink-0 border-t border-slate-200/70 px-7 py-3.5 flex items-center gap-4 bg-white">
        <Music size={16} className={canContinue ? 'text-violet-500' : 'text-slate-300'} />
        {canContinue ? (
          <div className="flex min-w-0 items-center gap-2">
            <span className="shrink-0 text-sm font-bold text-slate-800">背景音乐成片</span>
            <span className="relative h-3 w-3 shrink-0 rounded-full bg-emerald-500">
              <Check size={8} strokeWidth={3} className="absolute left-1/2 top-1/2 -translate-x-1/2 -translate-y-1/2 text-white" />
            </span>
            <span className="truncate text-[12px] font-medium text-slate-400">
              {bgmSkip
                ? `已跳过背景音乐 · 来源：${bgmSourceVideoLabel || '源视频'}`
                : `来源：${bgmSourceVideoLabel || '源视频'} · ${bgmUseRandom ? '随机背景音乐' : (bgmName || '指定背景音乐')} · 音量 ${bgmMusicVolume.toFixed(1)}x`}
            </span>
          </div>
        ) : (
          <div className="flex min-w-0 items-center gap-2">
            <span className="shrink-0 text-sm font-bold text-slate-400">背景音乐成片</span>
            <span className="truncate text-[12px] font-medium text-slate-400">
              {bgmSourceVideoPath ? `来源：${bgmSourceVideoLabel || '源视频'} · 待添加` : '等待源视频'}
            </span>
          </div>
        )}
        <div className="flex-1" />
        {!bgmSkip && (
          <button
            disabled={bgmGenerating || !bgmSourceVideoPath || (!bgmLibraryLoading && bgmLibraryItems.length === 0)}
            onClick={() => void handleGenerateBgm()}
            className={`flex h-10 items-center gap-2 rounded-xl px-5 text-[13px] font-bold transition ${bgmGenerating || !bgmSourceVideoPath || (!bgmLibraryLoading && bgmLibraryItems.length === 0)
              ? 'cursor-not-allowed bg-slate-100 text-slate-400'
              : bgmGeneratedVideoUrl
                ? 'border border-violet-100 bg-violet-50 text-violet-700 hover:border-violet-200 hover:bg-violet-100'
                : 'bg-gradient-to-r from-violet-500 to-purple-500 text-white shadow-[0_10px_24px_rgba(139,92,246,0.30)] hover:-translate-y-0.5'
            }`}
          >
            {bgmGenerating ? <Loader2 size={14} className="animate-spin" /> : bgmGeneratedVideoUrl ? <RotateCw size={14} /> : <Wand2 size={14} />}{bgmGenerating ? '添加中…' : bgmGeneratedVideoUrl ? '重新添加' : '添加背景音乐'}
          </button>
        )}
        <button disabled={!canContinue} onClick={() => void handleNext()} className={`flex h-10 items-center gap-2 rounded-xl px-5 text-[13px] font-bold transition ${canContinue ? 'bg-gradient-to-r from-violet-500 to-purple-500 text-white shadow-[0_10px_24px_rgba(139,92,246,0.30)] hover:-translate-y-0.5' : 'bg-slate-100 text-slate-400 cursor-not-allowed'}`}>下一步：封面设置 <ArrowRight size={14} /></button>
      </div>
    </div>
  );
}
