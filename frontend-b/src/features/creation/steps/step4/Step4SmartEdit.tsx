import { useCallback, useEffect, useMemo, useRef, useState, type MutableRefObject, type ReactNode } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  ArrowRight,
  Check,
  ChevronDown,
  Clapperboard,
  Download,
  Folder,
  Loader2,
  Play,
  RotateCw,
  Scissors,
  Upload,
  Wand2,
  Wind,
  X,
} from 'lucide-react';
import { API_BASE_URL } from '../../../../api/client';
import { getProject, updateProjectStep } from '../../../../api/project';
import { listMaterialLibraries, listMaterials, resolveMaterialFileUrl, type MaterialItem } from '../../../../api/settings';
import {
  generateSmartEditingTask,
  generateSmartEditManualTimelineTask,
  resolveSmartEditVideoUrl,
  uploadManualPipProjectMaterial,
  type ManualPipProjectMaterial,
  type SmartEditingTaskResult,
  type SmartEditManualTimelineTaskResult,
} from '../../../../api/videoEditing';
import { resolveGeneratedVideoUrl } from '../../../../api/videoGeneration';
import { RangeSliderField } from '../../../controls/RangeSliderField';
import ModalPortal from '../../../feedback/ModalPortal';
import { useToast } from '../../../feedback/ToastContext';
import {
  UploadProgressModal,
  createInitialUploadProgressFromSize,
  toUploadProgressView,
  type UploadProgressView,
} from '../../../feedback/UploadProgress';
import LazyThumb from '../../../../components/common/LazyThumb';
import { addWorkflowReturnTo, buildWorkflowReturnTo } from '../../../navigation/workflowReturn';
import { resolveSelectedFinalText, useCreation } from '../../CreationContext';
import { isStep2TtsUsable, isStep3MetahumanUsable } from '../../stepChainValidity';
import { formatTaskPollErrorDetail, useTaskPolling } from '../../../tasks/useTaskPolling';
import StepPreviewEmptyState, { PREVIEW_EMPTY_COPY, PREVIEW_SKIPPED_COPY } from '../StepPreviewEmptyState';
import { WORKFLOW_STEP_DEFAULTS } from '../../../../config/workflowStepDefaults';

export type Step4SaveState = 'idle' | 'saving' | 'saved' | 'error';
export type Step4PipMode = 'auto' | 'manual';

type SmartEditPlatform = 'deepseek';
type Step4Status = 'idle' | 'processing' | 'success' | 'error';
type Step4PreviewMode = 'preview' | 'result';
type ManualPipPosition = 'top' | 'middle' | 'bottom';

type ManualSegment = {
  id: string;
  legacyId?: string;
  segmentHash?: string;
  text: string;
  start: number;
  end: number;
  gapAfter?: number;
  materialId: string;
  materialPath?: string;
  materialSource?: string;
  position: ManualPipPosition;
};

type Props = {
  skip: boolean;
  onSkipChange: (skip: boolean) => void;
  pipMode: Step4PipMode;
  onPipModeChange: (mode: Step4PipMode) => void;
  onBusyChange?: (busy: boolean, message?: { title: string; detail: string }) => void;
  onSaveStateChange?: (state: Step4SaveState) => void;
};

const STEP_KEY = 'step4_smart_edit';
const SAVE_DEBOUNCE_MS = 1200;
const STEP_DEFAULTS = WORKFLOW_STEP_DEFAULTS.step4_smart_edit;
const PLATFORM_OPTIONS: Array<{ value: SmartEditPlatform; label: string }> = [
  { value: 'deepseek', label: 'DeepSeek 官方' },
];
const SLIDER_DENSITY_CLASS = '[&_button]:!h-5 [&_button]:!w-5 [&_input]:!h-1 [&_label]:!mb-1';

function buildManualTimelineSignaturePayload(payload: {
  projectName: string;
  referenceText: string;
  sourceVideoRaw: string;
  sourceProjectVideoPath: string;
  enableSilenceTrim: boolean;
  silenceThreshold: number;
  minSilenceDuration: number;
  keepSilence: number;
}) {
  return JSON.stringify({
    projectName: payload.projectName,
    referenceText: payload.referenceText,
    sourceVideoRaw: payload.sourceVideoRaw,
    sourceProjectVideoPath: payload.sourceProjectVideoPath,
    enableSilenceTrim: payload.enableSilenceTrim,
    silenceThreshold: payload.silenceThreshold,
    minSilenceDuration: payload.minSilenceDuration,
    keepSilence: payload.keepSilence,
  });
}

function normalizeManualSegmentText(value: string) {
  return String(value || '').replace(/\s+/g, '').trim();
}

function isStableManualSegmentId(value: string) {
  return /^seg_\d+_[0-9a-f]{8,}$/i.test(String(value || '').trim());
}

function isManualSegmentTimingClose(segment: ManualSegment, start: number, end: number) {
  return Math.abs(segment.start - start) < 0.15 && Math.abs(segment.end - end) < 0.15;
}

function hasManualMaterial(segment: ManualSegment | null | undefined) {
  return Boolean(segment?.materialId || segment?.materialPath || segment?.materialSource);
}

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
  if (!seconds) return '';
  const totalSeconds = Math.max(1, Math.round(seconds));
  const minutes = Math.floor(totalSeconds / 60);
  const rest = totalSeconds % 60;
  return `${minutes}:${String(rest).padStart(2, '0')}`;
}

function formatClock(value: unknown) {
  const seconds = Math.max(0, Math.round(parseDurationSeconds(value) ?? 0));
  const minutes = Math.floor(seconds / 60);
  const rest = seconds % 60;
  return `${String(minutes).padStart(2, '0')}:${String(rest).padStart(2, '0')}`;
}

function formatSegmentDuration(startValue: unknown, endValue: unknown) {
  const start = Number(startValue ?? 0);
  const end = Number(endValue ?? start);
  const duration = Math.max(0, Number.isFinite(end - start) ? end - start : 0);
  if (duration < 60) {
    const label = duration < 10 ? duration.toFixed(1).replace(/\.0$/, '') : String(Math.round(duration));
    return `${label}秒`;
  }
  const minutes = Math.floor(duration / 60);
  const seconds = Math.round(duration % 60);
  return `${minutes}分${String(seconds).padStart(2, '0')}秒`;
}

function stripTrailingSubtitlePunctuation(value: unknown) {
  const text = String(value ?? '').trim();
  const cleaned = text.replace(/[，。！？、；：""''【】（）《》…—,.!?;:'"\[\]\(\)<>]+$/u, '').trim();
  return cleaned || text;
}

function normalizeReferenceForCompare(value: unknown) {
  return String(value ?? '')
    .replace(/\s+/g, '')
    .replace(/[，。！？、；：,.!?;:"'“”‘’（）()[\]{}<>《》【】]/g, '')
    .toLowerCase();
}

function appendCacheKey(url: string, cacheKey: number | null) {
  if (!url || !cacheKey) return url;
  return `${url}${url.includes('?') ? '&' : '?'}t=${cacheKey}`;
}

function normalizePipMatchCount(value: unknown) {
  const parsed = Number(value ?? 0);
  return Number.isFinite(parsed) && parsed > 0 ? Math.floor(parsed) : 0;
}

function getPipMatchCount(result: SmartEditingTaskResult | null | undefined) {
  const value = result?.pip_matches_count ?? result?.matches_count ?? 0;
  return normalizePipMatchCount(value);
}

function normalizePlatform(_value: unknown): SmartEditPlatform {
  return STEP_DEFAULTS.platform as SmartEditPlatform;
}

function normalizePipMode(value: unknown): Step4PipMode {
  return String(value || '') === 'manual' ? 'manual' : STEP_DEFAULTS.pip_mode as Step4PipMode;
}

function materialIdOf(item: MaterialItem | null | undefined) {
  return String(item?.id || item?.material_id || '').trim();
}

function materialTitleOf(item: MaterialItem | null | undefined) {
  return String(item?.title || item?.file_name || item?.filename || item?.id || item?.material_id || '素材');
}

function materialSourceOf(item: MaterialItem | null | undefined) {
  return String((item as Record<string, unknown> | null | undefined)?.source || 'library');
}

function materialPathOf(item: MaterialItem | null | undefined) {
  return String((item as Record<string, unknown> | null | undefined)?.file_path || '');
}

function normalizeManualPipPosition(value: unknown): ManualPipPosition {
  const raw = String(value || '').trim();
  if (raw === 'top' || raw === 'bottom') return raw;
  return 'middle';
}

function normalizeVideoPathForCompare(value: unknown) {
  return String(value ?? '').trim().replace(/\\/g, '/').toLowerCase();
}

function toBackendPipPosition(value: ManualPipPosition): 'top' | 'center' | 'bottom' {
  return value === 'middle' ? 'center' : value;
}

function mapProjectMaterialToItem(material: ManualPipProjectMaterial): MaterialItem {
  const id = String(material.id || material.material_id || '').trim();
  return {
    id,
    material_id: String(material.material_id || id),
    file_name: material.file_name,
    filename: material.filename,
    title: material.title || material.file_name || material.filename || id,
    ...(material.file_path ? { file_path: material.file_path } : {}),
    ...(material.video_url ? { video_url: material.video_url } : {}),
    ...(material.thumbnail_url ? { thumbnail_url: material.thumbnail_url } : {}),
    source: material.source || 'project',
  } as MaterialItem;
}

function parseMaterialResolution(value: unknown) {
  const raw = String(value ?? '').trim();
  const match = raw.match(/(\d{2,5})\s*[xX×*]\s*(\d{2,5})/);
  if (!match) return null;
  const width = Number(match[1]);
  const height = Number(match[2]);
  return width > 0 && height > 0 ? { width, height } : null;
}

function formatMaterialResolution(size: { width: number; height: number } | null) {
  return size ? `${size.width}×${size.height}` : '';
}

function formatMaterialRatio(size: { width: number; height: number } | null) {
  if (!size) return '';
  if (Math.abs(size.width - size.height) <= 2) return '1:1';
  return size.width > size.height ? '横版' : '竖版';
}

function resolveMaybeApiUrl(value?: string | null) {
  if (!value) return '';
  if (/^https?:\/\//i.test(value)) return value;
  if (value.startsWith('/')) return `${API_BASE_URL}${value}`;
  return `${API_BASE_URL}/${value.replace(/^\/+/, '')}`;
}

function resolveMaterialThumbnailUrl(libraryName: string, item: MaterialItem | null | undefined) {
  const direct = String((item as Record<string, unknown> | null | undefined)?.thumbnail_url || '');
  if (direct) return resolveMaybeApiUrl(direct);
  const id = materialIdOf(item);
  if (!libraryName || !id) return '';
  return `${API_BASE_URL}/materials/${encodeURIComponent(libraryName)}/${encodeURIComponent(id)}/thumbnail`;
}

function resolveMaterialVideoUrl(libraryName: string, item: MaterialItem | null | undefined) {
  const direct = String((item as Record<string, unknown> | null | undefined)?.video_url || '');
  if (direct) return resolveMaybeApiUrl(direct);
  const id = materialIdOf(item);
  if (!libraryName || !id) return '';
  return resolveMaterialFileUrl(libraryName, id);
}

function buildManualSegments(value: unknown): ManualSegment[] {
  if (!Array.isArray(value)) return [];
  return value.map((segment, index) => {
    const item = segment as Record<string, unknown>;
    const gapAfter = Number(item.gap_after ?? item.gapAfter);
    return {
      id: String(item.segment_id || item.id || `seg_${index + 1}`),
      legacyId: String(item.legacy_segment_id || item.legacyId || ''),
      segmentHash: String(item.segment_hash || item.segmentHash || ''),
      text: String(item.text || '').trim(),
      start: Number(item.start || 0),
      end: Number(item.end || 0),
      gapAfter: Number.isFinite(gapAfter) ? gapAfter : undefined,
      materialId: String(item.material_id || item.materialId || ''),
      materialPath: String(item.material_path || item.materialPath || ''),
      materialSource: String(item.material_source || item.materialSource || ''),
      position: normalizeManualPipPosition(item.pip_position || item.position),
    };
  }).filter(segment => segment.text);
}

function serializeSegments(segments: ManualSegment[]) {
  return segments.map(segment => ({
    segment_id: segment.id,
    legacy_segment_id: segment.legacyId || '',
    segment_hash: segment.segmentHash || '',
    text: segment.text,
    start: segment.start,
    end: segment.end,
    gap_after: segment.gapAfter,
    material_id: segment.materialId,
    material_path: segment.materialPath || '',
    material_source: segment.materialSource || '',
    pip_position: toBackendPipPosition(segment.position),
    position: segment.position,
  }));
}

export default function Step4SmartEdit({
  skip,
  onSkipChange,
  pipMode,
  onPipModeChange,
  onBusyChange,
  onSaveStateChange,
}: Props) {
  const { projectName, goToNextStep, setCurrentStep, flushActiveDraft, step1, registerActiveDraftFlush } = useCreation();
  const navigate = useNavigate();
  const { showError, showInfo, showSuccess } = useToast();

  const [missingUpstreamStep, setMissingUpstreamStep] = useState<2 | 3>(3);

  const [referenceText, setReferenceText] = useState('');
  const [sourceVideoRaw, setSourceVideoRaw] = useState('');
  const [sourceProjectVideoPath, setSourceProjectVideoPath] = useState('');
  const [sourceDuration, setSourceDuration] = useState<number | null>(null);
  const [sourceGeneratedAt, setSourceGeneratedAt] = useState<number | null>(null);
  const [ttsSourceText, setTtsSourceText] = useState('');
  const [enableSilenceTrim, setEnableSilenceTrim] = useState(STEP_DEFAULTS.enable_silence_trim);
  const [silenceAdvancedOpen, setSilenceAdvancedOpen] = useState(false);
  const [silenceThreshold, setSilenceThreshold] = useState(STEP_DEFAULTS.silence_threshold);
  const [minSilenceDuration, setMinSilenceDuration] = useState(STEP_DEFAULTS.min_silence_duration);
  const [keepSilence, setKeepSilence] = useState(STEP_DEFAULTS.keep_silence);
  const [enablePip, setEnablePip] = useState(STEP_DEFAULTS.enable_pip);
  const [libraryName, setLibraryName] = useState(STEP_DEFAULTS.library_name);
  const [platform, setPlatform] = useState<SmartEditPlatform>(STEP_DEFAULTS.platform as SmartEditPlatform);
  const [deepMatch, setDeepMatch] = useState(STEP_DEFAULTS.deep_match);
  const [libraries, setLibraries] = useState<string[]>([]);
  const [librariesLoaded, setLibrariesLoaded] = useState(false);
  const [projectHydrated, setProjectHydrated] = useState(false);
  const explicitPipPreferenceRef = useRef<boolean | null>(null);
  const [materials, setMaterials] = useState<MaterialItem[]>([]);
  const [materialsLoading, setMaterialsLoading] = useState(false);
  const [manualProjectMaterials, setManualProjectMaterials] = useState<ManualPipProjectMaterial[]>([]);
  const [manualSegments, setManualSegments] = useState<ManualSegment[]>([]);
  const [manualDialogOpen, setManualDialogOpen] = useState(false);
  const [manualSelectedSegmentId, setManualSelectedSegmentId] = useState('');
  const [manualTimelineTaskId, setManualTimelineTaskId] = useState('');
  const [manualTimelinePreparing, setManualTimelinePreparing] = useState(false);
  const [manualTimelineSource, setManualTimelineSource] = useState('');
  const [manualTimelineSignature, setManualTimelineSignature] = useState('');
  const [manualUploading, setManualUploading] = useState(false);
  const [manualUploadProgress, setManualUploadProgress] = useState<UploadProgressView | null>(null);
  const [taskId, setTaskId] = useState('');
  const [generating, setGenerating] = useState(false);
  const [status, setStatus] = useState<Step4Status>('idle');
  const [errorMessage, setErrorMessage] = useState('');
  const [generatedVideoRaw, setGeneratedVideoRaw] = useState('');
  const [projectVideoPath, setProjectVideoPath] = useState('');
  const [generatedDuration, setGeneratedDuration] = useState<number | null>(null);
  const [generatedAt, setGeneratedAt] = useState<number | null>(null);
  const [previewMode, setPreviewMode] = useState<Step4PreviewMode>('preview');
  const [srtPath, setSrtPath] = useState('');
  const [trimmedVideoPath, setTrimmedVideoPath] = useState('');
  const [pipVideoPath, setPipVideoPath] = useState('');
  const [pipStatus, setPipStatus] = useState('disabled');
  const [pipErrorMessage, setPipErrorMessage] = useState('');
  const [pipMatchesCount, setPipMatchesCount] = useState(0);
  const [processingSteps, setProcessingSteps] = useState<string[]>([]);
  const [saveState, setSaveState] = useState<Step4SaveState>('idle');
  const [restoringProject, setRestoringProject] = useState(false);
  const restoringRef = useRef(false);
  const baselineRef = useRef('');
  const persistAfterRestoreRef = useRef(false);
  const uploadInputRef = useRef<HTMLInputElement | null>(null);

  const hasSourceVideo = Boolean(sourceVideoRaw || sourceProjectVideoPath);
  const sourceVideoPath = sourceProjectVideoPath || sourceVideoRaw;
  const currentFinalText = useMemo(() => resolveSelectedFinalText(step1).text.trim(), [step1]);
  const effectiveReferenceText = currentFinalText || referenceText.trim();
  const sourceMatchesCurrentCopy = useMemo(() => {
    const currentText = normalizeReferenceForCompare(effectiveReferenceText);
    const ttsText = normalizeReferenceForCompare(ttsSourceText);
    return !currentText || !ttsText || currentText === ttsText;
  }, [effectiveReferenceText, ttsSourceText]);
  const sourceDurationLabel = formatDuration(sourceDuration) || '时长读取中';
  const resultDurationLabel = formatDuration(skip ? sourceDuration : generatedDuration) || sourceDurationLabel;
  const sourcePreviewUrl = sourceVideoRaw ? appendCacheKey(resolveGeneratedVideoUrl(sourceVideoRaw), sourceGeneratedAt) : '';
  const generatedPreviewUrl = skip
    ? sourcePreviewUrl
    : generatedVideoRaw
      ? appendCacheKey(resolveSmartEditVideoUrl(generatedVideoRaw, projectName), generatedAt)
      : '';
  const canShowResultPreview = Boolean(!skip && generatedPreviewUrl);
  const canSwitchPreview = Boolean(canShowResultPreview && sourcePreviewUrl);
  const activePreviewMode: Step4PreviewMode = canShowResultPreview && (!sourcePreviewUrl || previewMode === 'result') ? 'result' : 'preview';
  const activePreviewUrl = activePreviewMode === 'result' ? generatedPreviewUrl : sourcePreviewUrl;
  const isResultPreview = activePreviewMode === 'result';
  const hasResult = Boolean((skip && hasSourceVideo) || generatedVideoRaw);
  const manualDisplayMaterials = useMemo(
    () => [
      ...manualProjectMaterials.map(mapProjectMaterialToItem),
      ...materials,
    ],
    [manualProjectMaterials, materials],
  );
  const currentManualTimelineSignature = useMemo(() => buildManualTimelineSignaturePayload({
    projectName: projectName || '',
    referenceText: effectiveReferenceText || '',
    sourceVideoRaw: sourceVideoRaw || '',
    sourceProjectVideoPath: sourceProjectVideoPath || '',
    enableSilenceTrim,
    silenceThreshold,
    minSilenceDuration,
    keepSilence,
  }), [
    effectiveReferenceText,
    enableSilenceTrim,
    keepSilence,
    minSilenceDuration,
    projectName,
    silenceThreshold,
    sourceProjectVideoPath,
    sourceVideoRaw,
  ]);
  const manualTimelineMatchesCurrent = manualTimelineSource === 'asr' && manualTimelineSignature === currentManualTimelineSignature;
  const visibleManualSegments = useMemo(
    () => manualTimelineMatchesCurrent ? manualSegments : [],
    [manualSegments, manualTimelineMatchesCurrent],
  );
  const configuredManualCount = visibleManualSegments.filter(segment => segment.materialId).length;
  const canGenerate = Boolean(projectName && hasSourceVideo && sourceMatchesCurrentCopy && !skip && !generating && (!enablePip || pipMode === 'manual' || libraryName));
  const canContinue = Boolean(!generating && sourceMatchesCurrentCopy && hasResult);

  const invalidateGeneratedSmartEdit = useCallback(() => {
    if (generatedVideoRaw || projectVideoPath || generatedAt !== null) {
      setGeneratedVideoRaw('');
      setProjectVideoPath('');
      setGeneratedDuration(null);
      setGeneratedAt(null);
      setPreviewMode('preview');
      setStatus('idle');
    }
  }, [generatedAt, generatedVideoRaw, projectVideoPath]);
  const selectedManualSegment = visibleManualSegments.find(segment => segment.id === manualSelectedSegmentId) ?? visibleManualSegments[0] ?? null;
  const selectedManualMaterial = selectedManualSegment
    ? manualDisplayMaterials.find(item => materialIdOf(item) === selectedManualSegment.materialId) ?? null
    : null;

  const mergeManualSegments = useCallback((nextSegments: Array<{
    segment_id?: string;
    legacy_segment_id?: string;
    segment_hash?: string;
    text?: string;
    start?: number;
    end?: number;
    gap_after?: number;
  }>) => {
    const existing = manualSegments;
    return nextSegments.map((segment, index) => {
      const nextId = String(segment.segment_id || `seg_${index + 1}`);
      const legacyId = String(segment.legacy_segment_id || '');
      const segmentHash = String(segment.segment_hash || '');
      const nextText = String(segment.text || '').trim();
      const nextTextKey = normalizeManualSegmentText(nextText);
      const nextStart = Number(segment.start || 0);
      const nextEnd = Number(segment.end || 0);
      const gapAfter = Number(segment.gap_after);
      const stableIdMatch = existing.find(item =>
        item.id === nextId
        && isStableManualSegmentId(nextId)
        && hasManualMaterial(item),
      );
      const exactLegacyMatch = existing.find(item =>
        (item.id === legacyId || item.legacyId === legacyId || item.id === nextId)
        && normalizeManualSegmentText(item.text) === nextTextKey
        && isManualSegmentTimingClose(item, nextStart, nextEnd)
        && hasManualMaterial(item),
      );
      const textTimingMatch = existing.find(item =>
        normalizeManualSegmentText(item.text) === nextTextKey
        && isManualSegmentTimingClose(item, nextStart, nextEnd)
        && hasManualMaterial(item),
      );
      const textMatches = existing.filter(item =>
        normalizeManualSegmentText(item.text) === nextTextKey
        && hasManualMaterial(item),
      );
      const uniqueTextMatch = textMatches.length === 1 ? textMatches[0] : null;
      const retained = stableIdMatch || exactLegacyMatch || textTimingMatch || uniqueTextMatch || null;
      return {
        id: nextId,
        legacyId,
        segmentHash,
        text: nextText || `口播句子 ${index + 1}`,
        start: nextStart,
        end: nextEnd,
        gapAfter: Number.isFinite(gapAfter) ? gapAfter : undefined,
        materialId: retained?.materialId || '',
        materialPath: retained?.materialPath || '',
        materialSource: retained?.materialSource || '',
        position: retained?.position || 'middle',
      } satisfies ManualSegment;
    });
  }, [manualSegments]);

  const buildManualTimelineSignature = useCallback(() => currentManualTimelineSignature, [currentManualTimelineSignature]);

  const buildPayload = useCallback((overrides?: Record<string, unknown>) => {
    const skipCompleted = Boolean(skip && hasSourceVideo);
    const generatedCompleted = Boolean(generatedVideoRaw);
    const completed = skipCompleted || generatedCompleted;
    const hasDraftContent = Boolean(
      skip
      || enablePip !== STEP_DEFAULTS.enable_pip
      || enableSilenceTrim !== STEP_DEFAULTS.enable_silence_trim
      || silenceThreshold !== STEP_DEFAULTS.silence_threshold
      || minSilenceDuration !== STEP_DEFAULTS.min_silence_duration
      || keepSilence !== STEP_DEFAULTS.keep_silence
      || libraryName
      || platform !== STEP_DEFAULTS.platform
      || pipMode !== STEP_DEFAULTS.pip_mode
      || deepMatch
      || configuredManualCount,
    );

    return {
      completed,
      status: completed ? 'completed' : (taskId || generating) ? 'processing' : hasDraftContent ? 'draft' : 'pending',
      skip_smart_edit: skip,
      enable_silence_trim: skip ? false : enableSilenceTrim,
      silence_threshold: silenceThreshold,
      min_silence_duration: minSilenceDuration,
      keep_silence: keepSilence,
      source_video_path: sourceVideoPath,
      source_generated_at: sourceGeneratedAt,
      enable_pip: skip ? false : enablePip,
      library_name: libraryName,
      platform,
      pip_mode: pipMode,
      deep_match: !skip && enablePip && pipMode === 'auto' ? deepMatch : false,
      manual_timeline_task_id: manualTimelineTaskId,
      manual_timeline_source: manualTimelineSource,
      manual_timeline_signature: manualTimelineSignature,
      manual_timeline_segments: serializeSegments(visibleManualSegments),
      manual_matches: serializeSegments(visibleManualSegments.filter(segment => segment.materialId)),
      manual_project_materials: manualProjectMaterials,
      task_id: taskId,
      generated_video_url: skipCompleted ? sourceVideoRaw : generatedVideoRaw,
      generated_duration: skipCompleted ? sourceDuration : generatedDuration,
      project_video_path: skipCompleted ? sourceProjectVideoPath : projectVideoPath,
      srt_path: srtPath,
      trimmed_video_path: trimmedVideoPath,
      pip_video_path: pipVideoPath,
      pip_status: pipStatus,
      pip_error_message: pipErrorMessage,
      pip_matches_count: pipMatchesCount,
      generated_at: skipCompleted ? sourceGeneratedAt : generatedAt,
      processing_steps: processingSteps,
      error_message: errorMessage,
      ...overrides,
    };
  }, [
    configuredManualCount,
    deepMatch,
    enablePip,
    enableSilenceTrim,
    errorMessage,
    generatedAt,
    generatedDuration,
    generatedVideoRaw,
    generating,
    hasSourceVideo,
    keepSilence,
    libraryName,
    manualProjectMaterials,
    manualTimelineSignature,
    manualTimelineSource,
    manualTimelineTaskId,
    minSilenceDuration,
    pipMode,
    pipErrorMessage,
    pipMatchesCount,
    pipStatus,
    pipVideoPath,
    platform,
    processingSteps,
    projectVideoPath,
    silenceThreshold,
    skip,
    sourceDuration,
    sourceGeneratedAt,
    sourceProjectVideoPath,
    sourceVideoPath,
    sourceVideoRaw,
    srtPath,
    taskId,
    trimmedVideoPath,
    visibleManualSegments,
  ]);

  const serializedDraft = useMemo(() => JSON.stringify(buildPayload()), [buildPayload]);

  const flushDraft = useCallback(async () => {
    if (!projectName) return;
    if (restoringRef.current) throw new Error('智能剪辑设置正在恢复，请稍后重试');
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
    onSaveStateChange?.(saveState);
    return () => onSaveStateChange?.('idle');
  }, [onSaveStateChange, saveState]);

  useEffect(() => {
    onBusyChange?.(
      Boolean(generating),
      generating
        ? {
          title: '正在执行智能剪辑',
          detail: '系统正在剪辑气口并合成画中画，完成前请不要切换项目或修改关键参数。',
        }
        : undefined,
    );
  }, [generating, onBusyChange]);

  useEffect(() => {
    let cancelled = false;
    setLibrariesLoaded(false);
    listMaterialLibraries()
      .then(nextLibraries => {
        if (cancelled) return;
        setLibraries(nextLibraries);
      })
      .catch(error => {
        if (!cancelled) showError(error instanceof Error ? error.message : '加载素材库失败');
      })
      .finally(() => {
        if (!cancelled) setLibrariesLoaded(true);
      });
    return () => { cancelled = true; };
  }, [showError]);

  useEffect(() => {
    if (!librariesLoaded || !projectHydrated) return;
    if (libraries.length > 0) {
      if (!libraryName) setLibraryName(libraries[0]);
      return;
    }
    if (pipMode === 'auto' && explicitPipPreferenceRef.current !== true && enablePip) {
      setEnablePip(false);
    }
  }, [enablePip, libraries, librariesLoaded, libraryName, pipMode, projectHydrated]);

  useEffect(() => {
    if (!libraryName) {
      setMaterials([]);
      return;
    }
    let cancelled = false;
    setMaterialsLoading(true);
    listMaterials(libraryName)
      .then(items => {
        if (!cancelled) setMaterials(items);
      })
      .catch(error => {
        if (!cancelled) {
          setMaterials([]);
          showError(error instanceof Error ? error.message : '加载素材失败');
        }
      })
      .finally(() => {
        if (!cancelled) setMaterialsLoading(false);
      });
    return () => { cancelled = true; };
  }, [libraryName, showError]);

  useEffect(() => {
    if (!projectName) {
      baselineRef.current = '';
      persistAfterRestoreRef.current = false;
      setRestoringProject(false);
      setReferenceText('');
      setTtsSourceText('');
      setSourceVideoRaw('');
      setSourceProjectVideoPath('');
      setSourceDuration(null);
      setGeneratedVideoRaw('');
      setPreviewMode('preview');
      setPipStatus('disabled');
      setPipErrorMessage('');
      setPipMatchesCount(0);
      setManualProjectMaterials([]);
      setManualSegments([]);
      setManualSelectedSegmentId('');
      setManualTimelineTaskId('');
      setManualTimelinePreparing(false);
      setManualTimelineSource('');
      setManualTimelineSignature('');
      setManualDialogOpen(false);
      setTaskId('');
      setGenerating(false);
      setSaveState('idle');
      restoringRef.current = false;
      setProjectHydrated(true);
      explicitPipPreferenceRef.current = null;
      return;
    }

    let cancelled = false;
    restoringRef.current = true;
    setProjectHydrated(false);
    explicitPipPreferenceRef.current = null;
    baselineRef.current = '';
    persistAfterRestoreRef.current = false;
    setRestoringProject(false);
    setManualProjectMaterials([]);
    setManualSegments([]);
    setManualSelectedSegmentId('');
    setManualTimelineTaskId('');
    setManualTimelinePreparing(false);
    setManualTimelineSource('');
    setManualTimelineSignature('');
    setManualDialogOpen(false);
    setPipStatus('disabled');
    setPipErrorMessage('');
    setPipMatchesCount(0);
    const restoreLoadingTimer = window.setTimeout(() => {
      if (!cancelled) setRestoringProject(true);
    }, 650);
    setSaveState('idle');
    getProject(projectName)
      .then(project => {
        if (cancelled) return;
        const step1 = project.steps?.step1_copywriting ?? {};
        const step2 = project.steps?.step2_tts ?? {};
        const step3 = project.steps?.step3_metahuman ?? {};
        const step4 = project.steps?.[STEP_KEY] ?? {};
        const hasStep4State = Object.keys(step4).length > 0;
        const restoredSkip = Boolean(step4.skip_smart_edit);
        const restoredPipMode = normalizePipMode(step4.pip_mode);
        const restoredGeneratedAt = typeof step4.generated_at === 'number' ? step4.generated_at : null;
        const restoredTaskId = String(step4.task_id || '');
        const restoredProcessing = String(step4.status || '') === 'processing' && restoredTaskId;
        const restoredReferenceText = String(step1.final_copy_text || step1.rewrite_text || step1.original_text || '');
        const restoredEnableSilenceTrim = step4.enable_silence_trim === undefined
          ? STEP_DEFAULTS.enable_silence_trim
          : Boolean(step4.enable_silence_trim);
        const restoredSilenceThreshold = Number(step4.silence_threshold ?? STEP_DEFAULTS.silence_threshold);
        const restoredMinSilenceDuration = Number(step4.min_silence_duration ?? STEP_DEFAULTS.min_silence_duration);
        const restoredKeepSilence = Number(step4.keep_silence ?? STEP_DEFAULTS.keep_silence);
        const restoredTimelineSegments = buildManualSegments(step4.manual_timeline_segments);
        const restoredManualMatches = buildManualSegments(step4.manual_matches);
        const restoredProjectMaterials = Array.isArray(step4.manual_project_materials)
          ? (step4.manual_project_materials as Array<Record<string, unknown>>).map((material) => ({
            id: String(material.id || material.material_id || ''),
            material_id: String(material.material_id || material.id || ''),
            file_name: typeof material.file_name === 'string' ? material.file_name : undefined,
            filename: typeof material.filename === 'string' ? material.filename : undefined,
            title: typeof material.title === 'string' ? material.title : undefined,
            file_path: String(material.file_path || ''),
            thumbnail_path: typeof material.thumbnail_path === 'string' ? material.thumbnail_path : undefined,
            video_url: typeof material.video_url === 'string' ? material.video_url : undefined,
            thumbnail_url: typeof material.thumbnail_url === 'string' ? material.thumbnail_url : undefined,
            source: String(material.source || 'project'),
          })).filter(material => material.id || material.material_id)
          : [];
        const ttsUsable = isStep2TtsUsable(project.steps as Record<string, Record<string, unknown>>);
        const metahumanUsable = isStep3MetahumanUsable(project.steps as Record<string, Record<string, unknown>>);
        setMissingUpstreamStep(ttsUsable ? 3 : 2);
        const currentSourceVideoRaw = metahumanUsable ? String(step3.generated_video_url || '') : '';
        const currentSourceProjectVideoPath = metahumanUsable ? String(step3.project_video_path || '') : '';
        const currentSourceVideoPath = currentSourceProjectVideoPath || currentSourceVideoRaw;
        const currentSourceGeneratedAt = metahumanUsable && typeof step3.generated_at === 'number' ? step3.generated_at : null;
        const restoredSourceVideoPath = String(step4.source_video_path || '');
        const restoredSourceGeneratedAt = typeof step4.source_generated_at === 'number' ? step4.source_generated_at : null;
        const restoredHasSourceVideo = Boolean(currentSourceVideoPath.trim());
        const restoredHasStep4Result = Boolean(String(step4.generated_video_url || step4.project_video_path || '').trim());
        const upstreamMissing = !currentSourceVideoPath && (restoredHasStep4Result || restoredSkip);
        const sourcePathChanged = Boolean(currentSourceVideoPath)
          && Boolean(restoredSourceVideoPath)
          && normalizeVideoPathForCompare(currentSourceVideoPath) !== normalizeVideoPathForCompare(restoredSourceVideoPath);
        const sourceVersionChanged = Boolean(currentSourceVideoPath)
          && Boolean(restoredSourceVideoPath)
          && currentSourceGeneratedAt !== null
          && (
            restoredSourceGeneratedAt !== null
              ? restoredSourceGeneratedAt !== currentSourceGeneratedAt
              : restoredGeneratedAt === null || restoredGeneratedAt < currentSourceGeneratedAt
          );
        const legacySourceVersionChanged = Boolean(currentSourceVideoPath)
          && !restoredSourceVideoPath
          && restoredHasStep4Result
          && currentSourceGeneratedAt !== null
          && restoredGeneratedAt !== null
          && restoredGeneratedAt < currentSourceGeneratedAt;
        const sourceChanged = upstreamMissing || sourcePathChanged || sourceVersionChanged || legacySourceVersionChanged;
        const restoredManualTimelineSignature = String(step4.manual_timeline_signature || '');
        const expectedManualTimelineSignature = buildManualTimelineSignaturePayload({
          projectName,
          referenceText: restoredReferenceText,
          sourceVideoRaw: currentSourceVideoRaw,
          sourceProjectVideoPath: currentSourceProjectVideoPath,
          enableSilenceTrim: restoredEnableSilenceTrim,
          silenceThreshold: restoredSilenceThreshold,
          minSilenceDuration: restoredMinSilenceDuration,
          keepSilence: restoredKeepSilence,
        });
        const manualTimelineStateValid = !sourceChanged
          && Boolean(restoredManualTimelineSignature)
          && restoredManualTimelineSignature === expectedManualTimelineSignature;
        persistAfterRestoreRef.current = sourceChanged;
        const hasExplicitPipChoice = hasStep4State && typeof step4.enable_pip === 'boolean' && (restoredHasStep4Result || String(step4.status || '') === 'draft');
        explicitPipPreferenceRef.current = sourceChanged ? null : (hasExplicitPipChoice ? Boolean(step4.enable_pip) : null);
        const shouldRestorePipOff = restoredHasSourceVideo && hasStep4State && step4.enable_pip === false && (restoredHasStep4Result || String(step4.status || '') === 'draft');
        const restoredGeneratedVideoUrl = (restoredSkip || sourceChanged) ? '' : String(step4.generated_video_url || '');
        const restoredSegments = manualTimelineStateValid ? (restoredTimelineSegments.length ? restoredTimelineSegments : restoredManualMatches) : [];

        setReferenceText(restoredReferenceText);
        setTtsSourceText(String(step2.source_text || ''));
        setSourceVideoRaw(currentSourceVideoRaw);
        setSourceProjectVideoPath(currentSourceProjectVideoPath);
        setSourceDuration(metahumanUsable ? parseDurationSeconds(step3.generated_duration) : null);
        setSourceGeneratedAt(currentSourceGeneratedAt);
        onSkipChange(sourceChanged ? false : restoredSkip);
        setEnableSilenceTrim(restoredEnableSilenceTrim);
        setSilenceThreshold(restoredSilenceThreshold);
        setMinSilenceDuration(restoredMinSilenceDuration);
        setKeepSilence(restoredKeepSilence);
        setEnablePip(sourceChanged ? false : !shouldRestorePipOff);
        setLibraryName(sourceChanged ? '' : String(step4.library_name || ''));
        setPlatform(normalizePlatform(step4.platform));
        setDeepMatch(sourceChanged ? false : Boolean(step4.deep_match));
        onPipModeChange(sourceChanged ? 'auto' : restoredPipMode);
        setManualTimelineTaskId(manualTimelineStateValid ? restoredProcessing ? String(step4.manual_timeline_task_id || '') : String(step4.manual_timeline_task_id || '') : '');
        setManualTimelinePreparing(manualTimelineStateValid ? String(step4.manual_timeline_source || '') === 'processing' && Boolean(step4.manual_timeline_task_id) : false);
        setManualTimelineSource(manualTimelineStateValid ? String(step4.manual_timeline_source || '') : '');
        setManualTimelineSignature(manualTimelineStateValid ? restoredManualTimelineSignature : '');
        setManualProjectMaterials(manualTimelineStateValid ? restoredProjectMaterials : []);
        setManualSegments(restoredSegments);
        setManualSelectedSegmentId(restoredSegments[0]?.id || '');
        setTaskId(sourceChanged ? '' : restoredProcessing ? restoredTaskId : '');
        setGenerating(sourceChanged ? false : Boolean(restoredProcessing));
        setStatus(sourceChanged ? 'idle' : restoredProcessing ? 'processing' : step4.completed ? 'success' : String(step4.status || '') === 'error' ? 'error' : 'idle');
        setErrorMessage(sourceChanged ? '' : String(step4.error_message || ''));
        setGeneratedVideoRaw(restoredGeneratedVideoUrl);
        setProjectVideoPath((restoredSkip || sourceChanged) ? '' : String(step4.project_video_path || ''));
        setGeneratedDuration((restoredSkip || sourceChanged) ? null : parseDurationSeconds(step4.generated_duration));
        setGeneratedAt((restoredSkip || sourceChanged) ? null : restoredGeneratedAt);
        setPreviewMode(restoredGeneratedVideoUrl ? 'result' : 'preview');
        setSrtPath(sourceChanged ? '' : String(step4.srt_path || ''));
        setTrimmedVideoPath(sourceChanged ? '' : String(step4.trimmed_video_path || ''));
        setPipVideoPath(sourceChanged ? '' : String(step4.pip_video_path || ''));
        setPipStatus(sourceChanged ? 'disabled' : String(step4.pip_status || 'disabled'));
        setPipErrorMessage(sourceChanged ? '' : String(step4.pip_error_message || ''));
        setPipMatchesCount(sourceChanged ? 0 : normalizePipMatchCount(step4.pip_matches_count));
        setProcessingSteps(sourceChanged ? [] : Array.isArray(step4.processing_steps) ? step4.processing_steps.map(item => String(item || '')) : []);
        setSaveState(sourceChanged ? 'idle' : step4.completed ? 'saved' : 'idle');
      })
      .catch(error => {
        if (!cancelled) {
          setSaveState('error');
          showError(error instanceof Error ? error.message : '加载智能剪辑状态失败');
        }
      })
      .finally(() => {
        window.clearTimeout(restoreLoadingTimer);
        if (!cancelled) {
          restoringRef.current = false;
          setRestoringProject(false);
          setProjectHydrated(true);
        }
      });

    return () => {
      cancelled = true;
      window.clearTimeout(restoreLoadingTimer);
    };
  }, [onPipModeChange, onSkipChange, projectName, showError]);

  useEffect(() => {
    if (!currentFinalText) return;
    setReferenceText(prev => prev === currentFinalText ? prev : currentFinalText);
  }, [currentFinalText]);

  useEffect(() => {
    if (skip || !generatedVideoRaw) setPreviewMode('preview');
  }, [generatedVideoRaw, skip]);

  useTaskPolling<SmartEditManualTimelineTaskResult>({
    taskId: manualTimelineTaskId,
    intervalMs: 2000,
    onTask: async (task) => {
        if (task.status === 'pending' || task.status === 'running') {
          setManualTimelinePreparing(true);
          setManualTimelineSource('processing');
          return;
        }
        setManualTimelineTaskId('');
        setManualTimelinePreparing(false);
        if (task.status === 'completed' && task.result) {
          const nextSignature = buildManualTimelineSignature();
          const resultSignature = String(task.result.signature || '');
          if (!resultSignature || resultSignature !== nextSignature) {
            setManualTimelineSource('');
            setManualTimelineSignature('');
            setManualSegments([]);
            setManualSelectedSegmentId('');
            return;
          }
          const nextSegments = mergeManualSegments(task.result.segments || []);
          setManualTimelineSource('asr');
          setManualTimelineSignature(nextSignature);
          setManualSegments(nextSegments);
          setManualSelectedSegmentId(nextSegments[0]?.id || '');
          setManualDialogOpen(true);
          showSuccess('逐句时间线已准备好，可以配置画中画。');
          return;
        }
        setManualTimelineSource('error');
        showError(task.error || '生成逐句时间线失败');
    },
    onNoticeablePollError: (error) => {
      showError(`逐句时间线任务状态查询失败，正在重试中${formatTaskPollErrorDetail(error)}`);
    },
  });

  useTaskPolling<SmartEditingTaskResult>({
    taskId,
    intervalMs: 1500,
    onTask: async (task) => {
        if (task.status === 'pending' || task.status === 'running') return;

        setTaskId('');
        setGenerating(false);
        if (task.status === 'completed' && task.result?.video_url) {
          const nextGeneratedAt = Date.now();
          setStatus('success');
          setErrorMessage('');
          setGeneratedVideoRaw(task.result.video_url);
          setProjectVideoPath(task.result.project_video_path || '');
          setGeneratedDuration(parseDurationSeconds(task.result.final_duration));
          setGeneratedAt(nextGeneratedAt);
          setPreviewMode('result');
          setSrtPath(task.result.srt_path || '');
          setTrimmedVideoPath(task.result.trimmed_video_path || '');
          setPipVideoPath(task.result.pip_video_path || '');
          const pipMatchCount = getPipMatchCount(task.result);
          const nextPipStatus = String(task.result.pip_status || (task.result.pip_applied ? 'applied' : enablePip ? 'skipped' : 'disabled'));
          setPipStatus(nextPipStatus);
          setPipErrorMessage(String(task.result.pip_error_message || ''));
          setPipMatchesCount(pipMatchCount);
          setProcessingSteps(Array.isArray(task.result.processing_steps) ? task.result.processing_steps : []);
          setSaveState('saved');
          if (enablePip && pipMode === 'auto') {
            if (task.result.pip_applied && pipMatchCount > 0) {
              showSuccess(`智能剪辑完成，已自动匹配 ${pipMatchCount} 段画中画素材`);
            } else {
              showInfo(task.result.pip_error_message || '智能剪辑完成，但没有匹配到合适的画中画素材，可进入「手动精调」添加。');
            }
          } else {
            showSuccess('智能剪辑完成');
          }
          return;
        }
        setStatus('error');
        setErrorMessage(task.error || '智能剪辑失败');
        setPipStatus('failed');
        setSaveState('error');
        showError(task.error || '智能剪辑失败');
    },
    onNoticeablePollError: (error) => {
      showError(`智能剪辑任务状态查询失败，正在重试中${formatTaskPollErrorDetail(error)}`);
    },
  });

  useEffect(() => {
    if (!projectName || restoringRef.current || generating || taskId) return;
    if (!baselineRef.current) {
      if (persistAfterRestoreRef.current) {
        baselineRef.current = '__restore_needs_save__';
        persistAfterRestoreRef.current = false;
      } else {
        baselineRef.current = serializedDraft;
        return;
      }
    }
    if (!baselineRef.current && !serializedDraft) {
      baselineRef.current = serializedDraft;
      return;
    }
    if (baselineRef.current === serializedDraft) {
      if (saveState === 'saving') setSaveState('saved');
      return;
    }

    setSaveState('saving');
    const timer = window.setTimeout(() => {
      void flushDraft().catch(() => undefined);
    }, SAVE_DEBOUNCE_MS);
    return () => window.clearTimeout(timer);
  }, [flushDraft, generating, projectName, saveState, serializedDraft, taskId]);

  async function persistDraft(options?: { showToast?: boolean; successMessage?: string }) {
    await flushDraft();
    if (options?.showToast) showSuccess(options.successMessage ?? '草稿已保存');
  }

  async function openMaterialSettings() {
    if (projectName) {
      try {
        await persistDraft({
          showToast: true,
          successMessage: '当前智能剪辑设置已保存，正在前往素材库',
        });
      } catch (error) {
        setSaveState('error');
        showError(error instanceof Error ? error.message : '保存当前智能剪辑设置失败，请保存成功后再前往素材库');
        return;
      }
    }
    navigate(addWorkflowReturnTo('/settings?section=materials', buildWorkflowReturnTo(projectName, 4)));
  }

  async function openPlatformSettings() {
    if (projectName) {
      try {
        await persistDraft({
          showToast: true,
          successMessage: '当前智能剪辑设置已保存，正在前往平台配置',
        });
      } catch (error) {
        setSaveState('error');
        showError(error instanceof Error ? error.message : '保存当前智能剪辑设置失败，请保存成功后再前往平台配置');
        return;
      }
    }
    navigate(addWorkflowReturnTo('/settings?section=general', buildWorkflowReturnTo(projectName, 4)));
  }

  async function openManualDialog() {
    if (!enablePip) {
      showInfo('请先开启画中画。');
      return;
    }
    const signature = buildManualTimelineSignature();
    if (visibleManualSegments.length) {
      setManualSelectedSegmentId(current => current || visibleManualSegments[0]?.id || '');
      setManualDialogOpen(true);
      return;
    }
    if (manualTimelinePreparing) {
      setManualSegments([]);
      setManualSelectedSegmentId('');
      setManualDialogOpen(true);
      return;
    }
    if (!hasSourceVideo) {
      showInfo('请先完成第 3 步生成口播。');
      return;
    }
    if (!sourceMatchesCurrentCopy) {
      showInfo('当前文案已变更，请先重新生成第 2 步配音和第 3 步口播，再进行智能剪辑。');
      return;
    }
    if (manualSegments.length || manualTimelineSignature !== signature) {
      setManualTimelineSource('');
      setManualTimelineSignature('');
    }
    setManualSegments([]);
    setManualSelectedSegmentId('');
    setManualDialogOpen(true);
    if (!libraryName) {
      showInfo('当前还没有素材库，可先查看逐句配置窗口。');
    }

    setManualTimelinePreparing(true);
    setManualTimelineSource('processing');
    setManualTimelineSignature(signature);
    try {
      const task = await generateSmartEditManualTimelineTask({
        project_name: projectName || '',
        signature,
        reference_text: effectiveReferenceText || undefined,
        enable_silence_trim: enableSilenceTrim,
        silence_threshold: silenceThreshold,
        min_silence_duration: minSilenceDuration,
        keep_silence: keepSilence,
      });
      setManualTimelineTaskId(task.task_id);
      showInfo('已提交逐句时间线任务');
    } catch (error) {
      setManualTimelinePreparing(false);
      setManualTimelineSource('error');
      showError(error instanceof Error ? error.message : '生成逐句时间线失败');
    }
  }

  function updateManualSegment(segmentId: string, patch: Partial<ManualSegment>) {
    invalidateGeneratedSmartEdit();
    setManualSegments(current => current.map(segment => segment.id === segmentId ? { ...segment, ...patch } : segment));
  }

  async function handleManualUpload(files: FileList | null) {
    const file = files?.[0];
    if (!file || !projectName || !selectedManualSegment) return;
    setManualUploading(true);
    setManualUploadProgress(createInitialUploadProgressFromSize(file.size));
    try {
      const response = await uploadManualPipProjectMaterial(projectName, file, {
        onUploadProgress: (progress) => setManualUploadProgress(toUploadProgressView(progress)),
      });
      const uploadedId = String(response.material?.id || response.material?.material_id || '');
      const uploadedPath = String(response.material?.file_path || '');
      if (response.material) {
        setManualProjectMaterials(current => [
          response.material as ManualPipProjectMaterial,
          ...current.filter(item => String(item.id || item.material_id || '') !== uploadedId),
        ]);
      }
      if (uploadedId) {
        updateManualSegment(selectedManualSegment.id, {
          materialId: uploadedId,
          materialPath: uploadedPath,
          materialSource: 'project',
        });
      }
      showSuccess(response.message || '素材上传成功');
    } catch (error) {
      showError(error instanceof Error ? error.message : '上传素材失败');
    } finally {
      setManualUploading(false);
      setManualUploadProgress(null);
      if (uploadInputRef.current) uploadInputRef.current.value = '';
    }
  }

  async function handleGenerate() {
    if (!projectName) {
      showError('请先选择或新建项目');
      return;
    }
    if (!hasSourceVideo) {
      showInfo('请先完成第 3 步生成口播。');
      return;
    }
    if (!sourceMatchesCurrentCopy) {
      showInfo('当前文案已变更，请先重新生成第 2 步配音和第 3 步口播，再进行智能剪辑。');
      return;
    }
    if (skip) {
      setPreviewMode('preview');
      await persistDraft({ showToast: true, successMessage: '已跳过智能剪辑，将直接使用原口播视频。' });
      return;
    }
    if (enablePip && pipMode === 'auto' && !libraryName) {
      showInfo('开启画中画时，请先选择素材库。');
      return;
    }
    if (enablePip && pipMode === 'manual' && !visibleManualSegments.some(segment => segment.materialId)) {
      showInfo('请先在逐句配画中画里至少配置一个素材。');
      return;
    }
    if (generating) return;

    setGenerating(true);
    setStatus('processing');
    setErrorMessage('');
    setGeneratedVideoRaw('');
    setGeneratedDuration(null);
    setGeneratedAt(null);
    setPreviewMode('preview');
    setProjectVideoPath('');
    setPipStatus('processing');
    setPipErrorMessage('');
    setPipMatchesCount(0);
    setProcessingSteps([]);
    setSaveState('saving');
    try {
      const task = await generateSmartEditingTask({
        project_name: projectName,
        reference_text: effectiveReferenceText || undefined,
        enable_silence_trim: enableSilenceTrim,
        silence_threshold: silenceThreshold,
        min_silence_duration: minSilenceDuration,
        keep_silence: keepSilence,
        source_video_path: sourceVideoPath,
        source_generated_at: sourceGeneratedAt,
        enable_pip: enablePip,
        library_name: enablePip ? libraryName : undefined,
        platform,
        deep_match: enablePip && pipMode === 'auto' ? deepMatch : false,
        pip_mode: pipMode,
        manual_matches: enablePip && pipMode === 'manual'
          ? visibleManualSegments
            .filter(segment => segment.materialId)
            .map(segment => ({
              segment_id: segment.id,
              text: segment.text,
              start: segment.start,
              end: segment.end,
              gap_after: segment.gapAfter,
              material_id: segment.materialId,
              material_path: segment.materialPath || '',
              material_source: segment.materialSource || '',
              pip_position: toBackendPipPosition(segment.position),
            }))
          : undefined,
      });
      setTaskId(task.task_id);
      const payload = buildPayload({
        completed: false,
        status: 'processing',
        task_id: task.task_id,
        generated_video_url: '',
        generated_duration: null,
        generated_at: null,
        project_video_path: '',
        processing_steps: [],
        error_message: '',
      });
      await updateProjectStep(projectName, { step_key: STEP_KEY, updates: payload });
      baselineRef.current = JSON.stringify(payload);
      setSaveState('saved');
      showInfo('已提交智能剪辑任务');
    } catch (error) {
      setGenerating(false);
      setStatus('error');
      setSaveState('error');
      const message = error instanceof Error ? error.message : '智能剪辑任务创建失败';
      setErrorMessage(message);
      showError(message);
    }
  }

  async function handleNext() {
    if (!canContinue) {
      showInfo(hasSourceVideo ? '请先生成剪辑，或开启跳过智能剪辑。' : '请先完成第 3 步生成口播。');
      return;
    }
    try {
      await persistDraft();
      goToNextStep();
    } catch (error) {
      setSaveState('error');
      showError(error instanceof Error ? error.message : '保存智能剪辑结果失败');
    }
  }

  const generateButton = !skip ? (
    <button
      type="button"
      disabled={!canGenerate}
      onClick={() => void handleGenerate()}
      className={`flex h-10 shrink-0 items-center justify-center gap-2 rounded-xl px-5 text-[13px] font-bold transition disabled:cursor-not-allowed disabled:translate-y-0 disabled:opacity-60 ${!canGenerate
        ? 'bg-slate-100 text-slate-400'
        : generatedVideoRaw && !generating
          ? 'border border-violet-100 bg-violet-50 text-violet-700 hover:border-violet-200 hover:bg-violet-100'
          : 'bg-gradient-to-r from-violet-500 to-purple-500 text-white shadow-[0_10px_24px_rgba(139,92,246,0.30)] hover:-translate-y-0.5'
        }`}
    >
      {generating ? <Loader2 size={14} className="animate-spin" /> : generatedVideoRaw ? <RotateCw size={14} /> : <Wand2 size={14} />}
      {generating ? '生成中...' : generatedVideoRaw ? '重新剪辑' : hasSourceVideo ? '生成剪辑' : '等待口播后生成'}
    </button>
  ) : null;

  const footerMeta = skip
    ? `跳过智能剪辑 · 原口播 · ${sourceDurationLabel}`
    : [
      enableSilenceTrim ? '气口裁剪' : '保留气口',
      enablePip ? `画中画 ${pipMode === 'manual' ? `${configuredManualCount} 段` : '自动'}` : '无画中画',
      resultDurationLabel,
    ].join(' · ');

  return (
    <div className="flex min-h-0 flex-1 flex-col overflow-hidden">
      {manualDialogOpen && (
        <ManualPipModal
          libraryName={libraryName}
          libraries={libraries}
          materials={manualDisplayMaterials}
          materialsLoading={materialsLoading}
          preparingTimeline={manualTimelinePreparing}
          segments={visibleManualSegments}
          selectedSegment={selectedManualSegment}
          selectedMaterial={selectedManualMaterial}
          configuredCount={configuredManualCount}
          uploading={manualUploading}
          uploadInputRef={uploadInputRef}
          onLibraryChange={setLibraryName}
          onSelectSegment={setManualSelectedSegmentId}
          onSelectMaterial={(materialId) => {
            if (!selectedManualSegment) return;
            const material = manualDisplayMaterials.find(item => materialIdOf(item) === materialId);
            updateManualSegment(selectedManualSegment.id, {
              materialId,
              materialPath: materialSourceOf(material) === 'project' ? materialPathOf(material) : '',
              materialSource: materialSourceOf(material),
            });
          }}
          onPositionChange={(position) => selectedManualSegment && updateManualSegment(selectedManualSegment.id, { position })}
          onUpload={(files) => void handleManualUpload(files)}
          onManageMaterials={() => void openMaterialSettings()}
          onClose={() => setManualDialogOpen(false)}
          onClearSegment={() => selectedManualSegment && updateManualSegment(selectedManualSegment.id, { materialId: '', materialPath: '', materialSource: '' })}
        />
      )}

      {restoringProject ? (
        <div className="flex min-h-0 flex-1 items-center justify-center px-7 py-5">
          <div className="flex max-w-[520px] flex-col items-center justify-center rounded-2xl border border-violet-100 bg-violet-50/40 px-8 py-10 text-center">
            <div className="mb-3 flex h-14 w-14 items-center justify-center rounded-2xl border border-violet-100 bg-white text-violet-500">
              <Loader2 size={26} className="animate-spin" />
            </div>
            <div className="text-[13px] font-black text-slate-800">正在加载智能剪辑状态</div>
            <div className="mt-1 text-[12px] text-slate-500">正在读取第 3 步口播视频和第 4 步草稿。</div>
          </div>
        </div>
      ) : (
        <div className="flex min-h-0 flex-1 gap-5 bg-slate-50/35 px-7 py-5">
          <div className="order-2 flex min-h-0 w-[392px] shrink-0 flex-col overflow-hidden rounded-2xl border border-slate-200 bg-white">
            <div className="flex shrink-0 items-center justify-between border-b border-slate-100 px-4 py-2.5">
              <span className="flex items-center gap-2 text-[13px] font-bold text-slate-700"><Scissors size={14} className="text-violet-500" />剪辑设置</span>
              <span aria-hidden className="h-8 w-8 shrink-0" />
            </div>
            <div className="custom-scrollbar flex min-h-0 flex-1 flex-col gap-4 overflow-y-auto px-4 py-3">
              <SilenceTrimCard
                disabled={skip}
                enabled={enableSilenceTrim}
                advancedOpen={silenceAdvancedOpen}
                threshold={silenceThreshold}
                minDuration={minSilenceDuration}
                keepSilence={keepSilence}
                onToggle={() => {
                  if (skip) return;
                  invalidateGeneratedSmartEdit();
                  setEnableSilenceTrim(value => !value);
                }}
                onAdvancedToggle={() => setSilenceAdvancedOpen(value => !value)}
                onThresholdChange={(val) => {
                  if (val !== silenceThreshold) invalidateGeneratedSmartEdit();
                  setSilenceThreshold(val);
                }}
                onMinDurationChange={(val) => {
                  if (val !== minSilenceDuration) invalidateGeneratedSmartEdit();
                  setMinSilenceDuration(val);
                }}
                onKeepSilenceChange={(val) => {
                  if (val !== keepSilence) invalidateGeneratedSmartEdit();
                  setKeepSilence(val);
                }}
              />

              <PipCard
                disabled={skip}
                enabled={enablePip}
                mode={pipMode}
                libraryName={libraryName}
                libraries={libraries}
                platform={platform}
                deepMatch={deepMatch}
                configuredCount={configuredManualCount}
                segmentCount={manualSegments.length}
                showOutcome={Boolean(hasResult && !generating && status === 'success')}
                pipStatus={pipStatus}
                pipErrorMessage={pipErrorMessage}
                pipMatchesCount={pipMatchesCount}
                onToggle={() => {
                  if (skip) return;
                  invalidateGeneratedSmartEdit();
                  setEnablePip(value => {
                    const next = !value;
                    explicitPipPreferenceRef.current = next;
                    return next;
                  });
                }}
                onModeChange={(nextMode) => {
                  if (nextMode !== pipMode) invalidateGeneratedSmartEdit();
                  onPipModeChange(nextMode);
                }}
                onLibraryChange={(nextLib) => {
                  if (nextLib !== libraryName) invalidateGeneratedSmartEdit();
                  setLibraryName(nextLib);
                }}
                onPlatformChange={setPlatform}
                onDeepMatchChange={(nextDeep) => {
                  if (nextDeep !== deepMatch) invalidateGeneratedSmartEdit();
                  setDeepMatch(nextDeep);
                }}
                onOpenManual={() => void openManualDialog()}
                onManageMaterials={() => void openMaterialSettings()}
                onManagePlatform={() => void openPlatformSettings()}
              />
            </div>
          </div>

          <section className="order-1 flex min-h-0 flex-1 flex-col overflow-hidden rounded-2xl border border-slate-200 bg-white">
            <div className="flex shrink-0 items-center justify-between border-b border-slate-100 px-5 py-3">
              <div className="flex min-w-0 items-center gap-2">
                <span className="text-[13px] font-bold text-slate-700">{isResultPreview ? '剪辑结果' : '预览'}</span>
                <span className="rounded-md bg-slate-100 px-2.5 py-1 text-[11px] font-bold text-slate-500">
                  {skip ? '已跳过' : isResultPreview ? `成片 · ${resultDurationLabel}` : hasSourceVideo ? `原口播 · ${sourceDurationLabel}` : '缺少口播视频'}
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
                      onClick={() => setPreviewMode('preview')}
                      className={`flex h-7 items-center rounded-md px-3 text-[11px] font-black transition ${
                        activePreviewMode === 'preview' ? 'bg-white text-violet-600 shadow-sm' : 'text-slate-500 hover:text-slate-700'
                      }`}
                    >
                      预览
                    </button>
                    <button
                      type="button"
                      onClick={() => setPreviewMode('result')}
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
            <div className="relative flex min-h-0 flex-1 items-center justify-center bg-zinc-950 p-6">
              <div className="relative flex aspect-[9/16] h-full items-center justify-center overflow-hidden rounded-2xl bg-gradient-to-b from-violet-200/25 to-zinc-800 shadow-2xl">
                {skip ? (
                  <StepPreviewEmptyState
                    icon={<Scissors size={28} />}
                    title={PREVIEW_SKIPPED_COPY.title}
                    detail={PREVIEW_SKIPPED_COPY.detail}
                  />
                ) : activePreviewUrl ? (
                  <video
                    key={activePreviewUrl}
                    controls
                    src={activePreviewUrl}
                    preload="metadata"
                    className="h-full w-full bg-black object-contain"
                    onLoadedMetadata={(event) => {
                      const nextDuration = Number(event.currentTarget.duration);
                      if (isResultPreview && !generatedDuration && Number.isFinite(nextDuration) && nextDuration > 0) {
                        setGeneratedDuration(nextDuration);
                      }
                      if (!isResultPreview && !sourceDuration && Number.isFinite(nextDuration) && nextDuration > 0) {
                        setSourceDuration(nextDuration);
                      }
                    }}
                  />
                ) : !hasSourceVideo ? (
                  <StepPreviewEmptyState
                    icon={<Clapperboard size={28} />}
                    title={PREVIEW_EMPTY_COPY.title}
                    detail={missingUpstreamStep === 2 ? '请先完成第 2 步配音与第 3 步口播生成。' : '请先完成第 3 步数字人口播视频生成。'}
                    actionLabel={missingUpstreamStep === 2 ? '去第 2 步生成配音' : '去第 3 步生成口播'}
                    onAction={() => {
                      void flushActiveDraft().catch(() => undefined).finally(() => setCurrentStep(missingUpstreamStep));
                    }}
                  />
                ) : (
                  <Play size={36} className="text-white/55" />
                )}
                {generating && (
                  <div className="absolute inset-0 flex flex-col items-center justify-center bg-black/70 text-white backdrop-blur-sm">
                    <Loader2 size={28} className="mb-3 animate-spin text-violet-300" />
                    <span className="text-sm font-bold">智能剪辑处理中...</span>
                    <div className="mt-2 space-y-0.5 text-center text-[11px] text-white/45">
                      {processingSteps.length ? processingSteps.slice(-2).map(step => <div key={step}>{step}</div>) : (
                        <>
                          <div>识别气口与停顿</div>
                          <div className="text-violet-300">正在合成画中画与成片</div>
                        </>
                      )}
                    </div>
                  </div>
                )}
              </div>
            </div>
          </section>
        </div>
      )}

      {errorMessage && status === 'error' ? (
        <div className="mx-7 mb-3 flex shrink-0 items-center gap-3 rounded-2xl border border-rose-200 bg-rose-50/30 px-4 py-3">
          <i className="fa-solid fa-circle-exclamation text-rose-500" />
          <span className="text-[12px] font-bold text-slate-700">{errorMessage}</span>
          <button
            type="button"
            onClick={() => void handleGenerate()}
            className="ml-auto flex h-8 items-center gap-1.5 rounded-lg bg-gradient-to-r from-violet-500 to-purple-500 px-3 text-[11px] font-bold text-white"
          >
            <RotateCw size={11} />
            重试
          </button>
        </div>
      ) : null}

      <div className="flex shrink-0 items-center gap-4 border-t border-slate-200/70 px-7 py-3.5">
        <Clapperboard size={16} className={hasResult ? 'text-violet-500' : 'text-slate-300'} />
        {hasResult ? (
          <div className="flex min-w-0 items-center gap-2">
            <span className="shrink-0 text-sm font-bold text-slate-800">最终成片</span>
            <span className="relative h-3 w-3 shrink-0 rounded-full bg-emerald-500">
              <Check size={8} strokeWidth={3} className="absolute left-1/2 top-1/2 -translate-x-1/2 -translate-y-1/2 text-white" />
            </span>
            <span className="truncate text-[12px] font-medium text-slate-400">{footerMeta}</span>
          </div>
        ) : (
          <span className="text-sm font-bold text-slate-400">{hasSourceVideo ? '成片 · 待生成' : '成片 · 等待口播视频'}</span>
        )}
        <div className="flex-1" />
        {generateButton}
        <button
          type="button"
          disabled={!canContinue}
          onClick={() => void handleNext()}
          className={`flex h-10 items-center gap-2 rounded-xl px-5 text-[13px] font-bold transition ${canContinue
            ? 'bg-gradient-to-r from-violet-500 to-purple-500 text-white shadow-[0_10px_24px_rgba(139,92,246,0.30)] hover:-translate-y-0.5'
            : 'cursor-not-allowed bg-slate-100 text-slate-400'
            }`}
        >
          下一步：添加字幕 <ArrowRight size={14} />
        </button>
      </div>
      <UploadProgressModal
        open={Boolean(manualUploadProgress)}
        progress={manualUploadProgress}
        title="正在上传画中画素材"
        description="素材正在传输到服务器，请保持页面打开。"
        processingTitle="正在保存画中画素材"
        processingDescription="上传完成，后端正在保存素材文件。"
      />
    </div>
  );
}

function SwitchPill({ active }: { active: boolean }) {
  return (
    <span className={`inline-flex h-5 w-9 items-center rounded-full p-0.5 ${active ? 'justify-end bg-violet-500' : 'justify-start bg-slate-300'}`}>
      <span className="h-4 w-4 rounded-full bg-white shadow-sm" />
    </span>
  );
}

function IconBox({ children, muted = false }: { children: ReactNode; muted?: boolean }) {
  return (
    <span className={`flex h-9 w-9 shrink-0 items-center justify-center rounded-xl ${muted ? 'bg-slate-200 text-slate-400' : 'bg-violet-50 text-violet-600'}`}>
      {children}
    </span>
  );
}

function SilenceTrimCard({
  disabled,
  enabled,
  advancedOpen,
  threshold,
  minDuration,
  keepSilence,
  onToggle,
  onAdvancedToggle,
  onThresholdChange,
  onMinDurationChange,
  onKeepSilenceChange,
}: {
  disabled: boolean;
  enabled: boolean;
  advancedOpen: boolean;
  threshold: number;
  minDuration: number;
  keepSilence: number;
  onToggle: () => void;
  onAdvancedToggle: () => void;
  onThresholdChange: (value: number) => void;
  onMinDurationChange: (value: number) => void;
  onKeepSilenceChange: (value: number) => void;
}) {
  return (
    <div className={`shrink-0 rounded-2xl border p-4 transition ${disabled || !enabled ? 'border-slate-200 bg-slate-50/60' : advancedOpen ? 'border-violet-200 bg-white ring-1 ring-violet-100' : 'border-slate-200 bg-white'}`}>
      <div className="flex items-start justify-between">
        <div className={`flex items-start gap-3 ${disabled || !enabled ? 'opacity-60' : ''}`}>
          <IconBox muted={disabled || !enabled}><Wind size={15} /></IconBox>
          <div>
            <div className={`text-[14px] font-black ${disabled || !enabled ? 'text-slate-500' : 'text-slate-800'}`}>剪辑气口</div>
            <div className="mt-0.5 text-[11px] text-slate-400">
              {enabled ? '去掉过长停顿，节奏更紧凑 · 已用智能默认' : '已关闭 · 保留原始停顿，不裁剪'}
            </div>
          </div>
        </div>
        <button type="button" disabled={disabled} onClick={onToggle} className="shrink-0 disabled:cursor-not-allowed">
          <SwitchPill active={enabled && !disabled} />
        </button>
      </div>
      {enabled ? (
        <>
          <button
            type="button"
            disabled={disabled}
            onClick={onAdvancedToggle}
            className={`mt-3 flex h-8 w-full items-center justify-between rounded-lg px-3 text-[11px] font-bold transition disabled:cursor-not-allowed ${advancedOpen ? 'bg-violet-50 text-violet-600' : 'bg-slate-50 text-slate-400 hover:text-violet-600'}`}
          >
            <span><i className="fa-solid fa-sliders mr-1.5 text-[10px]" />高级参数（静音阈值 / 最小停顿 / 保留停顿）</span>
            <ChevronDown size={11} className={`transition ${advancedOpen ? 'rotate-180' : ''}`} />
          </button>
          {advancedOpen ? (
            <div className={`mt-3 space-y-2.5 ${SLIDER_DENSITY_CLASS}`}>
              <RangeSliderField
                label="静音阈值"
                value={threshold}
                min={-60}
                max={-20}
                step={1}
                defaultValue={-40}
                onChange={onThresholdChange}
                formatValue={(value) => `${value.toFixed(0)}dB`}
                accentClassName="accent-violet-500"
                valueClassName="text-violet-600"
                showFilledTrack
                trackFillColor="#8b5cf6"
                disabled={disabled}
                inputClassName="bg-slate-200 h-1 rounded-lg"
              />
              <RangeSliderField
                label="最小停顿"
                value={minDuration}
                min={0.1}
                max={2}
                step={0.1}
                defaultValue={0.5}
                onChange={onMinDurationChange}
                formatValue={(value) => `${value.toFixed(1)}s`}
                accentClassName="accent-violet-500"
                valueClassName="text-violet-600"
                showFilledTrack
                trackFillColor="#8b5cf6"
                disabled={disabled}
                inputClassName="bg-slate-200 h-1 rounded-lg"
              />
              <RangeSliderField
                label="保留停顿"
                value={keepSilence}
                min={0}
                max={1}
                step={0.1}
                defaultValue={0.3}
                onChange={onKeepSilenceChange}
                formatValue={(value) => `${value.toFixed(1)}s`}
                accentClassName="accent-violet-500"
                valueClassName="text-violet-600"
                showFilledTrack
                trackFillColor="#8b5cf6"
                disabled={disabled}
                inputClassName="bg-slate-200 h-1 rounded-lg"
              />
            </div>
          ) : null}
        </>
      ) : (
        <div className="mt-3 text-[11px] font-medium text-slate-400">
          <i className="fa-solid fa-circle-info mr-1 text-[10px]" />
          开启后才显示高级参数（静音阈值等）
        </div>
      )}
    </div>
  );
}

function PipCard({
  disabled,
  enabled,
  mode,
  libraryName,
  libraries,
  platform,
  deepMatch,
  configuredCount,
  segmentCount,
  showOutcome,
  pipStatus,
  pipErrorMessage,
  pipMatchesCount,
  onToggle,
  onModeChange,
  onLibraryChange,
  onPlatformChange,
  onDeepMatchChange,
  onOpenManual,
  onManageMaterials,
  onManagePlatform,
}: {
  disabled: boolean;
  enabled: boolean;
  mode: Step4PipMode;
  libraryName: string;
  libraries: string[];
  platform: SmartEditPlatform;
  deepMatch: boolean;
  configuredCount: number;
  segmentCount: number;
  showOutcome: boolean;
  pipStatus: string;
  pipErrorMessage: string;
  pipMatchesCount: number;
  onToggle: () => void;
  onModeChange: (mode: Step4PipMode) => void;
  onLibraryChange: (value: string) => void;
  onPlatformChange: (value: SmartEditPlatform) => void;
  onDeepMatchChange: (value: boolean) => void;
  onOpenManual: () => void;
  onManageMaterials: () => void;
  onManagePlatform: () => void;
}) {
  const selectedPlatformLabel = PLATFORM_OPTIONS.find(option => option.value === platform)?.label ?? 'DeepSeek 官方';
  const autoMatchApplied = pipStatus === 'applied' || pipStatus === 'success' || pipMatchesCount > 0;
  const autoMatchSkipped = pipStatus === 'skipped';
  const showAutoMatchOutcome = showOutcome && mode === 'auto' && (autoMatchApplied || autoMatchSkipped);

  return (
    <div className={`shrink-0 rounded-2xl border p-4 transition ${disabled || !enabled ? 'border-slate-200 bg-slate-50/60' : mode === 'manual' ? 'border-violet-200 bg-white ring-1 ring-violet-100' : 'border-slate-200 bg-white'}`}>
      <div className="flex items-start justify-between">
        <div className={`flex items-start gap-3 ${disabled || !enabled ? 'opacity-60' : ''}`}>
          <IconBox muted={disabled || !enabled}><i className="fa-solid fa-clone text-sm" /></IconBox>
          <div>
            <div className={`text-[14px] font-black ${disabled || !enabled ? 'text-slate-500' : 'text-slate-800'}`}>画中画</div>
            <div className="mt-0.5 text-[11px] text-slate-400">
              {enabled ? '给口播叠加 B 卷 / 素材画面' : '已关闭 · 不叠加 B 卷 / 素材画面'}
            </div>
          </div>
        </div>
        <button type="button" disabled={disabled} onClick={onToggle} className="shrink-0 disabled:cursor-not-allowed">
          <SwitchPill active={enabled && !disabled} />
        </button>
      </div>
      {enabled ? (
        <>
          <div className="mt-3 inline-flex w-full items-center gap-1 rounded-lg bg-slate-100 p-1">
            <button
              type="button"
              disabled={disabled}
              onClick={() => onModeChange('auto')}
              className={`flex flex-1 items-center justify-center gap-1.5 rounded-md px-3 py-1.5 text-[12px] font-bold transition disabled:cursor-not-allowed ${mode === 'auto' ? 'bg-white text-violet-700 shadow-sm' : 'text-slate-500 hover:bg-white/60'}`}
            >
              <Wand2 size={12} />
              自动匹配
            </button>
            <button
              type="button"
              disabled={disabled}
              onClick={() => onModeChange('manual')}
              className={`flex flex-1 items-center justify-center gap-1.5 rounded-md px-3 py-1.5 text-[12px] font-bold transition disabled:cursor-not-allowed ${mode === 'manual' ? 'bg-white text-violet-700 shadow-sm' : 'text-slate-500 hover:bg-white/60'}`}
            >
              <i className="fa-solid fa-list-check text-[11px]" />
              手动精调
            </button>
          </div>
          {mode === 'auto' ? (
            <div className="mt-3 space-y-2.5">
              <MiniSelect
                icon={<i className="fa-solid fa-photo-film text-[11px]" />}
                label="素材库"
                value={libraryName}
                valueLabel={libraryName || '暂无素材库'}
                options={libraries.map(name => ({ value: name, label: name }))}
                disabled={disabled || !libraries.length}
                onChange={onLibraryChange}
                onManage={onManageMaterials}
                manageLabel="素材库管理"
                createLabel="去添加素材库"
              />
              {!libraries.length ? (
                <div className="flex items-center gap-2 rounded-lg border border-violet-100 bg-violet-50/70 px-3 py-2 text-[11px] font-bold text-slate-500">
                  <i className="fa-solid fa-circle-info shrink-0 text-[10px] text-violet-400" />
                  <span className="min-w-0 flex-1">还没有画中画素材库</span>
                  <button
                    type="button"
                    disabled={disabled}
                    onClick={onManageMaterials}
                    className="shrink-0 rounded-md bg-white px-2.5 py-1 text-[11px] font-bold text-violet-700 shadow-sm transition hover:bg-violet-100 disabled:cursor-not-allowed disabled:opacity-60"
                  >
                    去添加
                  </button>
                </div>
              ) : null}
              <MiniSelect
                icon={<i className="fa-solid fa-tower-broadcast text-[11px]" />}
                label="匹配平台"
                value={platform}
                valueLabel={selectedPlatformLabel}
                options={PLATFORM_OPTIONS}
                disabled={disabled}
                onChange={(value) => onPlatformChange(value as SmartEditPlatform)}
                onManage={onManagePlatform}
                manageLabel="平台配置"
                createLabel="去配置平台"
              />
              <button
                type="button"
                disabled={disabled}
                onClick={() => onDeepMatchChange(!deepMatch)}
                className="flex h-10 w-full items-center justify-between rounded-lg border border-slate-200 bg-white px-3 text-[12px] font-bold text-slate-700 transition disabled:cursor-not-allowed hover:border-violet-200"
              >
                <span className="flex items-center gap-2">
                  <i className="fa-solid fa-brain text-[11px] text-violet-500" />
                  深度语义匹配
                  <span className="text-[10px] font-medium text-slate-400">更贴文案，但更慢</span>
                </span>
                <SwitchPill active={deepMatch && !disabled} />
              </button>
              <div className="mt-3 flex items-center gap-1.5 rounded-lg bg-violet-50/60 px-3 py-2 text-[11px] leading-4 text-slate-500">
                <Wand2 size={12} className="shrink-0 text-violet-400" />
                自动：生成时按文案给每段匹配素材，无需逐段操作；想自己挑就切「手动精调」。
              </div>
              {showAutoMatchOutcome ? (
                <div
                  role="status"
                  aria-live="polite"
                  className={`flex items-start gap-2.5 rounded-lg border px-3 py-2.5 ${
                    autoMatchApplied
                      ? 'border-emerald-100 bg-emerald-50/80'
                      : 'border-amber-200 bg-amber-50/80'
                  }`}
                >
                  <i className={`fa-solid ${autoMatchApplied ? 'fa-circle-check text-emerald-500' : 'fa-circle-info text-amber-500'} mt-0.5 shrink-0 text-[12px]`} />
                  <div className="min-w-0">
                    <div className={`text-[11px] font-bold ${autoMatchApplied ? 'text-emerald-700' : 'text-amber-700'}`}>
                      {autoMatchApplied ? '自动匹配完成' : '未匹配到合适素材'}
                    </div>
                    <div className={`mt-0.5 text-[10px] leading-4 ${autoMatchApplied ? 'text-emerald-600' : 'text-amber-700/80'}`}>
                      {autoMatchApplied
                        ? pipMatchesCount > 0
                          ? `已匹配 ${pipMatchesCount} 段画中画素材，并应用到当前成片。`
                          : '画中画匹配结果已应用到当前成片。'
                        : (pipErrorMessage || '当前成片未添加画中画，可切换「手动精调」补充。')}
                    </div>
                  </div>
                </div>
              ) : null}
            </div>
          ) : (
            <div className="mt-3 space-y-2.5">
              <button
                type="button"
                disabled={disabled}
                onClick={onOpenManual}
                className="flex h-11 w-full items-center justify-center gap-2 rounded-xl border border-violet-200 bg-violet-50 text-[13px] font-bold text-violet-700 transition disabled:cursor-not-allowed disabled:opacity-60 hover:bg-violet-100"
              >
                <i className="fa-solid fa-pen-to-square text-[12px]" />
                逐句配画中画 · {configuredCount}/{segmentCount}
              </button>
            </div>
          )}
        </>
      ) : (
        <div className="mt-3 text-[11px] font-medium text-slate-400">
          <i className="fa-solid fa-circle-info mr-1 text-[10px]" />
          开启后才显示 自动/手动 与素材库选项
        </div>
      )}
    </div>
  );
}

function MiniSelect({
  icon,
  label,
  value,
  valueLabel,
  options,
  disabled,
  onChange,
  onManage,
  manageLabel = '素材库管理',
  createLabel = '去添加素材库',
  compact = false,
}: {
  icon: ReactNode;
  label: string;
  value: string;
  valueLabel: string;
  options: Array<{ value: string; label: string }>;
  disabled?: boolean;
  onChange: (value: string) => void;
  onManage?: () => void;
  manageLabel?: string;
  createLabel?: string;
  compact?: boolean;
}) {
  const [open, setOpen] = useState(false);
  const wrapperRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (!open) return;
    const handlePointerDown = (event: MouseEvent) => {
      if (!wrapperRef.current?.contains(event.target as Node)) setOpen(false);
    };
    window.addEventListener('mousedown', handlePointerDown);
    return () => window.removeEventListener('mousedown', handlePointerDown);
  }, [open]);

  return (
    <div ref={wrapperRef} className={`relative ${compact ? 'shrink-0' : ''}`}>
      <button
        type="button"
        disabled={disabled}
        onClick={() => setOpen(current => !current)}
        className={compact
          ? `inline-flex h-9 min-w-[128px] max-w-[180px] items-center gap-2 rounded-lg border bg-white px-3 text-[12px] font-bold text-slate-700 outline-none transition disabled:cursor-not-allowed disabled:bg-slate-50 disabled:text-slate-400 disabled:opacity-80 ${open || value ? 'border-violet-300 shadow-sm shadow-violet-500/10' : 'border-slate-200 hover:border-violet-300'} focus:border-violet-400 focus:ring-2 focus:ring-violet-100`
          : `flex h-10 w-full items-center justify-between rounded-lg border bg-white px-3 text-[12px] font-bold transition disabled:cursor-not-allowed disabled:opacity-60 ${open ? 'border-violet-300 text-violet-700 shadow-[0_0_0_3px_rgba(139,92,246,0.08)]' : 'border-slate-200 text-slate-700 hover:border-violet-200'}`
        }
      >
        <span className={`flex min-w-0 items-center ${compact ? 'gap-1.5' : 'gap-2'}`}>
          <span className="shrink-0 text-violet-500">{icon}</span>
          {label ? <span>{label}</span> : null}
        </span>
        <span className={`flex min-w-0 items-center gap-1 ${compact ? 'flex-1 text-slate-700' : 'pl-3 text-slate-500'}`}>
          <span className="truncate">{valueLabel}</span>
          <ChevronDown size={compact ? 12 : 11} className={`shrink-0 transition ${compact ? 'text-violet-500' : 'text-slate-300'} ${open ? 'rotate-180 text-violet-400' : ''}`} />
        </span>
      </button>
      {open && (
        <div className={`absolute top-[calc(100%+6px)] z-30 max-h-56 overflow-y-auto border border-slate-200 bg-white shadow-[0_18px_45px_rgba(15,23,42,0.14)] ${compact ? 'right-0 w-48 rounded-xl p-1.5' : 'left-0 right-0 rounded-lg py-1'}`}>
          {options.length ? options.map(option => {
            const active = option.value === value;
            return (
              <button
                key={option.value}
                type="button"
                onClick={() => {
                  onChange(option.value);
                  setOpen(false);
                }}
                className={`flex w-full items-center justify-between px-3 text-left font-bold transition ${compact ? 'rounded-lg py-1.5 text-[12px]' : 'h-8 text-[12px]'} ${active ? 'bg-violet-50 text-violet-700' : 'text-slate-600 hover:bg-slate-50 hover:text-slate-900'}`}
              >
                <span className="truncate">{option.label}</span>
                {active && <Check size={13} className="shrink-0 text-violet-500" />}
              </button>
            );
          }) : (
            <div className="px-3 py-2 text-[12px] font-bold text-slate-400">暂无选项</div>
          )}
          {onManage ? (
            <button
              type="button"
              onClick={() => {
                setOpen(false);
                onManage();
              }}
              className="mt-1 flex w-full items-center gap-2 border-t border-slate-100 px-3 py-2.5 text-left text-[12px] font-bold text-slate-500 transition hover:bg-violet-50 hover:text-violet-600"
            >
              <Folder size={12} className="shrink-0" />
              {options.length ? manageLabel : createLabel}
            </button>
          ) : null}
        </div>
      )}
    </div>
  );
}

function ManualPipModal({
  libraryName,
  libraries,
  materials,
  materialsLoading,
  preparingTimeline,
  segments,
  selectedSegment,
  selectedMaterial,
  configuredCount,
  uploading,
  uploadInputRef,
  onLibraryChange,
  onSelectSegment,
  onSelectMaterial,
  onPositionChange,
  onUpload,
  onManageMaterials,
  onClose,
  onClearSegment,
}: {
  libraryName: string;
  libraries: string[];
  materials: MaterialItem[];
  materialsLoading: boolean;
  preparingTimeline: boolean;
  segments: ManualSegment[];
  selectedSegment: ManualSegment | null;
  selectedMaterial: MaterialItem | null;
  configuredCount: number;
  uploading: boolean;
  uploadInputRef: MutableRefObject<HTMLInputElement | null>;
  onLibraryChange: (value: string) => void;
  onSelectSegment: (id: string) => void;
  onSelectMaterial: (id: string) => void;
  onPositionChange: (position: ManualPipPosition) => void;
  onUpload: (files: FileList | null) => void;
  onManageMaterials: () => void;
  onClose: () => void;
  onClearSegment: () => void;
}) {
  const selectedIndex = Math.max(0, segments.findIndex(segment => segment.id === selectedSegment?.id));
  const progress = segments.length ? Math.round((configuredCount / segments.length) * 100) : 0;
  const selectedMaterialThumbnail = resolveMaterialThumbnailUrl(libraryName, selectedMaterial);
  const selectedMaterialVideo = resolveMaterialVideoUrl(libraryName, selectedMaterial);
  const selectedMaterialResolution = parseMaterialResolution(selectedMaterial?.resolution);
  const [previewNaturalSize, setPreviewNaturalSize] = useState<{ width: number; height: number } | null>(selectedMaterialResolution);
  const previewSize = previewNaturalSize || selectedMaterialResolution;
  const previewResolutionLabel = formatMaterialResolution(previewSize) || '读取尺寸';
  const previewRatioLabel = formatMaterialRatio(previewSize);
  const previewAspectRatio = previewSize ? `${previewSize.width} / ${previewSize.height}` : '16 / 9';
  const previewFrameWidth = previewSize && previewSize.height > previewSize.width
    ? `${Math.max(160, Math.min(260, Math.round((300 * previewSize.width) / previewSize.height)))}px`
    : '100%';

  useEffect(() => {
    setPreviewNaturalSize(selectedMaterialResolution);
  }, [selectedMaterial?.resolution, selectedMaterialVideo]);

  return (
    <ModalPortal>
      <div className="fixed inset-0 z-[120] bg-slate-900/45 backdrop-blur-[2px]" onClick={onClose} />
      <div className="fixed left-1/2 top-1/2 z-[121] flex h-[min(760px,calc(100vh-56px))] w-[min(1220px,calc(100vw-40px))] -translate-x-1/2 -translate-y-1/2 flex-col overflow-hidden rounded-3xl bg-white shadow-[0_40px_120px_rgba(15,23,42,0.45)]">
        <div className="flex shrink-0 items-center justify-between border-b border-slate-100 px-6 py-4">
          <div className="flex items-center gap-2.5">
            <IconBox><i className="fa-solid fa-photo-film text-sm" /></IconBox>
            <div>
              <h3 className="text-[16px] font-black text-slate-900">逐句配画中画</h3>
              <p className="text-[11px] font-medium text-slate-400">为每句口播挑选叠加的 B 卷 / 素材画面</p>
            </div>
          </div>
          <div className="flex items-center gap-4">
            {preparingTimeline ? (
              <span className="inline-flex h-8 items-center gap-1.5 rounded-lg bg-violet-50 px-2.5 text-[11px] font-bold text-violet-700">
                <Loader2 size={12} className="animate-spin" />
                正在准备时间线
              </span>
            ) : null}
            <div className="flex items-center gap-2 text-[12px] font-bold text-slate-500">
              已配 <span className="text-violet-600">{configuredCount}</span> / {segments.length}
              <span className="inline-block h-1.5 w-24 overflow-hidden rounded-full bg-slate-100">
                <span className="block h-full rounded-full bg-violet-500" style={{ width: `${progress}%` }} />
              </span>
            </div>
            <button type="button" onClick={onClose} className="flex h-9 w-9 items-center justify-center rounded-full text-slate-400 transition hover:bg-slate-100">
              <X size={16} />
            </button>
          </div>
        </div>

        <div className="flex min-h-0 flex-1">
          <div className="flex w-[420px] shrink-0 flex-col border-r border-slate-100 bg-slate-50/50">
            <div className="shrink-0 px-4 pb-2 pt-3 text-[11px] font-bold text-slate-400">口播句子 · {segments.length} 句</div>
            {preparingTimeline ? (
              <div className="mx-3 mb-2 flex items-start gap-2 rounded-xl border border-violet-100 bg-white px-3 py-2 text-[11px] font-medium leading-4 text-slate-500">
                <Loader2 size={13} className="mt-0.5 shrink-0 animate-spin text-violet-500" />
                <span>正在按口播生成逐句时间线，完成后会自动刷新句子列表。</span>
              </div>
            ) : null}
            <div className="custom-scrollbar min-h-0 flex-1 space-y-1.5 overflow-y-auto px-3 pb-3">
              {segments.map((segment, index) => {
                const active = segment.id === selectedSegment?.id;
                const configured = Boolean(segment.materialId);
                const matchedMaterial = configured ? materials.find(item => materialIdOf(item) === segment.materialId) : null;
                const thumb = matchedMaterial ? resolveMaterialThumbnailUrl(libraryName, matchedMaterial) : '';
                const displayText = stripTrailingSubtitlePunctuation(segment.text);
                const segmentDuration = formatSegmentDuration(segment.start, segment.end);
                return (
                  <button
                    key={segment.id}
                    type="button"
                    onClick={() => onSelectSegment(segment.id)}
                    className={`flex w-full items-start gap-2.5 rounded-xl px-3 py-3.5 text-left transition ${active ? 'border-2 border-violet-400 bg-violet-50 shadow-sm' : 'border border-slate-200 bg-white hover:border-violet-200'}`}
                  >
                    <span className={`flex h-6 w-6 shrink-0 items-center justify-center rounded-full text-[11px] font-black ${active ? 'bg-violet-500 text-white' : 'bg-slate-100 text-slate-500'}`}>
                      {index + 1}
                    </span>
                    <span className="min-w-0 flex-1">
                      <span className={`block whitespace-normal break-words text-[13px] font-bold leading-5 ${active ? 'text-violet-900' : 'text-slate-700'}`}>{displayText}</span>
                      <span className={`mt-1.5 flex flex-wrap items-center gap-1.5 text-[10px] ${active ? 'font-bold text-violet-500' : 'font-medium text-slate-400'}`}>
                        <span>{formatClock(segment.start)}-{formatClock(segment.end)}</span>
                        <span className={`rounded-md px-1.5 py-0.5 ${active ? 'bg-violet-100 text-violet-700' : 'bg-slate-100 text-slate-500'}`}>时长 {segmentDuration}</span>
                        {active ? <span>配置中</span> : null}
                      </span>
                    </span>
                    {thumb ? (
                      <span className="mt-0.5 h-[42px] w-14 shrink-0 overflow-hidden rounded-md bg-zinc-200">
                        <LazyThumb src={thumb} alt={displayText} className="h-full w-full object-cover" />
                      </span>
                    ) : (
                      <span className={`mt-0.5 flex h-[42px] w-14 shrink-0 items-center justify-center rounded-md border border-dashed bg-white ${active ? 'border-violet-300 text-violet-400' : 'border-slate-300 text-slate-300'}`}>
                        <i className="fa-solid fa-plus text-[10px]" />
                      </span>
                    )}
                  </button>
                );
              })}
            </div>
          </div>

          <div className="flex min-w-0 flex-1 flex-col">
            <div className="shrink-0 border-b border-slate-100 px-6 py-4">
              <div className="flex items-center gap-2 text-[12px] font-bold text-violet-700">
                <span className="flex h-5 w-5 items-center justify-center rounded-full bg-violet-500 text-[10px] font-black text-white">{selectedSegment ? selectedIndex + 1 : '...'}</span>
                {selectedSegment ? `句${selectedIndex + 1} · ${formatClock(selectedSegment.start)} - ${formatClock(selectedSegment.end)}` : '正在准备句子时间线'}
                {selectedSegment ? (
                  <span className="rounded-md bg-violet-50 px-1.5 py-0.5 text-[10px] text-violet-600">时长 {formatSegmentDuration(selectedSegment.start, selectedSegment.end)}</span>
                ) : null}
              </div>
              <p className="mt-1.5 rounded-xl border border-slate-100 bg-slate-50 px-3.5 py-2.5 text-[13px] leading-relaxed text-slate-700">
                {selectedSegment ? stripTrailingSubtitlePunctuation(selectedSegment.text) : '请选择一句口播'}
              </p>
            </div>

            <div className="flex min-h-0 flex-1 gap-5 px-6 py-4">
              <div className="flex min-w-0 flex-1 flex-col">
                <div className="mb-2 flex shrink-0 items-center justify-start">
                  <MiniSelect
                    icon={<Folder size={11} />}
                    label=""
                    value={libraryName}
                    valueLabel={libraryName || '素材库'}
                    options={libraries.map(name => ({ value: name, label: name }))}
                    onChange={onLibraryChange}
                    disabled={!libraries.length}
                    onManage={onManageMaterials}
                    manageLabel="素材库管理"
                    createLabel="去添加素材库"
                    compact
                  />
                </div>
                <input
                  ref={uploadInputRef}
                  type="file"
                  accept="video/*"
                  className="hidden"
                  onChange={(event) => onUpload(event.target.files)}
                />
                <div className="custom-scrollbar min-h-0 flex-1 overflow-y-auto rounded-xl border border-slate-100 bg-slate-50/50 p-2">
                  <div className="grid grid-cols-3 gap-2">
                    <button
                      type="button"
                      disabled={uploading}
                      onClick={() => uploadInputRef.current?.click()}
                      className="flex aspect-video items-center justify-center rounded-lg border-2 border-dashed border-slate-300 bg-white text-slate-400 transition hover:border-violet-300 hover:text-violet-500 disabled:cursor-not-allowed disabled:opacity-60"
                    >
                      <span className="flex flex-col items-center gap-0.5">
                        {uploading ? <Loader2 size={13} className="animate-spin" /> : <Upload size={13} />}
                        <span className="text-[9px] font-bold">上传</span>
                      </span>
                    </button>
                    {materialsLoading ? (
                      <div className="col-span-3 flex aspect-video items-center justify-center rounded-lg bg-white text-[11px] font-bold text-slate-400">
                        <Loader2 size={13} className="mr-2 animate-spin text-violet-500" />
                        正在加载素材
                      </div>
                    ) : materials.map(item => {
                      const id = materialIdOf(item);
                      const active = selectedSegment?.materialId === id;
                      const thumb = resolveMaterialThumbnailUrl(libraryName, item);
                      return (
                        <button
                          key={id || materialTitleOf(item)}
                          type="button"
                          onClick={() => id && onSelectMaterial(id)}
                          className={`group relative aspect-video overflow-hidden rounded-lg bg-zinc-200 transition ${active ? 'ring-2 ring-violet-500' : 'hover:ring-2 hover:ring-violet-200'}`}
                        >
                          {thumb ? <LazyThumb src={thumb} alt={materialTitleOf(item)} className="h-full w-full object-cover" /> : null}
                          <span className={`absolute inset-0 flex items-center justify-center transition ${active ? 'bg-black/20 opacity-100' : 'bg-black/0 opacity-0 group-hover:bg-black/25 group-hover:opacity-100'}`}>
                            <i className="fa-solid fa-circle-play text-base text-white drop-shadow" />
                          </span>
                          <span className="absolute bottom-1 left-1 rounded bg-black/55 px-1 text-[8px] font-bold text-white">{item.duration || '0:06'}</span>
                          {active ? (
                            <span className="absolute right-1 top-1 flex h-4 w-4 items-center justify-center rounded-full bg-violet-500 text-white">
                              <Check size={9} strokeWidth={3} />
                            </span>
                          ) : null}
                        </button>
                      );
                    })}
                  </div>
                </div>
              </div>

              <section className="flex w-[330px] shrink-0 flex-col overflow-hidden rounded-2xl border border-slate-200 bg-white">
                <div className="flex shrink-0 items-start justify-between gap-3 border-b border-slate-100 px-4 py-2.5">
                  <div className="min-w-0">
                    <div className="text-[13px] font-bold text-slate-700">素材预览</div>
                    <div className="mt-0.5 truncate text-[10px] font-medium text-slate-400">{selectedMaterial ? materialTitleOf(selectedMaterial) : '选择素材后预览'}</div>
                  </div>
                  <div className="flex shrink-0 flex-col items-end gap-1">
                    <span className="text-[11px] font-medium text-slate-400">{previewResolutionLabel}</span>
                    <span className="text-[10px] font-bold text-slate-400">{[previewRatioLabel, selectedMaterial?.duration].filter(Boolean).join(' · ') || '未选择'}</span>
                  </div>
                </div>
                <div className="flex min-h-0 flex-1 items-center justify-center bg-zinc-950 p-3">
                  <div
                    className="relative flex max-h-full max-w-full items-center justify-center overflow-hidden rounded-xl bg-zinc-900"
                    style={{ aspectRatio: previewAspectRatio, width: previewFrameWidth }}
                  >
                    {selectedMaterialVideo ? (
                      <video
                        src={selectedMaterialVideo}
                        poster={selectedMaterialThumbnail || undefined}
                        controls
                        preload="metadata"
                        onLoadedMetadata={(event) => {
                          const width = event.currentTarget.videoWidth;
                          const height = event.currentTarget.videoHeight;
                          if (width > 0 && height > 0) setPreviewNaturalSize({ width, height });
                        }}
                        className="h-full w-full bg-black object-contain"
                      />
                    ) : selectedMaterialThumbnail ? (
                      <LazyThumb src={selectedMaterialThumbnail} alt={materialTitleOf(selectedMaterial)} className="h-full w-full object-contain" />
                    ) : (
                      <div className="flex h-full w-full flex-col items-center justify-center border border-dashed border-white/15 px-6 text-center">
                        <Play size={28} className="mb-3 text-white/25" />
                        <div className="text-[12px] font-bold text-white/60">选择素材后在这里预览</div>
                      </div>
                    )}
                  </div>
                </div>
                <div className="shrink-0 border-t border-slate-100 bg-white px-4 py-3">
                  <div className="mb-2 flex items-center justify-between">
                    <span className="text-[10px] font-bold text-slate-400">画中画位置</span>
                    <span className="text-[10px] font-bold text-violet-500">
                      {selectedSegment?.position === 'top' ? '上方' : selectedSegment?.position === 'bottom' ? '下方' : '中间'}
                    </span>
                  </div>
                  <div className="grid grid-cols-3 gap-1 rounded-lg bg-slate-100 p-0.5 text-[11px] font-bold">
                    {[
                      ['top', '上'],
                      ['middle', '中'],
                      ['bottom', '下'],
                    ].map(([value, label]) => (
                      <button
                        key={value}
                        type="button"
                        onClick={() => onPositionChange(value as ManualPipPosition)}
                        className={`h-7 rounded-md transition ${selectedSegment?.position === value ? 'bg-white text-violet-700 shadow-sm' : 'text-slate-500 hover:text-slate-700'}`}
                      >
                        {label}
                      </button>
                    ))}
                  </div>
                </div>
              </section>
            </div>

            <div className="flex shrink-0 items-center justify-end gap-2 border-t border-slate-100 px-6 py-3">
              <button type="button" onClick={onClearSegment} className="flex h-9 items-center gap-1.5 rounded-lg px-3 text-[12px] font-bold text-slate-400 transition hover:text-rose-500">
                <X size={12} />
                清除本句
              </button>
            </div>
          </div>
        </div>

        <div className="flex shrink-0 items-center justify-between border-t border-slate-100 bg-slate-50/60 px-6 py-4">
          <span className="text-[11px] font-medium text-slate-400"><i className="fa-solid fa-circle-info mr-1 text-slate-300" />未配素材的句子按原画面播放，可只给重点句配。</span>
          <div className="flex items-center gap-2">
            <button type="button" onClick={onClose} className="rounded-lg border border-slate-200 bg-white px-4 py-2 text-[13px] font-bold text-slate-600 transition hover:bg-slate-50">取消</button>
            <button type="button" onClick={onClose} className="rounded-lg bg-gradient-to-r from-violet-500 to-purple-500 px-6 py-2 text-[13px] font-bold text-white shadow-[0_10px_24px_rgba(139,92,246,0.30)] transition hover:-translate-y-0.5">
              完成（应用 {configuredCount} 句）
            </button>
          </div>
        </div>
      </div>
    </ModalPortal>
  );
}
