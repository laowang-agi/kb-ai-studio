import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { useNavigate } from 'react-router-dom';
import { Check, CircleCheck, CircleX, Clock, Download, Loader2, Paperclip, Plus, RotateCw, Upload, X, Zap } from 'lucide-react';
import {
  listPublishPlatforms,
  listPublishAccounts,
  validatePublishAccounts,
  type PublishPlatform,
  type PublishAccount,
} from '../../../../api/settings';
import {
  completeProjectDesktopPublish,
  createProjectPublishTask,
  getPublishCapability,
  prepareProjectDesktopPublish,
  uploadProjectCustomPublishVideo,
  resolveProjectPublishCustomVideoUrl,
  type ProjectPublishTaskResult,
  type PublishExecutionResult,
  type PublishCapability,
  type ProjectPublishTaskRequest,
} from '../../../../api/publish';
import { resolveCoverVideoUrl } from '../../../../api/cover';
import { API_BASE_URL } from '../../../../api/client';
import { getProject, updateProjectStep } from '../../../../api/project';
import { useToast } from '../../../feedback/ToastContext';
import {
  UploadProgressModal,
  createInitialUploadProgressFromSize,
  toUploadProgressView,
  type UploadProgressView,
} from '../../../feedback/UploadProgress';
import { useCreation } from '../../CreationContext';
import { isStep2TtsUsable, isStep3MetahumanUsable } from '../../stepChainValidity';
import { formatTaskPollErrorDetail, useTaskPolling } from '../../../tasks/useTaskPolling';
import { addWorkflowReturnTo, buildWorkflowReturnTo } from '../../../navigation/workflowReturn';
import { getDesktopBridge, getDesktopCapabilities, runDesktopPublish } from '../../../desktop/desktopBridge';
import { createWorkflowStepInitialSettings } from '../../../../config/workflowStepDefaults';
import { restorePublishAccountSelection } from './step8AccountSelection';
import {
  resolveStep8DesktopDownloadUrl,
  resolveStep8PublishRuntime,
  shouldValidatePublishAccountsOnServer,
} from './step8PublishRuntime';

export type Step8SaveState = 'idle' | 'saving' | 'saved' | 'error';
type StepStatus = 'idle' | 'processing' | 'completed' | 'error' | string;
type PublishMode = 'now' | 'scheduled';
type VideoSourceMode = 'workflow_result' | 'custom_upload';

type Props = {
  onBusyChange?: (busy: boolean, message?: { title: string; detail: string }) => void;
  onSaveStateChange?: (state: Step8SaveState) => void;
  onTopControlsChange?: (node: ReactNode | null) => void;
};

const STEP_KEY = 'step8_publish';
const SAVE_DEBOUNCE_MS = 1200;
const STEP_DEFAULTS = createWorkflowStepInitialSettings('step8_publish');
const DEFAULT_VIDEO_SOURCE_MODE: VideoSourceMode = STEP_DEFAULTS.use_custom_video || STEP_DEFAULTS.publish_use_custom_video
  ? 'custom_upload'
  : 'workflow_result';
const POLL_MS = 1500;
const AI_DECLARATION_TYPE = 'ai_generated';
const TITLE_MAX = 100;
const DEFAULT_PLATFORMS: PublishPlatform[] = [
  { key: 'douyin', name: '抖音' },
  { key: 'kuaishou', name: '快手' },
  { key: 'xhs', name: '小红书' },
  { key: 'tencent', name: '视频号' },
];
const PLATFORM_ICONS: Record<string, string> = {
  抖音: 'fa-brands fa-tiktok',
  快手: 'fa-solid fa-bolt',
  小红书: 'fa-solid fa-book-open',
  视频号: 'fa-brands fa-weixin',
};

function platformIcon(name: string): string {
  return PLATFORM_ICONS[name] || 'fa-solid fa-tower-broadcast';
}

function nowPlusMinutesLocal(minutes: number): string {
  const d = new Date(Date.now() + minutes * 60000);
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

function padDateTimePart(value: number) {
  return String(value).padStart(2, '0');
}

function formatDateTimeLocalValue(date: Date) {
  return `${date.getFullYear()}-${padDateTimePart(date.getMonth() + 1)}-${padDateTimePart(date.getDate())}T${padDateTimePart(date.getHours())}:${padDateTimePart(date.getMinutes())}`;
}

function normalizeDateTimeLocalValue(value: unknown) {
  const raw = String(value || '').trim();
  if (!raw) return '';
  if (/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$/.test(raw)) return raw;
  if (/^\d{4}-\d{2}-\d{2} \d{2}:\d{2}(:\d{2})?$/.test(raw)) {
    return raw.replace(' ', 'T').slice(0, 16);
  }
  const parsed = new Date(raw);
  if (Number.isNaN(parsed.getTime())) return raw.replace(' ', 'T').slice(0, 16);
  return formatDateTimeLocalValue(parsed);
}

function localToIso(value: string): string | null {
  const normalized = normalizeDateTimeLocalValue(value);
  if (!normalized) return null;
  const d = new Date(normalized);
  if (Number.isNaN(d.getTime())) return null;
  return d.toISOString();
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

function videoPathsReferToSameFile(leftPath: string, rightPath: string) {
  if (!leftPath || !rightPath) return false;
  const left = normalizeVideoPathForCompare(leftPath);
  const right = normalizeVideoPathForCompare(rightPath);
  if (left === right) return true;
  const leftName = left.split('/').filter(Boolean).pop();
  const rightName = right.split('/').filter(Boolean).pop();
  return Boolean(leftName && rightName && leftName === rightName);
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

function appendCacheKey(url: string, cacheKey: string | number | null) {
  if (!url || cacheKey == null) return url;
  return `${url}${url.includes('?') ? '&' : '?'}t=${encodeURIComponent(String(cacheKey))}`;
}

export default function Step8Publish({ onBusyChange, onSaveStateChange, onTopControlsChange }: Props) {
  const desktopRuntimeDetected = Boolean(getDesktopBridge());
  const { projectName, setCurrentStep, flushActiveDraft, registerActiveDraftFlush } = useCreation();
  const { showError, showInfo, showSuccess } = useToast();
  const navigate = useNavigate();

  const [missingUpstreamStep, setMissingUpstreamStep] = useState<2 | 3>(3);

  const customVideoInputRef = useRef<HTMLInputElement | null>(null);
  const restoringRef = useRef(false);
  const baselineRef = useRef('');

  const [publishTitle, setPublishTitle] = useState(STEP_DEFAULTS.title);
  const [publishTags, setPublishTags] = useState<string[]>([...STEP_DEFAULTS.tags]);
  const [publishTagInput, setPublishTagInput] = useState('');
  const [publishPlatforms, setPublishPlatforms] = useState<PublishPlatform[]>([]);
  const [publishAccounts, setPublishAccounts] = useState<PublishAccount[]>([]);
  const [publishDataLoading, setPublishDataLoading] = useState(true);
  const [publishAccountsLoaded, setPublishAccountsLoaded] = useState(false);
  const [publishCapability, setPublishCapability] = useState<PublishCapability | null>(null);
  const [desktopAutoPublishAvailable, setDesktopAutoPublishAvailable] = useState(false);
  const [desktopPublishAccountProtocolV2, setDesktopPublishAccountProtocolV2] = useState(false);
  const [selectedPlatforms, setSelectedPlatforms] = useState<Set<string>>(new Set(STEP_DEFAULTS.selected_platforms));
  const [selectedAccounts, setSelectedAccounts] = useState<Record<string, string[]>>({ ...STEP_DEFAULTS.selected_accounts });
  const [unresolvedSelectedAccountIds, setUnresolvedSelectedAccountIds] = useState<string[]>([]);
  const [publishMode, setPublishMode] = useState<PublishMode>(STEP_DEFAULTS.publish_mode as PublishMode);
  const [publishScheduledTime, setPublishScheduledTime] = useState(STEP_DEFAULTS.publish_scheduled_time);
  const [publishAiDeclarationEnabled, setPublishAiDeclarationEnabled] = useState(Boolean(STEP_DEFAULTS.declaration_type));
  const [publishSkip, setPublishSkip] = useState(STEP_DEFAULTS.skip_publish);

  const [videoSourceMode, setVideoSourceMode] = useState<VideoSourceMode>(DEFAULT_VIDEO_SOURCE_MODE);
  const [customVideoPath, setCustomVideoPath] = useState('');
  const [customVideoName, setCustomVideoName] = useState('');
  const [customVideoUploading, setCustomVideoUploading] = useState(false);
  const [customVideoUploadProgress, setCustomVideoUploadProgress] = useState<UploadProgressView | null>(null);
  const [customVideoVersion, setCustomVideoVersion] = useState<number | null>(null);

  const [workflowVideoPath, setWorkflowVideoPath] = useState('');
  const [workflowVideoPreviewPath, setWorkflowVideoPreviewPath] = useState('');
  const [workflowVideoLabel, setWorkflowVideoLabel] = useState('');
  const [workflowVideoVersion, setWorkflowVideoVersion] = useState<number | null>(null);
  const [coverPath, setCoverPath] = useState('');

  const [publishTaskId, setPublishTaskId] = useState<string | null>(null);
  const [publishStatus, setPublishStatus] = useState<StepStatus>('idle');
  const [publishError, setPublishError] = useState('');
  const [publishResults, setPublishResults] = useState<Record<string, PublishExecutionResult>>({});
  const [publishTaskMessage, setPublishTaskMessage] = useState('');
  const [publishValidating, setPublishValidating] = useState(false);

  const [saveState, setSaveState] = useState<Step8SaveState>('idle');

  const accountsByPlatform = useMemo(() => {
    const map: Record<string, PublishAccount[]> = {};
    for (const acc of publishAccounts) {
      (map[acc.platform] ||= []).push(acc);
    }
    return map;
  }, [publishAccounts]);

  const selectedAccountIds = useMemo(
    () => [...new Set([...Object.values(selectedAccounts).flat(), ...unresolvedSelectedAccountIds])],
    [selectedAccounts, unresolvedSelectedAccountIds],
  );

  const effectiveVideoPath = videoSourceMode === 'custom_upload' && customVideoPath ? customVideoPath : workflowVideoPath;
  const sourcePreviewUrl = useMemo(() => {
    if (videoSourceMode === 'custom_upload' && customVideoPath && projectName) return resolveProjectPublishCustomVideoUrl(projectName, customVideoVersion);
    return workflowVideoPreviewPath ? appendCacheKey(resolveCoverVideoUrl(workflowVideoPreviewPath, projectName), workflowVideoVersion) : '';
  }, [videoSourceMode, customVideoPath, projectName, customVideoVersion, workflowVideoPreviewPath, workflowVideoVersion]);

  const publishGenerating = publishStatus === 'processing' || Boolean(publishTaskId);
  const publishCompleted = publishSkip || (Object.keys(publishResults).length > 0 && !publishGenerating);
  const successCount = useMemo(() => Object.values(publishResults).filter(r => /成功|success|已发布|completed/i.test(String(r.status))).length, [publishResults]);
  const totalCount = Object.keys(publishResults).length;
  const publishBusyDetail = useMemo(() => {
    if (customVideoUploading) return '正在上传发布视频，完成前请不要切换项目。';
    if (publishValidating) return '正在校验发布账号状态，完成前请不要切换项目。';
    if (publishTaskMessage) return publishTaskMessage;
    if (publishGenerating && selectedAccountIds.length) {
      return `准备发布到 0/${selectedAccountIds.length} 个账号`;
    }
    return '完成前请不要切换项目。';
  }, [customVideoUploading, publishGenerating, publishTaskMessage, publishValidating, selectedAccountIds.length]);
  const publishBusyTitle = customVideoUploading ? '视频上传中' : publishValidating ? '账号校验中' : '发布处理中';
  const minScheduleTime = useMemo(() => nowPlusMinutesLocal(10), []);
  const publishRuntime = resolveStep8PublishRuntime(
    publishCapability,
    desktopAutoPublishAvailable,
    desktopRuntimeDetected,
  );
  const publishEnvironmentLoading = publishDataLoading;
  const autoPublishDisabledMessage = publishCapability?.message || '网页版暂不支持自动发布，请下载 PC 桌面版完成自动发布。';
  const desktopAutoPublishMode = !publishEnvironmentLoading && publishRuntime === 'desktop';
  const autoPublishBlocked = !publishEnvironmentLoading && publishRuntime === 'download';
  const desktopInstallerDownloadUrl = resolveStep8DesktopDownloadUrl(
    publishCapability?.desktop_downloads?.windows_x64?.url || publishCapability?.desktop_download_url,
    API_BASE_URL,
    typeof window === 'undefined' ? undefined : window.location.origin,
  );
  const macDesktopDownload = publishCapability?.desktop_downloads?.macos_arm64;
  const macDesktopInstallerDownloadUrl = macDesktopDownload?.available && macDesktopDownload.url
    ? resolveStep8DesktopDownloadUrl(
      macDesktopDownload.url,
      API_BASE_URL,
      typeof window === 'undefined' ? undefined : window.location.origin,
      '',
    )
    : '';
  const autoPublishModeLabel = desktopAutoPublishMode ? '本机自动发布' : '服务端自动发布';

  const buildPayload = useCallback((overrides?: Record<string, unknown>) => {
    const completed = publishSkip || (publishCompleted && successCount > 0);
    const usingCustomVideo = videoSourceMode === 'custom_upload';
    const normalizedPublishAt = publishMode === 'scheduled'
      ? normalizeDateTimeLocalValue(publishScheduledTime)
      : '';
    const selectedVideoPath = usingCustomVideo ? effectiveVideoPath : workflowVideoPath;
    const selectedVideoLabel = usingCustomVideo ? '自定义上传视频' : workflowVideoLabel;
    return {
      completed,
      status: publishSkip ? 'completed' : publishGenerating ? 'processing' : completed ? 'completed' : 'draft',
      skip_publish: publishSkip,
      title: publishTitle,
      tags: publishTags,
      selected_platforms: Array.from(selectedPlatforms),
      account_ids: selectedAccountIds,
      selected_accounts: selectedAccounts,
      publish_mode: publishMode,
      publish_schedule_enabled: publishMode === 'scheduled',
      publish_scheduled_time: normalizedPublishAt,
      publish_at: publishMode === 'scheduled' ? localToIso(normalizedPublishAt) : null,
      declaration_type: publishAiDeclarationEnabled ? AI_DECLARATION_TYPE : null,
      use_custom_video: usingCustomVideo,
      publish_use_custom_video: usingCustomVideo,
      custom_video_path: customVideoPath,
      publish_custom_video_path: customVideoPath,
      custom_video_name: customVideoName,
      publish_custom_video_name: customVideoName,
      video_path: usingCustomVideo ? effectiveVideoPath : '',
      publish_selected_video_path: selectedVideoPath,
      publish_selected_video_label: selectedVideoLabel,
      results: publishResults,
      task_id: publishTaskId || '',
      error_message: publishError,
      ...overrides,
    };
  }, [publishSkip, publishCompleted, successCount, publishGenerating, publishTitle, publishTags, selectedPlatforms, selectedAccountIds, selectedAccounts, publishMode, publishScheduledTime, publishAiDeclarationEnabled, videoSourceMode, customVideoPath, customVideoName, effectiveVideoPath, workflowVideoPath, workflowVideoLabel, publishResults, publishTaskId, publishError]);

  const serializedDraft = useMemo(() => JSON.stringify(buildPayload()), [buildPayload]);

  const flushDraft = useCallback(async () => {
    if (!projectName) return;
    if (restoringRef.current) throw new Error('发布设置正在恢复，请稍后重试');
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
    onBusyChange?.(publishGenerating || customVideoUploading || publishValidating, { title: publishBusyTitle, detail: publishBusyDetail });
  }, [publishGenerating, customVideoUploading, publishValidating, publishBusyTitle, publishBusyDetail, onBusyChange]);

  useEffect(() => {
    onSaveStateChange?.(saveState);
    return () => onSaveStateChange?.('idle');
  }, [onSaveStateChange, saveState]);

  // 加载平台 + 账号
  useEffect(() => {
    let cancelled = false;
    setPublishDataLoading(true);
    setPublishAccountsLoaded(false);
    Promise.all([
      getPublishCapability().catch(() => null),
      getDesktopCapabilities().catch(() => ({ available: false, autoPublish: false })),
      listPublishPlatforms().catch(() => [] as PublishPlatform[]),
      listPublishAccounts().catch(() => [] as PublishAccount[]),
    ]).then(([capability, desktopCapabilities, platforms, accounts]) => {
      if (cancelled) return;
      if (capability) setPublishCapability(capability);
      setDesktopAutoPublishAvailable(Boolean(desktopCapabilities.available && desktopCapabilities.autoPublish));
      setDesktopPublishAccountProtocolV2(Boolean(
        desktopCapabilities.available
        && Number('publishAccountLoginProtocol' in desktopCapabilities
          ? desktopCapabilities.publishAccountLoginProtocol || 0
          : 0) >= 2,
      ));
      setPublishPlatforms(platforms.length ? platforms : DEFAULT_PLATFORMS);
      setPublishAccounts(accounts);
    }).finally(() => {
      if (!cancelled) {
        setPublishDataLoading(false);
        setPublishAccountsLoaded(true);
      }
    });
    return () => { cancelled = true; };
  }, []);

  // 项目恢复
  useEffect(() => {
    if (!projectName) {
      restoringRef.current = false;
      baselineRef.current = '';
      setPublishTitle(STEP_DEFAULTS.title); setPublishTags([...STEP_DEFAULTS.tags]); setSelectedPlatforms(new Set(STEP_DEFAULTS.selected_platforms)); setSelectedAccounts({ ...STEP_DEFAULTS.selected_accounts });
      setUnresolvedSelectedAccountIds([]);
      setPublishResults({}); setPublishTaskId(null); setPublishStatus('idle'); setWorkflowVideoPath(''); setWorkflowVideoPreviewPath('');
      setWorkflowVideoVersion(null);
      setPublishSkip(STEP_DEFAULTS.skip_publish);
      setVideoSourceMode(DEFAULT_VIDEO_SOURCE_MODE);
      return;
    }
    if (!publishAccountsLoaded) {
      restoringRef.current = true;
      baselineRef.current = '';
      return;
    }
    let cancelled = false;
    restoringRef.current = true;
    baselineRef.current = '';
    setSaveState('idle');

    getProject(projectName)
      .then(project => {
        if (cancelled) return;
        const steps = (project.steps ?? {}) as Record<string, Record<string, unknown>>;
        const step1 = steps.step1_copywriting ?? {};
        const get = (k: string) => (steps[k] ?? {});
        const path = (k: string) => String(get(k).project_video_path || get(k).generated_video_url || '');
        const previewPath = (k: string) => String(get(k).generated_video_url || get(k).project_video_path || '');
        const skip = (k: string, f: string) => Boolean(get(k)[f]);

        const ttsUsable = isStep2TtsUsable(steps);
        const metahumanUsable = isStep3MetahumanUsable(steps);
        setMissingUpstreamStep(ttsUsable ? 3 : 2);
        const metahumanPath = metahumanUsable ? path('step3_metahuman') : '';
        const smartEditPath = path('step4_smart_edit');
        const subtitlePath = path('step5_subtitle');
        const bgmPath = path('step6_bgm');
        const coverPathValue = path('step7_cover');
        const metahumanGeneratedAt = metahumanUsable ? readGeneratedAt(get('step3_metahuman')) : null;
        const smartEditGeneratedAt = readGeneratedAt(get('step4_smart_edit'));
        const subtitleGeneratedAt = readGeneratedAt(get('step5_subtitle'));
        const bgmGeneratedAt = readGeneratedAt(get('step6_bgm'));
        const coverGeneratedAt = readGeneratedAt(get('step7_cover'));
        const smartEditUsable = metahumanUsable
          && !skip('step4_smart_edit', 'skip_smart_edit')
          && Boolean(smartEditPath)
          && videoPathMatchesSource(String(get('step4_smart_edit').source_video_path || ''), metahumanPath)
          && sourceVersionMatches(get('step4_smart_edit'), metahumanGeneratedAt);
        const subtitleExpectedSourcePath = smartEditUsable ? smartEditPath : metahumanPath;
        const subtitleExpectedSourceGeneratedAt = smartEditUsable ? smartEditGeneratedAt : metahumanGeneratedAt;
        const subtitleUsable = metahumanUsable
          && !skip('step5_subtitle', 'skip_subtitle')
          && Boolean(subtitlePath)
          && videoPathMatchesSource(String(get('step5_subtitle').source_video_path || ''), subtitleExpectedSourcePath)
          && sourceVersionMatches(get('step5_subtitle'), subtitleExpectedSourceGeneratedAt);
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
          && !skip('step6_bgm', 'skip_bgm')
          && Boolean(bgmPath)
          && videoPathMatchesSource(String(get('step6_bgm').source_video_path || ''), bgmExpectedSourcePath)
          && sourceVersionMatches(get('step6_bgm'), bgmExpectedSourceGeneratedAt);
        const coverExpectedSourcePath = bgmUsable
          ? bgmPath
          : subtitleUsable
            ? subtitlePath
            : smartEditUsable
              ? smartEditPath
              : metahumanPath;
        const coverExpectedSourceGeneratedAt = bgmUsable
          ? bgmGeneratedAt
          : subtitleUsable
            ? subtitleGeneratedAt
            : smartEditUsable
              ? smartEditGeneratedAt
              : metahumanGeneratedAt;
        const coverUsable = metahumanUsable
          && get('step7_cover').cover_enabled !== false
          && Boolean(coverPathValue)
          && videoPathMatchesSource(String(get('step7_cover').source_video_path || ''), coverExpectedSourcePath)
          && sourceVersionMatches(get('step7_cover'), coverExpectedSourceGeneratedAt)
          && (coverExpectedSourceGeneratedAt === null || coverGeneratedAt === null || coverGeneratedAt >= coverExpectedSourceGeneratedAt);

        let src = ''; let previewSrc = ''; let label = ''; let version: number | null = null;
        if (coverUsable) { src = coverPathValue; previewSrc = previewPath('step7_cover'); label = '带封面成片'; }
        else if (bgmUsable) { src = bgmPath; previewSrc = previewPath('step6_bgm'); label = '背景音乐成片'; }
        else if (subtitleUsable) { src = subtitlePath; previewSrc = previewPath('step5_subtitle'); label = '字幕成片'; }
        else if (smartEditUsable) { src = smartEditPath; previewSrc = previewPath('step4_smart_edit'); label = '智能剪辑'; }
        else if (metahumanPath) { src = metahumanPath; previewSrc = previewPath('step3_metahuman'); label = '生成口播'; }

        if (coverUsable) version = coverGeneratedAt;
        else if (bgmUsable) version = bgmGeneratedAt;
        else if (subtitleUsable) version = subtitleGeneratedAt;
        else if (smartEditUsable) version = smartEditGeneratedAt;
        else if (metahumanPath) version = metahumanGeneratedAt;

        const generatedTitle = String(step1.generated_title || step1.title || '');
        const generatedTopics = Array.isArray(step1.generated_topics) ? (step1.generated_topics as string[]) : (Array.isArray(step1.topics) ? (step1.topics as string[]) : []);

        const step8 = steps[STEP_KEY] ?? {};
        const restoredUseCustomVideo = Object.prototype.hasOwnProperty.call(step8, 'use_custom_video')
          ? Boolean(step8.use_custom_video)
          : Object.prototype.hasOwnProperty.call(step8, 'publish_use_custom_video')
            ? Boolean(step8.publish_use_custom_video)
            : STEP_DEFAULTS.use_custom_video;
        const restoredCustomVideoPath = String(step8.custom_video_path || step8.publish_custom_video_path || '');
        const savedPublishVideoPath = String(step8.publish_selected_video_path || step8.video_path || step8.publish_last_video_path || '');
        const restoredVideoPath = restoredUseCustomVideo ? restoredCustomVideoPath : src;
        const hasSavedPublishState = Boolean(step8.task_id || step8.publish_task_id || step8.results || step8.publish_results || step8.status || step8.publish_status);
        const savedPublishStillCurrent = !hasSavedPublishState || videoPathsReferToSameFile(savedPublishVideoPath, restoredVideoPath);
        const restoredResults = savedPublishStillCurrent
          ? ((step8.results || step8.publish_results || {}) as Record<string, PublishExecutionResult>)
          : {};
        const restoredTaskId = savedPublishStillCurrent ? String(step8.task_id || step8.publish_task_id || '') : '';
        const restoredStatus = savedPublishStillCurrent ? String(step8.status || step8.publish_status || 'idle') : 'idle';
        const restoredError = savedPublishStillCurrent ? String(step8.error_message || step8.publish_error_message || step8.publish_error || '') : '';
        setWorkflowVideoPath(src);
        setWorkflowVideoPreviewPath(previewSrc);
        setWorkflowVideoLabel(label);
        setWorkflowVideoVersion(version);
        setCoverPath(String(get('step7_cover').cover_image_path || ''));
        setPublishTitle(String(step8.title || generatedTitle || ''));
        setPublishTags(Array.isArray(step8.tags) ? (step8.tags as string[]) : generatedTopics);
        const restoredAccountSelection = restorePublishAccountSelection({
          selectedAccounts: step8.selected_accounts ?? STEP_DEFAULTS.selected_accounts,
          selectedPlatforms: step8.selected_platforms ?? STEP_DEFAULTS.selected_platforms,
          accountIds: step8.account_ids ?? STEP_DEFAULTS.account_ids,
          availableAccounts: publishAccounts,
        });
        setSelectedPlatforms(new Set(restoredAccountSelection.selectedPlatforms));
        setSelectedAccounts(restoredAccountSelection.selectedAccounts);
        setUnresolvedSelectedAccountIds(restoredAccountSelection.unresolvedAccountIds);
        const restoredPublishMode: PublishMode = String(step8.publish_mode || STEP_DEFAULTS.publish_mode) === 'scheduled' || step8.publish_schedule_enabled === true
          ? 'scheduled'
          : STEP_DEFAULTS.publish_mode as PublishMode;
        setPublishMode(restoredPublishMode);
        setPublishScheduledTime(normalizeDateTimeLocalValue(step8.publish_scheduled_time || step8.publish_at || STEP_DEFAULTS.publish_scheduled_time));
        setPublishAiDeclarationEnabled(step8.declaration_type === AI_DECLARATION_TYPE);
        setPublishSkip(step8.skip_publish === undefined ? STEP_DEFAULTS.skip_publish : Boolean(step8.skip_publish));
        setVideoSourceMode(restoredUseCustomVideo ? 'custom_upload' : DEFAULT_VIDEO_SOURCE_MODE);
        setCustomVideoPath(restoredCustomVideoPath);
        setCustomVideoName(String(step8.custom_video_name || step8.publish_custom_video_name || ''));
        setPublishResults(restoredResults);
        setPublishTaskId(restoredTaskId ? restoredTaskId : null);
        setPublishStatus(restoredStatus);
        setPublishError(restoredError);
        if (restoredCustomVideoPath) setCustomVideoVersion(Date.now());
      })
      .catch(error => { if (!cancelled) showError(error instanceof Error ? error.message : '加载发布配置失败'); })
      .finally(() => { if (!cancelled) restoringRef.current = false; });

    return () => { cancelled = true; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [projectName, publishAccounts, publishAccountsLoaded, showError]);

  // 轮询发布结果
  useTaskPolling<ProjectPublishTaskResult>({
    taskId: publishTaskId,
    intervalMs: POLL_MS,
    onTask: async (task) => {
        if (task.status === 'pending' || task.status === 'running') {
          setPublishTaskMessage(task.message || '');
          return;
        }
        if (task.status === 'completed' && task.result) {
          setPublishTaskId(null);
          setPublishStatus('completed');
          setPublishResults(task.result.results || {});
          setPublishError('');
          setPublishTaskMessage('');
          setSaveState('saved');
          showSuccess('发布任务已完成');
          if (projectName) {
            await updateProjectStep(projectName, { step_key: STEP_KEY, updates: buildPayload({ results: task.result.results, task_id: '', status: 'completed' }) });
          }
          return;
        }
        setPublishTaskId(null);
        setPublishStatus('error');
        setPublishError(task.error || '发布失败');
        setSaveState('error');
        showError(task.error || '发布失败');
    },
    onNoticeablePollError: (error) => {
      showError(`发布任务状态查询失败，正在重试中${formatTaskPollErrorDetail(error)}`);
    },
  });

  // 防抖保存
  useEffect(() => {
    if (!projectName || restoringRef.current || publishGenerating || customVideoUploading) return;
    if (!baselineRef.current) { baselineRef.current = serializedDraft; return; }
    if (baselineRef.current === serializedDraft) { if (saveState === 'saving') setSaveState('saved'); return; }
    setSaveState('saving');
    const timer = window.setTimeout(() => {
      void flushDraft().catch(() => undefined);
    }, SAVE_DEBOUNCE_MS);
    return () => window.clearTimeout(timer);
  }, [flushDraft, projectName, saveState, serializedDraft, publishGenerating, customVideoUploading]);

  function togglePlatform(platformName: string) {
    // A deliberate UI edit supersedes any legacy IDs that could not be
    // matched to the currently loaded account list.
    setUnresolvedSelectedAccountIds([]);
    setSelectedPlatforms(prev => {
      const next = new Set(prev);
      if (next.has(platformName)) {
        next.delete(platformName);
        setSelectedAccounts(acc => { const copy = { ...acc }; delete copy[platformName]; return copy; });
      } else {
        next.add(platformName);
      }
      return next;
    });
  }

  function toggleAccount(platformName: string, accountId: string) {
    setUnresolvedSelectedAccountIds([]);
    setSelectedPlatforms(prev => prev.has(platformName) ? prev : new Set(prev).add(platformName));
    setSelectedAccounts(prev => {
      const list = prev[platformName] ? [...prev[platformName]] : [];
      const idx = list.indexOf(accountId);
      if (idx >= 0) list.splice(idx, 1); else list.push(accountId);
      return { ...prev, [platformName]: list };
    });
  }

  function addTag() {
    const raw = publishTagInput.trim().replace(/^#+/, '').trim();
    if (!raw) return;
    const tag = `#${raw}`;
    setPublishTags(prev => (prev.includes(tag) ? prev : [...prev, tag]));
    setPublishTagInput('');
  }
  function removeTag(tag: string) {
    setPublishTags(prev => prev.filter(t => t !== tag));
  }

  async function handleUploadCustomVideo(file: File) {
    if (!projectName) return;
    setCustomVideoUploading(true);
    setCustomVideoUploadProgress(createInitialUploadProgressFromSize(file.size));
    try {
      const resp = await uploadProjectCustomPublishVideo(projectName, file, {
        onUploadProgress: (progress) => setCustomVideoUploadProgress(toUploadProgressView(progress)),
      });
      setCustomVideoPath(resp.path);
      setCustomVideoName(resp.filename || file.name);
      setVideoSourceMode('custom_upload');
      setCustomVideoVersion(Date.now());
      showSuccess('自定义视频已上传');
    } catch (error) {
      showError(error instanceof Error ? error.message : '视频上传失败');
    } finally {
      setCustomVideoUploading(false);
      setCustomVideoUploadProgress(null);
    }
  }

  function openAccountBinding(platformName: string) {
    void platformName;
    navigateToSettings();
  }
  function navigateToSettings() {
    navigate(addWorkflowReturnTo('/settings?section=accounts', buildWorkflowReturnTo(projectName, 8)));
  }

  function buildPublishRequest(platformKeys: string[]): ProjectPublishTaskRequest {
    return {
      video_path: videoSourceMode === 'custom_upload' ? effectiveVideoPath : null,
      selected_video_label: videoSourceMode === 'custom_upload' ? '自定义上传视频' : workflowVideoLabel,
      cover_path: coverPath || null,
      title: publishTitle.trim(),
      tags: publishTags.map(t => t.replace(/^#+/, '')),
      account_ids: selectedAccountIds,
      selected_platforms: platformKeys,
      publish_mode: publishMode,
      publish_at: publishMode === 'scheduled' ? localToIso(publishScheduledTime) : null,
      declaration_type: publishAiDeclarationEnabled ? AI_DECLARATION_TYPE : null,
      use_custom_video: videoSourceMode === 'custom_upload',
      custom_video_path: videoSourceMode === 'custom_upload' ? customVideoPath : null,
      custom_video_name: videoSourceMode === 'custom_upload' ? customVideoName : null,
    };
  }

  async function handlePublish() {
    if (!projectName) return;
    if (publishSkip) { showInfo('当前已跳过视频发布'); return; }
    if (publishEnvironmentLoading) { showInfo('正在检测发布环境，请稍候'); return; }
    if (autoPublishBlocked) { showInfo(autoPublishDisabledMessage); return; }
    if (!publishTitle.trim()) { showInfo('请填写发布标题'); return; }
    if (!selectedAccountIds.length) { showInfo('请至少选择一个发布账号'); return; }
    if (!effectiveVideoPath) { showInfo('没有可发布的视频'); return; }
    if (publishMode === 'scheduled') {
      const iso = localToIso(publishScheduledTime);
      if (!iso || new Date(publishScheduledTime).getTime() < Date.now() + 10 * 60000) { showInfo('定时发布需选择至少 10 分钟后的时间'); return; }
    }
    // Protocol-v2 desktop publishing uses the selected account locally. A
    // server-side validation immediately before it would contact the platform
    // from the data-centre IP and can trigger an unnecessary location check.
    if (shouldValidatePublishAccountsOnServer(
      publishRuntime,
      desktopPublishAccountProtocolV2 ? 2 : 0,
    )) {
      setPublishValidating(true);
      try {
        const validation = await validatePublishAccounts(selectedAccountIds);
        const invalid = (validation.results || []).filter(r => !/valid|正常|有效/i.test(String(r.status)));
        if (invalid.length) {
          showError(`部分账号已失效：${invalid.map(r => r.account_name).join('、')}，请到账户管理重新授权`);
          setPublishValidating(false);
          return;
        }
      } catch {
        // 校验失败不阻断，继续尝试发布
      }
      setPublishValidating(false);
    }
    setPublishStatus('processing');
    setPublishError('');
    setPublishResults({});
    setPublishTaskMessage(`准备发布到 0/${selectedAccountIds.length} 个账号`);
    let desktopRequestForFailure: ProjectPublishTaskRequest | null = null;
    try {
      const platformKeys = Array.from(selectedPlatforms).map(name => publishPlatforms.find(p => p.name === name)?.key || name);
      const publishRequest = buildPublishRequest(platformKeys);
      if (desktopAutoPublishMode) {
        desktopRequestForFailure = publishRequest;
        const prepared = await prepareProjectDesktopPublish(projectName, publishRequest);
        setPublishTaskMessage(`正在通过本机发布到 0/${selectedAccountIds.length} 个账号`);
        const desktopResult = await runDesktopPublish(projectName, publishRequest, prepared);
        const completed = await completeProjectDesktopPublish(projectName, {
          ...publishRequest,
          video_path: prepared.video_path,
          cover_path: prepared.cover_path || null,
          selected_video_label: prepared.selected_video_label,
          results: desktopResult.results,
          completed_at: Date.now(),
        });
        setPublishResults(completed.results);
        setPublishStatus('completed');
        setPublishTaskId(null);
        setPublishTaskMessage('');
        setSaveState('saved');
        showSuccess('本机自动发布已完成');
        return;
      }

      const task = await createProjectPublishTask(projectName, publishRequest);
      setPublishTaskId(task.task_id);
      setSaveState('saving');
      showInfo(publishMode === 'scheduled' ? '已创建定时发布任务' : '已提交发布任务，正在推送');
    } catch (error) {
      setPublishStatus('error');
      const msg = error instanceof Error ? error.message : '发布任务提交失败';
      setPublishError(msg);
      setSaveState('error');
      if (desktopAutoPublishMode && desktopRequestForFailure) {
        void completeProjectDesktopPublish(projectName, {
          ...desktopRequestForFailure,
          results: {},
          error: msg,
        }).catch(() => undefined);
      }
      showError(msg);
    }
  }

  const titleLen = publishTitle.length;
  const resultEntries = Object.entries(publishResults);
  const publishEditingLocked = publishSkip;
  const publishSubmitDisabled = publishSkip || publishGenerating || publishValidating || publishEnvironmentLoading || (!autoPublishBlocked && selectedAccountIds.length === 0);
  const topControls = useMemo(() => (
    <div className="flex min-w-0 items-center gap-2">
      <button
        type="button"
        disabled={publishGenerating || publishValidating}
        onClick={() => setPublishSkip(v => !v)}
        className={`flex h-9 items-center gap-2 rounded-lg border px-3 text-[12px] font-bold transition disabled:cursor-not-allowed disabled:opacity-60 ${publishSkip ? 'border-violet-200 bg-violet-50 text-violet-700' : 'border-slate-200 bg-white text-slate-600 hover:border-violet-200'}`}
      >
        <span className={`flex h-5 w-9 items-center rounded-full p-0.5 transition ${publishSkip ? 'justify-end bg-violet-500' : 'justify-start bg-slate-300'}`}>
          <span className="h-4 w-4 rounded-full bg-white shadow-sm" />
        </span>
        跳过视频发布
      </button>
    </div>
  ), [publishGenerating, publishSkip, publishValidating]);

  useEffect(() => {
    onTopControlsChange?.(topControls);
    return () => onTopControlsChange?.(null);
  }, [onTopControlsChange, topControls]);

  return (
    <div className="flex min-h-0 flex-1 flex-col overflow-hidden">
      <input ref={customVideoInputRef} type="file" accept="video/*" className="hidden" onChange={e => { const f = e.target.files?.[0]; if (f) void handleUploadCustomVideo(f); e.target.value = ''; }} />

      <div className={`flex min-h-0 flex-1 gap-4 bg-slate-50/35 px-5 py-5 transition ${publishEditingLocked ? 'pointer-events-none opacity-50' : ''}`}>
        {/* 左：待发布预览 + 视频源 */}
        <div className="flex w-[300px] shrink-0 flex-col overflow-hidden rounded-2xl border border-slate-200 bg-zinc-950 p-4">
          <div className="flex min-h-0 flex-1 items-center justify-center">
            <div className="relative flex aspect-[9/16] h-full max-h-[360px] items-center justify-center overflow-hidden rounded-2xl bg-gradient-to-b from-violet-300/15 to-zinc-800 shadow-2xl ring-1 ring-white/10">
              {sourcePreviewUrl ? (
                <video key={sourcePreviewUrl} controls src={sourcePreviewUrl} preload="metadata" className="h-full w-full object-contain" />
              ) : (
                <div className="flex flex-col items-center gap-2 px-4 text-center text-white/50">
                  <Paperclip size={24} />
                  <div className="text-sm font-bold text-white/80">暂无可发布视频</div>
                  <div className="text-[11px] leading-5 text-white/45">
                    {videoSourceMode === 'custom_upload'
                      ? '请点击下方按钮上传自定义发布视频。'
                      : missingUpstreamStep === 2
                        ? '请先完成第 2 步配音与第 3 步口播生成。'
                        : '请先完成第 3 步数字人口播视频生成。'}
                  </div>
                  {videoSourceMode === 'workflow_result' ? (
                    <button
                      type="button"
                      onClick={() => {
                        void flushActiveDraft().catch(() => undefined).finally(() => setCurrentStep(missingUpstreamStep));
                      }}
                      className="mt-1 inline-flex h-8 items-center gap-1.5 rounded-xl border border-violet-400/35 bg-violet-500/20 px-3.5 text-[11px] font-bold text-violet-100 transition hover:border-violet-300/60 hover:bg-violet-500/35"
                    >
                      {missingUpstreamStep === 2 ? '去第 2 步生成配音' : '去第 3 步生成口播'}
                    </button>
                  ) : null}
                </div>
              )}
            </div>
          </div>
          <div className="mt-3 shrink-0">
            <div className="mb-1.5 flex items-center justify-between text-[11px] font-bold text-white/45">
              <span>发布视频源</span>
              {sourcePreviewUrl ? (
                <a
                  href={sourcePreviewUrl}
                  download
                  className="inline-flex items-center gap-1 rounded-md border border-white/15 bg-white/10 px-2 py-0.5 text-[11px] font-bold text-white/85 transition hover:border-violet-300/50 hover:bg-violet-500/25 hover:text-white"
                >
                  <Download size={11} />
                  下载成片
                </a>
              ) : null}
            </div>
            <div className="inline-flex w-full items-center gap-1 rounded-lg bg-white/10 p-1 text-[11px] font-bold">
              <button onClick={() => setVideoSourceMode('workflow_result')} className={`flex-1 rounded-md px-2 py-1.5 ${videoSourceMode === 'workflow_result' ? 'bg-white text-violet-700' : 'text-white/60'}`}>工作流成片</button>
              <button onClick={() => setVideoSourceMode('custom_upload')} className={`flex-1 rounded-md px-2 py-1.5 ${videoSourceMode === 'custom_upload' ? 'bg-white text-violet-700' : 'text-white/60'}`}>上传自定义</button>
            </div>
            {videoSourceMode === 'custom_upload' ? (
              <button onClick={() => customVideoInputRef.current?.click()} disabled={customVideoUploading} className="mt-2 flex h-9 w-full items-center justify-center gap-1.5 rounded-lg border border-dashed border-white/20 text-[11px] font-bold text-white/70 transition hover:border-violet-300/40">
                {customVideoUploading ? <Loader2 size={12} className="animate-spin" /> : <Upload size={12} />}{customVideoName || '上传自定义视频'}
              </button>
            ) : null}
          </div>
        </div>

        {/* 中：发布内容 + 设置 */}
        <div className="flex min-w-0 flex-1 flex-col overflow-hidden rounded-2xl border border-slate-200 bg-white">
          <div className="custom-scrollbar min-h-0 flex-1 overflow-y-auto px-5 py-4 space-y-4">
            {autoPublishBlocked && !publishSkip && (
              <div className="rounded-xl border border-amber-200 bg-amber-50/80 px-3.5 py-3 text-[12px] leading-5 text-amber-800">
                <div className="flex items-center gap-2 font-bold">
                  <i className="fa-solid fa-circle-info text-amber-500" />
                  网页版暂不支持自动发布
                </div>
                <div className="mt-1 text-[11px] font-medium text-amber-700/90">
                  {autoPublishDisabledMessage}
                </div>
                <div className="mt-2.5 flex flex-wrap gap-2">
                  {sourcePreviewUrl ? (
                    <a
                      href={sourcePreviewUrl}
                      download
                      className="inline-flex h-8 items-center gap-1.5 rounded-lg bg-amber-600 px-3 text-[11px] font-bold text-white transition hover:bg-amber-700"
                    >
                      <Download size={12} />
                      下载当前成片（手动发布）
                    </a>
                  ) : null}
                  <a
                    href={desktopInstallerDownloadUrl}
                    className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-amber-300 bg-white px-3 text-[11px] font-bold text-amber-800 transition hover:border-amber-400 hover:bg-amber-100"
                  >
                    <Download size={12} />
                    下载 Windows 版
                  </a>
                  {macDesktopInstallerDownloadUrl ? (
                    <a
                      href={macDesktopInstallerDownloadUrl}
                      className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-amber-300 bg-white px-3 text-[11px] font-bold text-amber-800 transition hover:border-amber-400 hover:bg-amber-100"
                    >
                      <Download size={12} />
                      下载 macOS 版
                    </a>
                  ) : null}
                </div>
                {macDesktopInstallerDownloadUrl ? (
                  <div className="mt-2 text-[10px] font-medium text-amber-700/80">
                    macOS 版当前为未签名 DMG，首次打开需在“隐私与安全性”中选择仍要打开。
                  </div>
                ) : null}
              </div>
            )}
            {desktopAutoPublishMode && (
              <div className="rounded-xl border border-emerald-200 bg-emerald-50/80 px-3.5 py-3 text-[12px] leading-5 text-emerald-800">
                <div className="flex items-center gap-2 font-bold">
                  <i className="fa-solid fa-desktop text-emerald-500" />
                  本机自动发布已启用
                </div>
                <div className="mt-1 text-[11px] font-medium text-emerald-700/90">
                  生成与数据仍在服务器处理，发布动作会在当前电脑本机浏览器中执行。
                </div>
              </div>
            )}
            <div>
              <div className="mb-2.5 text-[13px] font-bold text-slate-700"><i className="fa-solid fa-pen-nib text-violet-500 text-xs mr-1.5" />发布内容</div>
              <div className="relative">
                <textarea value={publishTitle} maxLength={TITLE_MAX} onChange={e => setPublishTitle(e.target.value)} placeholder="请输入视频标题，一个好的标题能提升曝光…" className="h-16 w-full resize-none rounded-lg border border-slate-200 bg-white px-3 py-2 text-[13px] font-bold text-slate-700 outline-none focus:border-violet-300" />
                <span className={`absolute bottom-2 right-2 text-[10px] font-bold ${titleLen > 80 ? 'text-amber-500' : 'text-slate-400'}`}>{titleLen}/{TITLE_MAX}</span>
              </div>
              <div className="mt-2.5">
                <div className="flex flex-wrap gap-1.5">
                  {publishTags.map(tag => (
                    <span key={tag} className="inline-flex items-center gap-1 rounded-full bg-violet-100 px-2.5 py-1 text-[11px] font-bold text-violet-700">{tag}<button onClick={() => removeTag(tag)}><X size={9} className="opacity-60" /></button></span>
                  ))}
                  <span className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-2.5 py-1 text-[11px] font-bold text-slate-400">
                    <input value={publishTagInput} onChange={e => setPublishTagInput(e.target.value)} onKeyDown={e => { if (e.key === 'Enter') { e.preventDefault(); addTag(); } }} placeholder="输入话题，回车添加" className="w-28 bg-transparent outline-none" />
                  </span>
                </div>
                <div className="mt-1.5 text-[10px] text-slate-400">建议 3–5 个热门话题，有助于被更多用户发现</div>
              </div>
            </div>
            <div className={`border-t border-slate-100 pt-3.5 ${autoPublishBlocked ? 'opacity-60' : ''}`}>
              <div className="mb-2.5 flex items-center gap-2 text-[13px] font-bold text-slate-700">
                <span><i className="fa-solid fa-sliders text-violet-500 text-xs mr-1.5" />发布设置</span>
                {autoPublishBlocked ? (
                  <span className="rounded bg-amber-50 px-2 py-0.5 text-[10px] font-bold text-amber-700">
                    使用桌面版自动发布时生效
                  </span>
                ) : null}
              </div>
              <div className="text-[11px] font-bold text-slate-500 mb-1.5">发布时间</div>
              <div className="inline-flex w-full items-center gap-1 rounded-lg bg-slate-100 p-1 text-[12px] font-bold">
                <button disabled={autoPublishBlocked} onClick={() => setPublishMode('now')} className={`flex flex-1 items-center justify-center gap-1.5 rounded-md px-2 py-1.5 disabled:cursor-not-allowed ${publishMode === 'now' ? 'bg-white text-violet-700 shadow-sm' : 'text-slate-500'}`}><Zap size={11} />立即发布</button>
                <button disabled={autoPublishBlocked} onClick={() => setPublishMode('scheduled')} className={`flex flex-1 items-center justify-center gap-1.5 rounded-md px-2 py-1.5 disabled:cursor-not-allowed ${publishMode === 'scheduled' ? 'bg-white text-violet-700 shadow-sm' : 'text-slate-500'}`}><Clock size={11} />定时发布</button>
              </div>
              {publishMode === 'scheduled' && (
                <div className="mt-2.5">
                  <input disabled={autoPublishBlocked} type="datetime-local" min={minScheduleTime} value={publishScheduledTime} onChange={e => setPublishScheduledTime(normalizeDateTimeLocalValue(e.target.value))} className="h-10 w-full rounded-lg border border-slate-200 bg-white px-3 text-[13px] font-bold text-slate-700 outline-none focus:border-violet-300 disabled:cursor-not-allowed" />
                  <div className="mt-1.5 flex items-center gap-1.5 rounded-lg bg-violet-50/60 px-3 py-2 text-[11px] leading-4 text-slate-500"><i className="fa-solid fa-circle-info text-violet-400" />定时发布至少需提前 10 分钟；到点后系统自动推送。</div>
                </div>
              )}
              <div className="mt-3 flex items-start justify-between rounded-lg border border-slate-200 px-3 py-2.5">
                <div><div className="text-[12px] font-bold text-slate-700">AI 内容声明</div><div className="mt-0.5 text-[10px] text-slate-400">在支持的平台标注「AI 合成内容」</div></div>
                <button disabled={autoPublishBlocked} onClick={() => setPublishAiDeclarationEnabled(v => !v)} className={`flex h-5 w-9 items-center rounded-full p-0.5 transition disabled:cursor-not-allowed ${publishAiDeclarationEnabled ? 'bg-violet-500 justify-end' : 'bg-slate-300 justify-start'}`}><span className="h-4 w-4 rounded-full bg-white" /></button>
              </div>
            </div>
            {/* 发布结果 */}
            {resultEntries.length > 0 && (
              <div className="border-t border-slate-100 pt-3.5">
                <div className="mb-2.5 flex items-center justify-between"><span className="text-[13px] font-bold text-slate-700"><i className="fa-solid fa-circle-check text-emerald-500 text-xs mr-1.5" />发布结果</span><span className="text-[11px] font-bold text-emerald-600">成功 {successCount} / {totalCount}</span></div>
                <div className="space-y-1.5">
                  {resultEntries.map(([account, result]) => {
                    const ok = /成功|success|已发布|completed/i.test(String(result.status));
                    return (
                      <div key={account} className={`flex items-center gap-3 rounded-lg border px-3 py-2 ${ok ? 'border-emerald-200 bg-emerald-50/60' : 'border-rose-200 bg-rose-50/60'}`}>
                        <span className="flex h-7 w-7 items-center justify-center rounded-full bg-white text-violet-500 text-[11px]"><i className={platformIcon(result.platform)} /></span>
                        <span className="min-w-0 flex-1"><span className="block text-[12px] font-bold text-slate-700">{account} · {result.platform}</span><span className={`block text-[10px] ${ok ? 'text-slate-400' : 'text-rose-500'}`}>{result.message || (ok ? '已发布' : '失败')}</span></span>
                        <span className={`flex items-center gap-1 text-[11px] font-bold ${ok ? 'text-emerald-600' : 'text-rose-600'}`}>{ok ? <CircleCheck size={12} /> : <CircleX size={12} />}{ok ? '成功' : '失败'}</span>
                      </div>
                    );
                  })}
                </div>
              </div>
            )}
          </div>
        </div>

        {/* 右：平台与账号 */}
        <div className="flex w-[340px] shrink-0 flex-col overflow-hidden rounded-2xl border border-slate-200 bg-white">
          <div className="shrink-0 flex items-center justify-between border-b border-slate-100 px-4 py-2.5">
            <span className="flex items-center gap-2 text-[13px] font-bold text-slate-700"><i className="fa-solid fa-tower-broadcast text-violet-500 text-xs" />发布平台与账号</span>
            <span className="text-[10px] font-bold text-violet-600">已选 {selectedAccountIds.length}</span>
          </div>
          <div className="custom-scrollbar min-h-0 flex-1 overflow-y-auto px-4 py-3 space-y-2">
            {publishDataLoading ? (
              <div className="flex items-center justify-center gap-2 py-8 text-[12px] font-bold text-slate-400"><Loader2 size={14} className="animate-spin text-violet-400" />加载平台账号…</div>
            ) : publishPlatforms.map(platform => {
              const accounts = accountsByPlatform[platform.name] || [];
              const platformSelected = selectedPlatforms.has(platform.name);
              const selCount = (selectedAccounts[platform.name] || []).length;
              return (
                <div key={platform.key} className={`rounded-xl border transition ${platformSelected ? 'border-violet-300 bg-violet-50/60 shadow-sm' : 'border-slate-200 bg-white'}`}>
                  <div className="flex w-full items-center gap-3 px-3 py-2.5 text-left">
                    <button type="button" disabled={!accounts.length} onClick={() => togglePlatform(platform.name)} className="flex min-w-0 flex-1 items-center gap-3 text-left disabled:cursor-default">
                      <span className={`flex h-9 w-9 shrink-0 items-center justify-center rounded-lg ${platformSelected ? 'bg-violet-500 text-white' : 'bg-slate-100 text-slate-500'}`}><i className={`${platformIcon(platform.name)} text-[14px]`} /></span>
                      <span className="min-w-0 flex-1"><span className={`block truncate text-[13px] font-bold ${platformSelected ? 'text-slate-900' : 'text-slate-800'}`}>{platform.name}</span><span className={`block truncate text-[10px] font-medium ${accounts.length ? (platformSelected ? 'text-violet-500' : 'text-slate-400') : 'text-amber-500'}`}>{accounts.length ? (selCount ? `已选 ${selCount} 个账号` : `${accounts.length} 个可用账号`) : '暂无绑定账号'}</span></span>
                      {accounts.length > 0 && (
                        <span className={`flex h-[18px] w-[18px] shrink-0 items-center justify-center rounded-md border-2 ${platformSelected ? 'border-violet-500 bg-violet-500 text-white' : 'border-slate-300'}`}>{platformSelected && <Check size={10} />}</span>
                      )}
                    </button>
                    {!accounts.length && (
                      <button type="button" onClick={() => openAccountBinding(platform.name)} className="shrink-0 text-[10px] font-bold text-violet-600 hover:underline">去绑定</button>
                    )}
                  </div>
                  {platformSelected && accounts.length > 0 && (
                    <div className="border-t border-violet-100 px-3 py-2 space-y-1.5">
                      {accounts.map(account => {
                        const checked = (selectedAccounts[platform.name] || []).includes(account.id);
                        const invalid = !/valid|正常|有效/i.test(String(account.status));
                        return (
                          <button key={account.id} disabled={invalid} onClick={() => toggleAccount(platform.name, account.id)} className={`flex w-full items-center gap-2.5 rounded-lg px-2.5 py-1.5 text-left transition disabled:cursor-not-allowed disabled:opacity-50 ${checked ? 'bg-violet-100/70' : 'hover:bg-slate-50'}`}>
                            <span className="flex h-6 w-6 items-center justify-center rounded-full bg-white text-violet-500 text-[10px]"><i className="fa-solid fa-user" /></span>
                            <span className="flex-1 text-[12px] font-bold text-slate-700">{account.account_name}</span>
                            {invalid ? <span className="flex h-4 items-center rounded bg-rose-100 px-1.5 text-[9px] font-bold text-rose-600">失效</span> : <span className="flex h-4 items-center rounded bg-emerald-100 px-1.5 text-[9px] font-bold text-emerald-700">有效</span>}
                            <span className={`flex h-[18px] w-[18px] items-center justify-center rounded-md border-2 ${checked ? 'border-violet-500 bg-violet-500 text-white' : 'border-slate-300'}`}>{checked && <Check size={10} />}</span>
                          </button>
                        );
                      })}
                    </div>
                  )}
                  {platform.name === '小红书' && (
                    <div className="border-t border-amber-100 bg-amber-50/70 px-3 py-2 text-[10px] font-bold leading-4 text-amber-700">
                      慎用，小红书会检测自动发布
                    </div>
                  )}
                </div>
              );
            })}
          </div>
          {selectedAccountIds.length > 0 && (
            <div className="shrink-0 border-t border-slate-100 px-4 py-2.5">
              <div className="mb-1.5 text-[10px] font-bold text-slate-400">将发布到</div>
              <div className="flex flex-wrap gap-1.5">
                {Object.entries(selectedAccounts).flatMap(([platform, ids]) => ids.map(id => {
                  const acc = publishAccounts.find(a => a.id === id);
                  return <span key={id} className="inline-flex items-center gap-1 rounded-full bg-emerald-50 border border-emerald-200 px-2 py-0.5 text-[10px] font-bold text-emerald-700"><i className={platformIcon(platform)} />{acc?.account_name || id}</span>;
                }))}
              </div>
            </div>
          )}
        </div>
      </div>

      {/* 底栏 */}
      <div className="shrink-0 border-t border-slate-200/70 px-7 py-3.5 flex items-center gap-4 bg-white">
        <i className="fa-solid fa-paper-plane text-violet-400 text-base" />
        <span className="text-sm font-bold text-slate-500">
          {publishSkip
            ? '已跳过视频发布'
            : publishEnvironmentLoading
              ? '正在检测当前环境是否支持自动发布'
              : autoPublishBlocked
                ? '下载 PC 桌面版，即可继续使用自动发布'
                : <>将通过{autoPublishModeLabel}发布到 <span className="text-violet-600">{selectedAccountIds.length}</span> 个账号 · {publishMode === 'scheduled' ? '定时' : '立即'}</>}
        </span>
        <div className="flex-1" />
        {publishError && <span className="text-[11px] font-bold text-rose-500">{publishError}</span>}
        {autoPublishBlocked && !publishSkip ? (
          <div className="flex items-center gap-2">
            <a
              href={desktopInstallerDownloadUrl}
              className="flex h-11 items-center gap-2 rounded-xl border border-amber-200 bg-amber-50 px-5 text-[14px] font-bold text-amber-700 transition hover:bg-amber-100"
            >
              <Download size={14} />
              Windows 版
            </a>
            {macDesktopInstallerDownloadUrl ? (
              <a
                href={macDesktopInstallerDownloadUrl}
                className="flex h-11 items-center gap-2 rounded-xl border border-amber-200 bg-white px-5 text-[14px] font-bold text-amber-700 transition hover:bg-amber-50"
              >
                <Download size={14} />
                macOS 版
              </a>
            ) : null}
          </div>
        ) : (
          <button disabled={publishSubmitDisabled} onClick={() => void handlePublish()} className={`flex h-11 items-center gap-2 rounded-xl px-7 text-[14px] font-bold transition ${publishSubmitDisabled ? 'bg-slate-100 text-slate-400 cursor-not-allowed' : 'bg-gradient-to-r from-violet-500 to-purple-500 text-white shadow-[0_10px_24px_rgba(139,92,246,0.30)] hover:-translate-y-0.5'}`}>
            {publishGenerating || publishValidating || publishEnvironmentLoading ? <Loader2 size={14} className="animate-spin" /> : publishCompleted ? <RotateCw size={14} /> : <i className="fa-solid fa-paper-plane text-xs" />}
            {publishEnvironmentLoading ? '检测发布环境…' : publishValidating ? '校验账号…' : publishGenerating ? (publishMode === 'scheduled' ? '创建中…' : '发布中…') : publishCompleted ? '重新发布' : desktopAutoPublishMode ? '本机自动发布' : (publishMode === 'scheduled' ? '创建定时发布' : '立即发布')}
          </button>
        )}
      </div>
      <UploadProgressModal
        open={Boolean(customVideoUploadProgress)}
        progress={customVideoUploadProgress}
        title="正在上传发布视频"
        description="视频正在传输到服务器，请保持页面打开。"
        processingTitle="正在保存发布视频"
        processingDescription="上传完成，后端正在保存视频文件。"
      />
    </div>
  );
}
