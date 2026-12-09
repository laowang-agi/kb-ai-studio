import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { AlertTriangle, Check, ChevronDown, FolderOpen, Info, Languages, ListChecks, Loader2, MoreHorizontal, Plus, Search, Trash2, Wand2, X } from 'lucide-react';
import type { TTSEngine } from '../../api/tts';
import { PROJECT_STEP_UPDATED_EVENT, createProject, deleteProject, getProjects, updateProjectStep, validateProjectName, type ProjectState } from '../../api/project';
import { createWorkflowRun, preflightWorkflow, type WorkflowItem, type WorkflowPreflightIssue, type WorkflowRun } from '../../api/workflows';
import SidebarEngineStatus from '../backend/SidebarEngineStatus';
import ModalPortal from '../feedback/ModalPortal';
import { useToast } from '../feedback/ToastContext';
import BusyOverlay from '../feedback/BusyOverlay';
import TaskLogDrawer from '../tasks/TaskLogDrawer';
import { LogOutputButton } from '../tasks/LogOutputShortcut';
import { CreationProvider, resolveFinalText, useCreation, type ExtractMode } from './CreationContext';
import IslandProgress from './IslandProgress';
import { computeEffectiveCompletedSteps } from './stepChainValidity';
import Step1Copywriting from './steps/step1/Step1Copywriting';
import Step2Tts, { type Step2SaveState } from './steps/step2/Step2Tts';
import Step3Metahuman, { Step3ModeTabs, type Step3MetahumanMode, type Step3SaveState } from './steps/step3/Step3Metahuman';
import Step4SmartEdit, { type Step4PipMode, type Step4SaveState } from './steps/step4/Step4SmartEdit';
import Step5Subtitle, { type Step5SaveState } from './steps/step5/Step5Subtitle';
import Step6Bgm, { type Step6SaveState } from './steps/step6/Step6Bgm';
import Step7Cover, { type Step7SaveState } from './steps/step7/Step7Cover';
import Step8Publish, { type Step8SaveState } from './steps/step8/Step8Publish';
import ModeTabs from './steps/step1/ModeTabs';
import { serializeStep1 } from './steps/step1/hooks/useStep1Persistence';
import WorkflowQueueDrawer, { useWorkflowQueuePoll } from '../workflows/WorkflowQueueDrawer';
import WorkflowPreflightDialog from '../workflows/WorkflowPreflightDialog';
import { WORKFLOW_STEP_DEFAULTS } from '../../config/workflowStepDefaults';
import { enqueueCurrentProjectTask } from '../workflows/enqueueCurrentProject';
import { WorkflowEnqueueRequest } from '../workflows/workflowEnqueueRequest';
import { addReleaseReloadGuard } from '../updates/releaseUpdateState';
import {
  getEditableWorkflowProjects,
  isWorkflowManagedProject,
  resolveEditableProjectName,
  workflowQueueOpensResultProject,
  workflowQueueProjectTarget,
} from '../workflows/workflowProjectAccess';

type Props = {
  workflowStep: number;
  setWorkflowStep: (step: number) => void;
};

type BusyMessage = {
  title: string;
  detail: string;
  message?: string;
  nextMessage?: string;
  progress?: number | null;
  progressVisible?: boolean;
};

function parseRequestedStep(value: string | null): number | null {
  const parsed = Number.parseInt(value ?? '', 10);
  if (!Number.isFinite(parsed)) return null;
  return normalizeWorkflowStep(parsed);
}

function normalizeWorkflowStep(step: number): number {
  return Math.min(Math.max(step, 1), PROJECT_STEP_KEYS.length);
}

const PROJECT_STEP_KEYS = [
  'step1_copywriting',
  'step2_tts',
  'step3_metahuman',
  'step4_smart_edit',
  'step5_subtitle',
  'step6_bgm',
  'step7_cover',
  'step8_publish',
] as const;

export default function CreationShell({ workflowStep, setWorkflowStep }: Props) {
  const [searchParams, setSearchParams] = useSearchParams();
  const latestSearchRef = useRef(searchParams.toString());
  const [projectName, setProjectName] = useState<string | null>(() => searchParams.get('project')?.trim() || null);
  const [openQueueSignal, setOpenQueueSignal] = useState(0);
  const [openNewProjectSignal, setOpenNewProjectSignal] = useState(0);
  const didResolveInitialStepRef = useRef(false);

  useEffect(() => {
    latestSearchRef.current = searchParams.toString();
  }, [searchParams]);

  const updateSearchParams = useCallback((mutate: (params: URLSearchParams) => void) => {
    const nextParams = new URLSearchParams(latestSearchRef.current);
    mutate(nextParams);
    const nextSerialized = nextParams.toString();
    if (nextSerialized === latestSearchRef.current) return;
    latestSearchRef.current = nextSerialized;
    setSearchParams(nextParams, { replace: true });
  }, [setSearchParams]);

  const setWorkflowStepAndUrl = useCallback((step: number) => {
    const nextStep = normalizeWorkflowStep(step);
    setWorkflowStep(nextStep);
    updateSearchParams((params) => {
      params.set('step', String(nextStep));
    });
  }, [setWorkflowStep, updateSearchParams]);

  const setProjectNameAndUrl = useCallback((name: string | null) => {
    setProjectName(name);
    updateSearchParams((params) => {
      if (name) params.set('project', name);
      else params.delete('project');
    });
  }, [updateSearchParams]);

  useEffect(() => {
    const shouldOpenQueue = searchParams.get('queue') === 'open';
    const shouldOpenNew = searchParams.get('new') === '1';
    if (!shouldOpenQueue && !shouldOpenNew) return;
    if (shouldOpenQueue) setOpenQueueSignal((value) => value + 1);
    if (shouldOpenNew) setOpenNewProjectSignal((value) => value + 1);
    updateSearchParams((params) => {
      params.delete('queue');
      params.delete('new');
    });
  }, [searchParams, updateSearchParams]);

  useEffect(() => {
    const fromUrl = searchParams.get('project')?.trim() || null;
    if (fromUrl !== projectName) setProjectName(fromUrl);
  }, [searchParams]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    const requestedStep = parseRequestedStep(searchParams.get('step'));
    if (requestedStep) {
      didResolveInitialStepRef.current = true;
      if (workflowStep !== requestedStep) setWorkflowStep(requestedStep);
      return;
    }

    if (!didResolveInitialStepRef.current) {
      didResolveInitialStepRef.current = true;
      if (workflowStep !== 1) setWorkflowStep(1);
    }
  }, [searchParams]); // eslint-disable-line react-hooks/exhaustive-deps

  return (
    <CreationProvider
      workflowStep={workflowStep}
      setWorkflowStep={setWorkflowStepAndUrl}
      projectName={projectName}
      setProjectName={setProjectNameAndUrl}
    >
      <CreationBody openQueueSignal={openQueueSignal} openNewProjectSignal={openNewProjectSignal} />
    </CreationProvider>
  );
}

function CreationBody({
  openQueueSignal,
  openNewProjectSignal,
}: {
  openQueueSignal: number;
  openNewProjectSignal: number;
}) {
  const navigate = useNavigate();
  const { currentStep, setCurrentStep, steps, projectName, setProjectName, projectCreationRequestId, step1, updateStep1, step1Dirty, markStep1Dirty, flushActiveDraft } = useCreation();
  const { showError, showInfo, showSuccess } = useToast();
  const workflowQueue = useWorkflowQueuePoll();
  const [busy, setBusy] = useState(false);
  const [busyInfo, setBusyInfo] = useState<BusyMessage | null>(null);
  const [backendOutputOpen, setBackendOutputOpen] = useState(false);
  const [activeTaskId, setActiveTaskId] = useState<string | null>(null);
  const [projects, setProjects] = useState<ProjectState[]>([]);
  const [projectsLoading, setProjectsLoading] = useState(true);
  const [projectMenuOpen, setProjectMenuOpen] = useState(false);
  const [projectSearch, setProjectSearch] = useState('');
  const [projectActionMenu, setProjectActionMenu] = useState<string | null>(null);
  const [createDialogOpen, setCreateDialogOpen] = useState(false);
  const [newProjectName, setNewProjectName] = useState('');
  const [creatingProject, setCreatingProject] = useState(false);
  const [savingDraft, setSavingDraft] = useState(false);
  const [step2SaveState, setStep2SaveState] = useState<Step2SaveState>('idle');
  const [step2Engine, setStep2Engine] = useState<TTSEngine>(WORKFLOW_STEP_DEFAULTS.step2_tts.engine as TTSEngine);
  const [step3SaveState, setStep3SaveState] = useState<Step3SaveState>('idle');
  const [step3Mode, setStep3Mode] = useState<Step3MetahumanMode>(
    WORKFLOW_STEP_DEFAULTS.step3_metahuman.mode === 'multi' ? 'multi-camera' : 'single-camera',
  );
  const [step4SaveState, setStep4SaveState] = useState<Step4SaveState>('idle');
  const [step4Skip, setStep4Skip] = useState(WORKFLOW_STEP_DEFAULTS.step4_smart_edit.skip_smart_edit);
  const [step4PipMode, setStep4PipMode] = useState<Step4PipMode>(WORKFLOW_STEP_DEFAULTS.step4_smart_edit.pip_mode as Step4PipMode);
  const [step5SaveState, setStep5SaveState] = useState<Step5SaveState>('idle');
  const [step6SaveState, setStep6SaveState] = useState<Step6SaveState>('idle');
  const [step7SaveState, setStep7SaveState] = useState<Step7SaveState>('idle');
  const [step8SaveState, setStep8SaveState] = useState<Step8SaveState>('idle');
  const [step5TopControls, setStep5TopControls] = useState<ReactNode>(null);
  const [step6TopControls, setStep6TopControls] = useState<ReactNode>(null);
  const [step7TopControls, setStep7TopControls] = useState<ReactNode>(null);
  const [step8TopControls, setStep8TopControls] = useState<ReactNode>(null);
  const [deleteTarget, setDeleteTarget] = useState<string | null>(null);
  const [deletingProject, setDeletingProject] = useState(false);
  const [workflowQueueOpen, setWorkflowQueueOpen] = useState(false);
  const [addingWorkflowTask, setAddingWorkflowTask] = useState(false);
  const [preflightIssues, setPreflightIssues] = useState<WorkflowPreflightIssue[]>([]);
  const menuRef = useRef<HTMLDivElement | null>(null);
  const workflowEnqueueRequestRef = useRef<WorkflowEnqueueRequest | null>(null);
  const workflowEnqueueInFlightRef = useRef(false);
  if (!workflowEnqueueRequestRef.current) {
    workflowEnqueueRequestRef.current = new WorkflowEnqueueRequest();
  }

  const loadProjects = useCallback(async () => {
    setProjectsLoading(true);
    try {
      const nextProjects = await getProjects();
      setProjects(nextProjects);
      const currentProjectName = projectName?.trim() || '';
      const editableProjectName = resolveEditableProjectName(nextProjects, currentProjectName);
      if (editableProjectName) {
        if (editableProjectName !== currentProjectName) {
          setProjectName(editableProjectName);
        }
      } else if (projectName) {
        setProjectName(null);
        setProjectMenuOpen(false);
        setCreateDialogOpen(true);
      } else {
        setProjectMenuOpen(false);
        setCreateDialogOpen(true);
      }
    } catch (error) {
      setProjects([]);
      if (projectName) setProjectName(null);
      showError(error instanceof Error ? error.message : '加载项目列表失败');
    } finally {
      setProjectsLoading(false);
    }
  }, [projectName, setProjectName, showError]);

  useEffect(() => {
    void loadProjects();
  }, [loadProjects]);

  useEffect(() => {
    const handleProjectStepUpdated = (event: Event) => {
      const project = (event as CustomEvent<ProjectState>).detail;
      if (!project?.project_name) return;
      setProjects((currentProjects) => {
        const existingIndex = currentProjects.findIndex((item) => item.project_name === project.project_name);
        if (existingIndex === -1) return currentProjects;
        const nextProjects = [...currentProjects];
        nextProjects[existingIndex] = project;
        return nextProjects;
      });
    };

    window.addEventListener(PROJECT_STEP_UPDATED_EVENT, handleProjectStepUpdated);
    return () => window.removeEventListener(PROJECT_STEP_UPDATED_EVENT, handleProjectStepUpdated);
  }, []);

  useEffect(() => {
    if (projectCreationRequestId <= 0) return;
    setProjectMenuOpen(false);
    setCreateDialogOpen(true);
  }, [projectCreationRequestId]);

  useEffect(() => {
    if (openQueueSignal <= 0) return;
    setWorkflowQueueOpen(true);
  }, [openQueueSignal]);

  useEffect(() => {
    if (openNewProjectSignal <= 0) return;
    setProjectMenuOpen(false);
    setNewProjectName('');
    setCreateDialogOpen(true);
  }, [openNewProjectSignal]);

  useEffect(() => {
    window.scrollTo({ top: 0, behavior: 'auto' });
    document.querySelector('main')?.scrollTo({ top: 0, behavior: 'auto' });
  }, [currentStep]);

  useEffect(() => {
    if (!projectMenuOpen) return undefined;

    const handlePointerDown = (event: PointerEvent) => {
      if (!menuRef.current?.contains(event.target as Node)) {
        setProjectMenuOpen(false);
        setProjectActionMenu(null);
      }
    };

    window.addEventListener('pointerdown', handlePointerDown);
    return () => window.removeEventListener('pointerdown', handlePointerDown);
  }, [projectMenuOpen]);

  const handleSelectProject = async (name: string) => {
    if (name === projectName) {
      setProjectMenuOpen(false);
      setProjectActionMenu(null);
      return;
    }
    try {
      await flushActiveDraft();
      setProjectName(name);
      setProjectMenuOpen(false);
      setProjectActionMenu(null);
      showSuccess(`已切换到项目「${name}」`);
    } catch (error) {
      showError(error instanceof Error ? error.message : '当前设置保存失败，暂未切换项目');
    }
  };

  const handleCreateProject = async () => {
    const nextName = newProjectName.trim();
    if (!nextName || creatingProject) return;
    const nameError = validateProjectName(nextName);
    if (nameError) {
      showError(nameError);
      return;
    }

    setCreatingProject(true);
    try {
      if (projectName) await flushActiveDraft();
      await createProject({ name: nextName });
      if (!projectName && step1Dirty) {
        await updateProjectStep(nextName, {
          step_key: 'step1_copywriting',
          updates: serializeStep1(step1),
        });
        markStep1Dirty(false);
      }
      const nextProjects = await getProjects();
      setProjects(nextProjects);
      setProjectName(nextName);
      setCurrentStep(1);
      setProjectMenuOpen(false);
      setCreateDialogOpen(false);
      setNewProjectName('');
      showSuccess(`项目「${nextName}」已创建`);
    } catch (error) {
      showError(error instanceof Error ? error.message : '创建项目失败');
    } finally {
      setCreatingProject(false);
    }
  };

  const handleSaveDraft = async () => {
    if (!projectName) {
      showError('请先新建或选择项目');
      return;
    }
    if (savingDraft) return;

    setSavingDraft(true);
    try {
      await updateProjectStep(projectName, {
        step_key: 'step1_copywriting',
        updates: serializeStep1(step1),
      });
      markStep1Dirty(false);
      showSuccess('草稿已保存');
    } catch (error) {
      showError(error instanceof Error ? error.message : '保存草稿失败');
    } finally {
      setSavingDraft(false);
    }
  };

  const handleConfirmDeleteProject = async () => {
    if (!deleteTarget || deletingProject) return;
    const targetProject = projects.find((project) => project.project_name === deleteTarget);
    if (isWorkflowManagedProject(targetProject)) {
      showError('后台任务运行期间不能删除该项目，请先在任务队列取消');
      setDeleteTarget(null);
      return;
    }

    setDeletingProject(true);
    try {
      await deleteProject(deleteTarget);
      const remainingProjects = projects.filter((project) => project.project_name !== deleteTarget);
      setProjects(remainingProjects);
      if (projectName === deleteTarget) {
        const nextEditable = getEditableWorkflowProjects(remainingProjects)[0]?.project_name ?? null;
        setProjectName(nextEditable);
        if (!nextEditable) {
          setProjectMenuOpen(false);
          setCreateDialogOpen(true);
        }
      }
      showSuccess(`项目「${deleteTarget}」已删除`);
      setDeleteTarget(null);
    } catch (error) {
      showError(error instanceof Error ? error.message : '删除项目失败');
    } finally {
      setDeletingProject(false);
    }
  };

  const handleStepBusyChange = useCallback((nextBusy: boolean, message?: BusyMessage) => {
    setBusy(nextBusy);
    setBusyInfo(nextBusy ? message ?? null : null);
  }, []);

  const currentStepMeta = steps[currentStep - 1];
  const currentStepSubtitle = getStepSubtitle(currentStep);
  const busyMessage: BusyMessage = busyInfo ?? getCreationBusyMessage(currentStep, step1);
  const openCurrentProjectTaskLog = useCallback(() => {
    setBackendOutputOpen(true);
  }, []);
  const effectiveSavingDraft = currentStep === 2
    ? step2SaveState === 'saving'
    : currentStep === 3
      ? step3SaveState === 'saving'
      : currentStep === 4
        ? step4SaveState === 'saving'
        : currentStep === 5
          ? step5SaveState === 'saving'
          : currentStep === 6
            ? step6SaveState === 'saving'
            : currentStep === 7
              ? step7SaveState === 'saving'
              : currentStep === 8
                ? step8SaveState === 'saving'
                : savingDraft;
  const effectiveSaveError = currentStep === 2
    ? step2SaveState === 'error'
    : currentStep === 3
      ? step3SaveState === 'error'
      : currentStep === 4
        ? step4SaveState === 'error'
        : currentStep === 5
          ? step5SaveState === 'error'
          : currentStep === 6
            ? step6SaveState === 'error'
            : currentStep === 7
              ? step7SaveState === 'error'
              : currentStep === 8
                ? step8SaveState === 'error'
                : false;
  const effectiveGenerating = currentStep === 3 && step3SaveState === 'generating';
  const effectiveGenerationError = currentStep === 3 && step3SaveState === 'generation-error';
  const effectiveDirty = currentStep >= 2 && currentStep <= 8 ? false : step1Dirty;
  const currentProject = projects.find((project) => project.project_name === projectName);
  const liveStep1FinalText = currentStep === 1 && step1Dirty ? resolveFinalText(step1).text : null;
  const completedSteps = useMemo(
    () => computeEffectiveCompletedSteps(currentProject, liveStep1FinalText),
    [currentProject, liveStep1FinalText],
  );
  const projectSearchTerm = projectSearch.trim().toLowerCase();
  const editableProjects = getEditableWorkflowProjects(projects);
  const visibleProjects = projectSearchTerm
    ? editableProjects.filter((project) => project.project_name.toLowerCase().includes(projectSearchTerm))
    : editableProjects;
  const shouldBlockUnload = busy || addingWorkflowTask || effectiveSavingDraft || effectiveDirty;

  const openWorkflowProject = useCallback(async (run: WorkflowRun, item: WorkflowItem) => {
    try {
      await flushActiveDraft();
      const targetProjectName = workflowQueueProjectTarget(run, item);
      if (!targetProjectName) {
        showError('未找到该任务的来源项目');
        return;
      }
      const step = workflowQueueOpensResultProject(item)
        ? Math.min(8, Math.max(1, item.current_step || item.failed_step || 1))
        : currentStep;
      setWorkflowQueueOpen(false);
      navigate(`/creation?project=${encodeURIComponent(targetProjectName)}&step=${step}`);
    } catch (error) {
      showError(error instanceof Error ? error.message : '当前设置保存失败，暂未打开其他项目');
    }
  }, [currentStep, flushActiveDraft, navigate, showError]);

  const handleAddWorkflowTask = async () => {
    const sourceProjectName = projectName?.trim();
    if (!sourceProjectName) {
      showError('请先新建或选择项目');
      return;
    }
    if (addingWorkflowTask || busy || workflowEnqueueInFlightRef.current) return;

    workflowEnqueueInFlightRef.current = true;
    const enqueueRequest = workflowEnqueueRequestRef.current!;
    setAddingWorkflowTask(true);
    try {
      const clientRequestId = enqueueRequest.acquire(sourceProjectName);
      const { preflight, run } = await enqueueCurrentProjectTask({
        sourceProjectName,
        clientRequestId,
        flushDraft: flushActiveDraft,
        preflight: preflightWorkflow,
        createRun: createWorkflowRun,
      });
      if (!preflight.valid || preflight.errors.length) {
        enqueueRequest.clear();
        setPreflightIssues(preflight.errors.length ? preflight.errors : [{ message: '当前项目还不能添加到任务队列' }]);
        return;
      }
      if (!run) return;
      enqueueRequest.clear();
      workflowQueue.addRun(run);
      setWorkflowQueueOpen(true);
      showSuccess('已添加后台任务，可以继续修改当前项目');
      if (preflight.warnings.length) {
        showInfo(`任务已添加，同时有 ${preflight.warnings.length} 条提醒：${preflight.warnings[0].message}`);
      }
    } catch (error) {
      enqueueRequest.handleFailure(error);
      showError(error instanceof Error ? error.message : '添加任务失败');
    } finally {
      workflowEnqueueInFlightRef.current = false;
      setAddingWorkflowTask(false);
    }
  };

  useEffect(() => {
    if (!shouldBlockUnload) return undefined;

    const handleBeforeUnload = (event: BeforeUnloadEvent) => {
      event.preventDefault();
      event.returnValue = '';
    };

    window.addEventListener('beforeunload', handleBeforeUnload);
    return () => window.removeEventListener('beforeunload', handleBeforeUnload);
  }, [shouldBlockUnload]);

  useEffect(
    () => addReleaseReloadGuard(
      shouldBlockUnload,
      '当前口播项目有未保存设置或正在处理的任务，请完成保存后再刷新',
    ),
    [shouldBlockUnload],
  );

  if (projectName && projectsLoading && !currentProject) {
    return (
      <div className="mx-auto flex h-[calc(100vh-15rem)] min-h-[700px] max-h-[760px] w-full max-w-[1400px] items-center justify-center rounded-3xl border border-slate-200 bg-white shadow-[0_8px_40px_rgba(31,38,135,0.06)]">
        <div className="flex items-center gap-3 text-sm font-bold text-slate-400">
          <Loader2 size={18} className="animate-spin text-violet-500" />
          正在检查项目状态...
        </div>
      </div>
    );
  }

  return (
    <div className="w-full max-w-[1400px] mx-auto pb-12 relative z-10 animate-fade-in">
      <div className="relative flex h-[calc(100vh-15rem)] min-h-[700px] max-h-[760px] flex-col overflow-hidden rounded-3xl border border-slate-200 bg-white shadow-[0_8px_40px_rgba(31,38,135,0.06)] md:flex-row">
        <aside className="flex w-full shrink-0 flex-col border-b border-slate-200 bg-slate-50/70 p-2 md:w-60 md:border-b-0 md:border-r md:p-3">
          <div className="mb-3 hidden px-4 py-2.5 md:block">
            <div className="flex min-w-0 items-center gap-2">
              <span className="inline-flex h-6 shrink-0 items-center overflow-hidden rounded-lg border border-violet-100 bg-white shadow-[0_1px_5px_rgba(124,58,237,0.08)]">
                <span className="px-1.5 text-[9px] font-black tracking-[0.12em] text-violet-500">
                  STEP
                </span>
                <span className="flex h-full min-w-6 items-center justify-center bg-violet-600 px-1.5 text-[11px] font-black text-white">
                  {currentStep}
                </span>
              </span>
              <h2 className="truncate text-base font-black text-slate-900">
                {currentStepMeta?.name ?? '工作流'}
              </h2>
            </div>
            <p className="mt-2 line-clamp-2 text-[11px] font-bold leading-5 text-slate-500">
              {currentStepSubtitle}
            </p>
          </div>
          <div className="mx-4 mb-3 hidden h-px shrink-0 bg-slate-200/70 md:block" />
          <IslandProgress busy={busy} completedSteps={completedSteps} />
          <div className="mt-1 flex items-center gap-2 border-t border-slate-200/70 px-1 pt-2 md:hidden">
            <LogOutputButton onClick={openCurrentProjectTaskLog} className="shrink-0" />
            <div className="min-w-0 flex-1">
              <SidebarEngineStatus />
            </div>
          </div>
          <div className="hidden px-2 pb-1.5 pt-1 md:block">
            <LogOutputButton onClick={openCurrentProjectTaskLog} />
          </div>
          <div className="hidden border-t border-slate-200/70 px-2 pt-3 md:block">
            <SidebarEngineStatus />
          </div>
        </aside>

        <div className="flex min-w-0 flex-1 flex-col bg-white">
          <div className="shrink-0 border-b border-slate-200 bg-white px-3 py-3 md:px-7">
            <div className="flex flex-wrap items-center gap-2 md:flex-nowrap md:gap-4">
              {currentStep === 1 ? (
                <ModeTabs
                  value={step1.extractMode}
                  onChange={(mode: ExtractMode) => updateStep1({ extractMode: mode })}
                  disabled={busy}
                />
              ) : currentStep === 2 ? (
                <Step2EngineTabs value={step2Engine} onChange={setStep2Engine} disabled={busy} />
              ) : currentStep === 3 ? (
                <Step3ModeTabs value={step3Mode} onChange={setStep3Mode} disabled={busy} />
              ) : currentStep === 4 ? (
                <Step4TopControls
                  skip={step4Skip}
                  pipMode={step4PipMode}
                  disabled={busy}
                  onSkipChange={setStep4Skip}
                />
              ) : currentStep === 5 ? (
                step5TopControls
              ) : currentStep === 6 ? (
                step6TopControls
              ) : currentStep === 7 ? (
                step7TopControls
              ) : currentStep === 8 ? (
                step8TopControls
              ) : (
                <span className="text-sm font-extrabold text-slate-700">{steps[currentStep - 1]?.name ?? '工作流'}</span>
              )}

              <div className="hidden flex-1 md:block" />

              {projectName && (
                effectiveGenerating ? (
                  <span className="flex shrink-0 items-center gap-1.5 px-1 text-[12px] font-medium text-violet-600">
                    <Loader2 size={10} className="animate-spin" />
                    生成中
                  </span>
                ) : effectiveGenerationError ? (
                  <span className="flex shrink-0 items-center gap-1.5 px-1 text-[12px] font-medium text-rose-500">
                    <span className="h-2 w-2 rounded-full bg-rose-500" />
                    生成失败
                  </span>
                ) : effectiveSavingDraft ? (
                  <span className="flex shrink-0 items-center gap-1.5 px-1 text-[12px] font-medium text-slate-400">
                    <Loader2 size={10} className="animate-spin text-violet-500" />
                    保存中
                  </span>
                ) : effectiveSaveError ? (
                  <span className="flex shrink-0 items-center gap-1.5 px-1 text-[12px] font-medium text-rose-500">
                    <span className="h-2 w-2 rounded-full bg-rose-500" />
                    保存失败
                  </span>
                ) : effectiveDirty ? (
                  <button
                    type="button"
                    onClick={() => void handleSaveDraft()}
                    className="flex shrink-0 items-center gap-1.5 px-1 text-[12px] font-medium text-amber-600 transition hover:text-amber-700"
                    title="点击立即保存"
                  >
                    <span className="h-2 w-2 rounded-full bg-amber-500" />
                    未保存
                  </button>
                ) : (
                  <span className="flex shrink-0 items-center gap-1.5 px-1 text-[12px] font-medium text-slate-400">
                    <span className="relative h-[11px] w-[11px] rounded-full bg-emerald-500">
                      <Check size={7} strokeWidth={3} className="absolute left-1/2 top-1/2 -translate-x-1/2 -translate-y-1/2 text-white" />
                    </span>
                    已保存
                  </span>
                )
              )}

              {/* 当前项目 */}
              <div ref={menuRef} className="relative min-w-0 flex-1 basis-[170px] md:flex-none md:shrink-0 md:basis-auto">
                <button
                  type="button"
                  onClick={() => setProjectMenuOpen((open) => !open)}
                  className={`flex h-9 w-full max-w-none items-center gap-2 rounded-lg border px-3 text-left text-[13px] font-bold outline-none transition md:max-w-[220px] ${projectMenuOpen
                      ? 'border-violet-300 bg-violet-50/70 text-violet-700 shadow-sm shadow-violet-500/10'
                      : 'border-slate-200 bg-white text-slate-700 hover:border-violet-300 hover:bg-violet-50/30'
                    }`}
                >
                  <FolderOpen size={14} className="shrink-0 text-violet-500" />
                  <span className="min-w-0 flex-1 truncate">{projectName || '选择或新建项目'}</span>
                  <ChevronDown size={13} className={`shrink-0 transition ${projectMenuOpen ? 'rotate-180 text-violet-500' : 'text-slate-300'}`} />
                </button>

                {projectMenuOpen && (
                  <div className="absolute right-0 top-[calc(100%+8px)] z-40 w-[min(340px,calc(100vw-2rem))] overflow-visible rounded-2xl border border-slate-200 bg-white shadow-[0_18px_55px_rgba(15,23,42,0.14)]">
                    <div className="space-y-2 border-b border-slate-100 p-2.5">
                      {projects.length > 0 && (
                        <div className="relative">
                          <Search size={12} className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-slate-300" />
                          <input
                            value={projectSearch}
                            onChange={(event) => setProjectSearch(event.target.value)}
                            placeholder="搜索项目"
                            className="h-9 w-full rounded-lg border border-slate-200 bg-slate-50/70 pl-9 pr-3 text-[13px] text-slate-700 outline-none transition placeholder:text-slate-300 focus:border-violet-300"
                          />
                        </div>
                      )}
                      <button
                        type="button"
                        onClick={() => {
                          setNewProjectName('');
                          setCreateDialogOpen(true);
                          setProjectMenuOpen(false);
                          setProjectActionMenu(null);
                        }}
                        className="flex w-full items-center gap-2 rounded-lg bg-gradient-to-r from-violet-500 to-purple-500 px-3 py-2 text-left text-[13px] font-bold text-white shadow-[0_10px_24px_rgba(139,92,246,0.30)] transition hover:-translate-y-0.5"
                      >
                        <Plus size={14} />
                        新建项目
                      </button>
                    </div>
                    <div className={`custom-scrollbar p-2 ${visibleProjects.length > 3 ? 'max-h-72 overflow-y-auto' : 'overflow-visible'}`}>
                      {projectsLoading ? (
                        <div className="flex items-center gap-2 px-3 py-4 text-xs font-bold text-slate-400">
                          <Loader2 size={14} className="animate-spin" />
                          正在加载项目...
                        </div>
                      ) : visibleProjects.length ? (
                        visibleProjects.map((project) => {
                          const active = project.project_name === projectName;
                          return (
                            <div
                              key={project.project_name}
                              className={`group relative flex items-center gap-2 rounded-lg px-3 py-2.5 transition ${active ? 'bg-violet-50 text-violet-700' : 'text-slate-700 hover:bg-slate-50'
                                }`}
                            >
                              <button
                                type="button"
                                onClick={() => handleSelectProject(project.project_name)}
                                className="flex min-w-0 flex-1 items-center gap-2 text-left"
                              >
                                <span className={`flex h-8 w-8 shrink-0 items-center justify-center rounded-md ${active ? 'bg-white text-violet-500' : 'bg-slate-100 text-slate-500'}`}>
                                  <FolderOpen size={14} />
                                </span>
                                <span className="min-w-0 flex-1">
                                  <span className="block truncate text-sm font-extrabold">{project.project_name}</span>
                                  <span className="block truncate text-[11px] font-bold text-slate-400">
                                    {getProjectMenuMeta(project, steps)}
                                  </span>
                                </span>
                                {active && <Check size={15} className="shrink-0 text-violet-600" />}
                              </button>
                              <button
                                type="button"
                                onClick={(event) => {
                                  event.stopPropagation();
                                  setProjectActionMenu((name) => name === project.project_name ? null : project.project_name);
                                }}
                                className={`flex h-7 w-7 shrink-0 items-center justify-center rounded-md text-slate-400 transition hover:bg-white hover:text-violet-600 ${projectActionMenu === project.project_name ? 'opacity-100' : 'opacity-0 group-hover:opacity-100'}`}
                                title="项目操作"
                              >
                                <MoreHorizontal size={14} />
                              </button>
                              {projectActionMenu === project.project_name && (
                                <div className="absolute right-2 top-[calc(100%-2px)] z-50 w-[200px] overflow-hidden rounded-xl border border-slate-200 bg-white p-1 shadow-[0_18px_55px_rgba(15,23,42,0.14)]">
                                  <button
                                    type="button"
                                    onClick={(event) => {
                                      event.stopPropagation();
                                      if (isWorkflowManagedProject(project)) return;
                                      setProjectActionMenu(null);
                                      setDeleteTarget(project.project_name);
                                    }}
                                    disabled={isWorkflowManagedProject(project)}
                                    className="flex w-full items-center gap-2 rounded-lg px-3 py-2 text-left text-[13px] font-bold text-red-500 transition hover:bg-red-50 disabled:cursor-not-allowed disabled:opacity-40 disabled:hover:bg-transparent"
                                    title={isWorkflowManagedProject(project) ? '后台任务运行期间不能删除项目' : '删除项目'}
                                  >
                                    <Trash2 size={13} /> 删除项目
                                  </button>
                                </div>
                              )}
                            </div>
                          );
                        })
                      ) : (
                        <div className="rounded-lg bg-slate-50 px-3 py-4 text-xs font-bold leading-5 text-slate-400">
                          {projects.length ? '没有匹配的项目。' : '暂无项目，点击上方“新建项目”开始。'}
                        </div>
                      )}
                    </div>
                  </div>
                )}
              </div>
              <button
                type="button"
                onClick={() => setWorkflowQueueOpen(true)}
                className="relative inline-flex h-9 shrink-0 items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 text-[12px] font-bold text-slate-600 transition hover:border-violet-300 hover:bg-violet-50/40 hover:text-violet-700"
                title="查看批量制作任务进度；本页手动生成进度会直接显示在页面中"
              >
                <ListChecks size={14} />
                <span className="hidden sm:inline">批量任务</span>
                <span className="inline-flex min-w-5 items-center justify-center rounded-full bg-slate-100 px-1.5 py-0.5 text-[9px] font-black tabular-nums text-slate-600">
                  {workflowQueue.activeCount}
                </span>
              </button>
              <button
                type="button"
                onClick={() => void handleAddWorkflowTask()}
                disabled={!projectName || busy || addingWorkflowTask}
                className="inline-flex h-9 shrink-0 items-center gap-1.5 rounded-lg bg-violet-600 px-3.5 text-[12px] font-black text-white shadow-md shadow-violet-200 transition hover:bg-violet-700 disabled:cursor-not-allowed disabled:opacity-50"
                title="保存当前八步设置并添加后台任务"
              >
                {addingWorkflowTask ? <Loader2 size={14} className="animate-spin" /> : <Plus size={14} />}
                {addingWorkflowTask ? '正在添加' : '添加任务'}
              </button>
            </div>
          </div>

          <div className="min-h-0 flex flex-1 flex-col bg-white">
            {currentStep === 1 && <Step1Copywriting onBusyChange={handleStepBusyChange} />}
            {currentStep === 2 && (
              <Step2Tts
                engine={step2Engine}
                onEngineChange={setStep2Engine}
                onBusyChange={handleStepBusyChange}
                onTaskIdChange={setActiveTaskId}
                onSaveStateChange={setStep2SaveState}
              />
            )}
            {currentStep === 3 && (
              <Step3Metahuman
                mode={step3Mode}
                onModeChange={setStep3Mode}
                onBusyChange={handleStepBusyChange}
                onTaskIdChange={setActiveTaskId}
                onSaveStateChange={setStep3SaveState}
              />
            )}
            {currentStep === 4 && (
              <Step4SmartEdit
                skip={step4Skip}
                onSkipChange={setStep4Skip}
                pipMode={step4PipMode}
                onPipModeChange={setStep4PipMode}
                onBusyChange={handleStepBusyChange}
                onSaveStateChange={setStep4SaveState}
              />
            )}
            {currentStep === 5 && (
              <Step5Subtitle
                onBusyChange={handleStepBusyChange}
                onSaveStateChange={setStep5SaveState}
                onTopControlsChange={setStep5TopControls}
              />
            )}
            {currentStep === 6 && (
              <Step6Bgm
                onBusyChange={handleStepBusyChange}
                onSaveStateChange={setStep6SaveState}
                onTopControlsChange={setStep6TopControls}
              />
            )}
            {currentStep === 7 && (
              <Step7Cover
                onBusyChange={handleStepBusyChange}
                onSaveStateChange={setStep7SaveState}
                onTopControlsChange={setStep7TopControls}
              />
            )}
            {currentStep === 8 && (
              <Step8Publish
                onBusyChange={handleStepBusyChange}
                onSaveStateChange={setStep8SaveState}
                onTopControlsChange={setStep8TopControls}
              />
            )}
          </div>
        </div>

      </div>

      {(busy || addingWorkflowTask) && (
        <ModalPortal>
          <BusyOverlay
            className="fixed inset-0 z-[120]"
            title={addingWorkflowTask ? '正在保存设置并添加任务' : busyMessage.title}
            detail={addingWorkflowTask ? '正在冻结当前项目的八步设置，完成前请不要关闭页面。' : busyMessage.detail}
            message={addingWorkflowTask ? '先保存当前步骤，再执行完整预检并创建独立后台项目。' : busyMessage.message}
            nextMessage={addingWorkflowTask ? '添加完成后，源项目仍可继续修改并添加下一条任务。' : busyMessage.nextMessage}
            progress={addingWorkflowTask ? undefined : busyMessage.progress}
            progressVisible={addingWorkflowTask ? false : busyMessage.progressVisible}
            action={!addingWorkflowTask ? (
              <button
                type="button"
                onClick={openCurrentProjectTaskLog}
                className="inline-flex h-9 items-center gap-2 rounded-xl border border-violet-100 bg-violet-50 px-3 text-xs font-semibold text-violet-700 transition hover:border-violet-200 hover:bg-violet-100"
              >
                <Info size={14} />
                查看详情
              </button>
            ) : undefined}
            variant="bar"
          />
        </ModalPortal>
      )}

      {backendOutputOpen ? (
        <TaskLogDrawer
          mode={busy && (currentStep === 2 || currentStep === 3) ? 'current' : 'recent'}
          taskId={busy ? activeTaskId : null}
          awaitingTask={busy && (currentStep === 2 || currentStep === 3) && !activeTaskId}
          onClose={() => setBackendOutputOpen(false)}
        />
      ) : null}

      {createDialogOpen && (
        <ModalPortal>
          <div
            className="fixed inset-0 z-[120] flex items-center justify-center bg-black/40 px-4 backdrop-blur-sm"
            onClick={() => {
              if (!creatingProject) setCreateDialogOpen(false);
            }}
          >
            <div
              className="w-full max-w-md overflow-hidden rounded-2xl border border-white/10 bg-white text-slate-900 shadow-[0_24px_80px_rgba(0,0,0,0.35)]"
              onClick={(event) => event.stopPropagation()}
            >
              <div className="flex items-center justify-between border-b border-slate-100 px-6 py-5">
                <div className="min-w-0 pr-4">
                  <h3 className="text-lg font-black text-slate-900">新建口播项目</h3>
                  <p className="mt-1 text-xs leading-5 text-slate-500">创建后会自动切换到新项目，并用于保存当前创作流程。</p>
                </div>
                <button
                  type="button"
                  onClick={() => {
                    if (!creatingProject) setCreateDialogOpen(false);
                  }}
                  disabled={creatingProject}
                  className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full border border-slate-200 text-slate-400 transition hover:bg-slate-50 hover:text-slate-700 disabled:cursor-not-allowed disabled:opacity-50"
                >
                  <X size={16} />
                </button>
              </div>

              <div className="space-y-5 px-6 py-5">
                <div>
                  <label className="mb-2 block text-sm font-extrabold text-slate-800">项目名称</label>
                  <input
                    value={newProjectName}
                    onChange={(event) => setNewProjectName(event.target.value)}
                    onKeyDown={(event) => {
                      if (event.key === 'Enter') void handleCreateProject();
                    }}
                    placeholder="例如：新品种草口播 0524"
                    className="h-11 w-full rounded-lg border border-slate-200 bg-white px-4 text-sm font-bold text-slate-800 outline-none transition placeholder:text-slate-300 focus:border-violet-500 focus:ring-2 focus:ring-violet-500/20"
                    autoFocus
                  />
                  <div className="mt-2 flex items-center gap-1.5 text-[11px] text-slate-400">
                    <Info size={12} className="shrink-0" />
                    建议带上日期-主题（如 1207-新品种草），方便后续在列表里找到
                  </div>
                </div>

                <div className="flex items-center justify-end gap-2">
                  <button
                    type="button"
                    onClick={() => setCreateDialogOpen(false)}
                    disabled={creatingProject}
                    className="rounded-lg border border-slate-200 px-4 py-2 text-sm font-bold text-slate-600 transition hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-50"
                  >
                    取消
                  </button>
                  <button
                    type="button"
                    onClick={() => void handleCreateProject()}
                    disabled={creatingProject || !newProjectName.trim()}
                    className="flex items-center gap-1.5 rounded-lg bg-gradient-to-r from-violet-500 to-purple-500 px-5 py-2 text-sm font-bold text-white shadow-lg shadow-violet-500/30 transition hover:-translate-y-0.5 disabled:cursor-not-allowed disabled:translate-y-0 disabled:opacity-50"
                  >
                    {creatingProject ? (
                      <>
                        <Loader2 size={15} className="animate-spin" />
                        创建中...
                      </>
                    ) : (
                      <>
                        <Plus size={14} />
                        创建项目
                      </>
                    )}
                  </button>
                </div>
              </div>
            </div>
          </div>
        </ModalPortal>
      )}

      <WorkflowQueueDrawer
        open={workflowQueueOpen}
        runs={workflowQueue.runs}
        counts={workflowQueue.counts}
        group={workflowQueue.group}
        query={workflowQueue.query}
        page={workflowQueue.page}
        pageSize={workflowQueue.pageSize}
        total={workflowQueue.total}
        hasMore={workflowQueue.hasMore}
        initialLoading={workflowQueue.initialLoading}
        listLoading={workflowQueue.listLoading}
        pollWarning={workflowQueue.pollWarning}
        lastUpdatedAt={workflowQueue.lastUpdatedAt}
        onGroupChange={workflowQueue.setGroup}
        onQueryChange={workflowQueue.setQuery}
        onPageChange={workflowQueue.setPage}
        onRefresh={workflowQueue.refresh}
        onClose={() => setWorkflowQueueOpen(false)}
        onOpenProject={openWorkflowProject}
        onMutation={workflowQueue.applyMutation}
      />

      <WorkflowPreflightDialog
        issues={preflightIssues}
        onClose={() => setPreflightIssues([])}
        onJumpToStep={(step) => {
          setPreflightIssues([]);
          setCurrentStep(step);
        }}
      />

      {deleteTarget && (
        <ModalPortal>
          <div
            className="fixed inset-0 z-[120] flex items-center justify-center bg-black/40 px-4 backdrop-blur-sm"
            onClick={() => {
              if (!deletingProject) setDeleteTarget(null);
            }}
          >
            <div
              className="w-full max-w-[420px] overflow-hidden rounded-2xl border border-slate-200 bg-white text-slate-900 shadow-[0_18px_55px_rgba(15,23,42,0.14)]"
              onClick={(event) => event.stopPropagation()}
            >
              <div className="flex items-center gap-2 border-b border-slate-100 px-5 py-4">
                <AlertTriangle size={16} className="shrink-0 text-rose-500" />
                <h3 className="text-base font-black text-slate-900">删除项目</h3>
              </div>
              <div className="px-5 py-4 text-[13px] leading-6 text-slate-600">
                确定删除项目「<span className="font-bold text-slate-800">{deleteTarget}</span>」吗？项目里的流程草稿和生成记录也会一起删除，<span className="font-bold text-rose-600">不可恢复</span>。
              </div>
              <div className="flex items-center justify-end gap-2 border-t border-slate-100 px-5 py-3">
                <button
                  type="button"
                  onClick={() => setDeleteTarget(null)}
                  disabled={deletingProject}
                  className="rounded-lg border border-slate-200 px-4 py-1.5 text-[13px] font-bold text-slate-600 transition hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-50"
                >
                  取消
                </button>
                <button
                  type="button"
                  onClick={() => void handleConfirmDeleteProject()}
                  disabled={deletingProject}
                  className="flex items-center gap-1.5 rounded-lg bg-rose-500 px-4 py-1.5 text-[13px] font-bold text-white shadow-md shadow-rose-500/30 transition hover:bg-rose-600 disabled:cursor-not-allowed disabled:opacity-50"
                >
                  {deletingProject && <Loader2 size={14} className="animate-spin" />}
                  删除项目
                </button>
              </div>
            </div>
          </div>
        </ModalPortal>
      )}
    </div>
  );
}

function Step2EngineTabs({
  value,
  onChange,
  disabled,
}: {
  value: TTSEngine;
  onChange: (engine: TTSEngine) => void;
  disabled?: boolean;
}) {
  return (
    <div className="inline-flex shrink-0 items-center rounded-xl bg-slate-100 p-1">
      <button
        type="button"
        disabled={disabled}
        onClick={() => onChange('cosyvoice3')}
        className={`flex items-center gap-2 rounded-lg px-4 py-2 text-left transition disabled:cursor-not-allowed disabled:opacity-60 ${value === 'cosyvoice3' ? 'bg-white shadow' : 'hover:bg-white/60'
          }`}
      >
        <Languages size={11} className={value === 'cosyvoice3' ? 'text-violet-600' : 'text-slate-400'} />
        <span className="leading-none">
          <span className={`block text-[11px] font-bold leading-tight ${value === 'cosyvoice3' ? 'text-violet-700' : 'text-gray-500'}`}>TTS方案二 · 全球语言</span>
        </span>
      </button>
      <button
        type="button"
        disabled={disabled}
        onClick={() => onChange('indextts2')}
        className={`flex items-center gap-2 rounded-lg px-4 py-2 text-left transition disabled:cursor-not-allowed disabled:opacity-60 ${value === 'indextts2' ? 'bg-white shadow' : 'hover:bg-white/60'
          }`}
      >
        <Wand2 size={11} className={value === 'indextts2' ? 'text-violet-600' : 'text-slate-400'} />
        <span className="leading-none">
          <span className={`block text-[11px] font-bold leading-tight ${value === 'indextts2' ? 'text-violet-700' : 'text-gray-500'}`}>TTS方案一 · 情感控制</span>
        </span>
      </button>
    </div>
  );
}

function Step4TopControls({
  skip,
  pipMode,
  disabled,
  onSkipChange,
}: {
  skip: boolean;
  pipMode: Step4PipMode;
  disabled?: boolean;
  onSkipChange: (skip: boolean) => void;
}) {
  return (
    <div className="flex min-w-0 items-center gap-2">
      <button
        type="button"
        disabled={disabled}
        onClick={() => onSkipChange(!skip)}
        className={`flex h-9 items-center gap-2 rounded-lg border px-3 text-[12px] font-bold transition disabled:cursor-not-allowed disabled:opacity-60 ${skip
          ? 'border-violet-200 bg-violet-50 text-violet-700'
          : 'border-slate-200 bg-white text-slate-600 hover:border-violet-200'
          }`}
      >
        <span className={`inline-flex h-5 w-9 items-center rounded-full p-0.5 ${skip ? 'justify-end bg-violet-500' : 'justify-start bg-slate-300'}`}>
          <span className="h-4 w-4 rounded-full bg-white shadow-sm" />
        </span>
        跳过智能剪辑
      </button>
    </div>
  );
}

function getStepSubtitle(step: number) {
  switch (step) {
    case 1:
      return '选择来源 · 仿写润色 · 设为最终';
    case 2:
      return '选择音色 · 调整语速 · 生成配音';
    case 3:
      return '选择数字人 · 配置画面 · 生成口播';
    case 4:
      return '智能拆条 · 节奏优化 · 输出成片';
    case 5:
      return '生成字幕 · 调整样式 · 渲染视频';
    case 6:
      return '选择音乐 · 匹配情绪 · 混合音轨';
    case 7:
      return '选择封面 · 调整标题 · 保存模板';
    case 8:
      return '检查成片 · 配置账号 · 发布作品';
    default:
      return '按流程完成当前创作步骤';
  }
}

function getProjectMenuMeta(project: ProjectState, steps: Array<{ name: string }>) {
  const updatedAt = project.last_updated ? formatProjectMenuTime(project.last_updated) : '暂无更新时间';
  const stage = getProjectStageLabel(project, steps);
  return stage ? `${updatedAt} · ${stage}` : updatedAt;
}

function getCreationBusyMessage(currentStep: number, step1: ReturnType<typeof useCreation>['step1']) {
  if (currentStep !== 1) {
    return {
      title: '处理中',
      detail: '当前步骤正在处理，请稍候。',
    };
  }

  const mode = step1.extractMode;
  if (mode === 'topic') {
    if (step1.topic.copyStatus === 'processing' || step1.topic.copyTaskId) {
      return {
        title: '正在生成文案',
        detail: 'AI 正在根据选题和文案风格模板生成最终文案，完成前请不要切换或修改内容。',
      };
    }
    if (step1.topic.ideasStatus === 'processing' || step1.topic.ideasTaskId) {
      return {
        title: '正在生成选题',
        detail: 'AI 正在生成候选选题，完成前请保持当前页面。',
      };
    }
  }

  if (mode === 'custom' && (step1.customRewriteStatus === 'processing' || step1.customRewriteTaskId)) {
    return {
      title: '正在仿写文案',
      detail: 'AI 正在基于你的原稿生成仿写版本，请稍候。',
    };
  }

  if (mode === 'link' || mode === 'video' || mode === 'audio') {
    const draft = step1.drafts[mode];
    if (draft.extractStatus === 'processing' || draft.extractTaskId) {
      return {
        title: mode === 'link' ? '正在提取链接内容' : mode === 'video' ? '正在提取视频内容' : '正在提取音频内容',
        detail: '系统正在读取素材并准备原始文案，完成前请不要切换或修改当前步骤。',
      };
    }
    if (draft.rewriteStatus === 'processing' || draft.rewriteTaskId) {
      return {
        title: '正在仿写文案',
        detail: 'AI 正在按所选模板生成仿写文案，完成前请不要切换或修改内容。',
      };
    }
  }

  return {
    title: '处理中',
    detail: '当前步骤正在处理，请稍候。',
  };
}

function getProjectStageLabel(project: ProjectState, steps: Array<{ name: string }>) {
  const effectiveCompleted = computeEffectiveCompletedSteps(project);
  const firstIncompleteIndex = effectiveCompleted.findIndex((done) => !done);
  if (firstIncompleteIndex === -1) return '已完成';

  const label = steps[firstIncompleteIndex]?.name;
  return label ? `进行到 ${label}` : '';
}

function formatProjectMenuTime(value: string) {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return '暂无更新时间';

  const now = new Date();
  const yesterday = new Date(now);
  yesterday.setDate(now.getDate() - 1);
  const time = date.toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit', hour12: false });

  if (isSameDay(date, now)) return `今天 ${time}`;
  if (isSameDay(date, yesterday)) return `昨天 ${time}`;
  return `${date.getMonth() + 1}-${date.getDate()} ${time}`;
}

function isSameDay(a: Date, b: Date) {
  return a.getFullYear() === b.getFullYear()
    && a.getMonth() === b.getMonth()
    && a.getDate() === b.getDate();
}
