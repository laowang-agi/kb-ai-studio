import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  ArrowRight,
  Captions,
  Check,
  Download,
  Loader2,
  Maximize2,
  Play,
  RotateCw,
  Save,
  Search,
  Settings2,
  StopCircle,
  Wand2,
  X,
} from 'lucide-react';
import {
  generateSubtitleTask,
  renderSubtitleTask,
  getSubtitleSegments,
  extractKeywords,
  buildSubtitlePreviewComposition,
  resolveSubtitleVideoUrl,
  type SubtitleCompositionResponse,
  type SubtitleGenerateTaskResult,
  type SubtitleRenderTaskResult,
  type SubtitleSegment,
} from '../../../../api/subtitle';
import {
  listSubtitleTemplates,
  listSubtitleFonts,
  saveSubtitleTemplateFromWorkflowTask,
  type SubtitleTemplate,
  type SubtitleTemplateStyle,
  type FontInfo,
} from '../../../../api/subtitleTemplate';
import { getProject, updateProjectStep } from '../../../../api/project';
import { getTaskResult } from '../../../../api/extract';
import ModalPortal from '../../../feedback/ModalPortal';
import { useToast } from '../../../feedback/ToastContext';
import { addWorkflowReturnTo, buildWorkflowReturnTo } from '../../../navigation/workflowReturn';
import { useCreation } from '../../CreationContext';
import { isStep2TtsUsable, isStep3MetahumanUsable } from '../../stepChainValidity';
import { formatTaskPollErrorDetail, useTaskPolling } from '../../../tasks/useTaskPolling';
import { DEFAULT_SUBTITLE_STYLE, FALLBACK_SUBTITLE_FONTS, mergeSubtitleStyle } from '../../../subtitle/subtitleShared';
import { normalizeSubtitleStyleFontIdentifiers, resolveEffectiveSubtitleFont } from '../../../subtitle/fontLoader';
import { applyMainSubtitleHighlightConstraints } from '../../../subtitle/subtitleStyleRuntime';
import { WORKFLOW_STEP_DEFAULTS } from '../../../../config/workflowStepDefaults';
import {
  resolveSubtitleAnimationReplayTime,
  resolveSubtitlePausedPreviewTime,
} from '../../../subtitle/subtitlePreviewAnimations';
import {
  default as SubtitleTemplatePreviewCard,
  SubtitleTemplatePreviewCanvas,
} from '../../../subtitle/SubtitleTemplatePreviewCard';
import SubtitleStyleSettingsPanel from '../../../subtitle/SubtitleStyleSettingsPanel';
import { HyperframesSubtitleEditorLayer } from '../../../subtitle/HyperframesSubtitleEditorLayer';
import { neutralizeRendererDisplayMessage } from '../../../hyperframes/DoubleBufferedHyperframesPlayer';
import StepPreviewEmptyState, { PREVIEW_EMPTY_COPY, PREVIEW_SKIPPED_COPY, StepPreviewFrame } from '../StepPreviewEmptyState';

export type Step5SaveState = 'idle' | 'saving' | 'saved' | 'error';
type StepStatus = 'idle' | 'processing' | 'success' | 'completed' | 'error' | string;
type EditorTab = 'basic' | 'title' | 'highlight';

type Props = {
  onBusyChange?: (busy: boolean, message?: { title: string; detail: string }) => void;
  onSaveStateChange?: (state: Step5SaveState) => void;
  onTopControlsChange?: (node: ReactNode | null) => void;
};

const STEP_KEY = 'step5_subtitle';
const SAVE_DEBOUNCE_MS = 1200;
const STEP_DEFAULTS = WORKFLOW_STEP_DEFAULTS.step5_subtitle;
const POLL_MS = 1500;
const SUBTITLE_REFERENCE_WIDTH = 1080;
const SUBTITLE_REFERENCE_HEIGHT = 1920;
const SUBTITLE_LANDSCAPE_REFERENCE_HEIGHT = 1080;

function parseSubtitleAspectRatio(value: string): number {
  const parts = String(value || '').split('/').map(item => Number.parseFloat(item.trim()));
  if (parts.length === 2 && parts[0] > 0 && parts[1] > 0) return parts[0] / parts[1];
  return SUBTITLE_REFERENCE_WIDTH / SUBTITLE_REFERENCE_HEIGHT;
}

function resolveSubtitleRenderSize(aspectRatio: string): { width: number; height: number } {
  const aspect = parseSubtitleAspectRatio(aspectRatio);
  if (aspect >= 1) {
    const height = SUBTITLE_LANDSCAPE_REFERENCE_HEIGHT;
    return { width: Math.max(1, Math.round(height * aspect)), height };
  }
  const width = SUBTITLE_REFERENCE_WIDTH;
  return { width, height: Math.max(1, Math.round(width / aspect)) };
}

const normalizeSubtitleStyleFonts = (
  style: SubtitleTemplateStyle,
  fontList: FontInfo[],
  fallbackStyle?: Partial<SubtitleTemplateStyle> | null,
): SubtitleTemplateStyle => {
  const mergedFallback = mergeSubtitleStyle(fallbackStyle);
  return normalizeSubtitleStyleFontIdentifiers(style, fontList, mergedFallback);
};

function parseDurationSeconds(value: unknown): number | null {
  if (typeof value === 'number' && Number.isFinite(value)) return value;
  if (typeof value !== 'string') return null;
  const trimmed = value.trim();
  if (!trimmed) return null;
  if (/^\d+(\.\d+)?$/.test(trimmed)) {
    const parsed = Number(trimmed);
    return Number.isFinite(parsed) ? parsed : null;
  }
  return null;
}

function formatClock(seconds: number): string {
  const total = Math.max(0, Math.round(seconds || 0));
  const m = Math.floor(total / 60);
  const s = total % 60;
  return `${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`;
}

function normalizeVideoPathForCompare(value: string) {
  return value.replace(/\\/g, '/').replace(/[?#].*$/, '').trim();
}

function videoPathMatchesSource(sourcePath: string, expectedPath: string) {
  if (!sourcePath) return true;
  if (!expectedPath) return false;
  const source = normalizeVideoPathForCompare(sourcePath);
  const expected = normalizeVideoPathForCompare(expectedPath);
  if (source === expected) return true;
  const sourceName = source.split('/').filter(Boolean).pop();
  const expectedName = expected.split('/').filter(Boolean).pop();
  return Boolean(sourceName && expectedName && sourceName === expectedName);
}

function readGeneratedAt(step: Record<string, unknown>) {
  return typeof step.generated_at === 'number' ? step.generated_at : null;
}

function readSourceGeneratedAt(step: Record<string, unknown>) {
  return typeof step.source_generated_at === 'number' ? step.source_generated_at : null;
}

function sourceVersionMatches(step: Record<string, unknown>, expectedGeneratedAt: number | null) {
  if (expectedGeneratedAt === null) return true;
  const sourceGeneratedAt = readSourceGeneratedAt(step);
  if (sourceGeneratedAt !== null) return sourceGeneratedAt === expectedGeneratedAt;
  const generatedAt = readGeneratedAt(step);
  return generatedAt !== null && generatedAt >= expectedGeneratedAt;
}

function normalizeTitleForCompare(value: string) {
  return value.trim().replace(/\s+/g, ' ');
}

function appendCacheBuster(url: string, value: number | null) {
  if (!url || !value) return url;
  const separator = url.includes('?') ? '&' : '?';
  return `${url}${separator}t=${value}`;
}

export default function Step5Subtitle({ onBusyChange, onSaveStateChange, onTopControlsChange }: Props) {
  const { projectName, goToNextStep, setCurrentStep, flushActiveDraft, registerActiveDraftFlush } = useCreation();
  const { showError, showInfo, showSuccess } = useToast();
  const navigate = useNavigate();

  const [missingUpstreamStep, setMissingUpstreamStep] = useState<2 | 3>(3);

  const subtitleVideoRef = useRef<HTMLVideoElement | null>(null);
  const subtitlePreviewRef = useRef<HTMLDivElement | null>(null);
  const restoringRef = useRef(false);
  const baselineRef = useRef('');
  const persistAfterRestoreRef = useRef(false);
  const subtitleSegmentsSrtPathRef = useRef('');
  const subtitleKeywordRequestKeyRef = useRef('');
  const subtitleKeywordLastAutoAttemptRef = useRef('');
  const subtitlePendingAnimationReplayRef = useRef<{ time: number; resume: boolean } | null>(null);
  const persistedSubtitleResultRef = useRef<{
    generatedVideoUrl: string;
    projectVideoPath: string;
    generatedAt: number | null;
  } | null>(null);
  const prevSegmentsLenRef = useRef(0);
  const prevFirstSegTextRef = useRef('');

  // SRT 识别阶段
  const [subtitleSourceSrtTaskId, setSubtitleSourceSrtTaskId] = useState<string | null>(null);
  const [subtitleSourceSrtStatus, setSubtitleSourceSrtStatus] = useState<StepStatus>('idle');
  const [subtitleSourceSrtError, setSubtitleSourceSrtError] = useState('');
  const [subtitleSourceVideoPath, setSubtitleSourceVideoPath] = useState('');
  const [subtitleSourceGeneratedAt, setSubtitleSourceGeneratedAt] = useState<number | null>(null);
  const [subtitleSourceVideoLabel, setSubtitleSourceVideoLabel] = useState('');
  const [subtitleSourceVideoUrl, setSubtitleSourceVideoUrl] = useState('');
  const [subtitleSourceSrtPath, setSubtitleSourceSrtPath] = useState('');
  const [subtitleSourceSegments, setSubtitleSourceSegments] = useState<SubtitleSegment[]>([]);
  const [subtitleSourceSegmentsLoading, setSubtitleSourceSegmentsLoading] = useState(false);

  // 渲染阶段
  const [subtitleTaskId, setSubtitleTaskId] = useState<string | null>(null);
  const [subtitleGenerating, setSubtitleGenerating] = useState(false);
  const [subtitleTaskDetail, setSubtitleTaskDetail] = useState('');
  const [subtitleStatus, setSubtitleStatus] = useState<StepStatus>('idle');
  const [subtitleError, setSubtitleError] = useState('');
  const [subtitleGeneratedVideoUrl, setSubtitleGeneratedVideoUrl] = useState('');
  const [subtitleGeneratedAt, setSubtitleGeneratedAt] = useState<number | null>(null);
  const [subtitleProjectVideoPath, setSubtitleProjectVideoPath] = useState('');
  const [subtitleRenderEngine, setSubtitleRenderEngine] = useState('');

  // 模板与样式
  const [subtitleDraftStyle, setSubtitleDraftStyle] = useState<SubtitleTemplateStyle>(mergeSubtitleStyle());
  const [selectedSubtitleTemplateId, setSelectedSubtitleTemplateId] = useState(STEP_DEFAULTS.template_id);
  const [captionOverrides, setCaptionOverrides] = useState<Record<string, Record<string, string | number | boolean>>>({ ...STEP_DEFAULTS.caption_overrides });
  const [subtitleTemplates, setSubtitleTemplates] = useState<SubtitleTemplate[]>([]);
  const [subtitleEditorTab, setSubtitleEditorTab] = useState<EditorTab>('basic');
  const [subtitleSelectedLayer, setSubtitleSelectedLayer] = useState<'main' | 'title' | null>('main');
  const [subtitleFontOptions, setSubtitleFontOptions] = useState<FontInfo[]>([]);

  // 预览交互
  const [subtitlePreviewSegmentIndex, setSubtitlePreviewSegmentIndex] = useState(0);
  const [subtitlePreviewTimeSec, setSubtitlePreviewTimeSec] = useState(0);
  const [subtitleComposition, setSubtitleComposition] = useState<SubtitleCompositionResponse | null>(null);
  const [subtitleCompositionLoading, setSubtitleCompositionLoading] = useState(false);
  const [subtitleCompositionError, setSubtitleCompositionError] = useState('');
  const [subtitleHfPreviewReady, setSubtitleHfPreviewReady] = useState(false);
  const [subtitleIsPlaying, setSubtitleIsPlaying] = useState(false);
  const [subtitleViewMode, setSubtitleViewMode] = useState<'preview' | 'result'>('preview');
  const [subtitleVideoAspect, setSubtitleVideoAspect] = useState('9 / 16');

  // 拖拽/变换
  // 关键词 / 跳过 / 模板库
  const [subtitleKeywordsExtracting, setSubtitleKeywordsExtracting] = useState(false);
  const [subtitleSkip, setSubtitleSkip] = useState(STEP_DEFAULTS.skip_subtitle);
  const [subtitlePickerOpen, setSubtitlePickerOpen] = useState(false);
  const [subtitlePickerSearch, setSubtitlePickerSearch] = useState('');
  const [subtitlePickerSelectedId, setSubtitlePickerSelectedId] = useState('');
  const [saveAsTemplateOpen, setSaveAsTemplateOpen] = useState(false);
  const [saveAsTemplateName, setSaveAsTemplateName] = useState('');
  const [saveAsTemplateDesc, setSaveAsTemplateDesc] = useState('');
  const [saveAsTemplateSaving, setSaveAsTemplateSaving] = useState(false);

  // 标题
  const [generatedTitle, setGeneratedTitle] = useState('');

  // 持久化
  const [saveState, setSaveState] = useState<Step5SaveState>('idle');

  const subtitleRenderSize = useMemo(() => resolveSubtitleRenderSize(subtitleVideoAspect), [subtitleVideoAspect]);
  const subtitleVideoIsLandscape = subtitleRenderSize.width >= subtitleRenderSize.height;
  const selectedSubtitleTemplate = useMemo(
    () => subtitleTemplates.find(item => item.id === selectedSubtitleTemplateId) || null,
    [subtitleTemplates, selectedSubtitleTemplateId],
  );
  const subtitleFontChoices = useMemo(
    () => (subtitleFontOptions.length ? subtitleFontOptions : FALLBACK_SUBTITLE_FONTS),
    [subtitleFontOptions],
  );
  const subtitleTemplateBaseStyle = useMemo(
    () => mergeSubtitleStyle(selectedSubtitleTemplate?.style),
    [selectedSubtitleTemplate],
  );
  const subtitleEffectiveStyle = useMemo(
    () => normalizeSubtitleStyleFonts(mergeSubtitleStyle(subtitleDraftStyle), subtitleFontChoices, subtitleTemplateBaseStyle),
    [subtitleDraftStyle, subtitleFontChoices, subtitleTemplateBaseStyle],
  );
  const subtitleRuntimeStyle = useMemo(
    () => applyMainSubtitleHighlightConstraints(subtitleEffectiveStyle),
    [subtitleEffectiveStyle],
  );
  const subtitleSrtReady = subtitleSourceSrtStatus === 'success' && Boolean(subtitleSourceSrtPath);

  const buildPayload = useCallback((overrides?: Record<string, unknown>) => {
    const completed = subtitleSkip || Boolean(subtitleGeneratedVideoUrl);
    return {
      completed,
      status: subtitleSkip ? 'completed' : completed ? 'completed' : subtitleGenerating ? 'processing' : 'draft',
      skip_subtitle: subtitleSkip,
      template_id: selectedSubtitleTemplateId,
      title_text: generatedTitle,
      style: subtitleEffectiveStyle,
      caption_overrides: captionOverrides,
      task_id: subtitleTaskId || '',
      source_video_path: subtitleSourceVideoPath,
      source_generated_at: subtitleSourceGeneratedAt,
      source_video_label: subtitleSourceVideoLabel,
      source_srt_path: subtitleSourceSrtPath,
      source_srt_task_id: subtitleSourceSrtTaskId || '',
      source_srt_status: subtitleSourceSrtStatus,
      source_srt_error: subtitleSourceSrtError,
      generated_video_url: subtitleGeneratedVideoUrl,
      project_video_path: subtitleProjectVideoPath,
      generated_at: subtitleGeneratedAt,
      render_engine: subtitleRenderEngine,
      error_message: subtitleError,
      ...overrides,
    };
  }, [subtitleSkip, subtitleGeneratedVideoUrl, subtitleGenerating, selectedSubtitleTemplateId, generatedTitle, subtitleEffectiveStyle, captionOverrides, subtitleTaskId, subtitleSourceVideoPath, subtitleSourceGeneratedAt, subtitleSourceVideoLabel, subtitleSourceSrtPath, subtitleSourceSrtTaskId, subtitleSourceSrtStatus, subtitleSourceSrtError, subtitleProjectVideoPath, subtitleGeneratedAt, subtitleRenderEngine, subtitleError]);

  const serializedDraft = useMemo(() => JSON.stringify(buildPayload()), [buildPayload]);

  const buildSafeDraftPayload = useCallback(() => {
    const payload = buildPayload();
    const persistedResult = persistedSubtitleResultRef.current;
    return persistedResult && !subtitleSkip && !payload.generated_video_url
      ? {
          ...payload,
          completed: true,
          status: 'completed',
          generated_video_url: persistedResult.generatedVideoUrl,
          project_video_path: persistedResult.projectVideoPath,
          generated_at: persistedResult.generatedAt,
        }
      : payload;
  }, [buildPayload, subtitleSkip]);

  const flushDraft = useCallback(async () => {
    if (!projectName) return;
    if (restoringRef.current) throw new Error('字幕设置正在恢复，请稍后重试');
    const payload = buildSafeDraftPayload();
    setSaveState('saving');
    try {
      await updateProjectStep(projectName, { step_key: STEP_KEY, updates: payload });
      baselineRef.current = JSON.stringify(payload);
      setSaveState('saved');
    } catch (error) {
      setSaveState('error');
      throw error;
    }
  }, [buildSafeDraftPayload, projectName]);

  useEffect(() => {
    registerActiveDraftFlush(flushDraft);
    return () => registerActiveDraftFlush(null);
  }, [flushDraft, registerActiveDraftFlush]);

  // 上报忙碌 / 保存状态
  useEffect(() => {
    onBusyChange?.(
      subtitleGenerating || subtitleSourceSrtStatus === 'processing',
      {
        title: '字幕处理中',
        detail: subtitleGenerating
          ? subtitleTaskDetail || '正在准备字幕渲染任务。'
          : '正在识别字幕内容，完成前请不要切换项目或修改关键参数。',
      },
    );
  }, [subtitleGenerating, subtitleSourceSrtStatus, subtitleTaskDetail, onBusyChange]);

  useEffect(() => {
    onSaveStateChange?.(saveState);
    return () => onSaveStateChange?.('idle');
  }, [onSaveStateChange, saveState]);

  // 字体 + 模板列表
  useEffect(() => {
    void listSubtitleFonts().then(setSubtitleFontOptions).catch(() => undefined);
    void listSubtitleTemplates().then(setSubtitleTemplates).catch(() => undefined);
  }, []);

  useEffect(() => {
    setSubtitleDraftStyle((current) => {
      const normalized = normalizeSubtitleStyleFonts(mergeSubtitleStyle(current), subtitleFontChoices, subtitleTemplateBaseStyle);
      if (
        normalized.font_name === current.font_name &&
        normalized.title_font_name === current.title_font_name &&
        normalized.keyword_font_name === current.keyword_font_name
      ) {
        return current;
      }
      return {
        ...current,
        font_name: normalized.font_name,
        title_font_name: normalized.title_font_name,
        keyword_font_name: normalized.keyword_font_name,
      };
    });
  }, [subtitleFontChoices, subtitleTemplateBaseStyle]);

  // 项目恢复
  useEffect(() => {
    if (!projectName) {
      baselineRef.current = '';
      persistAfterRestoreRef.current = false;
      setSubtitleSourceVideoPath(''); setSubtitleSourceVideoUrl(''); setSubtitleSourceVideoLabel('');
      setSubtitleSourceGeneratedAt(null);
      setSubtitleSourceSrtPath(''); setSubtitleSourceSrtTaskId(null); setSubtitleSourceSrtStatus('idle');
      setSubtitleSourceSegments([]); setSubtitleTaskId(null); setSubtitleGenerating(false); setSubtitleTaskDetail('');
      setSubtitleStatus('idle'); setSubtitleGeneratedVideoUrl(''); setSubtitleGeneratedAt(null); setSubtitleProjectVideoPath(''); setSubtitleRenderEngine(''); setSubtitleSkip(STEP_DEFAULTS.skip_subtitle);
      setSelectedSubtitleTemplateId(STEP_DEFAULTS.template_id); setCaptionOverrides({ ...STEP_DEFAULTS.caption_overrides });
      subtitleSegmentsSrtPathRef.current = '';
      subtitleKeywordRequestKeyRef.current = '';
      subtitleKeywordLastAutoAttemptRef.current = '';
      prevSegmentsLenRef.current = 0;
      prevFirstSegTextRef.current = '';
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
        const step1 = (project.steps?.step1_copywriting ?? {}) as Record<string, unknown>;
        const step3 = (project.steps?.step3_metahuman ?? {}) as Record<string, unknown>;
        const step4 = (project.steps?.step4_smart_edit ?? {}) as Record<string, unknown>;
        const step5 = (project.steps?.[STEP_KEY] ?? {}) as Record<string, unknown>;

        const ttsUsable = isStep2TtsUsable(project.steps as Record<string, Record<string, unknown>>);
        const metahumanUsable = isStep3MetahumanUsable(project.steps as Record<string, Record<string, unknown>>);
        setMissingUpstreamStep(ttsUsable ? 3 : 2);
        const smartEditSkip = Boolean(step4.skip_smart_edit);
        const smartEditVideoPath = String(step4.project_video_path || step4.generated_video_url || '');
        const metahumanVideoPath = metahumanUsable ? String(step3.project_video_path || step3.generated_video_url || '') : '';
        const smartEditGeneratedAt = readGeneratedAt(step4);
        const metahumanGeneratedAt = metahumanUsable ? readGeneratedAt(step3) : null;
        const smartEditUsable = metahumanUsable
          && !smartEditSkip
          && Boolean(smartEditVideoPath)
          && videoPathMatchesSource(String(step4.source_video_path || ''), metahumanVideoPath)
          && sourceVersionMatches(step4, metahumanGeneratedAt);
        const sourcePath = smartEditUsable ? smartEditVideoPath : metahumanVideoPath;
        const sourceGeneratedAt = smartEditUsable ? smartEditGeneratedAt : metahumanGeneratedAt;
        const smartEditSrtPath = smartEditUsable ? String(step4.srt_path || '') : '';
        const currentTitleText = String(step1.generated_title || step1.title || '');
        const sourceLabelFallback = smartEditUsable ? '智能剪辑' : '生成口播';
        const restoredSkip = Boolean(step5.skip_subtitle);
        const restoredGeneratedVideoUrl = String(step5.generated_video_url || '');
        const restoredRenderEngine = String(step5.render_engine || '');
        const restoredProjectVideoPath = String(step5.project_video_path || '');
        const restoredGeneratedAt = readGeneratedAt(step5);
        const restoredSourceVideoPath = String(step5.source_video_path || '');
        const restoredSourceGeneratedAt = readSourceGeneratedAt(step5);
        const restoredSourceVideoLabel = String(step5.source_video_label || '');
        const restoredSourceSrtPath = String(step5.source_srt_path || '');
        const restoredTitleText = String(step5.title_text || '');
        const hasRestoredSourceState = Boolean(restoredSourceSrtPath || restoredGeneratedVideoUrl || restoredSourceVideoPath);
        const upstreamMissing = !sourcePath && (hasRestoredSourceState || restoredSkip);
        const sourcePathChanged = Boolean(sourcePath)
          && !videoPathMatchesSource(restoredSourceVideoPath, sourcePath);
        const sourceVersionChanged = Boolean(sourcePath)
          && hasRestoredSourceState
          && sourceGeneratedAt !== null
          && (
            restoredSourceGeneratedAt !== null
              ? restoredSourceGeneratedAt !== sourceGeneratedAt
              : restoredGeneratedAt === null || restoredGeneratedAt < sourceGeneratedAt
          );
        const sourceChanged = upstreamMissing || sourcePathChanged || sourceVersionChanged;
        const titleChanged = Boolean(restoredGeneratedVideoUrl)
          && normalizeTitleForCompare(restoredTitleText) !== normalizeTitleForCompare(currentTitleText);
        const legacyRenderResult = Boolean(restoredGeneratedVideoUrl) && restoredRenderEngine !== 'hyperframes';
        const renderStateChanged = sourceChanged || titleChanged || legacyRenderResult;
        persistAfterRestoreRef.current = renderStateChanged;
        const sourceLabel = !restoredSkip && !sourceChanged && restoredSourceVideoLabel
          ? restoredSourceVideoLabel
          : sourceLabelFallback;
        const shouldKeepGeneratedResult = Boolean(restoredGeneratedVideoUrl) && !restoredSkip && !renderStateChanged;
        const shouldRestoreRenderTask = Boolean(step5.task_id) && !restoredSkip && !renderStateChanged && !restoredGeneratedVideoUrl;
        const shouldKeepSourceSrtTask = Boolean(step5.source_srt_task_id) && !restoredSkip && !sourceChanged;
        const nextSourceSrtPath = !restoredSkip && !sourceChanged
          ? String(restoredSourceSrtPath || smartEditSrtPath)
          : smartEditSrtPath;
        const nextSourceSrtStatus = !restoredSkip && !sourceChanged
          ? String(step5.source_srt_status || (nextSourceSrtPath ? 'success' : 'idle'))
          : nextSourceSrtPath ? 'success' : 'idle';

        if (renderStateChanged || restoredSkip) {
          subtitleSegmentsSrtPathRef.current = '';
          subtitleKeywordRequestKeyRef.current = '';
          subtitleKeywordLastAutoAttemptRef.current = '';
          persistedSubtitleResultRef.current = null;
        } else if (titleChanged) {
          persistedSubtitleResultRef.current = null;
        } else if (restoredGeneratedVideoUrl) {
          persistedSubtitleResultRef.current = {
            generatedVideoUrl: restoredGeneratedVideoUrl,
            projectVideoPath: restoredProjectVideoPath,
            generatedAt: restoredGeneratedAt,
          };
        } else {
          persistedSubtitleResultRef.current = null;
        }

        setGeneratedTitle(currentTitleText);

        setSubtitleSourceVideoPath(sourcePath);
        setSubtitleSourceGeneratedAt(sourceGeneratedAt);
        setSubtitleSourceVideoLabel(sourceLabel);
        setSubtitleSourceVideoUrl(sourcePath ? resolveSubtitleVideoUrl(sourcePath, projectName) : '');

        setSubtitleSourceSrtPath(nextSourceSrtPath);
        setSubtitleSourceSrtTaskId(shouldKeepSourceSrtTask ? String(step5.source_srt_task_id) : null);
        setSubtitleSourceSrtStatus(nextSourceSrtStatus);
        setSubtitleSourceSrtError(sourceChanged ? '' : String(step5.source_srt_error || ''));
        setSubtitleSkip(restoredSkip);
        setSelectedSubtitleTemplateId(String(step5.template_id ?? STEP_DEFAULTS.template_id));
        setCaptionOverrides(
          step5.caption_overrides && typeof step5.caption_overrides === 'object'
            ? { ...(step5.caption_overrides as Record<string, Record<string, string | number | boolean>>) }
            : { ...STEP_DEFAULTS.caption_overrides },
        );
        setSubtitleDraftStyle(step5.style ? mergeSubtitleStyle(step5.style as Partial<SubtitleTemplateStyle>) : mergeSubtitleStyle());
        setSubtitleTaskId(shouldRestoreRenderTask ? String(step5.task_id) : null);
        setSubtitleTaskDetail(shouldRestoreRenderTask ? '正在恢复字幕任务状态。' : '');
        setSubtitleGeneratedVideoUrl(shouldKeepGeneratedResult ? restoredGeneratedVideoUrl : '');
        setSubtitleGeneratedAt(shouldKeepGeneratedResult ? restoredGeneratedAt : null);
        setSubtitleProjectVideoPath(shouldKeepGeneratedResult ? restoredProjectVideoPath : '');
        setSubtitleRenderEngine(shouldKeepGeneratedResult ? 'hyperframes' : '');
        setSubtitleError(renderStateChanged ? '' : String(step5.error_message || ''));
        setSubtitleGenerating(shouldRestoreRenderTask);
        setSubtitleStatus(shouldKeepGeneratedResult ? String(step5.status || 'idle') : 'idle');
      })
      .catch(error => { if (!cancelled) showError(error instanceof Error ? error.message : '加载字幕配置失败'); })
      .finally(() => { if (!cancelled) restoringRef.current = false; });

    return () => { cancelled = true; };
  }, [projectName, showError]);

  // 自动触发 SRT 识别
  const triggerSubtitleSourceGeneration = useCallback(async () => {
    if (!projectName || !subtitleSourceVideoPath) return;
    setSubtitleSourceSegments([]);
    setSubtitlePreviewSegmentIndex(0);
    subtitleSegmentsSrtPathRef.current = '';
    subtitleKeywordRequestKeyRef.current = '';
    subtitleKeywordLastAutoAttemptRef.current = '';
    setSubtitleSourceSrtTaskId(null);
    setSubtitleSourceSrtPath('');
    setSubtitleSourceSrtStatus('processing');
    setSubtitleSourceSrtError('');
    try {
      const task = await generateSubtitleTask({
        project_name: projectName,
        step_key: STEP_KEY,
        video_path: subtitleSourceVideoPath,
        source_generated_at: subtitleSourceGeneratedAt,
        language: 'zh',
      });
      setSubtitleSourceSrtTaskId(task.task_id);
      await updateProjectStep(projectName, {
        step_key: STEP_KEY,
        updates: buildPayload({
          source_srt_path: '',
          source_generated_at: subtitleSourceGeneratedAt,
          source_srt_task_id: task.task_id,
          source_srt_status: 'processing',
          source_srt_error: '',
        }),
      });
    } catch (error) {
      setSubtitleSourceSrtStatus('error');
      setSubtitleSourceSrtError(error instanceof Error ? error.message : '字幕识别启动失败');
      showError(error instanceof Error ? error.message : '字幕识别失败');
    }
  }, [projectName, subtitleSourceVideoPath, subtitleSourceGeneratedAt, buildPayload, showError]);

  useEffect(() => {
    if (restoringRef.current) return;
    if (!projectName || !subtitleSourceVideoPath || subtitleSkip) return;
    if (subtitleSrtReady) return;
    if (subtitleSourceSrtStatus === 'processing') return;
    if (subtitleSourceSrtStatus === 'error' && subtitleSourceSrtTaskId) return;
    if (subtitleSourceSrtTaskId) return;
    void triggerSubtitleSourceGeneration();
  }, [projectName, subtitleSourceVideoPath, subtitleSkip, subtitleSrtReady, subtitleSourceSrtStatus, subtitleSourceSrtTaskId, triggerSubtitleSourceGeneration]);

  // 轮询 SRT 识别
  useTaskPolling<SubtitleGenerateTaskResult>({
    taskId: subtitleSourceSrtTaskId,
    intervalMs: POLL_MS,
    onTask: async (task) => {
        if (task.status === 'pending' || task.status === 'running') return;
        if (task.status === 'completed' && task.result) {
          const nextSourceGeneratedAt = typeof task.result.source_generated_at === 'number'
            ? task.result.source_generated_at
            : subtitleSourceGeneratedAt;
          setSubtitleSourceSrtPath(task.result.srt_path || '');
          if (task.result.source_video_path) setSubtitleSourceVideoPath(task.result.source_video_path);
          setSubtitleSourceGeneratedAt(nextSourceGeneratedAt);
          if (task.result.source_video_label) setSubtitleSourceVideoLabel(task.result.source_video_label);
          setSubtitleSourceSrtStatus('success');
          setSubtitleSourceSrtError('');
          setSubtitleSourceSrtTaskId(null);
          setSubtitleSourceSegments([]);
          setSubtitlePreviewSegmentIndex(0);
          subtitleSegmentsSrtPathRef.current = '';
          if (projectName) {
            await updateProjectStep(projectName, {
              step_key: STEP_KEY,
              updates: buildPayload({ source_srt_path: task.result.srt_path, source_generated_at: nextSourceGeneratedAt, source_srt_status: 'success', source_srt_task_id: '', source_srt_error: '' }),
            });
          }
          return;
        }
        setSubtitleSourceSrtStatus('error');
        setSubtitleSourceSrtError(task.error || '字幕识别失败');
        setSubtitleSourceSrtTaskId(null);
        showError(task.error || '字幕识别失败');
    },
    onNoticeablePollError: (error) => {
      showError(`字幕识别任务状态查询失败，正在重试中${formatTaskPollErrorDetail(error)}`);
    },
  });

  // 加载字幕片段
  useEffect(() => {
    if (!subtitleSourceSrtPath || subtitleSourceSrtStatus !== 'success') {
      if (subtitleSourceSrtStatus !== 'processing') {
        setSubtitleSourceSegments([]);
        setSubtitlePreviewSegmentIndex(0);
        subtitleSegmentsSrtPathRef.current = '';
      }
      return;
    }
    if (subtitleSegmentsSrtPathRef.current === subtitleSourceSrtPath) return;
    let cancelled = false;
    setSubtitleSourceSegmentsLoading(true);
    void getSubtitleSegments({ srt_path: subtitleSourceSrtPath })
      .then(result => {
        if (cancelled) return;
        const segments = Array.isArray(result.segments) ? result.segments : [];
        setSubtitleSourceSegments(segments);
        setSubtitlePreviewSegmentIndex(segments.length ? 0 : -1);
        subtitleSegmentsSrtPathRef.current = subtitleSourceSrtPath;
      })
      .catch(error => {
        if (cancelled) return;
        const message = error instanceof Error ? error.message : '加载字幕内容失败';
        setSubtitleSourceSegments([]);
        setSubtitlePreviewSegmentIndex(0);
        subtitleSegmentsSrtPathRef.current = '';
        setSubtitleSourceSrtStatus('error');
        setSubtitleSourceSrtError(message);
        showError(message);
      })
      .finally(() => { if (!cancelled) setSubtitleSourceSegmentsLoading(false); });
    return () => { cancelled = true; };
  }, [subtitleSourceSrtPath, subtitleSourceSrtStatus, showError]);

  // 自动提取关键词
  const requestSubtitleKeywordExtraction = useCallback((srtPath?: string) => {
    const resolvedProjectName = (projectName || '').trim();
    const resolvedSrtPath = (srtPath || subtitleSourceSrtPath || '').trim();
    if (!resolvedProjectName && !resolvedSrtPath) return;

    const requestKey = `${resolvedProjectName || 'project'}|${resolvedSrtPath || 'latest'}`;
    subtitleKeywordRequestKeyRef.current = requestKey;
    setSubtitleKeywordsExtracting(true);
    void extractKeywords({
      project_name: resolvedProjectName || undefined,
      srt_path: resolvedSrtPath || undefined,
    })
      .then(result => {
        if (subtitleKeywordRequestKeyRef.current !== requestKey) return;
        const keywords = result?.keywords || [];
        if (keywords.length > 0) {
          setSubtitleDraftStyle(prev => ({ ...prev, keywords }));
        }
      })
      .catch(error => console.warn('[Subtitle] AI keyword extraction failed:', error))
      .finally(() => {
        if (subtitleKeywordRequestKeyRef.current !== requestKey) return;
        subtitleKeywordRequestKeyRef.current = '';
        setSubtitleKeywordsExtracting(false);
      });
  }, [projectName, subtitleSourceSrtPath]);

  useEffect(() => {
    const curLen = subtitleSourceSegments.length;
    const curFirst = subtitleSourceSegments[0]?.text || '';
    if (curLen === prevSegmentsLenRef.current && curFirst === prevFirstSegTextRef.current) return;
    prevSegmentsLenRef.current = curLen;
    prevFirstSegTextRef.current = curFirst;
    setSubtitleDraftStyle(current => {
      if (!current.keywords || current.keywords.length === 0) return current;
      return { ...current, keywords: [] };
    });
  }, [subtitleSourceSegments]);

  useEffect(() => {
    if (!subtitleDraftStyle.keyword_enable) return;
    if (subtitleDraftStyle.keywords && subtitleDraftStyle.keywords.length > 0) return;
    if (subtitleKeywordsExtracting) return;
    if (subtitleSourceSrtStatus !== 'success' || !subtitleSourceSrtPath) return;
    if (subtitleSourceSegmentsLoading || subtitleSourceSegments.length === 0) return;

    const firstText = subtitleSourceSegments[0]?.text || '';
    const attemptKey = `${projectName || 'project'}|${subtitleSourceSrtPath}|${subtitleSourceSegments.length}|${firstText}`;
    if (subtitleKeywordLastAutoAttemptRef.current === attemptKey) return;
    subtitleKeywordLastAutoAttemptRef.current = attemptKey;
    requestSubtitleKeywordExtraction(subtitleSourceSrtPath);
  }, [
    projectName,
    requestSubtitleKeywordExtraction,
    subtitleDraftStyle.keyword_enable,
    subtitleDraftStyle.keywords,
    subtitleKeywordsExtracting,
    subtitleSourceSegments,
    subtitleSourceSegmentsLoading,
    subtitleSourceSrtPath,
    subtitleSourceSrtStatus,
  ]);

  // 轮询渲染结果
  useTaskPolling<SubtitleRenderTaskResult>({
    taskId: subtitleTaskId,
    intervalMs: POLL_MS,
    onTask: async (task) => {
        if (task.status === 'pending') {
          const queueAhead = Math.max(0, Number(task.queue_ahead || 0));
          setSubtitleTaskDetail(
            queueAhead > 0
              ? `正在排队，前方还有 ${queueAhead} 个字幕任务。`
              : '字幕任务正在等待调度。',
          );
          return;
        }
        if (task.status === 'running') {
          setSubtitleTaskDetail(task.message || '正在渲染字幕视频。');
          return;
        }
        if (task.status === 'completed' && task.result) {
          setSubtitleTaskId(null);
          setSubtitleGenerating(false);
          setSubtitleTaskDetail('');
          const nextAt = Date.now();
          const nextVideoUrl = task.result.video_url || '';
          const nextProjectVideoPath = task.result.project_video_path || '';
          const nextSourcePath = task.result.source_video_path || subtitleSourceVideoPath;
          const nextSourceGeneratedAt = typeof task.result.source_generated_at === 'number'
            ? task.result.source_generated_at
            : subtitleSourceGeneratedAt;
          const nextSourceLabel = task.result.source_video_label || subtitleSourceVideoLabel;
          const nextSrtPath = task.result.srt_path || subtitleSourceSrtPath;
          const nextRenderEngine = String(task.result.render_engine || '');
          if (nextRenderEngine !== 'hyperframes') {
            const engineError = '字幕任务未返回可用的渲染结果，已拒绝使用该成片，请重新生成。';
            setSubtitleStatus('error');
            setSubtitleError(engineError);
            showError(engineError);
            if (projectName) {
              await updateProjectStep(projectName, {
                step_key: STEP_KEY,
                updates: buildPayload({
                  completed: false,
                  status: 'error',
                  task_id: '',
                  generated_video_url: '',
                  project_video_path: '',
                  generated_at: null,
                  render_engine: '',
                  error_message: engineError,
                }),
              });
            }
            return;
          }
          setSubtitleGeneratedVideoUrl(nextVideoUrl);
          setSubtitleProjectVideoPath(nextProjectVideoPath);
          setSubtitleGeneratedAt(nextAt);
          setSubtitleRenderEngine('hyperframes');
          persistedSubtitleResultRef.current = {
            generatedVideoUrl: nextVideoUrl,
            projectVideoPath: nextProjectVideoPath,
            generatedAt: nextAt,
          };
          setSubtitleSourceVideoPath(nextSourcePath);
          setSubtitleSourceGeneratedAt(nextSourceGeneratedAt);
          setSubtitleSourceVideoLabel(nextSourceLabel);
          setSubtitleSourceSrtPath(nextSrtPath);
          setSubtitleSourceSrtTaskId(null);
          setSubtitleSourceSrtStatus('success');
          setSubtitleSourceSrtError('');
          setSubtitleStatus('completed');
          setSubtitleError('');
          setSaveState('saved');
          showSuccess('字幕渲染完成');
          if (projectName) {
            await updateProjectStep(projectName, {
              step_key: STEP_KEY,
              updates: buildPayload({
                completed: true,
                generated_video_url: nextVideoUrl,
                project_video_path: nextProjectVideoPath,
                generated_at: nextAt,
                render_engine: 'hyperframes',
                task_id: '',
                status: 'completed',
                source_video_path: nextSourcePath,
                source_generated_at: nextSourceGeneratedAt,
                source_video_label: nextSourceLabel,
                source_srt_path: nextSrtPath,
                source_srt_task_id: '',
                source_srt_status: 'success',
                source_srt_error: '',
                error_message: '',
              }),
            });
          }
          return;
        }
        const taskError = task.error || '字幕渲染失败';
        setSubtitleTaskId(null);
        setSubtitleGenerating(false);
        setSubtitleTaskDetail('');
        setSubtitleStatus('error');
        setSaveState('error');
        setSubtitleError(taskError);
        showError(taskError);
        if (projectName) {
          void updateProjectStep(projectName, {
            step_key: STEP_KEY,
            updates: buildPayload({ task_id: '', status: 'error', error_message: taskError }),
          }).catch(() => null);
        }
    },
    onNoticeablePollError: (error) => {
      showError(`字幕渲染任务状态查询失败，正在重试中${formatTaskPollErrorDetail(error)}`);
    },
  });

  // 防抖自动保存
  useEffect(() => {
    if (!projectName || restoringRef.current || subtitleGenerating || subtitleTaskId || subtitleSourceSrtStatus === 'processing') return;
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
  }, [flushDraft, projectName, saveState, serializedDraft, subtitleGenerating, subtitleTaskId, subtitleSourceSrtStatus]);

  // 拖拽 / 缩放 / 旋转
  const syncSubtitlePreviewTime = useCallback((timeSec: number) => {
    setSubtitlePreviewTimeSec(timeSec);
    if (!subtitleSourceSegments.length) return;
    const idx = subtitleSourceSegments.findIndex((seg, index) => {
      const isLast = index === subtitleSourceSegments.length - 1;
      return timeSec >= seg.start && (timeSec < seg.end || (isLast && timeSec <= seg.end));
    });
    if (idx >= 0) setSubtitlePreviewSegmentIndex(idx);
  }, [subtitleSourceSegments]);

  function queueSubtitleAnimationReplay(updates: Partial<SubtitleTemplateStyle>) {
    const video = subtitleVideoRef.current;
    if (!video || video.paused || video.ended) return;

    const mainChanged = updates.animation !== undefined
      && String(updates.animation || 'none') !== String(subtitleRuntimeStyle.animation || 'none');
    const titleChanged = updates.title_animation !== undefined
      && String(updates.title_animation || 'none') !== String(subtitleRuntimeStyle.title_animation || 'none');
    const replayMain = mainChanged && String(updates.animation || 'none') !== 'none';
    const replayTitle = titleChanged && String(updates.title_animation || 'none') !== 'none';
    if (!replayMain && !replayTitle) return;

    const time = replayMain
      ? resolveSubtitleAnimationReplayTime(subtitleSourceSegments, video.currentTime)
      : Math.max(0, Number(updates.title_start_time ?? subtitleRuntimeStyle.title_start_time ?? 0) || 0);
    subtitlePendingAnimationReplayRef.current = { time, resume: true };
  }

  const handleSubtitleHfStyleApplied = useCallback(() => {
    const replay = subtitlePendingAnimationReplayRef.current;
    if (!replay) return;
    subtitlePendingAnimationReplayRef.current = null;
    const video = subtitleVideoRef.current;
    if (!video || video.ended) return;
    video.currentTime = replay.time;
    syncSubtitlePreviewTime(replay.time);
    if (replay.resume && video.paused) {
      void video.play().catch(() => undefined);
    }
  }, [syncSubtitlePreviewTime]);

  useEffect(() => {
    return () => {
      if (subtitleVideoRef.current) {
        subtitleVideoRef.current.pause();
      }
    };
  }, []);

  const invalidateGeneratedSubtitle = useCallback(() => {
    persistedSubtitleResultRef.current = null;
    if (subtitleGeneratedVideoUrl || subtitleProjectVideoPath || subtitleGeneratedAt !== null) {
      setSubtitleGeneratedVideoUrl('');
      setSubtitleProjectVideoPath('');
      setSubtitleGeneratedAt(null);
      setSubtitleRenderEngine('');
      setSubtitleStatus('idle');
    }
  }, [subtitleGeneratedAt, subtitleGeneratedVideoUrl, subtitleProjectVideoPath]);

  function updateDraftStyleInfo(field: string, value: unknown) {
    const currentVal = (subtitleDraftStyle as Record<string, unknown>)[field];
    if (JSON.stringify(currentVal) !== JSON.stringify(value)) {
      invalidateGeneratedSubtitle();
    }
    queueSubtitleAnimationReplay({ [field]: value } as Partial<SubtitleTemplateStyle>);
    setSubtitleDraftStyle(prev => ({ ...prev, [field]: value } as SubtitleTemplateStyle));
    if (field === 'keyword_enable' && value === true) {
      const hasKeywords = Boolean(subtitleDraftStyle.keywords && subtitleDraftStyle.keywords.length > 0);
      if (!hasKeywords) {
        requestSubtitleKeywordExtraction();
      }
    }
  }
  function applyDraftStyleUpdates(updates: Partial<SubtitleTemplateStyle>) {
    const changed = Object.entries(updates).some(
      ([key, value]) => JSON.stringify((subtitleDraftStyle as Record<string, unknown>)[key]) !== JSON.stringify(value),
    );
    if (changed) {
      invalidateGeneratedSubtitle();
    }
    queueSubtitleAnimationReplay(updates);
    setSubtitleDraftStyle(prev => ({ ...prev, ...updates }));
    if (updates.keyword_enable === true) {
      const hasKeywords = Boolean(subtitleDraftStyle.keywords && subtitleDraftStyle.keywords.length > 0);
      if (!hasKeywords) {
        requestSubtitleKeywordExtraction();
      }
    }
  }

  function startSubtitleVideoPreview() {
    const video = subtitleVideoRef.current;
    if (!video) return;
    subtitlePendingAnimationReplayRef.current = null;
    video.currentTime = 0;
    video.muted = false;
    syncSubtitlePreviewTime(0);
    void video.play()
      .then(() => setSubtitleIsPlaying(true))
      .catch(() => {
        video.muted = true;
        void video.play()
          .then(() => setSubtitleIsPlaying(true))
          .catch(() => setSubtitleIsPlaying(false));
      });
  }
  function stopSubtitleVideoPreview() {
    subtitlePendingAnimationReplayRef.current = null;
    const video = subtitleVideoRef.current;
    if (video) {
      video.pause();
      video.currentTime = 0;
    }
    setSubtitleIsPlaying(false);
    syncSubtitlePreviewTime(0);
  }
  function seekSubtitlePreviewSegment(index: number) {
    if (!subtitleSourceSegments.length) return;
    const nextIndex = Math.min(subtitleSourceSegments.length - 1, Math.max(0, index));
    const segment = subtitleSourceSegments[nextIndex];
    const nextTime = Number(segment?.start ?? 0);
    setSubtitlePreviewSegmentIndex(nextIndex);
    setSubtitlePreviewTimeSec(nextTime);
    if (subtitleVideoRef.current && Number.isFinite(nextTime)) {
      subtitleVideoRef.current.currentTime = Math.max(0, nextTime);
    }
  }

  async function persistDraft() {
    await flushDraft();
  }

  async function handleGenerateSubtitle() {
    if (subtitleNeedsSourceRetry) { void triggerSubtitleSourceGeneration(); return; }
    if (!projectName || !subtitleSourceVideoPath || !subtitleSrtReady) { showInfo('请先完成字幕识别'); return; }
    setSubtitleGenerating(true);
    setSubtitleTaskDetail('正在提交字幕渲染任务。');
    setSubtitleStatus('processing');
    setSubtitleError('');
    setSubtitleRenderEngine('');
    try {
      const resolvedSrtPath = subtitleSourceSrtPath;
      const task = await renderSubtitleTask({
        project_name: projectName,
        step_key: STEP_KEY,
        video_path: subtitleSourceVideoPath,
        source_generated_at: subtitleSourceGeneratedAt,
        srt_path: resolvedSrtPath,
        template_id: selectedSubtitleTemplateId || undefined,
        style: subtitleRuntimeStyle,
        caption_overrides: captionOverrides,
        title_text: generatedTitle || undefined,
      });
      setSubtitleTaskId(task.task_id);
      setSubtitleTaskDetail('任务已提交，正在进入字幕队列。');
      persistedSubtitleResultRef.current = null;
      setSubtitleGeneratedVideoUrl('');
      setSubtitleGeneratedAt(null);
      setSubtitleProjectVideoPath('');
      setSaveState('saving');
      await updateProjectStep(projectName, {
        step_key: STEP_KEY,
        updates: buildPayload({
          completed: false,
          task_id: task.task_id,
          status: 'processing',
          source_video_path: subtitleSourceVideoPath,
          source_generated_at: subtitleSourceGeneratedAt,
          source_video_label: subtitleSourceVideoLabel,
          source_srt_path: resolvedSrtPath,
          source_srt_task_id: '',
          source_srt_status: subtitleSourceSrtStatus,
          source_srt_error: '',
          generated_video_url: '',
          project_video_path: '',
          generated_at: null,
          render_engine: '',
          error_message: '',
        }),
      });
    } catch (error) {
      setSubtitleGenerating(false);
      setSubtitleTaskDetail('');
      setSubtitleStatus('error');
      const msg = error instanceof Error ? error.message : '字幕渲染启动失败';
      setSubtitleError(msg);
      setSaveState('error');
      showError(msg);
    }
  }

  function applySubtitleTemplate(templateId: string) {
    if (subtitleSkip) return;
    const template = subtitleTemplates.find(item => item.id === templateId);
    if (!template) return;
    invalidateGeneratedSubtitle();
    setSelectedSubtitleTemplateId(templateId);
    setSubtitleDraftStyle(normalizeSubtitleStyleFonts(mergeSubtitleStyle({ ...template.style, keywords: [] }), subtitleFontChoices, template.style));
    subtitleKeywordLastAutoAttemptRef.current = '';
    setSubtitlePickerOpen(false);
    showSuccess(`已应用模板「${template.name}」`);
  }

  function openSubtitleTemplatePicker() {
    if (subtitleSkip) return;
    setSubtitlePickerSelectedId(selectedSubtitleTemplateId || sortedTemplates[0]?.id || '');
    setSubtitlePickerSearch('');
    setSubtitlePickerOpen(true);
  }

  function confirmSubtitleTemplatePicker() {
    if (!subtitlePickerSelectedId) return;
    applySubtitleTemplate(subtitlePickerSelectedId);
  }

  async function openSubtitleTemplateSettings() {
    if (projectName) {
      try {
        await persistDraft();
      } catch (error) {
        showError(error instanceof Error ? error.message : '保存当前字幕设置失败，请保存成功后再前往模板管理');
        return;
      }
    }
    setSubtitlePickerOpen(false);
    navigate(addWorkflowReturnTo('/settings?section=subtitleTemplates', buildWorkflowReturnTo(projectName, 5)));
  }

  function resetSubtitleDraftStyle() {
    if (subtitleSkip) return;
    invalidateGeneratedSubtitle();
    subtitleKeywordLastAutoAttemptRef.current = '';
    if (selectedSubtitleTemplate) {
      setSubtitleDraftStyle(normalizeSubtitleStyleFonts(mergeSubtitleStyle({ ...selectedSubtitleTemplate.style, keywords: [] }), subtitleFontChoices, selectedSubtitleTemplate.style));
    } else {
      setSubtitleDraftStyle(normalizeSubtitleStyleFonts(mergeSubtitleStyle(DEFAULT_SUBTITLE_STYLE), subtitleFontChoices, DEFAULT_SUBTITLE_STYLE));
    }
  }

  async function handleSaveAsTemplate() {
    if (!projectName || !saveAsTemplateName.trim()) return;
    setSaveAsTemplateSaving(true);
    try {
      const task = await saveSubtitleTemplateFromWorkflowTask({
        template_id: `subtitle-template-${Date.now()}`,
        project_name: projectName,
        step_key: STEP_KEY,
        template_name: saveAsTemplateName.trim(),
        description: saveAsTemplateDesc.trim(),
        style: mergeSubtitleStyle(subtitleEffectiveStyle),
        source_video_path: subtitleSourceVideoPath,
        source_srt_path: subtitleSourceSrtPath,
        title_text: generatedTitle || undefined,
      });
      let done = false;
      for (let i = 0; i < 40 && !done; i++) {
        const result = await getTaskResult(task.task_id);
        if (result.status === 'completed') { done = true; break; }
        if (result.status === 'failed') throw new Error(result.error || '保存模板失败');
        await new Promise(resolve => setTimeout(resolve, 1000));
      }
      if (!done) throw new Error('保存模板超时');
      const templates = await listSubtitleTemplates();
      setSubtitleTemplates(templates);
      setSaveAsTemplateOpen(false);
      setSaveAsTemplateName('');
      setSaveAsTemplateDesc('');
      showSuccess('模板已保存');
    } catch (error) {
      showError(error instanceof Error ? error.message : '保存模板失败');
    } finally {
      setSaveAsTemplateSaving(false);
    }
  }

  async function handleNext() {
    try { await persistDraft(); goToNextStep(); }
    catch (error) { showError(error instanceof Error ? error.message : '保存失败'); }
  }

  // 派生 UI
  const subtitlePreviewSegment = subtitlePreviewSegmentIndex >= 0 ? (subtitleSourceSegments[subtitlePreviewSegmentIndex] ?? null) : null;
  const subtitlePreviewMainText = subtitleIsPlaying
    ? (subtitlePreviewSegment?.text || '')
    : (subtitlePreviewSegment?.text || (subtitleSrtReady ? (subtitleSourceSegments[0]?.text || '') : ''));
  const subtitleMainAnimation = String(subtitleEffectiveStyle.animation || 'none');
  const subtitleTitleAnimation = String(subtitleEffectiveStyle.title_animation || 'none');
  const subtitlePausedPreviewAnimation = subtitleMainAnimation === 'none' && subtitleTitleAnimation !== 'none'
    ? subtitleTitleAnimation
    : subtitleMainAnimation;
  const subtitleTitleEditStart = Math.max(0, Number(subtitleEffectiveStyle.title_start_time ?? 0) || 0);
  const subtitleTitleEditDuration = Math.max(1 / 30, Number(subtitleEffectiveStyle.title_duration ?? 5) || 5);
  const subtitleTitleEditTime = subtitleTitleEditStart + Math.min(0.6, Math.max(1 / 30, subtitleTitleEditDuration * 0.5));
  const subtitleHfPreviewTime = subtitleIsPlaying
    ? subtitlePreviewTimeSec
    : subtitleEditorTab === 'title' && subtitleEffectiveStyle.title_enable
      ? subtitleTitleEditTime
      : resolveSubtitlePausedPreviewTime(subtitlePreviewTimeSec, subtitlePreviewSegment, subtitlePausedPreviewAnimation);
  const subtitleFontFallbackNotice = useMemo(() => {
    const sampleText = [subtitlePreviewMainText, generatedTitle]
      .filter(Boolean)
      .join('\n');
    return resolveEffectiveSubtitleFont(subtitleFontChoices, subtitleEffectiveStyle.font_name, sampleText).message;
  }, [generatedTitle, subtitleEffectiveStyle.font_name, subtitleFontChoices, subtitlePreviewMainText]);
  const subtitleCompositionStructureKey = JSON.stringify({
    font_name: subtitleRuntimeStyle.font_name,
    title_font_name: subtitleRuntimeStyle.title_font_name,
    keyword_font_name: subtitleRuntimeStyle.keyword_font_name,
    keywords: subtitleRuntimeStyle.keywords,
    keyword_enable: subtitleRuntimeStyle.keyword_enable,
    title_enable: subtitleRuntimeStyle.title_enable,
    title_start_time: subtitleRuntimeStyle.title_start_time,
    title_duration: subtitleRuntimeStyle.title_duration,
    title_text: generatedTitle,
  });
  const subtitleRuntimeStyleRef = useRef(subtitleRuntimeStyle);
  subtitleRuntimeStyleRef.current = subtitleRuntimeStyle;
  const subtitleHasHfComposition = Boolean(subtitleComposition?.html);

  useEffect(() => {
    if (!projectName || !subtitleSourceVideoPath || !subtitleSourceSrtPath || !subtitleSrtReady) {
      setSubtitleComposition(null);
      setSubtitleCompositionLoading(false);
      setSubtitleCompositionError('');
      setSubtitleHfPreviewReady(false);
      return;
    }
    let cancelled = false;
    // Keep the last official player frame visible until the replacement HTML is
    // ready so no local text renderer is exposed during the rebuild.
    setSubtitleCompositionLoading(true);
    setSubtitleCompositionError('');
    const timer = window.setTimeout(() => {
      void buildSubtitlePreviewComposition(projectName, {
        project_name: projectName,
        step_key: STEP_KEY,
        video_path: subtitleSourceVideoPath,
        srt_path: subtitleSourceSrtPath,
        template_id: selectedSubtitleTemplateId || undefined,
        style: subtitleRuntimeStyleRef.current,
        title_text: generatedTitle || undefined,
      })
        .then((result) => {
          if (!cancelled) setSubtitleComposition(result);
        })
        .catch((error) => {
          if (cancelled) return;
          setSubtitleCompositionError(neutralizeRendererDisplayMessage(error instanceof Error ? error.message : '字幕预览生成失败'));
        })
        .finally(() => {
          if (!cancelled) setSubtitleCompositionLoading(false);
        });
    }, 350);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [generatedTitle, projectName, selectedSubtitleTemplateId, subtitleCompositionStructureKey, subtitleSourceSrtPath, subtitleSourceVideoPath, subtitleSrtReady]);
  const subtitleResultVideoUrl = useMemo(
    () => subtitleGeneratedVideoUrl
      ? appendCacheBuster(resolveSubtitleVideoUrl(subtitleGeneratedVideoUrl, projectName), subtitleGeneratedAt)
      : '',
    [subtitleGeneratedVideoUrl, subtitleGeneratedAt, projectName],
  );

  useEffect(() => {
    setSubtitleViewMode(subtitleResultVideoUrl ? 'result' : 'preview');
  }, [subtitleResultVideoUrl]);

  const subtitleNeedsSourceRetry = Boolean(subtitleSourceVideoPath && subtitleSourceSrtStatus === 'error');
  const canPreview = Boolean(subtitleSourceVideoUrl && subtitleSrtReady && !subtitleSourceSegmentsLoading);
  const generating = subtitleGenerating || subtitleSourceSrtStatus === 'processing';
  const skipToggleLocked = generating || subtitleSourceSegmentsLoading || subtitlePickerOpen || saveAsTemplateOpen || saveAsTemplateSaving;
  const subtitleEditingLocked = subtitleSkip;
  const canContinue = !generating && !subtitleSourceSegmentsLoading && (subtitleSkip || Boolean(subtitleGeneratedVideoUrl));
  const srtBadge = subtitleSourceSrtStatus === 'processing' ? '识别 SRT'
    : subtitleSourceSrtStatus === 'error' ? '识别失败'
      : subtitleSrtReady ? `复用 SRT · ${subtitleSourceSegments.length} 条` : '';
  const primaryLabel = subtitleGenerating ? '字幕生成中…'
    : subtitleNeedsSourceRetry ? '重新获取字幕'
      : subtitleGeneratedVideoUrl ? '重新生成字幕' : '生成字幕';
  const sortedTemplates = [...subtitleTemplates].sort((a, b) => Number(b.isDefault) - Number(a.isDefault) || String(b.updatedAt).localeCompare(String(a.updatedAt)));
  const normalizedTemplateSearch = subtitlePickerSearch.trim().toLowerCase();
  const filteredSubtitleTemplates = normalizedTemplateSearch
    ? sortedTemplates.filter(template => [template.name, template.description].filter(Boolean).join(' ').toLowerCase().includes(normalizedTemplateSearch))
    : sortedTemplates;
  const topControls = useMemo(() => (
    <div className="flex min-w-0 items-center gap-2">
      <button
        type="button"
        disabled={skipToggleLocked}
        onClick={() => {
          if (skipToggleLocked) return;
          setSubtitleSkip(v => !v);
        }}
        className={`flex h-9 items-center gap-2 rounded-lg border px-3 text-[12px] font-bold transition disabled:cursor-not-allowed disabled:opacity-60 ${subtitleSkip ? 'border-violet-200 bg-violet-50 text-violet-700' : 'border-slate-200 bg-white text-slate-600 hover:border-violet-200'}`}
      >
        <span className={`flex h-5 w-9 items-center rounded-full p-0.5 transition ${subtitleSkip ? 'bg-violet-500 justify-end' : 'bg-slate-300 justify-start'}`}>
          <span className="h-4 w-4 rounded-full bg-white shadow-sm" />
        </span>
        跳过添加字幕
      </button>
      {!subtitleSkip && srtBadge ? (
        <span className={`flex h-8 items-center gap-1.5 rounded-lg border px-2.5 text-[11px] font-bold ${subtitleSourceSrtStatus === 'error' ? 'border-rose-100 bg-rose-50 text-rose-600' : subtitleSrtReady ? 'border-emerald-100 bg-emerald-50 text-emerald-700' : 'border-amber-100 bg-amber-50 text-amber-600'}`}>
          <i className="fa-solid fa-closed-captioning text-[10px]" />{srtBadge}
        </span>
      ) : null}
    </div>
  ), [skipToggleLocked, srtBadge, subtitleSkip, subtitleSourceSrtStatus, subtitleSrtReady]);

  useEffect(() => {
    onTopControlsChange?.(topControls);
    return () => onTopControlsChange?.(null);
  }, [onTopControlsChange, topControls]);

  useEffect(() => {
    if (!subtitleSkip) return;
    setSubtitlePickerOpen(false);
    setSaveAsTemplateOpen(false);
    setSubtitleTaskId(null);
    setSubtitleGenerating(false);
    persistedSubtitleResultRef.current = null;
    setSubtitleGeneratedVideoUrl('');
    setSubtitleGeneratedAt(null);
    setSubtitleProjectVideoPath('');
    setSubtitleRenderEngine('');
    if (subtitleVideoRef.current) subtitleVideoRef.current.pause();
    setSubtitleIsPlaying(false);
  }, [subtitleSkip]);

  return (
    <div className="flex min-h-0 flex-1 flex-col overflow-hidden">
      {/* 主体：左预览 + 右样式面板 */}
      <div className="flex min-h-0 flex-1 gap-5 bg-slate-50/35 px-7 py-5">
        {/* 左：竖屏预览 */}
        <div className="flex min-w-0 flex-1 flex-col overflow-hidden rounded-2xl border border-slate-200 bg-white">
          <div className="flex shrink-0 items-center justify-between border-b border-slate-100 px-5 py-3">
            <div className="flex min-w-0 items-center gap-2">
              <span className="text-[13px] font-bold text-slate-700">
                {subtitleViewMode === 'result' && subtitleResultVideoUrl ? '字幕结果' : '预览'}
              </span>
              <span className="rounded-md bg-slate-100 px-2.5 py-1 text-[11px] font-bold text-slate-500">
                {subtitleViewMode === 'result' && subtitleResultVideoUrl
                  ? `主字幕 · ${subtitleSourceSegments.length} 条`
                  : subtitleSkip
                    ? '已跳过'
                    : subtitleSourceSegments.length > 0
                      ? `字幕 · ${subtitleSourceSegments.length} 条`
                      : '等待字幕'}
              </span>
              {subtitleViewMode === 'result' && subtitleResultVideoUrl && subtitleRenderEngine ? (
                <span className="rounded-md bg-emerald-50 px-2.5 py-1 text-[11px] font-bold text-emerald-700">
                  HTML
                </span>
              ) : null}
            </div>
            <div className="flex shrink-0 items-center gap-2">
              {!subtitleSkip && subtitleResultVideoUrl ? (
                <a
                  href={subtitleResultVideoUrl}
                  download
                  className="flex h-7 items-center gap-1 rounded-lg border border-slate-200 bg-white px-2.5 text-[11px] font-bold text-slate-600 transition hover:border-violet-200 hover:bg-violet-50 hover:text-violet-700"
                >
                  <Download size={12} />
                  下载
                </a>
              ) : null}
              {subtitleResultVideoUrl ? (
                <div className="flex h-8 shrink-0 items-center rounded-lg bg-slate-100 p-0.5">
                  <button
                    type="button"
                    onClick={() => setSubtitleViewMode('preview')}
                    className={`flex h-7 items-center rounded-md px-3 text-[11px] font-black transition ${
                      subtitleViewMode === 'preview' ? 'bg-white text-violet-600 shadow-sm' : 'text-slate-500 hover:text-slate-700'
                    }`}
                  >
                    预览
                  </button>
                  <button
                    type="button"
                    onClick={() => setSubtitleViewMode('result')}
                    className={`flex h-7 items-center rounded-md px-3 text-[11px] font-black transition ${
                      subtitleViewMode === 'result' ? 'bg-white text-violet-600 shadow-sm' : 'text-slate-500 hover:text-slate-700'
                    }`}
                  >
                    结果
                  </button>
                </div>
              ) : null}
            </div>
          </div>
          {subtitleViewMode === 'result' && subtitleResultVideoUrl ? (
            <div className="flex min-h-0 flex-1 items-center justify-center bg-zinc-950 p-6">
              <video key={subtitleResultVideoUrl} controls src={subtitleResultVideoUrl} preload="metadata" className="h-full max-h-[420px] w-full rounded-2xl bg-black object-contain shadow-2xl ring-1 ring-white/10" />
            </div>
          ) : (
          <>
          <div ref={subtitlePreviewRef} className="relative flex min-h-0 flex-1 items-center justify-center bg-zinc-950 p-6">
            {subtitleSkip ? (
              <StepPreviewFrame>
                <StepPreviewEmptyState
                  icon={<i className="fa-solid fa-forward text-2xl" />}
                  title={PREVIEW_SKIPPED_COPY.title}
                  detail={PREVIEW_SKIPPED_COPY.detail}
                />
              </StepPreviewFrame>
            ) : !subtitleSourceVideoPath ? (
              <StepPreviewFrame>
                <StepPreviewEmptyState
                  icon={<Captions size={28} />}
                  title={PREVIEW_EMPTY_COPY.title}
                  detail={missingUpstreamStep === 2 ? '请先完成第 2 步配音与第 3 步口播生成。' : '请先完成第 3 步数字人口播视频生成。'}
                  actionLabel={missingUpstreamStep === 2 ? '去第 2 步生成配音' : '去第 3 步生成口播'}
                  onAction={() => {
                    void flushActiveDraft().catch(() => undefined).finally(() => setCurrentStep(missingUpstreamStep));
                  }}
                />
              </StepPreviewFrame>
            ) : subtitleSourceSrtStatus === 'processing' ? (
              <div className="flex flex-col items-center gap-2 text-center text-white/60">
                <Loader2 size={28} className="animate-spin text-violet-300" />
                <div className="text-sm font-bold text-white/85">正在自动识别字幕…</div>
                <div className="text-[12px] text-white/45">识别完成后可调样式、生成成片</div>
              </div>
            ) : subtitleNeedsSourceRetry ? (
              <div className="flex flex-col items-center gap-3 text-center text-white/60">
                <i className="fa-solid fa-circle-exclamation text-rose-400 text-2xl" />
                <div className="text-sm font-bold text-white/85">字幕识别失败</div>
                <div className="text-[12px] text-white/45">{subtitleSourceSrtError || '请重试'}</div>
                <button onClick={() => void triggerSubtitleSourceGeneration()} className="flex h-8 items-center gap-1.5 rounded-lg border border-rose-300/40 bg-rose-500/20 px-3 text-[11px] font-bold text-rose-200"><RotateCw size={11} />重新获取字幕</button>
              </div>
            ) : (
              <SubtitleTemplatePreviewCanvas
                videoRef={subtitleVideoRef}
                videoSrc={subtitleSourceVideoUrl || undefined}
                videoVisible={Boolean(subtitleSourceVideoUrl)}
                muted={false}
                aspectRatio={`${subtitleRenderSize.width} / ${subtitleRenderSize.height}`}
                renderWidth={subtitleRenderSize.width}
                renderHeight={subtitleRenderSize.height}
                onVideoLoad={(w, h) => setSubtitleVideoAspect(`${w} / ${h}`)}
                onVideoPlayStateChange={setSubtitleIsPlaying}
                onVideoCurrentTimeChange={syncSubtitlePreviewTime}
                onVideoEnded={() => { if (subtitleVideoRef.current) subtitleVideoRef.current.currentTime = 0; setSubtitleIsPlaying(false); syncSubtitlePreviewTime(0); }}
                className={`relative flex items-center justify-center overflow-hidden rounded-2xl shadow-2xl ring-1 ring-white/10 ${subtitleVideoIsLandscape ? 'w-full max-w-full' : 'h-full max-h-[420px]'}`}
                canvasBackground="linear-gradient(180deg, rgba(196,181,253,0.15) 0%, #27272a 100%)"
                mediaFit="contain"
                showSafeZone={!subtitleIsPlaying}
                captionOverlaySlot={subtitleHasHfComposition && subtitleComposition ? (
                  <>
                    <HyperframesSubtitleEditorLayer
                      html={subtitleComposition.html}
                      width={subtitleComposition.width}
                      height={subtitleComposition.height}
                      currentTime={subtitleHfPreviewTime}
                      style={subtitleRuntimeStyle}
                      playbackVideoRef={subtitleVideoRef}
                      interactive
                      controlsVisible={!subtitleIsPlaying}
                      activeLayer={subtitleEditorTab === 'title' ? 'title' : 'main'}
                      selectedLayer={subtitleSelectedLayer}
                      entry="workflow-subtitle"
                      renderWidth={subtitleComposition.width}
                      renderHeight={subtitleComposition.height}
                      className="h-full w-full"
                      onActiveLayerChange={(layer) => setSubtitleEditorTab(layer === 'title' ? 'title' : 'basic')}
                      onSelectedLayerChange={setSubtitleSelectedLayer}
                      onStyleCommit={(patch) => {
                        const changed = Object.entries(patch).some(
                          ([key, value]) => JSON.stringify((subtitleDraftStyle as Record<string, unknown>)[key]) !== JSON.stringify(value),
                        );
                        if (changed) {
                          invalidateGeneratedSubtitle();
                        }
                        setSubtitleDraftStyle((current) => ({ ...current, ...patch } as SubtitleTemplateStyle));
                      }}
                      onStyleApplied={handleSubtitleHfStyleApplied}
                      onReadyChange={(ready) => {
                        setSubtitleHfPreviewReady(ready);
                        if (ready) setSubtitleCompositionError('');
                      }}
                      onError={(message, context) => {
                        if (!context?.hasActive) {
                          setSubtitleHfPreviewReady(false);
                          setSubtitleCompositionError(message);
                        }
                      }}
                    />
                    {!subtitleHfPreviewReady ? (
                      <div className="absolute left-2 top-2 rounded bg-black/60 px-2 py-1 text-[9px] font-bold text-violet-100">
                        {subtitleCompositionError || 'HTML 字幕预览准备中'}
                      </div>
                    ) : null}
                  </>
                ) : subtitleCompositionLoading || subtitleCompositionError ? (
                  <div className="absolute left-2 top-2 rounded bg-black/60 px-2 py-1 text-[9px] font-bold text-violet-100">
                    {subtitleCompositionError || 'HTML 字幕预览生成中'}
                  </div>
                ) : null}
              />
            )}
            {!subtitleSkip && subtitleSourceSegments.length > 0 ? (
              <button
                type="button"
                disabled={!canPreview}
                onClick={() => subtitleIsPlaying ? stopSubtitleVideoPreview() : startSubtitleVideoPreview()}
                title={subtitleIsPlaying ? '停止预览' : '预览'}
                aria-label={subtitleIsPlaying ? '停止预览' : '预览'}
                className={`absolute bottom-5 right-5 z-40 flex h-9 w-9 items-center justify-center rounded-xl border transition ${
                  !canPreview
                    ? 'cursor-not-allowed border-white/10 bg-white/5 text-white/30'
                    : subtitleIsPlaying
                      ? 'border-rose-300/30 bg-rose-500/85 text-white shadow-[0_10px_24px_rgba(244,63,94,0.24)] hover:bg-rose-500'
                      : 'border-violet-300/30 bg-violet-500/90 text-white shadow-[0_10px_24px_rgba(139,92,246,0.30)] hover:bg-violet-500'
                }`}
              >
                {subtitleIsPlaying ? <StopCircle size={15} /> : <Play size={14} />}
              </button>
            ) : null}
          </div>
          {/* 条目导航 */}
          {!subtitleSkip && subtitleSourceSegments.length > 0 && (
            <div className="shrink-0 border-t border-white/10 bg-zinc-950 px-5 py-3">
              <div className="flex items-center gap-3">
                <button onClick={() => seekSubtitlePreviewSegment(subtitlePreviewSegmentIndex - 1)} className="flex h-8 w-8 items-center justify-center rounded-lg bg-white/10 text-white/70 transition hover:bg-white/20"><i className="fa-solid fa-chevron-left text-[12px]" /></button>
                <div className="min-w-0 flex-1 rounded-lg bg-white/[0.08] px-3 py-1.5">
                  <div className="flex items-center justify-between text-[10px] font-bold text-white/45">
                    <span>第 {subtitlePreviewSegmentIndex + 1} / {subtitleSourceSegments.length} 条</span>
                    <span className="tabular-nums">{formatClock(subtitlePreviewSegment?.start || 0)} – {formatClock(subtitlePreviewSegment?.end || 0)}</span>
                  </div>
                  <div className="mt-0.5 truncate text-[12px] font-medium text-white/85">{subtitlePreviewSegment?.text || ''}</div>
                </div>
                <button onClick={() => seekSubtitlePreviewSegment(subtitlePreviewSegmentIndex + 1)} className="flex h-8 w-8 items-center justify-center rounded-lg bg-white/10 text-white/70 transition hover:bg-white/20"><i className="fa-solid fa-chevron-right text-[12px]" /></button>
              </div>
            </div>
          )}
          </>
          )}
        </div>

        {/* 右：样式面板 */}
        <div className="flex w-[392px] shrink-0 flex-col overflow-hidden rounded-2xl border border-slate-200 bg-white">
          <div className="shrink-0 flex items-center justify-between border-b border-slate-100 px-4 py-2.5">
            <span className="flex items-center gap-2 text-[13px] font-bold text-slate-700"><i className="fa-solid fa-font text-violet-500 text-xs" />字幕样式</span>
            <div className="flex items-center gap-1.5">
              <button disabled={subtitleEditingLocked} onClick={resetSubtitleDraftStyle} title="重置为默认/模板" className="flex h-8 w-8 items-center justify-center rounded-lg border border-slate-200 bg-white text-slate-400 transition hover:border-violet-300 hover:text-violet-600 disabled:cursor-not-allowed disabled:opacity-50 disabled:hover:border-slate-200 disabled:hover:text-slate-400"><RotateCw size={13} /></button>
              <button disabled={subtitleEditingLocked} onClick={() => setSaveAsTemplateOpen(true)} title="保存模板" aria-label="保存模板" className="flex h-8 w-8 items-center justify-center rounded-lg border border-slate-200 bg-white text-slate-400 transition hover:border-violet-300 hover:text-violet-600 disabled:cursor-not-allowed disabled:opacity-50 disabled:hover:border-slate-200 disabled:hover:text-slate-400"><Save size={13} /></button>
              <button disabled={subtitleEditingLocked} onClick={openSubtitleTemplatePicker} className="flex h-8 items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 text-[12px] font-bold text-slate-600 transition hover:border-violet-200 hover:bg-violet-50/40 hover:text-violet-700 disabled:cursor-not-allowed disabled:opacity-50 disabled:hover:border-slate-200 disabled:hover:bg-white disabled:hover:text-slate-600"><Maximize2 size={12} className="text-violet-500" />选择模版</button>
            </div>
          </div>
          <div className={`custom-scrollbar min-h-0 flex-1 overflow-y-auto px-4 py-3 transition ${subtitleEditingLocked ? 'pointer-events-none opacity-50' : ''}`}>
            {subtitleFontFallbackNotice ? (
              <div className="mb-3 rounded-xl border border-amber-200 bg-amber-50 px-3 py-2 text-[12px] font-semibold leading-5 text-amber-800">
                {subtitleFontFallbackNotice}
              </div>
            ) : null}
            <SubtitleStyleSettingsPanel
              style={subtitleDraftStyle}
              fontList={subtitleFontChoices}
              activeTab={subtitleEditorTab}
              onTabChange={(tab) => {
                setSubtitleEditorTab(tab)
                setSubtitleSelectedLayer(tab === 'title' ? 'title' : 'main')
              }}
              selectedLayer={subtitleSelectedLayer}
              keywordsExtracting={subtitleKeywordsExtracting}
              updateDraftStyleInfo={updateDraftStyleInfo}
              applyDraftStyleUpdates={applyDraftStyleUpdates}
            />
          </div>
        </div>
      </div>

      {/* 底栏 */}
      <div className="shrink-0 border-t border-slate-200/70 px-7 py-3.5 flex items-center gap-4 bg-white">
        <Captions size={16} className={canContinue ? 'text-violet-500' : 'text-slate-300'} />
        {canContinue ? (
          <div className="flex min-w-0 items-center gap-2">
            <span className="shrink-0 text-sm font-bold text-slate-800">字幕成片</span>
            <span className="relative h-3 w-3 shrink-0 rounded-full bg-emerald-500">
              <Check size={8} strokeWidth={3} className="absolute left-1/2 top-1/2 -translate-x-1/2 -translate-y-1/2 text-white" />
            </span>
            <span className="truncate text-[12px] font-medium text-slate-400">
              {subtitleSkip
                ? `已跳过添加字幕 · 来源：${subtitleSourceVideoLabel || '源视频'}`
                : `来源：${subtitleSourceVideoLabel || '源视频'} · 主字幕 · ${subtitleSourceSegments.length} 条`}
            </span>
          </div>
        ) : (
          <span className="text-sm font-bold text-slate-400">
            {subtitleSrtReady ? '字幕成片 · 待生成' : '字幕成片 · 等待字幕识别'}
          </span>
        )}
        <div className="flex-1" />
        {!subtitleSkip && (
          <button disabled={subtitleGenerating || (!subtitleNeedsSourceRetry && !subtitleSrtReady)} onClick={() => void handleGenerateSubtitle()} className={`flex h-10 items-center gap-2 rounded-xl px-5 text-[13px] font-bold transition ${subtitleGenerating || (!subtitleNeedsSourceRetry && !subtitleSrtReady)
            ? 'cursor-not-allowed bg-slate-100 text-slate-400'
            : subtitleGeneratedVideoUrl
              ? 'border border-violet-100 bg-violet-50 text-violet-700 hover:border-violet-200 hover:bg-violet-100'
              : 'bg-gradient-to-r from-violet-500 to-purple-500 text-white shadow-[0_10px_24px_rgba(139,92,246,0.30)] hover:-translate-y-0.5'
            }`}>
            {subtitleGenerating ? <Loader2 size={14} className="animate-spin" /> : subtitleNeedsSourceRetry ? <RotateCw size={14} /> : subtitleGeneratedVideoUrl ? <RotateCw size={14} /> : <Wand2 size={14} />}{primaryLabel}
          </button>
        )}
        <button disabled={!canContinue} onClick={() => void handleNext()} className={`flex h-10 items-center gap-2 rounded-xl px-5 text-[13px] font-bold transition ${canContinue ? 'bg-gradient-to-r from-violet-500 to-purple-500 text-white shadow-[0_10px_24px_rgba(139,92,246,0.30)] hover:-translate-y-0.5' : 'bg-slate-100 text-slate-400 cursor-not-allowed'}`}>下一步：背景音乐 <ArrowRight size={14} /></button>
      </div>

      {/* 模板库弹窗 */}
      {subtitlePickerOpen && (
        <ModalPortal>
          <div className="fixed inset-0 z-[120] flex items-center justify-center bg-slate-950/35 px-4 backdrop-blur-sm" onClick={() => setSubtitlePickerOpen(false)}>
            <div
              className="flex max-h-[86vh] w-full max-w-[860px] flex-col overflow-hidden rounded-2xl bg-white shadow-[0_30px_80px_rgba(15,23,42,0.25)]"
              onClick={e => e.stopPropagation()}
            >
              <div className="flex items-center justify-between border-b border-slate-100 px-6 py-4">
                <div className="flex min-w-0 items-center gap-2">
                  <Captions size={18} className="shrink-0 text-violet-500" />
                  <h3 className="text-lg font-black text-slate-900">选择字幕模板</h3>
                  <span className="ml-2 shrink-0 text-xs text-slate-400">共 {sortedTemplates.length} 个</span>
                </div>
                <button
                  type="button"
                  onClick={() => setSubtitlePickerOpen(false)}
                  className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full text-slate-400 transition hover:bg-slate-100 hover:text-slate-700"
                  aria-label="关闭"
                >
                  <X size={18} />
                </button>
              </div>

              <div className="flex items-center gap-3 border-b border-slate-100 px-6 py-3">
                <div className="relative flex-1">
                  <Search size={13} className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-slate-300" />
                  <input
                    value={subtitlePickerSearch}
                    onChange={event => setSubtitlePickerSearch(event.target.value)}
                    placeholder="搜索模板名称 / 描述"
                    className="h-9 w-full rounded-lg border border-slate-200 bg-slate-50/70 pl-9 pr-3 text-[13px] text-slate-700 outline-none transition placeholder:text-slate-300 focus:border-violet-300"
                  />
                </div>
                <button
                  type="button"
                  onClick={() => void openSubtitleTemplateSettings()}
                  className="flex h-9 items-center gap-1.5 rounded-lg border border-violet-200 bg-violet-50 px-4 text-[12px] font-bold text-violet-700 transition hover:border-violet-300 hover:bg-violet-100"
                >
                  <Settings2 size={12} />
                  添加模板
                </button>
              </div>

              <div className="custom-scrollbar min-h-[280px] overflow-y-auto px-6 py-4">
                {filteredSubtitleTemplates.length ? (
                  <div className="grid content-start justify-start gap-4" style={{ gridTemplateColumns: 'repeat(auto-fill, minmax(128px, 144px))' }}>
                    {filteredSubtitleTemplates.map(template => {
                      const active = template.id === subtitlePickerSelectedId;
                      return (
                        <SubtitleTemplatePreviewCard
                          key={template.id}
                          template={template}
                          fontList={subtitleFontChoices}
                          selected={active}
                          onClick={() => setSubtitlePickerSelectedId(template.id)}
                        />
                      );
                    })}
                  </div>
                ) : (
                  <div className="flex min-h-[280px] flex-col items-center justify-center rounded-xl border border-dashed border-slate-200 bg-slate-50/50 text-center">
                    <Captions size={34} className="mb-3 text-slate-300" />
                    <div className="text-[13px] font-bold text-slate-600">{sortedTemplates.length ? '没有匹配的字幕模板' : '暂无字幕模板'}</div>
                    <div className="mt-1 text-[12px] text-slate-400">{sortedTemplates.length ? '可以换个关键词再试试。' : '可以先把当前字幕样式保存为模板。'}</div>
                  </div>
                )}
              </div>

              <div className="flex items-center justify-end gap-2 border-t border-slate-100 px-6 py-4">
                <button
                  type="button"
                  onClick={() => setSubtitlePickerOpen(false)}
                  className="rounded-lg border border-slate-200 px-4 py-2 text-sm font-bold text-slate-600 transition hover:bg-slate-50"
                >
                  取消
                </button>
                <button
                  type="button"
                  onClick={confirmSubtitleTemplatePicker}
                  disabled={!subtitlePickerSelectedId}
                  className="rounded-lg bg-gradient-to-r from-violet-500 to-purple-500 px-5 py-2 text-sm font-bold text-white shadow-[0_10px_24px_rgba(139,92,246,0.30)] transition hover:-translate-y-0.5 disabled:cursor-not-allowed disabled:translate-y-0 disabled:opacity-50"
                >
                  使用该模板
                </button>
              </div>
            </div>
          </div>
        </ModalPortal>
      )}

      {/* 保存为模板弹窗 */}
      {saveAsTemplateOpen && (
        <ModalPortal>
          <div className="fixed inset-0 z-[120] flex items-center justify-center bg-black/50 p-4 backdrop-blur-sm" onClick={() => !saveAsTemplateSaving && setSaveAsTemplateOpen(false)}>
            <div className="w-full max-w-[440px] overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-[0_24px_60px_rgba(15,23,42,0.16)]" onClick={e => e.stopPropagation()}>
              <div className="flex items-center justify-between border-b border-slate-100 px-5 py-3.5">
                <h3 className="flex items-center gap-2 text-[15px] font-black text-slate-900"><i className="fa-solid fa-bookmark text-violet-500 text-sm" />保存为新模板</h3>
                <button onClick={() => !saveAsTemplateSaving && setSaveAsTemplateOpen(false)} className="flex h-8 w-8 items-center justify-center rounded-full text-slate-400 hover:bg-slate-100"><X size={16} /></button>
              </div>
              <div className="space-y-3 px-5 py-4">
                <div>
                  <div className="mb-1.5 text-[11px] font-bold text-slate-500">模板名称</div>
                  <input value={saveAsTemplateName} onChange={e => setSaveAsTemplateName(e.target.value)} placeholder="如：种草白字" className="h-10 w-full rounded-lg border border-slate-200 bg-white px-3 text-[13px] font-bold text-slate-700 outline-none focus:border-violet-300" />
                </div>
                <div>
                  <div className="mb-1.5 text-[11px] font-bold text-slate-500">描述（选填）</div>
                  <input value={saveAsTemplateDesc} onChange={e => setSaveAsTemplateDesc(e.target.value)} placeholder="如：白字黑边 / 底部居中 / 关键词黄高亮" className="h-10 w-full rounded-lg border border-slate-200 bg-white px-3 text-[12px] text-slate-600 outline-none focus:border-violet-300" />
                </div>
              </div>
              <div className="flex items-center justify-end gap-2 border-t border-slate-100 px-5 py-3.5">
                <button onClick={() => setSaveAsTemplateOpen(false)} disabled={saveAsTemplateSaving} className="rounded-lg border border-slate-200 px-4 py-2 text-[13px] font-bold text-slate-600 hover:bg-slate-50 disabled:opacity-50">取消</button>
                <button onClick={() => void handleSaveAsTemplate()} disabled={saveAsTemplateSaving || !saveAsTemplateName.trim()} className="flex items-center gap-1.5 rounded-lg bg-gradient-to-r from-violet-500 to-purple-500 px-5 py-2 text-[13px] font-bold text-white shadow-[0_10px_24px_rgba(139,92,246,0.30)] disabled:opacity-50">{saveAsTemplateSaving && <Loader2 size={13} className="animate-spin" />}保存模板</button>
              </div>
            </div>
          </div>
        </ModalPortal>
      )}
    </div>
  );
}
