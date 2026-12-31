import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { useNavigate } from 'react-router-dom';
import { ArrowRight, Check, Download, Image as ImageIcon, Loader2, Maximize2, RotateCw, Save, Search, Settings2, Wand2, X } from 'lucide-react';
import {
  uploadProjectCustomCover,
  copyProjectCoverTemplateImage,
  applyProjectCoverTask,
  buildProjectCoverPreviewComposition,
  resolveCoverVideoUrl,
  DEFAULT_COVER_STYLE,
  type CoverStyleDraft,
  type CoverTextLayout,
  type CoverSourceMode,
  type CustomCoverMode,
  type ProjectCoverApplyTaskResult,
  type ProjectCoverCompositionResponse,
} from '../../../../api/cover';
import {
  listCoverTemplates,
  saveCoverTemplateFromWorkflow,
  resolveCoverTemplateImageUrl,
  type CoverTemplate,
} from '../../../../api/coverTemplate';
import { listSubtitleFonts, type FontInfo } from '../../../../api/subtitleTemplate';
import { getProject, updateProjectStep } from '../../../../api/project';
import { useToast } from '../../../feedback/ToastContext';
import ModalPortal from '../../../feedback/ModalPortal';
import {
  UploadProgressModal,
  createInitialUploadProgressFromSize,
  toUploadProgressView,
  type UploadProgressView,
} from '../../../feedback/UploadProgress';
import { addWorkflowReturnTo, buildWorkflowReturnTo } from '../../../navigation/workflowReturn';
import { useCreation } from '../../CreationContext';
import { isStep2TtsUsable, isStep3MetahumanUsable } from '../../stepChainValidity';
import { formatTaskPollErrorDetail, useTaskPolling } from '../../../tasks/useTaskPolling';
import { HyperframesCoverEditorCanvas } from '../../../cover/HyperframesCoverEditorCanvas';
import { HyperframesCoverTemplatePreview } from '../../../cover/HyperframesCoverTemplatePreview';
import { neutralizeRendererDisplayMessage } from '../../../hyperframes/DoubleBufferedHyperframesPlayer';
import { CoverSettingsPanel } from '../../../cover/CoverSettingsPanel';
import { CoverTextLayersPanel } from '../../../cover/CoverTextLayersPanel';
import {
  createPrimaryCoverTextLayout,
  composeCoverLayerStyle,
  deriveLegacyCoverFields,
  getCoverTextLayoutRenderSignature,
  MAX_COVER_TEXT_LAYER_LENGTH,
  normalizeCoverTextLayout,
  resolvePrimaryCoverLayer,
  toCoverTextLayerStyle,
  updateCoverTextLayer,
} from '../../../cover/coverTextLayout';
import { getCoverPreviewCompositionStructureKey } from '../../../cover/coverPreviewComposition';
import { resolveTemplatePreviewCoverUrl } from '../../../cover/coverShared';
import StepPreviewEmptyState, { PREVIEW_EMPTY_COPY, StepPreviewFrame } from '../StepPreviewEmptyState';
import { createWorkflowStepInitialSettings } from '../../../../config/workflowStepDefaults';

export type Step7SaveState = 'idle' | 'saving' | 'saved' | 'error';
type StepStatus = 'idle' | 'processing' | 'completed' | 'error' | string;
type Step7PreviewMode = 'preview' | 'result';
type CoverRenderSettings = {
  custom_cover_path: string;
  custom_cover_asset_version: string;
  custom_cover_mode: string;
  template_id: string;
  composition_template: string;
};

type Props = {
  onBusyChange?: (busy: boolean, message?: { title: string; detail: string }) => void;
  onSaveStateChange?: (state: Step7SaveState) => void;
  onTopControlsChange?: (node: ReactNode | null) => void;
};

const STEP_KEY = 'step7_cover';
const SAVE_DEBOUNCE_MS = 1200;
const STEP_DEFAULTS = createWorkflowStepInitialSettings('step7_cover');
const DEFAULT_COVER_SOURCE_MODE = STEP_DEFAULTS.source_mode as CoverSourceMode;
const POLL_MS = 1500;
function mergeCoverStyle(style?: Partial<CoverStyleDraft> | null): CoverStyleDraft {
  return { ...DEFAULT_COVER_STYLE, ...(style || {}) };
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

function createCoverRenderSettings(
  customCoverPath: string,
  customCoverAssetVersion: string,
  customCoverMode: string,
  templateId: string,
  compositionTemplate: string,
): CoverRenderSettings {
  return {
    custom_cover_path: customCoverPath,
    custom_cover_asset_version: customCoverAssetVersion,
    custom_cover_mode: customCoverMode,
    template_id: templateId,
    composition_template: compositionTemplate,
  };
}

function restoreCoverRenderSettings(value: unknown, fallback: CoverRenderSettings): CoverRenderSettings {
  const source = value && typeof value === 'object' ? value as Record<string, unknown> : {};
  return createCoverRenderSettings(
    String(source.custom_cover_path ?? fallback.custom_cover_path),
    String(source.custom_cover_asset_version ?? fallback.custom_cover_asset_version),
    String(source.custom_cover_mode ?? fallback.custom_cover_mode),
    String(source.template_id ?? fallback.template_id),
    String(source.composition_template ?? fallback.composition_template),
  );
}

function coverRenderSettingsMatch(left: CoverRenderSettings | null, right: CoverRenderSettings) {
  return Boolean(left)
    && left?.custom_cover_path === right.custom_cover_path
    && left?.custom_cover_asset_version === right.custom_cover_asset_version
    && left?.custom_cover_mode === right.custom_cover_mode
    && left?.template_id === right.template_id
    && left?.composition_template === right.composition_template;
}

export default function Step7Cover({ onBusyChange, onSaveStateChange, onTopControlsChange }: Props) {
  const { projectName, goToNextStep, setCurrentStep, flushActiveDraft, registerActiveDraftFlush } = useCreation();
  const { showError, showInfo, showSuccess } = useToast();
  const navigate = useNavigate();

  const [missingUpstreamStep, setMissingUpstreamStep] = useState<2 | 3>(3);
  const [projectHydrated, setProjectHydrated] = useState(false);
  const [coverTemplatesLoaded, setCoverTemplatesLoaded] = useState(false);
  const [needsInitialDefaultTemplate, setNeedsInitialDefaultTemplate] = useState(false);

  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const restoringRef = useRef(false);
  const baselineRef = useRef('');
  const persistAfterRestoreRef = useRef(false);

  const [coverEnabled, setCoverEnabled] = useState(STEP_DEFAULTS.cover_enabled);
  const [customCoverPath, setCustomCoverPath] = useState(STEP_DEFAULTS.custom_cover_path);
  const [customCoverMode, setCustomCoverMode] = useState<CustomCoverMode>(STEP_DEFAULTS.custom_cover_mode as CustomCoverMode);
  const [customCoverName, setCustomCoverName] = useState('');
  const [coverUploading, setCoverUploading] = useState(false);
  const [coverUploadProgress, setCoverUploadProgress] = useState<UploadProgressView | null>(null);
  const [coverAssetVersion, setCoverAssetVersion] = useState<string>('');
  const [coverTextLayout, setCoverTextLayout] = useState<CoverTextLayout>(() => createPrimaryCoverTextLayout(mergeCoverStyle()));
  const [selectedCoverTextLayerId, setSelectedCoverTextLayerId] = useState<string | null>('main-title');
  const [coverTitleText, setCoverTitleText] = useState('');
  const [coverRenderTitleText, setCoverRenderTitleText] = useState('');
  const [coverRenderTextLayout, setCoverRenderTextLayout] = useState<CoverTextLayout | null>(null);
  const [generatedTitle, setGeneratedTitle] = useState('');

  const [coverTemplates, setCoverTemplates] = useState<CoverTemplate[]>([]);
  const [selectedCoverTemplateId, setSelectedCoverTemplateId] = useState(STEP_DEFAULTS.template_id);
  const [coverFontOptions, setCoverFontOptions] = useState<FontInfo[]>([]);
  const [pickerOpen, setPickerOpen] = useState(false);
  const [pickerSearch, setPickerSearch] = useState('');
  const [pickerSelectedId, setPickerSelectedId] = useState('');
  const [templateApplying, setTemplateApplying] = useState(false);
  const [saveOpen, setSaveOpen] = useState(false);
  const [saveName, setSaveName] = useState('');
  const [saveDesc, setSaveDesc] = useState('');
  const [saving, setSaving] = useState(false);

  const [coverTaskId, setCoverTaskId] = useState<string | null>(null);
  const [coverGenerating, setCoverGenerating] = useState(false);
  const [coverStatus, setCoverStatus] = useState<StepStatus>('idle');
  const [coverError, setCoverError] = useState('');
  const [coverGeneratedVideoUrl, setCoverGeneratedVideoUrl] = useState('');
  const [coverGeneratedAt, setCoverGeneratedAt] = useState<number | null>(null);
  const [coverProjectVideoPath, setCoverProjectVideoPath] = useState('');
  const [coverRenderEngine, setCoverRenderEngine] = useState('');
  const [coverRenderSettings, setCoverRenderSettings] = useState<CoverRenderSettings | null>(null);
  const [coverViewMode, setCoverViewMode] = useState<Step7PreviewMode>('preview');
  const [coverCompositionTemplate, setCoverCompositionTemplate] = useState(STEP_DEFAULTS.composition_template);
  const [coverComposition, setCoverComposition] = useState<ProjectCoverCompositionResponse | null>(null);
  const [coverCompositionLoading, setCoverCompositionLoading] = useState(false);
  const [coverCompositionError, setCoverCompositionError] = useState('');
  const [coverSourceVideoPath, setCoverSourceVideoPath] = useState('');
  const [coverSourceVideoLabel, setCoverSourceVideoLabel] = useState('');
  const [coverSourceGeneratedAt, setCoverSourceGeneratedAt] = useState<number | null>(null);

  const [saveState, setSaveState] = useState<Step7SaveState>('idle');
  const hasCustomCover = Boolean(customCoverPath);
  const legacyCoverFields = useMemo(() => deriveLegacyCoverFields(coverTextLayout, generatedTitle), [coverTextLayout, generatedTitle]);
  const coverStyle = legacyCoverFields.style;
  const coverDisplayTitle = (resolvePrimaryCoverLayer(coverTextLayout) ? (coverTitleText || generatedTitle) : '').trim();
  const selectedCoverTextLayer = coverTextLayout.layers.find(layer => layer.id === selectedCoverTextLayerId) || null;
  const selectedCoverStyle = selectedCoverTextLayer
    ? composeCoverLayerStyle(selectedCoverTextLayer.style, coverTextLayout.canvas.image_blur_strength)
    : coverStyle;
  const coverStyleRef = useRef(coverStyle);
  coverStyleRef.current = coverStyle;
  const coverTextLayoutRef = useRef(coverTextLayout);
  coverTextLayoutRef.current = coverTextLayout;
  const coverShowsText = coverEnabled && (!hasCustomCover || customCoverMode === 'overlay_text');
  const generatedPreviewUrl = useMemo(() => (coverGeneratedVideoUrl ? resolveCoverVideoUrl(coverGeneratedVideoUrl, projectName) : ''), [coverGeneratedVideoUrl, projectName]);
  const canShowResultPreview = Boolean(coverEnabled && generatedPreviewUrl);
  const activePreviewMode: Step7PreviewMode = canShowResultPreview && coverViewMode === 'result'
    ? 'result'
    : 'preview';
  const isResultPreview = activePreviewMode === 'result';
  const showPreviewTabs = canShowResultPreview;
  const selectedTemplate = useMemo(() => coverTemplates.find(t => t.id === selectedCoverTemplateId) || null, [coverTemplates, selectedCoverTemplateId]);
  const currentCoverRenderSettings = useMemo(() => createCoverRenderSettings(
    customCoverPath,
    coverAssetVersion,
    customCoverMode,
    selectedCoverTemplateId,
    coverCompositionTemplate,
  ), [coverAssetVersion, coverCompositionTemplate, customCoverMode, customCoverPath, selectedCoverTemplateId]);
  const coverCompositionStructureKey = useMemo(() => getCoverPreviewCompositionStructureKey({
    contextId: projectName || '',
    sourceKey: JSON.stringify({
      sourceVideoPath: coverSourceVideoPath,
      customCoverPath,
      coverAssetVersion,
    }),
    titleText: coverDisplayTitle,
    overlayText: coverShowsText,
    compositionTemplate: coverCompositionTemplate,
    templateId: selectedCoverTemplateId,
    style: coverStyle,
    textLayout: coverTextLayout,
  }), [coverAssetVersion, coverCompositionTemplate, coverDisplayTitle, coverShowsText, coverSourceVideoPath, coverStyle, coverTextLayout, customCoverPath, projectName, selectedCoverTemplateId]);

  const buildPayload = useCallback((overrides?: Record<string, unknown>) => {
    const completed = Boolean(coverSourceVideoPath) && (Boolean(coverGeneratedVideoUrl) || !coverEnabled);
    return {
      completed,
      status: completed ? 'completed' : coverGenerating ? 'processing' : 'draft',
      cover_enabled: coverEnabled,
      source_mode: DEFAULT_COVER_SOURCE_MODE,
      custom_cover_path: customCoverPath,
      custom_cover_asset_version: coverAssetVersion,
      custom_cover_mode: customCoverMode,
      style: coverStyle,
      text_layout: coverTextLayout,
      title_text: coverTitleText,
      manual_title_text: coverTitleText,
      binding_overrides: coverTitleText ? { generated_title: coverTitleText } : {},
      render_title_text: coverGeneratedVideoUrl ? coverRenderTitleText : '',
      render_text_layout: coverGeneratedVideoUrl ? coverRenderTextLayout : null,
      render_settings: coverGeneratedVideoUrl ? coverRenderSettings : null,
      template_id: selectedCoverTemplateId,
      composition_template: coverCompositionTemplate,
      task_id: coverTaskId || '',
      source_video_path: coverSourceVideoPath,
      source_video_label: coverSourceVideoLabel,
      source_generated_at: coverSourceGeneratedAt,
      generated_video_url: coverGeneratedVideoUrl,
      project_video_path: coverProjectVideoPath,
      generated_at: coverGeneratedAt,
      render_engine: coverRenderEngine,
      error_message: coverError,
      ...overrides,
    };
  }, [coverGeneratedVideoUrl, coverEnabled, coverGenerating, customCoverPath, coverAssetVersion, customCoverMode, coverStyle, coverTextLayout, coverTitleText, coverRenderTitleText, coverRenderTextLayout, coverRenderSettings, selectedCoverTemplateId, coverCompositionTemplate, coverTaskId, coverSourceVideoPath, coverSourceVideoLabel, coverSourceGeneratedAt, coverProjectVideoPath, coverGeneratedAt, coverRenderEngine, coverError]);

  const serializedDraft = useMemo(() => JSON.stringify(buildPayload()), [buildPayload]);

  const flushDraft = useCallback(async () => {
    if (!projectName) return;
    if (restoringRef.current) throw new Error('封面设置正在恢复，请稍后重试');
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
    onBusyChange?.(coverGenerating || coverUploading || templateApplying, { title: '封面处理中', detail: '完成前请不要切换项目或修改关键参数。' });
  }, [coverGenerating, coverUploading, onBusyChange, templateApplying]);

  useEffect(() => {
    if (restoringRef.current || coverGenerating || !coverGeneratedVideoUrl) return;
    const renderedLayoutMatches = coverRenderTextLayout
      && getCoverTextLayoutRenderSignature(coverRenderTextLayout) === getCoverTextLayoutRenderSignature(coverTextLayout);
    if (
      normalizeTitleForCompare(coverRenderTitleText) === normalizeTitleForCompare(coverDisplayTitle)
      && renderedLayoutMatches
      && coverRenderSettingsMatch(coverRenderSettings, currentCoverRenderSettings)
    ) return;
    setCoverGeneratedVideoUrl('');
    setCoverGeneratedAt(null);
    setCoverProjectVideoPath('');
    setCoverRenderTitleText('');
    setCoverRenderTextLayout(null);
    setCoverRenderSettings(null);
    setCoverRenderEngine('');
    setCoverViewMode('preview');
    setCoverStatus('idle');
    setCoverError('');
  }, [coverDisplayTitle, coverGeneratedVideoUrl, coverGenerating, coverRenderSettings, coverRenderTextLayout, coverRenderTitleText, coverTextLayout, currentCoverRenderSettings]);

  useEffect(() => {
    onSaveStateChange?.(saveState);
    return () => onSaveStateChange?.('idle');
  }, [onSaveStateChange, saveState]);

  useEffect(() => {
    void listSubtitleFonts().then(setCoverFontOptions).catch(() => undefined);
    void listCoverTemplates()
      .then(setCoverTemplates)
      .catch(() => undefined)
      .finally(() => setCoverTemplatesLoaded(true));
  }, []);

  // 项目恢复
  useEffect(() => {
    if (!projectName) {
      baselineRef.current = '';
      persistAfterRestoreRef.current = false;
      setProjectHydrated(true);
      setNeedsInitialDefaultTemplate(false);
      const defaultLayout = createPrimaryCoverTextLayout(mergeCoverStyle());
      setCoverEnabled(STEP_DEFAULTS.cover_enabled); setCustomCoverPath(STEP_DEFAULTS.custom_cover_path); setCoverAssetVersion(STEP_DEFAULTS.custom_cover_asset_version); setCustomCoverMode(STEP_DEFAULTS.custom_cover_mode as CustomCoverMode); setCoverTextLayout(defaultLayout); setSelectedCoverTextLayerId(defaultLayout.layers[0]?.id || null);
      setCoverTitleText(''); setCoverRenderTitleText(''); setCoverRenderTextLayout(null); setCoverRenderSettings(null); setCoverTaskId(null); setCoverGenerating(false); setCoverStatus('idle');
      setCoverGeneratedVideoUrl(''); setCoverGeneratedAt(null); setCoverSourceVideoPath('');
      setCoverSourceGeneratedAt(null);
      setCoverProjectVideoPath(''); setCoverRenderEngine(''); setCoverViewMode('preview');
      setCoverCompositionTemplate(STEP_DEFAULTS.composition_template); setCoverComposition(null); setCoverCompositionLoading(false); setCoverCompositionError('');
      return;
    }
    let cancelled = false;
    restoringRef.current = true;
    setProjectHydrated(false);
    setNeedsInitialDefaultTemplate(false);
    baselineRef.current = '';
    persistAfterRestoreRef.current = false;
    setSaveState('idle');

    getProject(projectName)
      .then(project => {
        if (cancelled) return;
        const step1 = (project.steps?.step1_copywriting ?? {}) as Record<string, unknown>;
        const step3 = (project.steps?.step3_metahuman ?? {}) as Record<string, unknown>;
        const step4 = (project.steps?.step4_smart_edit ?? {}) as Record<string, unknown>;
        const step5 = (project.steps?.step5_subtitle ?? {}) as Record<string, unknown>;
        const step6 = (project.steps?.step6_bgm ?? {}) as Record<string, unknown>;
        const step7 = (project.steps?.[STEP_KEY] ?? {}) as Record<string, unknown>;
        const currentGeneratedTitle = String(step1.generated_title || step1.title || '').slice(0, MAX_COVER_TEXT_LAYER_LENGTH);

        const ttsUsable = isStep2TtsUsable(project.steps as Record<string, Record<string, unknown>>);
        const metahumanUsable = isStep3MetahumanUsable(project.steps as Record<string, Record<string, unknown>>);
        setMissingUpstreamStep(ttsUsable ? 3 : 2);
        const bgmSkip = Boolean(step6.skip_bgm);
        const subtitleSkip = Boolean(step5.skip_subtitle);
        const smartEditSkip = Boolean(step4.skip_smart_edit);
        const bgmPath = String(step6.project_video_path || step6.generated_video_url || '');
        const subtitlePath = String(step5.project_video_path || step5.generated_video_url || '');
        const smartEditPath = String(step4.project_video_path || step4.generated_video_url || '');
        const metahumanPath = metahumanUsable ? String(step3.project_video_path || step3.generated_video_url || '') : '';
        const metahumanGeneratedAt = metahumanUsable ? readGeneratedAt(step3) : null;
        const smartEditGeneratedAt = readGeneratedAt(step4);
        const subtitleGeneratedAt = readGeneratedAt(step5);
        const bgmGeneratedAt = readGeneratedAt(step6);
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
        const bgmExpectedSourcePath = subtitleUsable
          ? subtitlePath
          : smartEditUsable
            ? smartEditPath
            : metahumanPath;
        const bgmExpectedSourceGeneratedAt = subtitleUsable
          ? subtitleGeneratedAt
          : smartEditUsable
            ? smartEditGeneratedAt
            : metahumanGeneratedAt;
        const bgmUsable = metahumanUsable
          && !bgmSkip
          && Boolean(bgmPath)
          && videoPathMatchesSource(String(step6.source_video_path || ''), bgmExpectedSourcePath)
          && sourceVersionMatches(step6, bgmExpectedSourceGeneratedAt);
        let sourcePath = ''; let sourceLabel = ''; let sourceGeneratedAt: number | null = null;
        if (bgmUsable) { sourcePath = bgmPath; sourceLabel = '背景音乐成片'; }
        else if (subtitleUsable) { sourcePath = subtitlePath; sourceLabel = '字幕成片'; }
        else if (smartEditUsable) { sourcePath = smartEditPath; sourceLabel = '智能剪辑'; }
        else if (metahumanPath) { sourcePath = metahumanPath; sourceLabel = '生成口播'; }
        if (bgmUsable) sourceGeneratedAt = bgmGeneratedAt;
        else if (subtitleUsable) sourceGeneratedAt = subtitleGeneratedAt;
        else if (smartEditUsable) sourceGeneratedAt = smartEditGeneratedAt;
        else if (metahumanPath) sourceGeneratedAt = metahumanGeneratedAt;
        const restoredCoverEnabled = step7.cover_enabled === undefined ? STEP_DEFAULTS.cover_enabled : Boolean(step7.cover_enabled);
        const restoredGeneratedVideoUrl = String(step7.generated_video_url || '');
        const restoredRenderEngine = String(step7.render_engine || '');
        const restoredGeneratedAt = readGeneratedAt(step7);
        const restoredSourceVideoPath = String(step7.source_video_path || '');
        const restoredSourceGeneratedAt = readSourceGeneratedAt(step7);
        const restoredBindingOverrides = step7.binding_overrides && typeof step7.binding_overrides === 'object'
          ? step7.binding_overrides as Record<string, unknown>
          : {};
        const restoredManualTitle = String(restoredBindingOverrides.generated_title ?? step7.manual_title_text ?? step7.title_text ?? '').slice(0, MAX_COVER_TEXT_LAYER_LENGTH);
        const restoredRenderTitle = String(step7.render_title_text || step7.title_text || '').slice(0, MAX_COVER_TEXT_LAYER_LENGTH);
        const restoredCustomCoverPath = String(step7.custom_cover_path ?? STEP_DEFAULTS.custom_cover_path);
        const restoredCustomCoverAssetVersion = String(step7.custom_cover_asset_version ?? STEP_DEFAULTS.custom_cover_asset_version);
        const restoredCustomCoverMode = (step7.custom_cover_mode as CustomCoverMode) || STEP_DEFAULTS.custom_cover_mode as CustomCoverMode;
        const restoredTemplateId = String(step7.template_id ?? STEP_DEFAULTS.template_id);
        const restoredCompositionTemplate = String(step7.composition_template || STEP_DEFAULTS.composition_template);
        const restoredLegacyStyle = (
          step7.style && typeof step7.style === 'object'
            ? step7.style
            : step7
        ) as Partial<CoverStyleDraft>;
        const restoredTextLayout = normalizeCoverTextLayout(step7.text_layout, restoredLegacyStyle, restoredManualTitle);
        const restoredRenderTextLayout = step7.render_text_layout
          ? normalizeCoverTextLayout(step7.render_text_layout, restoredLegacyStyle, restoredRenderTitle)
          : normalizeCoverTextLayout(step7.text_layout, restoredLegacyStyle, restoredRenderTitle);
        const restoredCurrentRenderSettings = createCoverRenderSettings(
          restoredCustomCoverPath,
          restoredCustomCoverAssetVersion,
          restoredCustomCoverMode,
          restoredTemplateId,
          restoredCompositionTemplate,
        );
        const restoredLastRenderSettings = restoreCoverRenderSettings(
          step7.render_settings,
          restoredCurrentRenderSettings,
        );
        const currentRenderTitle = (resolvePrimaryCoverLayer(restoredTextLayout) ? (restoredManualTitle || currentGeneratedTitle) : '').trim();
        const upstreamMissing = !sourcePath && Boolean(restoredGeneratedVideoUrl || restoredSourceVideoPath);
        const sourcePathChanged = Boolean(sourcePath)
          && Boolean(restoredSourceVideoPath)
          && normalizeVideoPathForCompare(restoredSourceVideoPath) !== normalizeVideoPathForCompare(sourcePath);
        const sourceVersionChanged = Boolean(sourcePath)
          && sourceGeneratedAt !== null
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
        // The source label is display-only copy. The workflow orchestrator and
        // editor may use different wording for the same file, so only the
        // source identity/version may invalidate an existing cover result.
        const sourceChanged = upstreamMissing || sourcePathChanged || sourceVersionChanged || legacySourceVersionChanged;
        const titleChanged = restoredCoverEnabled
          && Boolean(restoredGeneratedVideoUrl)
          && normalizeTitleForCompare(restoredRenderTitle) !== normalizeTitleForCompare(currentRenderTitle);
        const textLayoutChanged = restoredCoverEnabled
          && Boolean(restoredGeneratedVideoUrl)
          && getCoverTextLayoutRenderSignature(restoredRenderTextLayout) !== getCoverTextLayoutRenderSignature(restoredTextLayout);
        const renderSettingsChanged = restoredCoverEnabled
          && Boolean(restoredGeneratedVideoUrl)
          && !coverRenderSettingsMatch(restoredLastRenderSettings, restoredCurrentRenderSettings);
        const legacyRenderResult = Boolean(restoredGeneratedVideoUrl) && restoredRenderEngine !== 'hyperframes';
        const renderStateChanged = sourceChanged || titleChanged || textLayoutChanged || renderSettingsChanged || legacyRenderResult;
        persistAfterRestoreRef.current = renderStateChanged;
        const shouldKeepGeneratedResult = restoredCoverEnabled && Boolean(restoredGeneratedVideoUrl) && !renderStateChanged;
        const shouldRestoreTask = restoredCoverEnabled && Boolean(step7.task_id) && !renderStateChanged && !restoredGeneratedVideoUrl;

        const isFreshUnconfiguredStep7 = Boolean(
          !step7.template_id
          && !step7.text_layout
          && !step7.style
          && !step7.custom_cover_path
          && !step7.generated_video_url
          && !step7.task_id
          && (!step7.status || step7.status === 'pending'),
        );
        setNeedsInitialDefaultTemplate(isFreshUnconfiguredStep7);

        setGeneratedTitle(currentGeneratedTitle);
        setCoverSourceVideoPath(sourcePath);
        setCoverSourceVideoLabel(sourceLabel);
        setCoverSourceGeneratedAt(sourceGeneratedAt);

        setCoverEnabled(restoredCoverEnabled);
        setCustomCoverPath(restoredCustomCoverPath);
        setCoverAssetVersion(restoredCustomCoverAssetVersion);
        setCustomCoverMode(restoredCustomCoverMode);
        setCoverTextLayout(restoredTextLayout);
        setSelectedCoverTextLayerId(resolvePrimaryCoverLayer(restoredTextLayout)?.id || restoredTextLayout.layers.at(-1)?.id || null);
        setCoverTitleText(resolvePrimaryCoverLayer(restoredTextLayout) ? restoredManualTitle : '');
        setCoverRenderTitleText(shouldKeepGeneratedResult || shouldRestoreTask ? restoredRenderTitle : '');
        setCoverRenderTextLayout(shouldKeepGeneratedResult || shouldRestoreTask ? restoredRenderTextLayout : null);
        setCoverRenderSettings(shouldKeepGeneratedResult || shouldRestoreTask ? restoredLastRenderSettings : null);
        setSelectedCoverTemplateId(restoredTemplateId);
        setCoverCompositionTemplate(restoredCompositionTemplate);
        setCoverTaskId(shouldRestoreTask ? String(step7.task_id) : null);
        setCoverGeneratedVideoUrl(shouldKeepGeneratedResult ? restoredGeneratedVideoUrl : '');
        setCoverGeneratedAt(shouldKeepGeneratedResult && typeof step7.generated_at === 'number' ? (step7.generated_at as number) : null);
        setCoverProjectVideoPath(shouldKeepGeneratedResult ? String(step7.project_video_path || '') : '');
        setCoverRenderEngine(shouldKeepGeneratedResult ? 'hyperframes' : '');
        setCoverViewMode(shouldKeepGeneratedResult ? 'result' : 'preview');
        setCoverError(renderStateChanged ? '' : String(step7.error_message || ''));
        setCoverGenerating(shouldRestoreTask);
        setCoverStatus(shouldKeepGeneratedResult ? String(step7.status || 'idle') : 'idle');
      })
      .catch(error => { if (!cancelled) showError(error instanceof Error ? error.message : '加载封面配置失败'); })
      .finally(() => {
        if (!cancelled) {
          restoringRef.current = false;
          setProjectHydrated(true);
        }
      });

    return () => { cancelled = true; };
  }, [projectName, showError]);

  // 首次进入未配置的第 7 步时自动套用用户的「默认」封面模板（如中央锁屏），保持字号/位置美观且不改后端静态默认契约
  useEffect(() => {
    if (!projectName || !projectHydrated || restoringRef.current || !needsInitialDefaultTemplate || !coverTemplatesLoaded) return;
    setNeedsInitialDefaultTemplate(false);
    const defaultTpl = coverTemplates.find(t => t.isDefault) || coverTemplates[0];
    if (!defaultTpl) return;
    const nextLayout = normalizeCoverTextLayout(defaultTpl.textLayout, defaultTpl.style, defaultTpl.previewTitleText);
    baselineRef.current = '';
    persistAfterRestoreRef.current = true;
    setSelectedCoverTemplateId(defaultTpl.id);
    setCoverTextLayout(nextLayout);
    if (!resolvePrimaryCoverLayer(nextLayout)) setCoverTitleText('');
    setSelectedCoverTextLayerId(resolvePrimaryCoverLayer(nextLayout)?.id || nextLayout.layers.at(-1)?.id || null);
    setCoverCompositionTemplate(defaultTpl.compositionTemplate || 'classic-title');
    if (defaultTpl.customCoverMode) {
      setCustomCoverMode(defaultTpl.customCoverMode);
    }
    if (defaultTpl.coverImagePath) {
      void copyProjectCoverTemplateImage(projectName, defaultTpl.id)
        .then(asset => {
          setCustomCoverPath(asset.path || '');
          setCoverAssetVersion(asset.asset_version || '');
          setCustomCoverName(defaultTpl.name);
        })
        .catch(() => undefined);
    }
  }, [coverTemplates, coverTemplatesLoaded, needsInitialDefaultTemplate, projectHydrated, projectName]);

  // 轮询合成结果
  useTaskPolling<ProjectCoverApplyTaskResult>({
    taskId: coverTaskId,
    intervalMs: POLL_MS,
    onTask: async (task) => {
        if (task.status === 'pending' || task.status === 'running') return;
        if (task.status === 'completed' && task.result) {
          setCoverTaskId(null);
          setCoverGenerating(false);
          const nextAt = Date.now();
          const completedRenderTitle = coverRenderTitleText || coverDisplayTitle;
          const nextRenderEngine = String(task.result.render_engine || '');
          if (nextRenderEngine !== 'hyperframes') {
            const engineError = '封面任务未返回可用的渲染结果，已拒绝使用该成片，请重新生成。';
            setCoverStatus('error');
            setCoverError(engineError);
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
          setCoverGeneratedVideoUrl(task.result.video_url || '');
          setCoverProjectVideoPath(task.result.project_video_path || '');
          setCoverGeneratedAt(nextAt);
          setCoverRenderEngine('hyperframes');
          setCoverRenderTitleText(completedRenderTitle);
          setCoverRenderTextLayout(coverTextLayout);
          setCoverRenderSettings(currentCoverRenderSettings);
          setCoverViewMode('result');
          setCoverStatus('completed');
          setCoverError('');
          setSaveState('saved');
          showSuccess('封面已添加');
          if (projectName) {
            await updateProjectStep(projectName, {
              step_key: STEP_KEY,
              updates: buildPayload({
                completed: true,
                generated_video_url: task.result.video_url,
                project_video_path: task.result.project_video_path,
                generated_at: nextAt,
                render_engine: 'hyperframes',
                task_id: '',
                status: 'completed',
                title_text: coverTitleText,
                manual_title_text: coverTitleText,
                render_title_text: completedRenderTitle,
                render_text_layout: coverTextLayout,
                render_settings: currentCoverRenderSettings,
              }),
            });
          }
          return;
        }
        setCoverTaskId(null);
        setCoverGenerating(false);
        setCoverStatus('error');
        setCoverError(task.error || '封面合成失败');
        setSaveState('error');
        showError(task.error || '封面合成失败');
    },
    onNoticeablePollError: (error) => {
      showError(`封面任务状态查询失败，正在重试中${formatTaskPollErrorDetail(error)}`);
    },
  });

  useEffect(() => {
    if (!coverEnabled) {
      setCoverViewMode('preview');
      return;
    }
    if (coverViewMode === 'result' && !coverGeneratedVideoUrl) setCoverViewMode('preview');
  }, [coverEnabled, coverGeneratedVideoUrl, coverViewMode]);

  useEffect(() => {
    if (needsInitialDefaultTemplate) return;
    if (!projectName || !coverEnabled || (!coverSourceVideoPath && !hasCustomCover)) {
      setCoverComposition(null);
      setCoverCompositionLoading(false);
      setCoverCompositionError('');
      return;
    }

    let cancelled = false;
    setCoverCompositionLoading(true);
    setCoverCompositionError('');
    const timer = window.setTimeout(() => {
      void buildProjectCoverPreviewComposition(projectName, {
        ...coverStyleRef.current,
        text_layout: coverTextLayoutRef.current,
        title_text: coverDisplayTitle,
        cover_enabled: coverEnabled,
        source_mode: DEFAULT_COVER_SOURCE_MODE,
        custom_cover_path: customCoverPath || null,
        custom_cover_asset_version: coverAssetVersion,
        custom_cover_mode: customCoverMode,
        template_id: selectedCoverTemplateId,
        composition_template: coverCompositionTemplate,
      })
        .then(result => {
          if (cancelled) return;
          setCoverComposition(result);
        })
        .catch(error => {
          if (cancelled) return;
          setCoverCompositionError(neutralizeRendererDisplayMessage(error instanceof Error ? error.message : '封面预览生成失败'));
        })
        .finally(() => {
          if (!cancelled) setCoverCompositionLoading(false);
        });
    }, 450);

    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [coverCompositionStructureKey, coverEnabled, needsInitialDefaultTemplate]);

  // 防抖保存
  useEffect(() => {
    if (!projectName || restoringRef.current || needsInitialDefaultTemplate || coverGenerating || coverTaskId || coverUploading || templateApplying) return;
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
  }, [flushDraft, needsInitialDefaultTemplate, projectName, saveState, serializedDraft, coverGenerating, coverTaskId, coverUploading, templateApplying]);

  function updateCoverStyle<K extends keyof CoverStyleDraft>(key: K, value: CoverStyleDraft[K]) {
    if (key === 'image_blur_strength') {
      updateCoverImageBlur(Number(value));
      return;
    }
    if (!selectedCoverTextLayerId) return;
    setCoverTextLayout(prev => updateCoverTextLayer(prev, selectedCoverTextLayerId, layer => (
      layer.locked ? layer : { ...layer, style: toCoverTextLayerStyle({ ...layer.style, [key]: value }) }
    )));
  }

  function updateCoverImageBlur(value: number) {
    setCoverTextLayout(prev => ({ ...prev, canvas: { ...prev.canvas, image_blur_strength: value } }));
  }

  async function handleUploadFile(file: File) {
    if (!projectName) return;
    setCoverUploading(true);
    setCoverUploadProgress(createInitialUploadProgressFromSize(file.size));
    try {
      const resp = await uploadProjectCustomCover(projectName, file, {
        onUploadProgress: (progress) => setCoverUploadProgress(toUploadProgressView(progress)),
      });
      setCustomCoverPath(resp.path);
      setCoverAssetVersion(resp.asset_version);
      setCustomCoverMode('image_only');
      setCustomCoverName(file.name);
      showSuccess('自定义封面已上传');
    } catch (error) {
      showError(error instanceof Error ? error.message : '封面上传失败');
    } finally {
      setCoverUploading(false);
      setCoverUploadProgress(null);
    }
  }

  function clearCustomCover() {
    setCustomCoverPath('');
    setCoverAssetVersion('');
    setCustomCoverMode('image_only');
    setCustomCoverName('');
  }

  async function applyCoverTemplate(template: CoverTemplate) {
    if (!projectName || templateApplying) return;
    setTemplateApplying(true);
    try {
      const projectAsset = template.coverImagePath
        ? await copyProjectCoverTemplateImage(projectName, template.id)
        : null;
      const nextLayout = normalizeCoverTextLayout(template.textLayout, template.style, template.previewTitleText);
      setSelectedCoverTemplateId(template.id);
      setCoverTextLayout(nextLayout);
      if (!resolvePrimaryCoverLayer(nextLayout)) setCoverTitleText('');
      setSelectedCoverTextLayerId(resolvePrimaryCoverLayer(nextLayout)?.id || nextLayout.layers.at(-1)?.id || null);
      setCoverCompositionTemplate(template.compositionTemplate || 'classic-title');
      setCustomCoverPath(projectAsset?.path || '');
      setCoverAssetVersion(projectAsset?.asset_version || '');
      setCustomCoverName(projectAsset ? template.name : '');
      if (template.customCoverMode) setCustomCoverMode(template.customCoverMode);
      setPickerOpen(false);
      showSuccess(`已应用模板「${template.name}」`);
    } catch (error) {
      showError(error instanceof Error ? error.message : '应用封面模板失败');
    } finally {
      setTemplateApplying(false);
    }
  }

  function openCoverTemplatePicker() {
    setPickerSelectedId(selectedCoverTemplateId || sortedTemplates[0]?.id || '');
    setPickerSearch('');
    setPickerOpen(true);
  }

  function confirmCoverTemplatePicker() {
    if (!pickerSelectedId) return;
    const template = coverTemplates.find(item => item.id === pickerSelectedId);
    if (template) void applyCoverTemplate(template);
  }

  async function openCoverTemplateSettings() {
    if (projectName) {
      try {
        await persistDraft();
      } catch (error) {
        showError(error instanceof Error ? error.message : '保存当前封面设置失败，请保存成功后再前往模板管理');
        return;
      }
    }
    setPickerOpen(false);
    navigate(addWorkflowReturnTo('/settings?section=coverTemplates', buildWorkflowReturnTo(projectName, 7)));
  }

  function resetCoverStyle() {
    if (selectedTemplate) {
      const nextLayout = normalizeCoverTextLayout(selectedTemplate.textLayout, selectedTemplate.style, selectedTemplate.previewTitleText);
      setCoverTextLayout(nextLayout);
      if (!resolvePrimaryCoverLayer(nextLayout)) setCoverTitleText('');
      setSelectedCoverTextLayerId(resolvePrimaryCoverLayer(nextLayout)?.id || nextLayout.layers.at(-1)?.id || null);
      setCoverCompositionTemplate(selectedTemplate.compositionTemplate || 'classic-title');
    } else {
      const nextLayout = createPrimaryCoverTextLayout(mergeCoverStyle());
      setCoverTextLayout(nextLayout);
      setSelectedCoverTextLayerId(nextLayout.layers[0]?.id || null);
      setCoverCompositionTemplate('classic-title');
    }
  }

  async function persistDraft() {
    await flushDraft();
  }

  async function handleApplyCover() {
    if (!projectName) return;
    if (!coverEnabled) { showInfo('当前已跳过封面'); return; }
    if (!coverSourceVideoPath) { showInfo('请先准备源视频'); return; }
    const renderTitleText = coverDisplayTitle;
    setCoverGenerating(true);
    setCoverStatus('processing');
    setCoverError('');
    setCoverGeneratedVideoUrl('');
    setCoverProjectVideoPath('');
    setCoverGeneratedAt(null);
    setCoverRenderTitleText(renderTitleText);
    setCoverRenderTextLayout(coverTextLayout);
    setCoverRenderSettings(currentCoverRenderSettings);
    setCoverRenderEngine('');
    setCoverViewMode('preview');
    try {
      const task = await applyProjectCoverTask(projectName, {
        ...coverStyle,
        text_layout: coverTextLayout,
        title_text: renderTitleText,
        manual_title_text: coverTitleText,
        binding_overrides: coverTitleText ? { generated_title: coverTitleText } : {},
        render_title_text: renderTitleText,
        cover_enabled: coverEnabled,
        source_mode: DEFAULT_COVER_SOURCE_MODE,
        custom_cover_path: customCoverPath || null,
        custom_cover_asset_version: coverAssetVersion,
        custom_cover_mode: customCoverMode,
        template_id: selectedCoverTemplateId,
        composition_template: coverCompositionTemplate,
        source_video_path: coverSourceVideoPath,
      });
      setCoverTaskId(task.task_id);
      setSaveState('saving');
      await updateProjectStep(projectName, {
        step_key: STEP_KEY,
        updates: buildPayload({
          completed: false,
          task_id: task.task_id,
          status: 'processing',
          generated_video_url: '',
          project_video_path: '',
          generated_at: null,
          render_title_text: renderTitleText,
          render_text_layout: null,
          render_settings: currentCoverRenderSettings,
          render_engine: '',
        }),
      });
    } catch (error) {
      setCoverGenerating(false);
      setCoverStatus('error');
      const msg = error instanceof Error ? error.message : '封面合成启动失败';
      setCoverError(msg);
      setSaveState('error');
      showError(msg);
    }
  }

  async function handleToggleCoverEnabled() {
    const nextEnabled = !coverEnabled;
    setCoverEnabled(nextEnabled);
    if (!projectName || restoringRef.current || coverGenerating || coverTaskId || coverUploading || templateApplying) return;
    const completed = nextEnabled ? Boolean(coverGeneratedVideoUrl) : Boolean(coverSourceVideoPath);
    const status = nextEnabled
      ? (coverGeneratedVideoUrl ? 'completed' : coverGenerating ? 'processing' : 'draft')
      : (coverSourceVideoPath ? 'completed' : 'draft');
    const payload = buildPayload({
      cover_enabled: nextEnabled,
      completed,
      status,
    });
    setSaveState('saving');
    try {
      await updateProjectStep(projectName, { step_key: STEP_KEY, updates: payload });
      baselineRef.current = JSON.stringify(payload);
      setSaveState('saved');
    } catch {
      setSaveState('error');
    }
  }

  async function handleSaveTemplate() {
    if (!projectName || !saveName.trim()) return;
    setSaving(true);
    try {
      await saveCoverTemplateFromWorkflow({
        template_id: `cover-template-${Date.now()}`,
        project_name: projectName,
        template_name: saveName.trim(),
        description: saveDesc.trim(),
        style: coverStyle,
        layoutVersion: 2,
        textLayout: coverTextLayout,
        source_mode: DEFAULT_COVER_SOURCE_MODE,
        custom_cover_path: customCoverPath || null,
        custom_cover_mode: customCoverMode,
        composition_template: coverCompositionTemplate,
        title_text: coverDisplayTitle,
      });
      const templates = await listCoverTemplates();
      setCoverTemplates(templates);
      setSaveOpen(false);
      setSaveName('');
      setSaveDesc('');
      showSuccess('封面模板已保存');
    } catch (error) {
      showError(error instanceof Error ? error.message : '保存模板失败');
    } finally {
      setSaving(false);
    }
  }

  async function handleNext() {
    try { await persistDraft(); goToNextStep(); }
    catch (error) { showError(error instanceof Error ? error.message : '保存失败'); }
  }

  const canContinue = !coverGenerating && !coverUploading && !templateApplying && (!coverEnabled || Boolean(coverGeneratedVideoUrl));
  const coverSettingsDisabled = !coverEnabled || coverGenerating || coverUploading || templateApplying;
  const primaryLabel = coverGenerating ? '添加封面中…' : coverGeneratedVideoUrl ? '重新添加封面' : '添加封面';
  const sortedTemplates = [...coverTemplates].sort((a, b) => Number(b.isDefault) - Number(a.isDefault) || String(b.updatedAt).localeCompare(String(a.updatedAt)));
  const normalizedTemplateSearch = pickerSearch.trim().toLowerCase();
  const filteredCoverTemplates = normalizedTemplateSearch
    ? sortedTemplates.filter(template => [template.name, template.description].filter(Boolean).join(' ').toLowerCase().includes(normalizedTemplateSearch))
    : sortedTemplates;
  const resolveCoverTemplatePreviewSource = (template: Pick<CoverTemplate, 'id' | 'coverImagePath' | 'previewClassName' | 'updatedAt'>) => (
    template.coverImagePath
      ? resolveCoverTemplateImageUrl(template.id, `${template.coverImagePath}:${template.updatedAt || ''}`)
      : resolveTemplatePreviewCoverUrl(template.previewClassName)
  );
  const topControls = useMemo(() => (
    <div className="flex min-w-0 items-center gap-2">
      <button
        type="button"
        disabled={coverGenerating || coverUploading}
        onClick={() => void handleToggleCoverEnabled()}
        className={`flex h-9 items-center gap-2 rounded-lg border px-3 text-[12px] font-bold transition disabled:cursor-not-allowed disabled:opacity-60 ${!coverEnabled
          ? 'border-violet-200 bg-violet-50 text-violet-700'
          : 'border-slate-200 bg-white text-slate-600 hover:border-violet-200'
          }`}
      >
        <span className={`inline-flex h-5 w-9 items-center rounded-full p-0.5 ${!coverEnabled ? 'justify-end bg-violet-500' : 'justify-start bg-slate-300'}`}>
          <span className="h-4 w-4 rounded-full bg-white shadow-sm" />
        </span>
        跳过添加封面
      </button>
    </div>
  ), [coverEnabled, coverGenerating, coverUploading]);

  useEffect(() => {
    onTopControlsChange?.(topControls);
    return () => onTopControlsChange?.(null);
  }, [onTopControlsChange, topControls]);

  return (
    <div className="flex min-h-0 flex-1 flex-col overflow-hidden">
      <input ref={fileInputRef} type="file" accept="image/*" className="hidden" onChange={e => { const f = e.target.files?.[0]; if (f) void handleUploadFile(f); e.target.value = ''; }} />

      <div className="flex min-h-0 flex-1 gap-5 bg-slate-50/35 px-7 py-5">
        {/* 左：封面预览 */}
        <div className={`flex min-w-0 flex-1 flex-col overflow-hidden rounded-2xl border border-slate-200 bg-white ${coverEnabled ? '' : 'opacity-50'}`}>
          <div className="flex h-11 shrink-0 items-center justify-between border-b border-slate-100 px-4">
            <div className="flex min-w-0 items-center gap-2">
              <span className="text-[13px] font-bold text-slate-700">{isResultPreview ? '封面结果' : '预览'}</span>
              <span className="rounded-lg bg-slate-100 px-2 py-1 text-[11px] font-bold text-slate-500">
                {isResultPreview ? '带封面成片' : '封面预览'}
              </span>
              {isResultPreview && coverRenderEngine ? (
                <span className="rounded-lg bg-emerald-50 px-2 py-1 text-[11px] font-bold text-emerald-700">
                  HTML
                </span>
              ) : null}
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
              {showPreviewTabs ? (
                <div className="flex h-8 shrink-0 items-center rounded-lg bg-slate-100 p-0.5">
                  <button
                    type="button"
                    onClick={() => setCoverViewMode('preview')}
                    className={`flex h-7 items-center rounded-md px-3 text-[11px] font-black transition ${
                      activePreviewMode === 'preview' ? 'bg-white text-violet-600 shadow-sm' : 'text-slate-500 hover:text-slate-700'
                    }`}
                  >
                    预览
                  </button>
                  {canShowResultPreview ? (
                    <button
                      type="button"
                      onClick={() => setCoverViewMode('result')}
                      className={`flex h-7 items-center rounded-md px-3 text-[11px] font-black transition ${
                        activePreviewMode === 'result' ? 'bg-white text-violet-600 shadow-sm' : 'text-slate-500 hover:text-slate-700'
                      }`}
                    >
                      结果
                    </button>
                  ) : null}
                </div>
              ) : null}
            </div>
          </div>
          <div className="flex min-h-0 flex-1 items-center justify-center bg-zinc-950 p-5">
          {isResultPreview && generatedPreviewUrl ? (
            <div className="relative flex aspect-[9/16] h-full max-h-[440px] items-center justify-center overflow-hidden rounded-2xl bg-black ring-1 ring-white/10">
              <video key={generatedPreviewUrl} controls src={generatedPreviewUrl} preload="metadata" className="h-full w-full object-contain" />
              <span className="absolute left-2 top-2 flex items-center gap-1 rounded bg-black/60 px-1.5 py-0.5 text-[9px] font-bold text-violet-200"><ImageIcon size={9} />带封面成片</span>
            </div>
          ) : !coverSourceVideoPath && !hasCustomCover ? (
            <StepPreviewFrame>
              <StepPreviewEmptyState
                icon={<ImageIcon size={28} />}
                title={PREVIEW_EMPTY_COPY.title}
                detail={missingUpstreamStep === 2 ? '请先完成第 2 步配音与第 3 步口播生成。' : '请先完成第 3 步数字人口播视频生成。'}
                actionLabel={missingUpstreamStep === 2 ? '去第 2 步生成配音' : '去第 3 步生成口播'}
                onAction={() => {
                  void flushActiveDraft().catch(() => undefined).finally(() => setCurrentStep(missingUpstreamStep));
                }}
              />
            </StepPreviewFrame>
          ) : (
            <div className="relative flex aspect-[9/16] h-full max-h-[440px] items-center justify-center overflow-hidden rounded-2xl bg-black ring-1 ring-white/10">
              {coverComposition?.html ? (
                <HyperframesCoverEditorCanvas
                  html={coverComposition.html}
                  width={coverComposition.width}
                  height={coverComposition.height}
                  style={selectedCoverStyle}
                  textLayout={coverTextLayout}
                  selectedLayerId={selectedCoverTextLayerId}
                  interactive={coverEnabled && coverShowsText}
                  showSafeZone
                  className="h-full w-full"
                  onStyleChange={(patch) => {
                    if (!selectedCoverTextLayerId) return;
                    setCoverTextLayout(prev => updateCoverTextLayer(prev, selectedCoverTextLayerId, layer => (
                      layer.locked ? layer : { ...layer, style: toCoverTextLayerStyle({ ...layer.style, ...patch }) }
                    )));
                  }}
                  onSelectedLayerIdChange={setSelectedCoverTextLayerId}
                />
              ) : (
                <div className="flex h-full w-full flex-col items-center justify-center px-5 text-center text-[12px] font-bold text-slate-400">
                  {coverCompositionLoading ? <Loader2 size={20} className="mb-2 animate-spin text-violet-300" /> : <ImageIcon size={22} className="mb-2 text-slate-500" />}
                  <span>{coverCompositionError || (coverCompositionLoading ? 'HTML 封面预览生成中' : 'HTML 封面预览暂不可用')}</span>
                </div>
              )}
              {coverCompositionLoading && coverComposition?.html ? (
                <span className="pointer-events-none absolute right-2 top-2 z-50 flex items-center gap-1 rounded bg-black/60 px-1.5 py-0.5 text-[9px] font-bold text-violet-200">
                  <Loader2 size={9} className="animate-spin" />更新中
                </span>
              ) : null}
              {coverComposition?.html && coverCompositionError ? (
                <span data-hf-preview-error="true" className="pointer-events-none absolute left-2 top-2 z-50 max-w-[calc(100%-1rem)] rounded bg-amber-500/90 px-2 py-1 text-[9px] font-bold text-white shadow-sm">
                  {coverCompositionError}
                </span>
              ) : null}
            </div>
          )}
          </div>
        </div>

        {/* 右：设置面板 */}
        <div className="flex w-[392px] shrink-0 flex-col overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-sm">
          <div className="shrink-0 flex items-center justify-between border-b border-slate-100 px-4 py-2.5">
            <span className="flex items-center gap-2 text-[13px] font-bold text-slate-700">
              <ImageIcon size={13} className="text-violet-500" />
              封面设置
            </span>
            <div className="flex items-center gap-1.5">
              <button disabled={coverSettingsDisabled} onClick={resetCoverStyle} title="重置样式" className="flex h-8 w-8 items-center justify-center rounded-lg border border-slate-200 bg-white text-slate-400 transition hover:border-violet-300 hover:text-violet-600 disabled:cursor-not-allowed disabled:opacity-50">
                <RotateCw size={13} />
              </button>
              <button disabled={coverSettingsDisabled} onClick={() => setSaveOpen(true)} title="保存封面模板" aria-label="保存封面模板" className="flex h-8 w-8 items-center justify-center rounded-lg border border-slate-200 bg-white text-slate-400 transition hover:border-violet-300 hover:text-violet-600 disabled:cursor-not-allowed disabled:opacity-50">
                <Save size={13} />
              </button>
              <button disabled={coverSettingsDisabled} onClick={openCoverTemplatePicker} className="flex h-8 items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 text-[12px] font-bold text-slate-600 transition hover:border-violet-200 hover:bg-violet-50/40 hover:text-violet-700 disabled:cursor-not-allowed disabled:opacity-50">
                <Maximize2 size={12} className="text-violet-500" />
                封面模板
              </button>
            </div>
          </div>
          <div className={`custom-scrollbar min-h-0 flex-1 overflow-y-auto ${coverEnabled ? '' : 'pointer-events-none opacity-50'}`}>
            <CoverTextLayersPanel
              layout={coverTextLayout}
              selectedLayerId={selectedCoverTextLayerId}
              generatedTitle={generatedTitle}
              primaryTitleText={coverTitleText}
              disabled={coverSettingsDisabled}
              pureImageMode={hasCustomCover && customCoverMode === 'image_only'}
              onLayoutChange={(nextLayout) => {
                setCoverTextLayout(nextLayout);
                if (!resolvePrimaryCoverLayer(nextLayout)) setCoverTitleText('');
              }}
              onSelectedLayerIdChange={setSelectedCoverTextLayerId}
              onPrimaryTitleTextChange={setCoverTitleText}
            />
            
            {/* 封面来源与样式 */}
            <CoverSettingsPanel
              variant="full"
              styleContentScrollable={false}
              className="!border-0 !bg-transparent pb-2"
              hasCustomCover={hasCustomCover}
              customCoverMode={customCoverMode}
              onCustomCoverModeChange={setCustomCoverMode}
              onClearCustomCover={clearCustomCover}
              customCoverName={customCoverName}
              disabled={coverSettingsDisabled}
              uploading={coverUploading}
              fontList={coverFontOptions}
              style={selectedCoverStyle}
              styleDisabled={!selectedCoverTextLayer || selectedCoverTextLayer.locked}
              styleTitle={selectedCoverTextLayer?.name || ''}
              hasTextLayer={Boolean(selectedCoverTextLayer)}
              imageBlurStrength={coverTextLayout.canvas.image_blur_strength}
              onStyleChange={updateCoverStyle}
              onImageBlurChange={updateCoverImageBlur}
              onUploadRequested={() => fileInputRef.current?.click()}
            />

          </div>
        </div>
      </div>

      {/* 底栏 */}
      <div className="shrink-0 border-t border-slate-200/70 px-7 py-3.5 flex items-center gap-4 bg-white">
        <ImageIcon size={16} className={canContinue ? 'text-violet-500' : 'text-slate-300'} />
        {canContinue ? (
          <div className="flex min-w-0 items-center gap-2">
            <span className="shrink-0 text-sm font-bold text-slate-800">封面成片</span>
            <span className="relative h-3 w-3 shrink-0 rounded-full bg-emerald-500">
              <Check size={8} strokeWidth={3} className="absolute left-1/2 top-1/2 -translate-x-1/2 -translate-y-1/2 text-white" />
            </span>
            <span className="truncate text-[12px] font-medium text-slate-400">
              {!coverEnabled
                ? `已跳过封面 · 来源：${coverSourceVideoLabel || '源视频'}`
                : `来源：${coverSourceVideoLabel || '源视频'}`}
            </span>
          </div>
        ) : (
          <div className="flex min-w-0 items-center gap-2">
            <span className="shrink-0 text-sm font-bold text-slate-400">封面成片</span>
            <span className="truncate text-[12px] font-medium text-slate-400">
              {coverSourceVideoPath ? `来源：${coverSourceVideoLabel || '源视频'} · 待添加` : '等待源视频'}
            </span>
          </div>
        )}
        <div className="flex-1" />
        {coverEnabled && (
          <button
            disabled={coverGenerating || coverUploading || !coverSourceVideoPath}
            onClick={() => void handleApplyCover()}
            className={`flex h-10 items-center gap-2 rounded-xl px-5 text-[13px] font-bold transition ${coverGenerating || coverUploading || !coverSourceVideoPath
              ? 'cursor-not-allowed bg-slate-100 text-slate-400'
              : coverGeneratedVideoUrl
                ? 'border border-violet-100 bg-violet-50 text-violet-700 hover:border-violet-200 hover:bg-violet-100'
                : 'bg-gradient-to-r from-violet-500 to-purple-500 text-white shadow-[0_10px_24px_rgba(139,92,246,0.30)] hover:-translate-y-0.5'
              }`}
          >
            {coverGenerating ? <Loader2 size={14} className="animate-spin" /> : coverGeneratedVideoUrl ? <RotateCw size={14} /> : <Wand2 size={14} />}{primaryLabel}
          </button>
        )}
        <button disabled={!canContinue} onClick={() => void handleNext()} className={`flex h-10 items-center gap-2 rounded-xl px-5 text-[13px] font-bold transition ${canContinue ? 'bg-gradient-to-r from-violet-500 to-purple-500 text-white shadow-[0_10px_24px_rgba(139,92,246,0.30)] hover:-translate-y-0.5' : 'bg-slate-100 text-slate-400 cursor-not-allowed'}`}>下一步：视频发布 <ArrowRight size={14} /></button>
      </div>

      {/* 模板库弹窗 */}
      {pickerOpen && (
        <ModalPortal>
          <div className="fixed inset-0 z-[120] flex items-center justify-center bg-slate-950/35 px-4 backdrop-blur-sm" onClick={() => { if (!templateApplying) setPickerOpen(false); }}>
            <div
              className="flex max-h-[86vh] w-full max-w-[860px] flex-col overflow-hidden rounded-2xl bg-white shadow-[0_30px_80px_rgba(15,23,42,0.25)]"
              onClick={e => e.stopPropagation()}
            >
              <div className="flex items-center justify-between border-b border-slate-100 px-6 py-4">
                <div className="flex min-w-0 items-center gap-2">
                  <ImageIcon size={18} className="shrink-0 text-violet-500" />
                  <h3 className="text-lg font-black text-slate-900">选择封面模板</h3>
                  <span className="ml-2 shrink-0 text-xs text-slate-400">共 {sortedTemplates.length} 个</span>
                </div>
                <button
                  type="button"
                  onClick={() => setPickerOpen(false)}
                  disabled={templateApplying}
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
                    value={pickerSearch}
                    onChange={event => setPickerSearch(event.target.value)}
                    placeholder="搜索模板名称 / 描述"
                    className="h-9 w-full rounded-lg border border-slate-200 bg-slate-50/70 pl-9 pr-3 text-[13px] text-slate-700 outline-none transition placeholder:text-slate-300 focus:border-violet-300"
                  />
                </div>
                <button
                  type="button"
                  onClick={() => void openCoverTemplateSettings()}
                  className="flex h-9 items-center gap-1.5 rounded-lg border border-violet-200 bg-violet-50 px-4 text-[12px] font-bold text-violet-700 transition hover:border-violet-300 hover:bg-violet-100"
                >
                  <Settings2 size={12} />
                  添加模板
                </button>
              </div>

              <div className="custom-scrollbar min-h-[280px] overflow-y-auto px-6 py-4">
                {filteredCoverTemplates.length ? (
                  <div className="grid content-start justify-start gap-4" style={{ gridTemplateColumns: 'repeat(auto-fill, minmax(128px, 144px))' }}>
                    {filteredCoverTemplates.map(template => {
                      const cover = resolveCoverTemplatePreviewSource(template);
                      const active = template.id === pickerSelectedId;
                      return (
                        <button
                          key={template.id}
                          type="button"
                          onClick={() => setPickerSelectedId(template.id)}
                          className={`group overflow-hidden rounded-xl border-2 bg-white text-left transition ${active ? 'border-violet-500 shadow-[0_12px_30px_rgba(139,92,246,0.16)]' : 'border-slate-200 hover:border-violet-300 hover:shadow-sm'}`}
                        >
                          <div className="relative flex aspect-[9/16] items-center justify-center bg-zinc-900">
                            <HyperframesCoverTemplatePreview
                              template={{ ...template, style: mergeCoverStyle(template.style) }}
                              baseImageUrl={cover}
                              titleText={template.previewTitleText || '封面标题'}
                              className="h-full w-full"
                            />
                            {template.isDefault && <span className="absolute left-1.5 top-1.5 rounded bg-black/55 px-1.5 py-0.5 text-[9px] font-bold text-white/80">默认</span>}
                            {active && <span className="absolute right-1.5 top-1.5 flex h-5 w-5 items-center justify-center rounded-full bg-violet-500 text-white shadow-sm"><Check size={11} strokeWidth={3} /></span>}
                          </div>
                          <div className="px-2.5 py-2">
                            <div className="truncate text-[12px] font-black text-slate-700">{template.name}</div>
                            {template.description ? <div className="mt-0.5 truncate text-[10px] font-medium text-slate-400">{template.description}</div> : null}
                            <div className="mt-0.5 text-[9px] font-bold text-violet-500">{template.textLayout?.layers.length || 1} 个文字图层</div>
                          </div>
                        </button>
                      );
                    })}
                  </div>
                ) : (
                  <div className="flex min-h-[280px] flex-col items-center justify-center rounded-xl border border-dashed border-slate-200 bg-slate-50/50 text-center">
                    <ImageIcon size={34} className="mb-3 text-slate-300" />
                    <div className="text-[13px] font-bold text-slate-600">{sortedTemplates.length ? '没有匹配的封面模板' : '暂无封面模板'}</div>
                    <div className="mt-1 text-[12px] text-slate-400">{sortedTemplates.length ? '可以换个关键词再试试。' : '可以先把当前封面样式保存为模板。'}</div>
                  </div>
                )}
              </div>

              <div className="flex items-center justify-between gap-4 border-t border-slate-100 px-6 py-4">
                <span className="text-[11px] font-medium text-slate-400">使用后将替换当前全部文字图层</span>
                <div className="flex items-center gap-2">
                  <button
                  type="button"
                  onClick={() => setPickerOpen(false)}
                  disabled={templateApplying}
                  className="rounded-lg border border-slate-200 px-4 py-2 text-sm font-bold text-slate-600 transition hover:bg-slate-50"
                >
                  取消
                  </button>
                  <button
                  type="button"
                  onClick={confirmCoverTemplatePicker}
                  disabled={!pickerSelectedId || templateApplying}
                  className="rounded-lg bg-gradient-to-r from-violet-500 to-purple-500 px-5 py-2 text-sm font-bold text-white shadow-[0_10px_24px_rgba(139,92,246,0.30)] transition hover:-translate-y-0.5 disabled:cursor-not-allowed disabled:translate-y-0 disabled:opacity-50"
                >
                  {templateApplying ? <><Loader2 size={14} className="mr-2 inline animate-spin" />应用中…</> : '使用该模板'}
                  </button>
                </div>
              </div>
            </div>
          </div>
        </ModalPortal>
      )}

      {/* 保存为模板弹窗 */}
      {saveOpen && (
        <ModalPortal>
          <div className="fixed inset-0 z-[120] flex items-center justify-center bg-black/50 p-4 backdrop-blur-sm" onClick={() => !saving && setSaveOpen(false)}>
            <div className="w-full max-w-[420px] overflow-hidden rounded-2xl bg-white text-slate-900 shadow-2xl" onClick={e => e.stopPropagation()}>
              <div className="flex items-center justify-between border-b border-slate-100 px-5 py-3.5">
                <h3 className="flex items-center gap-2 text-[15px] font-black text-slate-900"><i className="fa-solid fa-bookmark text-violet-500 text-sm" />保存封面模板</h3>
                <button onClick={() => !saving && setSaveOpen(false)} className="flex h-8 w-8 items-center justify-center rounded-full text-slate-400 hover:bg-slate-100"><X size={16} /></button>
              </div>
              <div className="space-y-3 px-5 py-4">
                <div><div className="mb-1.5 text-[11px] font-bold text-slate-500">模板名称</div><input value={saveName} onChange={e => setSaveName(e.target.value)} placeholder="如：黄字爆款封面" className="h-10 w-full rounded-lg border border-slate-200 bg-white px-3 text-[13px] font-bold text-slate-800 caret-slate-900 outline-none placeholder:text-slate-400 focus:border-violet-300" /></div>
                <div><div className="mb-1.5 text-[11px] font-bold text-slate-500">描述（选填）</div><input value={saveDesc} onChange={e => setSaveDesc(e.target.value)} placeholder="简单说明这个封面风格" className="h-10 w-full rounded-lg border border-slate-200 bg-white px-3 text-[12px] text-slate-700 caret-slate-900 outline-none placeholder:text-slate-400 focus:border-violet-300" /></div>
              </div>
              <div className="flex items-center justify-end gap-2 border-t border-slate-100 px-5 py-3.5">
                <button onClick={() => setSaveOpen(false)} disabled={saving} className="rounded-lg border border-slate-200 px-4 py-2 text-[13px] font-bold text-slate-600 hover:bg-slate-50 disabled:opacity-50">取消</button>
                <button onClick={() => void handleSaveTemplate()} disabled={saving || !saveName.trim()} className="flex items-center gap-1.5 rounded-lg bg-gradient-to-r from-violet-500 to-purple-500 px-5 py-2 text-[13px] font-bold text-white shadow-[0_10px_24px_rgba(139,92,246,0.30)] disabled:opacity-50">{saving && <Loader2 size={13} className="animate-spin" />}保存模板</button>
              </div>
            </div>
          </div>
        </ModalPortal>
      )}
      <UploadProgressModal
        open={Boolean(coverUploadProgress)}
        progress={coverUploadProgress}
        title="正在上传封面"
        description="封面文件正在传输到服务器，请保持页面打开。"
        processingTitle="正在保存封面"
        processingDescription="上传完成，后端正在保存封面文件。"
      />
    </div>
  );
}
