import { createContext, useContext, useMemo, useRef, useState, useCallback, type ReactNode } from 'react';
import { workflowSteps, type WorkflowStep } from '../workflow/data';
import { WORKFLOW_STEP_DEFAULTS } from '../../config/workflowStepDefaults';

const STEP1_DEFAULTS = WORKFLOW_STEP_DEFAULTS.step1_copywriting;

export type ExtractMode = 'link' | 'video' | 'audio' | 'custom' | 'topic';

export type StepStatus = 'idle' | 'processing' | 'success' | 'error';

export type ExtractModeDraft = {
  originalText: string;
  rewriteText: string;
  platform: string;
  extractStatus: StepStatus;
  rewriteStatus: StepStatus;
  extractError: string;
  rewriteError: string;
  extractTaskId: string | null;
  rewriteTaskId: string | null;
};

export type FinalCopySource =
  | 'link_original' | 'link_rewrite'
  | 'video_original' | 'video_rewrite'
  | 'audio_original' | 'audio_rewrite'
  | 'custom' | 'custom_rewrite' | 'topic';

const EMPTY_DRAFT: ExtractModeDraft = {
  originalText: '',
  rewriteText: '',
  platform: '',
  extractStatus: 'idle',
  rewriteStatus: 'idle',
  extractError: '',
  rewriteError: '',
  extractTaskId: null,
  rewriteTaskId: null,
};

export type TopicMethod = 'input' | 'library';

export type TopicState = {
  method: TopicMethod;
  inputTheme: string;
  benchmarkLibraryId: string;
  styleTemplateId: string;
  ideas: string[];
  selectedIdea: string;
  generatedCopy: string;
  ideasStatus: StepStatus;
  copyStatus: StepStatus;
  ideasError: string;
  copyError: string;
  ideasTaskId: string | null;
  copyTaskId: string | null;
  ideasGenerationToken?: string;
  copyGenerationToken?: string;
};

const EMPTY_TOPIC: TopicState = {
  method: 'input',
  inputTheme: '',
  benchmarkLibraryId: '',
  styleTemplateId: '',
  ideas: [],
  selectedIdea: '',
  generatedCopy: '',
  ideasStatus: 'idle',
  copyStatus: 'idle',
  ideasError: '',
  copyError: '',
  ideasTaskId: null,
  copyTaskId: null,
  ideasGenerationToken: '',
  copyGenerationToken: '',
};

export type Step1State = {
  extractMode: ExtractMode;
  drafts: Record<'link' | 'video' | 'audio', ExtractModeDraft>;
  linkUrl: string;
  videoFileName: string;
  audioFileName: string;
  customText: string;
  customRewriteText: string;
  customRewriteStatus: StepStatus;
  customRewriteError: string;
  customRewriteTaskId: string | null;
  selectedRewriteTemplateName: string;
  finalCopySource: FinalCopySource;
  generatedTitle: string;
  generatedTopics: string[];
  titleSourceText: string;
  titleTaskId: string | null;
  lastCheckedFinalCopyText: string;
  lastTranslatedFinalCopyText: string;
  topic: TopicState;
};

export type ActiveDraftFlush = () => Promise<void>;

function createDefaultStep1(): Step1State {
  return {
    extractMode: 'link',
    drafts: { link: { ...EMPTY_DRAFT }, video: { ...EMPTY_DRAFT }, audio: { ...EMPTY_DRAFT } },
    linkUrl: '',
    videoFileName: '',
    audioFileName: '',
    customText: '',
    customRewriteText: '',
    customRewriteStatus: 'idle',
    customRewriteError: '',
    customRewriteTaskId: null,
    selectedRewriteTemplateName: STEP1_DEFAULTS.selected_rewrite_template_name,
    finalCopySource: 'link_original',
    generatedTitle: '',
    generatedTopics: [],
    titleSourceText: '',
    titleTaskId: null,
    lastCheckedFinalCopyText: '',
    lastTranslatedFinalCopyText: '',
    topic: { ...EMPTY_TOPIC },
  };
}

type CreationContextValue = {
  currentStep: number;
  setCurrentStep: (s: number) => void;
  goToNextStep: () => void;
  goToPrevStep: () => void;
  steps: WorkflowStep[];

  projectName: string | null;
  setProjectName: (name: string | null) => void;
  requestProjectCreation: () => void;
  projectCreationRequestId: number;

  step1: Step1State;
  updateStep1: (patch: Partial<Step1State>) => void;
  updateDraft: (mode: 'link' | 'video' | 'audio', patch: Partial<ExtractModeDraft>) => void;
  updateTopic: (patch: Partial<TopicState>) => void;
  resetDraft: (mode: 'link' | 'video' | 'audio') => void;
  resetStep1: () => void;

  step1Dirty: boolean;
  markStep1Dirty: (dirty: boolean) => void;
  registerActiveDraftFlush: (flush: ActiveDraftFlush | null) => void;
  flushActiveDraft: ActiveDraftFlush;
};

const CreationContext = createContext<CreationContextValue | null>(null);

type ProviderProps = {
  workflowStep: number;
  setWorkflowStep: (s: number) => void;
  projectName: string | null;
  setProjectName: (name: string | null) => void;
  children: ReactNode;
};

export function CreationProvider({ workflowStep, setWorkflowStep, projectName, setProjectName, children }: ProviderProps) {
  const [step1, setStep1] = useState<Step1State>(() => createDefaultStep1());
  const [step1Dirty, setStep1Dirty] = useState(false);
  const [projectCreationRequestId, setProjectCreationRequestId] = useState(0);
  const activeDraftFlushRef = useRef<ActiveDraftFlush | null>(null);

  const registerActiveDraftFlush = useCallback((flush: ActiveDraftFlush | null) => {
    activeDraftFlushRef.current = flush;
  }, []);

  const flushActiveDraft = useCallback(async () => {
    const flush = activeDraftFlushRef.current;
    if (flush) await flush();
  }, []);

  const requestProjectCreation = useCallback(() => {
    setProjectCreationRequestId(value => value + 1);
  }, []);

  const updateStep1 = useCallback((patch: Partial<Step1State>) => {
    setStep1(prev => ({ ...prev, ...patch }));
    setStep1Dirty(true);
  }, []);

  const updateDraft = useCallback((mode: 'link' | 'video' | 'audio', patch: Partial<ExtractModeDraft>) => {
    setStep1(prev => ({
      ...prev,
      drafts: { ...prev.drafts, [mode]: { ...prev.drafts[mode], ...patch } },
    }));
    setStep1Dirty(true);
  }, []);

  const resetDraft = useCallback((mode: 'link' | 'video' | 'audio') => {
    setStep1(prev => ({
      ...prev,
      drafts: { ...prev.drafts, [mode]: { ...EMPTY_DRAFT } },
    }));
    setStep1Dirty(true);
  }, []);

  const updateTopic = useCallback((patch: Partial<TopicState>) => {
    setStep1(prev => ({ ...prev, topic: { ...prev.topic, ...patch } }));
    setStep1Dirty(true);
  }, []);

  const resetStep1 = useCallback(() => {
    setStep1(createDefaultStep1());
    setStep1Dirty(false);
  }, []);

  const value = useMemo<CreationContextValue>(() => ({
    currentStep: workflowStep,
    setCurrentStep: setWorkflowStep,
    goToNextStep: () => setWorkflowStep(Math.min(8, workflowStep + 1)),
    goToPrevStep: () => setWorkflowStep(Math.max(1, workflowStep - 1)),
    steps: workflowSteps,
    projectName,
    setProjectName,
    requestProjectCreation,
    projectCreationRequestId,
    step1,
    updateStep1,
    updateDraft,
    updateTopic,
    resetDraft,
    resetStep1,
    step1Dirty,
    markStep1Dirty: setStep1Dirty,
    registerActiveDraftFlush,
    flushActiveDraft,
  }), [workflowStep, setWorkflowStep, projectName, setProjectName, requestProjectCreation, projectCreationRequestId, step1, updateStep1, updateDraft, updateTopic, resetDraft, resetStep1, step1Dirty, registerActiveDraftFlush, flushActiveDraft]);

  return <CreationContext.Provider value={value}>{children}</CreationContext.Provider>;
}

export function useCreation() {
  const ctx = useContext(CreationContext);
  if (!ctx) throw new Error('useCreation must be used within CreationProvider');
  return ctx;
}

function getFinalSourceText(state: Step1State, source: FinalCopySource): string {
  switch (source) {
    case 'link_original':
      return state.drafts.link.originalText;
    case 'link_rewrite':
      return state.drafts.link.rewriteText;
    case 'video_original':
      return state.drafts.video.originalText;
    case 'video_rewrite':
      return state.drafts.video.rewriteText;
    case 'audio_original':
      return state.drafts.audio.originalText;
    case 'audio_rewrite':
      return state.drafts.audio.rewriteText;
    case 'custom':
      return state.customText;
    case 'custom_rewrite':
      return state.customRewriteText;
    case 'topic':
      return state.topic.generatedCopy;
    default:
      return '';
  }
}

export function resolveSelectedFinalText(state: Step1State): { source: FinalCopySource; text: string } {
  return { source: state.finalCopySource, text: getFinalSourceText(state, state.finalCopySource) };
}

function hasFinalSourceText(state: Step1State, source: FinalCopySource): boolean {
  return getFinalSourceText(state, source).trim().length > 0;
}

export function inferFinalCopySource(state: Step1State, preferred: FinalCopySource = state.finalCopySource): FinalCopySource {
  if (hasFinalSourceText(state, preferred)) return preferred;

  if (state.extractMode === 'custom') {
    if (hasFinalSourceText(state, 'custom_rewrite')) return 'custom_rewrite';
    if (hasFinalSourceText(state, 'custom')) return 'custom';
  }

  if (state.extractMode === 'topic' && hasFinalSourceText(state, 'topic')) {
    return 'topic';
  }

  if (state.extractMode === 'link' || state.extractMode === 'video' || state.extractMode === 'audio') {
    const rewriteSource = `${state.extractMode}_rewrite` as FinalCopySource;
    const originalSource = `${state.extractMode}_original` as FinalCopySource;
    if (hasFinalSourceText(state, rewriteSource)) return rewriteSource;
    if (hasFinalSourceText(state, originalSource)) return originalSource;
  }

  const fallbackOrder: FinalCopySource[] = [
    'link_rewrite',
    'video_rewrite',
    'audio_rewrite',
    'custom_rewrite',
    'custom',
    'topic',
    'link_original',
    'video_original',
    'audio_original',
  ];

  return fallbackOrder.find(source => hasFinalSourceText(state, source)) ?? preferred;
}

/** Helper: 解析最终文案来源 → 实际文本 */
export function resolveFinalText(state: Step1State): { source: FinalCopySource; text: string } {
  const source = inferFinalCopySource(state);
  return { source, text: getFinalSourceText(state, source) };
}

export function enumerateFinalSources(state: Step1State): Array<{ source: FinalCopySource; text: string; label: string }> {
  return [
    { source: 'link_rewrite', text: state.drafts.link.rewriteText, label: '🔗 链接 · 仿写' },
    { source: 'link_original', text: state.drafts.link.originalText, label: '🔗 链接 · 原文' },
    { source: 'video_rewrite', text: state.drafts.video.rewriteText, label: '📹 视频 · 仿写' },
    { source: 'video_original', text: state.drafts.video.originalText, label: '📹 视频 · 原文' },
    { source: 'audio_rewrite', text: state.drafts.audio.rewriteText, label: '🎵 音频 · 仿写' },
    { source: 'audio_original', text: state.drafts.audio.originalText, label: '🎵 音频 · 原文' },
    { source: 'custom_rewrite', text: state.customRewriteText, label: '✏️ 自定义 · AI 仿写' },
    { source: 'custom', text: state.customText, label: '✏️ 自定义 · 原稿' },
    { source: 'topic', text: state.topic.generatedCopy, label: '💡 AI 选题' },
  ];
}
