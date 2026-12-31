import { useCallback, useEffect, useRef } from 'react';
import { getProject, updateProjectStep } from '../../../../../api/project';
import { resolveFinalText, useCreation, type Step1State, type ExtractMode, type ExtractModeDraft, type FinalCopySource, type TopicState } from '../../../CreationContext';

const STEP_KEY = 'step1_copywriting';
const SAVE_DEBOUNCE_MS = 1200;

/** 把 Step1State 平铺成后端 step1_copywriting 字段（与 frontend-a 字段命名对齐） */
export function serializeStep1(step1: Step1State, completed = false): Record<string, unknown> {
  const resolved = resolveFinalText(step1);
  const activeDraftMode = step1.extractMode === 'custom' || step1.extractMode === 'topic' ? 'link' : step1.extractMode;
  const activeDraft = step1.drafts[activeDraftMode];
  const sourceText = step1.extractMode === 'custom'
    ? step1.customText
    : step1.extractMode === 'topic'
      ? step1.topic.generatedCopy
      : activeDraft.originalText;
  const hasOriginal = Boolean(sourceText.trim());
  const hasRewrite = step1.extractMode === 'custom'
    ? Boolean((step1.customRewriteText || step1.customText).trim())
    : step1.extractMode === 'topic'
      ? Boolean(step1.topic.generatedCopy.trim())
      : Boolean(activeDraft.rewriteText.trim());
  const isComplete = completed || hasRewrite;

  return {
    status: isComplete ? 'completed' : hasOriginal ? 'draft' : 'pending',
    method: step1.extractMode,
    link_url: step1.linkUrl,
    video_file_name: step1.videoFileName,
    audio_file_name: step1.audioFileName,
    custom_text: step1.customText,
    custom_rewrite_text: step1.customRewriteText,
    custom_rewrite_status: step1.customRewriteStatus,
    custom_rewrite_error: step1.customRewriteError,
    custom_rewrite_task_id: step1.customRewriteTaskId,
    selected_rewrite_template_name: step1.selectedRewriteTemplateName,
    final_copy_source: resolved.source,
    final_copy_text: resolved.text,
    generated_title: step1.generatedTitle,
    generated_topics: step1.generatedTopics,
    title_source_text: step1.titleSourceText,
    title_task_id: step1.titleTaskId || '',
    last_checked_final_copy_text: step1.lastCheckedFinalCopyText,
    last_translated_final_copy_text: step1.lastTranslatedFinalCopyText,
    topic_benchmark_library_id: step1.topic.benchmarkLibraryId,
    topic_style_template_id: step1.topic.styleTemplateId,
    topic_ideas: step1.topic.ideas,
    selected_topic_idea: step1.topic.selectedIdea,
    topic_generated_copy: step1.topic.generatedCopy,
    topic_ideas_task_id: step1.topic.ideasTaskId,
    topic_copy_task_id: step1.topic.copyTaskId,
    topic_ideas_generation_token: step1.topic.ideasGenerationToken || '',
    topic_copy_generation_token: step1.topic.copyGenerationToken || '',
    extract_task_id: activeDraft.extractTaskId,
    rewrite_task_id: activeDraft.rewriteTaskId,
    topic: {
      method: step1.topic.method,
      inputTheme: step1.topic.inputTheme,
      benchmarkLibraryId: step1.topic.benchmarkLibraryId,
      styleTemplateId: step1.topic.styleTemplateId,
      ideas: step1.topic.ideas,
      selectedIdea: step1.topic.selectedIdea,
      generatedCopy: step1.topic.generatedCopy,
      ideasStatus: step1.topic.ideasStatus,
      copyStatus: step1.topic.copyStatus,
      ideasError: step1.topic.ideasError,
      copyError: step1.topic.copyError,
      ideasTaskId: step1.topic.ideasTaskId,
      copyTaskId: step1.topic.copyTaskId,
      ideasGenerationToken: step1.topic.ideasGenerationToken || '',
      copyGenerationToken: step1.topic.copyGenerationToken || '',
    },
    mode_drafts: step1.drafts,
    original_text: sourceText,
    rewrite_text: step1.extractMode === 'custom' || step1.extractMode === 'topic' ? '' : activeDraft.rewriteText,
    platform: step1.extractMode === 'custom' || step1.extractMode === 'topic' ? '' : activeDraft.platform,
    extract_status: step1.extractMode === 'custom' || step1.extractMode === 'topic' ? 'skipped' : activeDraft.extractStatus,
    rewrite_status: step1.extractMode === 'custom' || step1.extractMode === 'topic' ? 'skipped' : activeDraft.rewriteStatus,
    completed: isComplete,
  };
}

function isExtractMode(v: unknown): v is ExtractMode {
  return v === 'link' || v === 'video' || v === 'audio' || v === 'custom' || v === 'topic';
}

function isDraftLike(v: unknown): v is Partial<ExtractModeDraft> {
  return typeof v === 'object' && v !== null;
}

function isFinalCopySource(v: unknown): v is FinalCopySource {
  return v === 'link_original' || v === 'link_rewrite'
    || v === 'video_original' || v === 'video_rewrite'
    || v === 'audio_original' || v === 'audio_rewrite'
    || v === 'custom' || v === 'custom_rewrite' || v === 'topic';
}

/** 从后端 step 数据恢复出 Step1State patch（容错处理） */
export function deserializeStep1(step: Record<string, unknown>): Partial<Step1State> {
  const patch: Partial<Step1State> = {};
  if (isExtractMode(step.method)) patch.extractMode = step.method;
  if (typeof step.link_url === 'string') patch.linkUrl = step.link_url;
  if (typeof step.video_file_name === 'string') patch.videoFileName = step.video_file_name;
  if (typeof step.audio_file_name === 'string') patch.audioFileName = step.audio_file_name;
  if (typeof step.custom_text === 'string') patch.customText = step.custom_text;
  if (typeof step.custom_rewrite_text === 'string') patch.customRewriteText = step.custom_rewrite_text;
  if (typeof step.custom_rewrite_status === 'string') patch.customRewriteStatus = step.custom_rewrite_status as any;
  if (typeof step.custom_rewrite_error === 'string') patch.customRewriteError = step.custom_rewrite_error;
  if (typeof step.custom_rewrite_task_id === 'string') patch.customRewriteTaskId = step.custom_rewrite_task_id;
  if (typeof step.selected_rewrite_template_name === 'string') patch.selectedRewriteTemplateName = step.selected_rewrite_template_name;
  if (isFinalCopySource(step.final_copy_source)) patch.finalCopySource = step.final_copy_source;
  if (typeof step.generated_title === 'string') patch.generatedTitle = step.generated_title;
  if (Array.isArray(step.generated_topics)) patch.generatedTopics = step.generated_topics.filter((t: unknown): t is string => typeof t === 'string');
  if (typeof step.title_source_text === 'string') patch.titleSourceText = step.title_source_text;
  if (typeof step.title_task_id === 'string' && step.title_task_id) patch.titleTaskId = step.title_task_id;
  if (typeof step.last_checked_final_copy_text === 'string') patch.lastCheckedFinalCopyText = step.last_checked_final_copy_text;
  if (typeof step.last_translated_final_copy_text === 'string') patch.lastTranslatedFinalCopyText = step.last_translated_final_copy_text;
  patch.topic = pickTopic(step.topic, step);
  if (isDraftLike(step.mode_drafts)) {
    const md = step.mode_drafts as Record<string, unknown>;
    const draftsPatch: Step1State['drafts'] = {
      link: pickDraft(md.link),
      video: pickDraft(md.video),
      audio: pickDraft(md.audio),
    };
    patch.drafts = draftsPatch;
  } else if (patch.extractMode === 'link' || patch.extractMode === 'video' || patch.extractMode === 'audio') {
    patch.drafts = {
      link: pickDraft(patch.extractMode === 'link' ? step : undefined),
      video: pickDraft(patch.extractMode === 'video' ? step : undefined),
      audio: pickDraft(patch.extractMode === 'audio' ? step : undefined),
    };
  }
  return patch;
}

function pickTopic(d: unknown, flat?: Record<string, unknown>): TopicState {
  const base: TopicState = {
    method: 'input', inputTheme: '', benchmarkLibraryId: '', styleTemplateId: '',
    ideas: [], selectedIdea: '', generatedCopy: '',
    ideasStatus: 'idle', copyStatus: 'idle', ideasError: '', copyError: '',
    ideasTaskId: null, copyTaskId: null,
    ideasGenerationToken: '', copyGenerationToken: '',
  };
  const o = isDraftLike(d) ? d as Record<string, unknown> : {};
  const flatObj = flat ?? {};
  return {
    ...base,
    method: o.method === 'library' ? 'library' : 'input',
    inputTheme: typeof o.inputTheme === 'string' ? o.inputTheme : '',
    benchmarkLibraryId: typeof o.benchmarkLibraryId === 'string' ? o.benchmarkLibraryId : typeof flatObj.topic_benchmark_library_id === 'string' ? flatObj.topic_benchmark_library_id : '',
    styleTemplateId: typeof o.styleTemplateId === 'string' ? o.styleTemplateId : typeof flatObj.topic_style_template_id === 'string' ? flatObj.topic_style_template_id : '',
    ideas: Array.isArray(o.ideas)
      ? o.ideas.filter((x: unknown): x is string => typeof x === 'string')
      : Array.isArray(flatObj.topic_ideas) ? flatObj.topic_ideas.filter((x: unknown): x is string => typeof x === 'string') : [],
    selectedIdea: typeof o.selectedIdea === 'string' ? o.selectedIdea : typeof flatObj.selected_topic_idea === 'string' ? flatObj.selected_topic_idea : '',
    generatedCopy: typeof o.generatedCopy === 'string' ? o.generatedCopy : typeof flatObj.topic_generated_copy === 'string' ? flatObj.topic_generated_copy : '',
    ideasStatus: typeof o.ideasStatus === 'string' ? o.ideasStatus as any : base.ideasStatus,
    copyStatus: typeof o.copyStatus === 'string' ? o.copyStatus as any : base.copyStatus,
    ideasError: typeof o.ideasError === 'string' ? o.ideasError : base.ideasError,
    copyError: typeof o.copyError === 'string' ? o.copyError : base.copyError,
    ideasTaskId: firstNonEmptyString(o.ideasTaskId, flatObj.topic_ideas_task_id) || null,
    copyTaskId: firstNonEmptyString(o.copyTaskId, flatObj.topic_copy_task_id) || null,
    ideasGenerationToken: firstNonEmptyString(o.ideasGenerationToken, flatObj.topic_ideas_generation_token),
    copyGenerationToken: firstNonEmptyString(o.copyGenerationToken, flatObj.topic_copy_generation_token),
  };
}

function firstNonEmptyString(...values: unknown[]): string {
  for (const value of values) {
    if (typeof value === 'string' && value.trim()) return value.trim();
  }
  return '';
}

function pickDraft(d: unknown): ExtractModeDraft {
  const base: ExtractModeDraft = {
    originalText: '', rewriteText: '', platform: '',
    extractStatus: 'idle', rewriteStatus: 'idle',
    extractError: '', rewriteError: '',
    extractTaskId: null, rewriteTaskId: null,
  };
  if (!isDraftLike(d)) return base;
  const obj = d as Record<string, unknown>;
  return {
    ...base,
    originalText: typeof obj.originalText === 'string' ? obj.originalText : typeof obj.original_text === 'string' ? obj.original_text : base.originalText,
    rewriteText: typeof obj.rewriteText === 'string' ? obj.rewriteText : typeof obj.rewrite_text === 'string' ? obj.rewrite_text : base.rewriteText,
    platform: typeof obj.platform === 'string' ? obj.platform : base.platform,
    extractStatus: typeof obj.extractStatus === 'string' ? obj.extractStatus as any : typeof obj.extract_status === 'string' ? obj.extract_status as any : base.extractStatus,
    rewriteStatus: typeof obj.rewriteStatus === 'string' ? obj.rewriteStatus as any : typeof obj.rewrite_status === 'string' ? obj.rewrite_status as any : base.rewriteStatus,
    extractError: typeof obj.extractError === 'string' ? obj.extractError : base.extractError,
    rewriteError: typeof obj.rewriteError === 'string' ? obj.rewriteError : base.rewriteError,
    extractTaskId: typeof obj.extractTaskId === 'string' ? obj.extractTaskId : typeof obj.extract_task_id === 'string' ? obj.extract_task_id : base.extractTaskId,
    rewriteTaskId: typeof obj.rewriteTaskId === 'string' ? obj.rewriteTaskId : typeof obj.rewrite_task_id === 'string' ? obj.rewrite_task_id : base.rewriteTaskId,
  };
}

/** Step 1 的加载（首次）+ 自动节流保存。无 project 时全是 no-op。 */
export function useStep1Persistence() {
  const { projectName, step1, updateStep1, resetStep1, step1Dirty, markStep1Dirty, registerActiveDraftFlush } = useCreation();
  const restoringRef = useRef(false);

  const flushDraft = useCallback(async () => {
    if (!projectName) return;
    if (restoringRef.current) throw new Error('文案设置正在恢复，请稍后重试');
    await updateProjectStep(projectName, { step_key: STEP_KEY, updates: serializeStep1(step1) });
    markStep1Dirty(false);
  }, [markStep1Dirty, projectName, step1]);

  useEffect(() => {
    registerActiveDraftFlush(flushDraft);
    return () => registerActiveDraftFlush(null);
  }, [flushDraft, registerActiveDraftFlush]);

  // 加载：projectName 变化时一次性拉取并合并到 step1
  useEffect(() => {
    resetStep1();
    if (!projectName) return;
    let cancelled = false;
    restoringRef.current = true;
    getProject(projectName)
      .then(project => {
        if (cancelled) return;
        const step = project.steps?.[STEP_KEY];
        if (!step) {
          markStep1Dirty(false);
          return;
        }
        const patch = deserializeStep1(step as Record<string, unknown>);
        if (Object.keys(patch).length) {
          updateStep1(patch);
          // 恢复出来不算用户修改
          markStep1Dirty(false);
        }
      })
      .catch(() => { /* 加载失败：保持默认 step1，不打扰 */ })
      .finally(() => {
        if (!cancelled) restoringRef.current = false;
      });
    return () => { cancelled = true; };
  }, [projectName]); // eslint-disable-line react-hooks/exhaustive-deps

  // 保存：dirty 时 debounce 1.2s 后写后端
  useEffect(() => {
    if (!projectName) return;
    if (!step1Dirty) return;
    if (restoringRef.current) return;
    const handle = window.setTimeout(() => {
      void flushDraft()
        .catch(() => { /* 保存失败不打扰，留着 dirty，下次还会重试 */ });
    }, SAVE_DEBOUNCE_MS);
    return () => window.clearTimeout(handle);
  }, [flushDraft, projectName, step1Dirty]);
}
