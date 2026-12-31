import {
  lazy,
  Suspense,
  useCallback,
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
  type FormEvent,
} from 'react'
import {
  AlertCircle,
  Check,
  ChevronDown,
  Clock3,
  FolderOpen,
  Loader2,
  LockKeyhole,
  MonitorUp,
  PencilLine,
  Plus,
  RefreshCw,
  Trash2,
  X,
} from 'lucide-react'
import {
  Link,
  useLocation,
  useNavigate,
  useSearchParams,
} from 'react-router-dom'

import {
  PROJECT_STEP_UPDATED_EVENT,
  createProject,
  deleteProject,
  getProject,
  getProjects,
  type ProjectState,
} from '../../api/project'
import { getApiUserId } from '../../api/client'
import {
  COMPLIANCE_NOTICE_ACKNOWLEDGED_EVENT,
  isComplianceNoticeAcknowledged,
} from '../../features/compliance/ComplianceNotice'
import ConfirmDialogB from '../../features/feedback/ConfirmDialogB'
import ModalPortal from '../../features/feedback/ModalPortal'
import { useToast } from '../../features/feedback/ToastContext'
import { friendlyTtsTaskError } from '../../features/tasks/friendlyTtsError'
import { isWorkflowManagedProject } from '../../features/workflows/workflowProjectAccess'
import {
  MOBILE_CREATION_STEPS,
  getMobileCreationStepData,
  getMobileCreationStepStatus,
  getMobileCreationStepSummary,
  getMobileProjectCompletedCount,
  getMobileProjectCurrentStep,
  mobileCreationStepStatusLabel,
  parseMobileCreationStep,
  resolveMobileCreationSelection,
  sortMobileCreationProjects,
  type MobileCreationStepStatus,
} from '../mobileCreationPresentation'
import {
  buildMobileCreationEditorHistoryState,
  clearMobileCreationEditorHistoryState,
  isMobileCreationEditorHistoryEntry,
} from '../mobileCreationEditorNavigation'
import { shouldOpenNewProjectDialog } from './mobileCreationNewProjectGate'
import {
  ensureRequestedMobileCreationProject,
  normalizeMobileCreationSearchParams,
} from './mobileCreationStudioDeepLink'

const MobileCreationCopywriting = lazy(() => import('./MobileCreationCopywriting'))
const MobileCreationTts = lazy(() => import('./MobileCreationTts'))
const MobileCreationAvatarVideo = lazy(() => import('./MobileCreationAvatarVideo'))
const MobileCreationSmartEdit = lazy(() => import('./MobileCreationSmartEdit'))
const MobileCreationSubtitle = lazy(() => import('./MobileCreationSubtitle'))
const MobileCreationBgm = lazy(() => import('./MobileCreationBgm'))
const MobileCreationCover = lazy(() => import('./MobileCreationCover'))
const MobileCreationPublish = lazy(() => import('./MobileCreationPublish'))

function errorMessage(error: unknown, fallback: string) {
  return error instanceof Error && error.message.trim() ? error.message : fallback
}

export default function MobileCreationStudio() {
  const { showError, showSuccess } = useToast()
  const location = useLocation()
  const navigate = useNavigate()
  const [searchParams, setSearchParams] = useSearchParams()
  const requestVersion = useRef(0)
  const [projects, setProjects] = useState<ProjectState[]>([])
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState('')
  const [pickerOpen, setPickerOpen] = useState(false)
  const [createOpen, setCreateOpen] = useState(false)
  const [createName, setCreateName] = useState('')
  const [createError, setCreateError] = useState('')
  const [creating, setCreating] = useState(false)
  const [deleteTarget, setDeleteTarget] = useState<ProjectState | null>(null)
  const [deleting, setDeleting] = useState(false)
  const [creationNoticeAcceptedThisSession, setCreationNoticeAcceptedThisSession] = useState(false)

  const loadProjects = useCallback(async () => {
    const version = ++requestVersion.current
    setLoading(true)
    setLoadError('')
    try {
      const result = await getProjects()
      const requestedProjectName = new URLSearchParams(window.location.search).get('project')
      const hydrated = await ensureRequestedMobileCreationProject(
        result,
        requestedProjectName,
        (projectName) => getProject(projectName, { silentError: true }),
      )
      if (version === requestVersion.current) setProjects(sortMobileCreationProjects(hydrated))
    } catch (error) {
      if (version === requestVersion.current) {
        setLoadError(errorMessage(error, '项目加载失败，请稍后重试。'))
      }
    } finally {
      if (version === requestVersion.current) setLoading(false)
    }
  }, [])

  useEffect(() => {
    void loadProjects()
    return () => {
      requestVersion.current += 1
    }
  }, [loadProjects])

  useEffect(() => {
    const handleProjectStepUpdated = (event: Event) => {
      const project = (event as CustomEvent<ProjectState>).detail
      if (!project?.project_name) return
      setProjects((current) => sortMobileCreationProjects([
        project,
        ...current.filter((item) => item.project_name !== project.project_name),
      ]))
    }
    window.addEventListener(PROJECT_STEP_UPDATED_EVENT, handleProjectStepUpdated)
    return () => window.removeEventListener(PROJECT_STEP_UPDATED_EVENT, handleProjectStepUpdated)
  }, [])

  const sortedProjects = useMemo(() => sortMobileCreationProjects(projects), [projects])
  const requestedProjectName = searchParams.get('project')
  const requestedStep = searchParams.get('step')
  const selection = useMemo(
    () => resolveMobileCreationSelection(sortedProjects, requestedProjectName, requestedStep),
    [requestedProjectName, requestedStep, sortedProjects],
  )
  const selectedProject = useMemo(
    () => sortedProjects.find((item) => item.project_name === selection.projectName) ?? null,
    [selection.projectName, sortedProjects],
  )

  const setSelection = useCallback((projectName: string | null, step: number) => {
    const nextParams = new URLSearchParams(searchParams)
    if (projectName) nextParams.set('project', projectName)
    else nextParams.delete('project')
    nextParams.set('step', String(parseMobileCreationStep(step) ?? 1))
    nextParams.delete('edit')
    setSearchParams(nextParams, { replace: true })
  }, [searchParams, setSearchParams])

  const openStepEditor = useCallback((step: number) => {
    const parsedStep = parseMobileCreationStep(step) ?? 1
    const nextParams = new URLSearchParams(searchParams)
    nextParams.set('step', String(parsedStep))
    nextParams.set('edit', String(parsedStep))
    setSearchParams(nextParams, {
      state: buildMobileCreationEditorHistoryState(location.state, {
        projectName: selection.projectName ?? '',
        step: parsedStep,
      }),
    })
  }, [
    location.state,
    searchParams,
    selection.projectName,
    setSearchParams,
  ])

  const closeStepEditor = useCallback(() => {
    const editorStep = parseMobileCreationStep(searchParams.get('edit'))
    if (
      editorStep
      && isMobileCreationEditorHistoryEntry(location.state, {
        projectName: selection.projectName ?? '',
        step: editorStep,
      })
    ) {
      navigate(-1)
      return
    }
    const nextParams = new URLSearchParams(searchParams)
    nextParams.delete('edit')
    setSearchParams(nextParams, { replace: true })
  }, [
    location.state,
    navigate,
    searchParams,
    selection.projectName,
    setSearchParams,
  ])

  const handleProjectUpdated = useCallback((project: ProjectState) => {
    setProjects((current) => sortMobileCreationProjects([
      project,
      ...current.filter((item) => item.project_name !== project.project_name),
    ]))
  }, [])

  useEffect(() => {
    if (loading || loadError) return
    const normalizedProject = selection.projectName
    const normalizedStep = String(selection.step)
    const liveParams = new URLSearchParams(window.location.search)
    if (
      (liveParams.get('project') || null) === normalizedProject
      && liveParams.get('step') === normalizedStep
    ) return

    const nextParams = normalizeMobileCreationSearchParams(
      window.location.search,
      normalizedProject,
      selection.step,
    )
    setSearchParams(nextParams, { replace: true })
  }, [
    loadError,
    loading,
    requestedProjectName,
    requestedStep,
    searchParams,
    selection.projectName,
    selection.step,
    setSearchParams,
  ])

  useEffect(() => {
    setPickerOpen(false)
  }, [selection.projectName])

  useEffect(() => {
    const handleComplianceAcknowledged = (event: Event) => {
      const detail = (event as CustomEvent<{ featureKey?: string }>).detail
      if (detail?.featureKey === 'creation') {
        setCreationNoticeAcceptedThisSession(true)
      }
    }
    window.addEventListener(
      COMPLIANCE_NOTICE_ACKNOWLEDGED_EVENT,
      handleComplianceAcknowledged,
    )
    return () => {
      window.removeEventListener(
        COMPLIANCE_NOTICE_ACKNOWLEDGED_EVENT,
        handleComplianceAcknowledged,
      )
    }
  }, [])

  useEffect(() => {
    const requested = searchParams.get('new') === '1'
    const noticeAcknowledged = isComplianceNoticeAcknowledged(
      getApiUserId() || 'anonymous',
      'creation',
    )
    if (!shouldOpenNewProjectDialog({
      loading,
      requested,
      noticeAcknowledged,
      noticeAcceptedThisSession: creationNoticeAcceptedThisSession,
    })) return
    setCreateName('')
    setCreateError('')
    setCreateOpen(true)
    const nextParams = new URLSearchParams(searchParams)
    nextParams.delete('new')
    setSearchParams(nextParams, { replace: true })
  }, [
    creationNoticeAcceptedThisSession,
    loading,
    searchParams,
    setSearchParams,
  ])

  const openCreateDialog = () => {
    setCreateName('')
    setCreateError('')
    setCreateOpen(true)
  }

  const closeCreateDialog = useCallback(() => {
    if (!creating) setCreateOpen(false)
  }, [creating])

  const handleCreateProject = async () => {
    const name = createName.trim()
    if (!name || creating) {
      if (!name) setCreateError('请输入项目名称')
      return
    }
    if (sortedProjects.some((project) => project.project_name === name)) {
      setCreateError('同名项目已存在，可从项目列表直接选择')
      return
    }

    setCreating(true)
    setCreateError('')
    try {
      const created = await createProject({ name })
      setProjects((current) => sortMobileCreationProjects([
        created,
        ...current.filter((project) => project.project_name !== created.project_name),
      ]))
      const createdStep = getMobileProjectCurrentStep(created)
      const nextParams = new URLSearchParams(searchParams)
      nextParams.set('project', created.project_name)
      nextParams.set('step', String(createdStep))
      nextParams.set('edit', String(createdStep))
      nextParams.delete('new')
      setSearchParams(nextParams, {
        // Creating a project is a context switch, not a drill-in from that
        // project's overview. Closing the editor must therefore remove
        // `edit` in place instead of popping back to the previously selected
        // project.
        state: clearMobileCreationEditorHistoryState(location.state),
      })
      setCreateOpen(false)
      setCreateName('')
      showSuccess(`项目“${created.project_name}”已创建`)
    } catch (error) {
      setCreateError(errorMessage(error, '创建项目失败，请稍后重试。'))
    } finally {
      setCreating(false)
    }
  }

  const handleDeleteProject = async () => {
    if (!deleteTarget || deleting) return
    if (isWorkflowManagedProject(deleteTarget)) {
      setDeleteTarget(null)
      showError('后台任务运行期间不能删除该项目，请先到任务页查看状态')
      return
    }

    const target = deleteTarget
    setDeleting(true)
    try {
      await deleteProject(target.project_name)
      const remaining = sortMobileCreationProjects(
        projects.filter((project) => project.project_name !== target.project_name),
      )
      setProjects(remaining)
      if (selection.projectName === target.project_name) {
        const nextProject = remaining[0] ?? null
        setSelection(
          nextProject?.project_name ?? null,
          nextProject ? getMobileProjectCurrentStep(nextProject) : 1,
        )
      }
      setDeleteTarget(null)
      setPickerOpen(false)
      showSuccess(`项目“${target.project_name}”已删除`)
    } catch (error) {
      showError(errorMessage(error, '删除项目失败'))
    } finally {
      setDeleting(false)
    }
  }

  const selectProject = (project: ProjectState) => {
    if (project.project_name === selection.projectName) {
      setPickerOpen(false)
      return
    }
    setSelection(project.project_name, getMobileProjectCurrentStep(project))
    setPickerOpen(false)
    showSuccess(`已切换到项目“${project.project_name}”`)
  }

  const selectedStep = selection.step
  const projectCurrentStep = selectedProject ? getMobileProjectCurrentStep(selectedProject) : 1
  const completedCount = selectedProject ? getMobileProjectCompletedCount(selectedProject) : 0
  const projectLocked = isWorkflowManagedProject(selectedProject)
  const editorStep = parseMobileCreationStep(searchParams.get('edit'))

  useEffect(() => {
    const mainContent = document.getElementById('mobile-main-content')
    mainContent?.scrollTo({ top: 0, left: 0, behavior: 'auto' })
  }, [editorStep, selection.projectName])

  if (!loading && !loadError && selectedProject && editorStep === selectedStep && editorStep === 1) {
    return (
      <Suspense fallback={<CreationStudioSkeleton />}>
        <MobileCreationCopywriting
          key={selectedProject.project_name}
          project={selectedProject}
          onProjectUpdated={handleProjectUpdated}
          onExit={closeStepEditor}
        />
      </Suspense>
    )
  }

  if (!loading && !loadError && selectedProject && editorStep === selectedStep && editorStep === 2) {
    return (
      <Suspense fallback={<CreationStudioSkeleton />}>
        <MobileCreationTts
          project={selectedProject}
          onProjectUpdated={handleProjectUpdated}
          onExit={closeStepEditor}
        />
      </Suspense>
    )
  }

  if (!loading && !loadError && selectedProject && editorStep === selectedStep && editorStep === 3) {
    return (
      <Suspense fallback={<CreationStudioSkeleton />}>
        <MobileCreationAvatarVideo
          project={selectedProject}
          onProjectUpdated={handleProjectUpdated}
          onExit={closeStepEditor}
        />
      </Suspense>
    )
  }

  if (!loading && !loadError && selectedProject && editorStep === selectedStep && editorStep === 4) {
    return (
      <Suspense fallback={<CreationStudioSkeleton />}>
        <MobileCreationSmartEdit
          project={selectedProject}
          onProjectUpdated={handleProjectUpdated}
          onExit={closeStepEditor}
        />
      </Suspense>
    )
  }

  if (!loading && !loadError && selectedProject && editorStep === selectedStep && editorStep === 5) {
    return (
      <Suspense fallback={<CreationStudioSkeleton />}>
        <MobileCreationSubtitle
          project={selectedProject}
          onProjectUpdated={handleProjectUpdated}
          onExit={closeStepEditor}
        />
      </Suspense>
    )
  }

  if (!loading && !loadError && selectedProject && editorStep === selectedStep && editorStep === 6) {
    return (
      <Suspense fallback={<CreationStudioSkeleton />}>
        <MobileCreationBgm
          project={selectedProject}
          onProjectUpdated={handleProjectUpdated}
          onExit={closeStepEditor}
        />
      </Suspense>
    )
  }

  if (!loading && !loadError && selectedProject && editorStep === selectedStep && editorStep === 7) {
    return (
      <Suspense fallback={<CreationStudioSkeleton />}>
        <MobileCreationCover
          project={selectedProject}
          onProjectUpdated={handleProjectUpdated}
          onExit={closeStepEditor}
        />
      </Suspense>
    )
  }

  if (!loading && !loadError && selectedProject && editorStep === selectedStep && editorStep === 8) {
    return (
      <Suspense fallback={<CreationStudioSkeleton />}>
        <MobileCreationPublish
          project={selectedProject}
          onProjectUpdated={handleProjectUpdated}
          onExit={closeStepEditor}
        />
      </Suspense>
    )
  }

  return (
    <>
      <div className="mx-auto w-full max-w-3xl px-4 pb-[max(2rem,env(safe-area-inset-bottom))] pt-3 min-[640px]:px-6 min-[640px]:pt-5">
        <header className="flex items-start justify-between gap-4">
          <div>
            <p className="text-[12px] font-medium leading-4 text-violet-600">新建口播</p>
            <h2 className="mt-1 text-[22px] font-semibold leading-7 text-slate-950">全部步骤</h2>
            <p className="mt-1 max-w-xl text-[14px] font-normal leading-6 text-slate-500">
              选择项目，从当前进度继续完成 8 步创作。
            </p>
          </div>
          <button
            type="button"
            onClick={() => void loadProjects()}
            disabled={loading || creating || deleting}
            className="flex h-11 min-w-11 shrink-0 items-center justify-center rounded-xl text-slate-500 transition active:scale-95 active:bg-slate-100 disabled:cursor-not-allowed disabled:opacity-45 focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-slate-200"
            aria-label="刷新项目状态"
          >
            <RefreshCw
              size={19}
              className={loading ? 'animate-spin motion-reduce:animate-none' : ''}
              aria-hidden="true"
            />
          </button>
        </header>

        {loading ? (
          <CreationStudioSkeleton />
        ) : loadError ? (
          <LoadError message={loadError} onRetry={() => void loadProjects()} />
        ) : (
          <>
            <section className="mt-6 border-y border-slate-200 py-3" aria-label="项目选择">
              <div className="flex items-stretch gap-2">
                <button
                  type="button"
                  onClick={() => setPickerOpen((open) => !open)}
                  disabled={!sortedProjects.length || creating || deleting}
                  aria-expanded={pickerOpen}
                  className="flex min-h-12 min-w-0 flex-1 items-center gap-3 rounded-xl px-2 text-left transition active:bg-slate-100 disabled:cursor-not-allowed disabled:opacity-50 focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-violet-100"
                >
                  <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-violet-100 text-violet-700">
                    <FolderOpen size={20} aria-hidden="true" />
                  </span>
                  <span className="min-w-0 flex-1">
                    <span className="block text-[11px] font-medium leading-4 text-slate-400">当前项目</span>
                    <span className="mt-0.5 block truncate text-[14px] font-semibold leading-5 text-slate-950">
                      {selectedProject?.project_name || '还没有项目'}
                    </span>
                  </span>
                  <ChevronDown
                    size={18}
                    className={`shrink-0 text-slate-400 transition-transform ${pickerOpen ? 'rotate-180' : ''}`}
                    aria-hidden="true"
                  />
                </button>
                <button
                  type="button"
                  onClick={openCreateDialog}
                  disabled={creating || deleting}
                  className="flex h-12 min-w-12 items-center justify-center rounded-xl bg-violet-600 text-white shadow-md shadow-violet-200 transition active:scale-95 active:bg-violet-700 disabled:cursor-not-allowed disabled:opacity-45 focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-violet-200"
                  aria-label="新建项目"
                >
                  <Plus size={20} aria-hidden="true" />
                </button>
                <button
                  type="button"
                  onClick={() => {
                    if (selectedProject) setDeleteTarget(selectedProject)
                  }}
                  disabled={!selectedProject || projectLocked || creating || deleting}
                  className="flex h-12 min-w-12 items-center justify-center rounded-xl border border-slate-200 bg-white text-rose-600 transition active:scale-95 active:bg-rose-50 disabled:cursor-not-allowed disabled:text-slate-300 focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-rose-100"
                  aria-label={projectLocked ? '后台任务运行期间不能删除项目' : '删除当前项目'}
                >
                  <Trash2 size={19} aria-hidden="true" />
                </button>
              </div>

              {pickerOpen ? (
                <div className="mt-3 max-h-[44dvh] overflow-y-auto border-t border-slate-200 pt-2" aria-label="项目列表">
                  {sortedProjects.map((project) => {
                    const active = project.project_name === selection.projectName
                    const locked = isWorkflowManagedProject(project)
                    const currentStep = getMobileProjectCurrentStep(project)
                    const projectCompleted = getMobileProjectCompletedCount(project)
                    return (
                      <button
                        key={project.project_name}
                        type="button"
                        onClick={() => selectProject(project)}
                        aria-current={active ? 'true' : undefined}
                        className={`flex min-h-[64px] w-full items-center gap-3 border-b border-slate-100 px-2 py-2 text-left transition last:border-b-0 active:bg-slate-100 focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-inset focus-visible:ring-violet-100 ${
                          active ? 'bg-violet-50/70' : ''
                        }`}
                      >
                        <span className={`flex h-9 w-9 shrink-0 items-center justify-center rounded-xl ${
                          active ? 'bg-violet-600 text-white' : 'bg-slate-100 text-slate-500'
                        }`}>
                          {active ? <Check size={17} aria-hidden="true" /> : <FolderOpen size={17} aria-hidden="true" />}
                        </span>
                        <span className="min-w-0 flex-1">
                          <span className="flex min-w-0 items-center gap-2">
                            <span className="truncate text-[14px] font-semibold leading-5 text-slate-900">{project.project_name}</span>
                            {locked ? <LockKeyhole size={13} className="shrink-0 text-amber-600" aria-label="后台任务管理中" /> : null}
                          </span>
                          <span className="mt-1 block text-[12px] font-normal leading-5 text-slate-500">
                            {projectCompleted}/8 步已完成 · 当前第 {currentStep} 步
                          </span>
                        </span>
                      </button>
                    )
                  })}
                </div>
              ) : null}
            </section>

            {selectedProject ? (
              <>
                <ProjectProgress
                  project={selectedProject}
                  currentStep={projectCurrentStep}
                  completedCount={completedCount}
                  locked={projectLocked}
                />

                <section className="mt-8" aria-labelledby="mobile-creation-steps">
                  <div className="mb-3 flex items-end justify-between gap-3">
                    <div>
                      <h3 id="mobile-creation-steps" className="text-[18px] font-semibold leading-6 text-slate-950">
                        创作步骤
                      </h3>
                      <p className="mt-1 text-[12px] font-normal leading-5 text-slate-500">
                        当前第 {selectedStep} 步，点选后查看保存状态。
                      </p>
                    </div>
                    <span className="shrink-0 text-[12px] font-medium leading-4 text-slate-400">
                      {completedCount}/8
                    </span>
                  </div>

                  <ol className="border-t border-slate-200">
                    {MOBILE_CREATION_STEPS.map((definition) => {
                      const stepData = getMobileCreationStepData(selectedProject, definition.index)
                      const status = getMobileCreationStepStatus(stepData)
                      const selected = definition.index === selectedStep
                      const current = definition.index === projectCurrentStep
                      const summaries = getMobileCreationStepSummary(definition, stepData)
                      const persistedError = readPersistedError(stepData.error_message, definition.index)
                      return (
                        <li key={definition.key} className="border-b border-slate-200">
                          <button
                            type="button"
                            onClick={() => setSelection(selectedProject.project_name, definition.index)}
                            aria-expanded={selected}
                            aria-controls={selected ? `mobile-step-detail-${definition.index}` : undefined}
                            className={`flex min-h-[78px] w-full items-center gap-3 px-2 py-3 text-left transition active:bg-slate-100 focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-inset focus-visible:ring-violet-100 ${
                              selected ? 'bg-violet-50/60' : ''
                            }`}
                          >
                            <StepMarker index={definition.index} status={status} selected={selected} />
                            <span className="min-w-0 flex-1">
                              <span className="flex flex-wrap items-center gap-x-2 gap-y-1">
                                <span className="text-[14px] font-semibold leading-5 text-slate-950">{definition.name}</span>
                                {current ? (
                                  <span className="rounded-full bg-violet-100 px-2 py-0.5 text-[11px] font-medium leading-4 text-violet-700">
                                    当前进度
                                  </span>
                                ) : null}
                              </span>
                              <span className="mt-1 block truncate text-[12px] font-normal leading-5 text-slate-500">
                                {definition.description}
                              </span>
                            </span>
                            <span className={`shrink-0 text-[11px] font-semibold leading-4 ${stepStatusTextClass(status)}`}>
                              {mobileCreationStepStatusLabel(status)}
                            </span>
                          </button>

                          {selected ? (
                            <div
                              id={`mobile-step-detail-${definition.index}`}
                              className="bg-violet-50/35 px-4 pb-5 pl-[3.75rem]"
                            >
                              <ul className="space-y-2 border-l-2 border-violet-200 pl-3">
                                {summaries.map((summary) => (
                                  <li key={summary} className="text-[12px] font-normal leading-5 text-slate-600">
                                    {summary}
                                  </li>
                                ))}
                              </ul>

                              {status === 'error' ? (
                                <div className="mt-3 flex items-start gap-2 rounded-xl bg-rose-50 px-3 py-2.5 text-[12px] font-medium leading-5 text-rose-700" role="alert">
                                  <AlertCircle size={15} className="mt-0.5 shrink-0" aria-hidden="true" />
                                  <span>{persistedError || '后端记录该步骤需要处理，请在继续前检查。'}</span>
                                </div>
                              ) : null}

                              {status === 'processing' ? (
                                <div className="mt-3 flex items-start gap-2 rounded-xl bg-amber-50 px-3 py-2.5 text-[12px] font-medium leading-5 text-amber-800">
                                  <Clock3 size={15} className="mt-0.5 shrink-0" aria-hidden="true" />
                                  <span>后端状态为处理中；本页不会估算进度或完成时间。</span>
                                </div>
                              ) : null}

                              <div className="mt-4 border-t border-violet-100 pt-3">
                                <p className="text-[12px] font-normal leading-5 text-slate-500">
                                  此步骤支持在手机继续编辑，保存后会同步到服务器。
                                </p>
                                <div className="mt-2 flex flex-wrap gap-2">
                                  <button
                                    type="button"
                                    onClick={() => openStepEditor(definition.index)}
                                    disabled={projectLocked}
                                    className="inline-flex min-h-11 items-center justify-center rounded-xl bg-violet-600 px-4 text-[14px] font-semibold leading-5 text-white shadow-sm shadow-violet-200 transition active:scale-[0.98] active:bg-violet-700 disabled:cursor-not-allowed disabled:bg-slate-200 disabled:text-slate-400 disabled:shadow-none focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-violet-200"
                                  >
                                    在手机编辑此步
                                  </button>
                                  {status === 'processing' || projectLocked ? (
                                    <Link
                                      to="/tasks"
                                      className="inline-flex min-h-11 items-center justify-center rounded-xl px-3 text-[13px] font-semibold leading-5 text-amber-700 transition active:bg-amber-50 focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-amber-100"
                                    >
                                      查看后台任务
                                    </Link>
                                  ) : null}
                                  <Link
                                    to="/download"
                                    className="inline-flex min-h-11 items-center justify-center gap-2 rounded-xl px-3 text-[13px] font-semibold leading-5 text-violet-700 transition active:bg-violet-50 focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-violet-100"
                                  >
                                    <MonitorUp size={15} aria-hidden="true" />
                                    到电脑端继续
                                  </Link>
                                </div>
                              </div>
                            </div>
                          ) : null}
                        </li>
                      )
                    })}
                  </ol>
                </section>
              </>
            ) : (
              <EmptyProjects onCreate={openCreateDialog} />
            )}
          </>
        )}
      </div>

      <CreateProjectDialog
        open={createOpen}
        name={createName}
        error={createError}
        busy={creating}
        onNameChange={(value) => {
          setCreateName(value)
          if (createError) setCreateError('')
        }}
        onCancel={closeCreateDialog}
        onSubmit={() => void handleCreateProject()}
      />

      <ConfirmDialogB
        open={Boolean(deleteTarget)}
        title="删除口播项目"
        description={deleteTarget
          ? `确定删除“${deleteTarget.project_name}”吗？项目步骤和已保存状态将一并移除。`
          : undefined}
        confirmLabel="确认删除"
        busyLabel="删除中..."
        busy={deleting}
        tone="danger"
        onCancel={() => {
          if (!deleting) setDeleteTarget(null)
        }}
        onConfirm={handleDeleteProject}
      />
    </>
  )
}

function ProjectProgress({
  project,
  currentStep,
  completedCount,
  locked,
}: {
  project: ProjectState
  currentStep: number
  completedCount: number
  locked: boolean
}) {
  const currentDefinition = MOBILE_CREATION_STEPS[currentStep - 1]
  const batchStatus = batchStatusLabel(project.batch_context?.item?.status)

  return (
    <section className="mt-7" aria-labelledby="mobile-project-progress">
      <div className="flex items-start gap-4">
        <span className="flex h-14 w-14 shrink-0 items-center justify-center rounded-2xl bg-slate-950 text-[20px] font-bold leading-7 text-white">
          {currentStep}
        </span>
        <div className="min-w-0 flex-1">
          <p className="text-[12px] font-medium leading-4 text-violet-600">当前真实进度</p>
          <h3 id="mobile-project-progress" className="mt-1 text-[20px] font-semibold leading-7 text-slate-950">
            {completedCount === 8 ? '8 个步骤均已完成' : `第 ${currentStep} 步 · ${currentDefinition.name}`}
          </h3>
          <p className="mt-1 text-[12px] font-normal leading-5 text-slate-500">
            已完成 {completedCount}/8 步 · 最近更新 {formatProjectTime(project.last_updated)}
          </p>
        </div>
      </div>

      <div className="mt-4 grid grid-cols-8 gap-1" aria-label={`已完成 ${completedCount} 个步骤`}>
        {MOBILE_CREATION_STEPS.map((definition) => {
          const status = getMobileCreationStepStatus(project.steps?.[definition.key])
          return (
            <span
              key={definition.key}
              className={`h-1.5 rounded-full ${
                status === 'completed'
                  ? 'bg-emerald-500'
                  : definition.index === currentStep
                    ? 'bg-violet-600'
                    : status === 'error'
                      ? 'bg-rose-500'
                      : 'bg-slate-200'
              }`}
            />
          )
        })}
      </div>

      {locked ? (
        <div className="mt-4 flex items-start gap-3 border-y border-amber-200 bg-amber-50/70 py-3">
          <LockKeyhole size={18} className="mt-0.5 shrink-0 text-amber-700" aria-hidden="true" />
          <div className="min-w-0 flex-1">
            <p className="text-[14px] font-semibold leading-5 text-amber-900">后台任务管理中{batchStatus ? ` · ${batchStatus}` : ''}</p>
            <p className="mt-1 text-[12px] font-normal leading-5 text-amber-800">
              可查看真实步骤状态，但任务运行期间不能删除或在手机上修改项目。
            </p>
          </div>
          <Link
            to="/tasks"
            className="inline-flex min-h-11 shrink-0 items-center justify-center rounded-xl px-2 text-[13px] font-semibold leading-5 text-amber-800 transition active:bg-amber-100 focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-amber-100"
          >
            查看任务
          </Link>
        </div>
      ) : null}
    </section>
  )
}

function StepMarker({
  index,
  status,
  selected,
}: {
  index: number
  status: MobileCreationStepStatus
  selected: boolean
}) {
  const base = selected
    ? 'bg-violet-600 text-white'
    : status === 'completed'
      ? 'bg-emerald-100 text-emerald-700'
      : status === 'processing'
        ? 'bg-amber-100 text-amber-700'
        : status === 'error'
          ? 'bg-rose-100 text-rose-700'
          : 'bg-slate-100 text-slate-500'

  return (
    <span className={`flex h-10 w-10 shrink-0 items-center justify-center rounded-xl text-[14px] font-semibold leading-5 ${base}`}>
      {status === 'completed' ? (
        <Check size={17} aria-hidden="true" />
      ) : status === 'processing' ? (
        <Loader2 size={17} className="animate-spin motion-reduce:animate-none" aria-hidden="true" />
      ) : status === 'error' ? (
        <AlertCircle size={17} aria-hidden="true" />
      ) : status === 'draft' ? (
        <PencilLine size={16} aria-hidden="true" />
      ) : (
        index
      )}
    </span>
  )
}

function stepStatusTextClass(status: MobileCreationStepStatus) {
  if (status === 'completed') return 'text-emerald-700'
  if (status === 'processing') return 'text-amber-700'
  if (status === 'error') return 'text-rose-700'
  if (status === 'draft') return 'text-violet-700'
  return 'text-slate-400'
}

function CreationStudioSkeleton() {
  return (
    <div className="mt-7" role="status" aria-label="正在加载创作项目">
      <div className="h-20 animate-pulse border-y border-slate-200 bg-slate-100" />
      <div className="mt-8 flex items-center gap-4">
        <div className="h-14 w-14 animate-pulse rounded-2xl bg-slate-200" />
        <div className="flex-1 space-y-2">
          <div className="h-3 w-24 animate-pulse rounded bg-slate-200" />
          <div className="h-5 w-2/3 animate-pulse rounded bg-slate-200" />
          <div className="h-3 w-1/2 animate-pulse rounded bg-slate-100" />
        </div>
      </div>
      <div className="mt-8 border-t border-slate-200">
        {Array.from({ length: 6 }, (_, index) => (
          <div key={index} className="flex min-h-[76px] items-center gap-3 border-b border-slate-200 px-2">
            <div className="h-10 w-10 animate-pulse rounded-xl bg-slate-200" />
            <div className="flex-1 space-y-2">
              <div className="h-4 w-1/3 animate-pulse rounded bg-slate-200" />
              <div className="h-3 w-2/3 animate-pulse rounded bg-slate-100" />
            </div>
          </div>
        ))}
      </div>
    </div>
  )
}

function LoadError({ message, onRetry }: { message: string; onRetry: () => void }) {
  return (
    <div className="mt-8 border-y border-rose-100 bg-rose-50/60 py-8 text-center" role="alert">
      <AlertCircle size={27} className="mx-auto text-rose-500" aria-hidden="true" />
      <p className="mx-auto mt-3 max-w-md px-4 text-[14px] font-medium leading-6 text-rose-700">{message}</p>
      <button
        type="button"
        onClick={onRetry}
        className="mt-4 inline-flex min-h-11 items-center justify-center gap-2 rounded-xl border border-rose-200 bg-white px-5 text-[14px] font-semibold leading-5 text-rose-700 transition active:scale-[0.98] active:bg-rose-50 focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-rose-100"
      >
        <RefreshCw size={17} aria-hidden="true" />
        重新加载
      </button>
    </div>
  )
}

function EmptyProjects({ onCreate }: { onCreate: () => void }) {
  return (
    <section className="mt-9 border-y border-dashed border-slate-300 py-12 text-center">
      <span className="mx-auto flex h-14 w-14 items-center justify-center rounded-2xl bg-slate-100 text-slate-400">
        <FolderOpen size={26} aria-hidden="true" />
      </span>
      <h3 className="mt-4 text-[20px] font-semibold leading-7 text-slate-900">还没有口播项目</h3>
      <p className="mx-auto mt-2 max-w-sm px-4 text-[14px] font-normal leading-6 text-slate-500">
        新建项目后，服务器会创建完整的 8 步状态，刷新页面也能继续查看。
      </p>
      <button
        type="button"
        onClick={onCreate}
        className="mt-5 inline-flex min-h-12 items-center justify-center gap-2 rounded-2xl bg-violet-600 px-6 text-[14px] font-semibold leading-5 text-white shadow-lg shadow-violet-200 transition active:scale-[0.98] active:bg-violet-700 focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-violet-200"
      >
        <Plus size={18} aria-hidden="true" />
        新建项目
      </button>
    </section>
  )
}

function CreateProjectDialog({
  open,
  name,
  error,
  busy,
  onNameChange,
  onCancel,
  onSubmit,
}: {
  open: boolean
  name: string
  error: string
  busy: boolean
  onNameChange: (value: string) => void
  onCancel: () => void
  onSubmit: () => void
}) {
  const titleId = useId()
  const descriptionId = useId()
  const inputRef = useRef<HTMLInputElement | null>(null)

  useEffect(() => {
    if (!open) return
    const previousOverflow = document.body.style.overflow
    document.body.style.overflow = 'hidden'
    const frame = window.requestAnimationFrame(() => inputRef.current?.focus())
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape' && !busy) onCancel()
    }
    window.addEventListener('keydown', handleKeyDown)
    return () => {
      window.cancelAnimationFrame(frame)
      window.removeEventListener('keydown', handleKeyDown)
      document.body.style.overflow = previousOverflow
    }
  }, [busy, onCancel, open])

  if (!open) return null

  const submit = (event: FormEvent) => {
    event.preventDefault()
    onSubmit()
  }

  return (
    <ModalPortal>
      <div
        className="fixed inset-0 z-[120] flex items-end bg-black/40 px-3 pb-[max(0.75rem,env(safe-area-inset-bottom))] pt-[max(1rem,env(safe-area-inset-top))] backdrop-blur-sm min-[640px]:items-center min-[640px]:justify-center"
        onClick={() => {
          if (!busy) onCancel()
        }}
      >
        <form
          role="dialog"
          aria-modal="true"
          aria-labelledby={titleId}
          aria-describedby={descriptionId}
          onSubmit={submit}
          onClick={(event) => event.stopPropagation()}
          className="w-full max-w-md rounded-[1.75rem] bg-white px-5 pb-5 pt-6 shadow-2xl min-[640px]:px-7 min-[640px]:pb-7"
        >
          <div className="flex items-start gap-3">
            <div className="min-w-0 flex-1">
              <h3 id={titleId} className="text-[20px] font-semibold leading-7 text-slate-950">新建口播项目</h3>
              <p id={descriptionId} className="mt-1 text-[14px] font-normal leading-6 text-slate-500">
                创建后会切换到新项目，并由服务器保存 8 个步骤状态。
              </p>
            </div>
            <button
              type="button"
              onClick={onCancel}
              disabled={busy}
              className="flex h-11 min-w-11 shrink-0 items-center justify-center rounded-full text-slate-400 transition active:bg-slate-100 disabled:cursor-not-allowed disabled:opacity-45 focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-slate-200"
              aria-label="关闭新建项目对话框"
            >
              <X size={20} aria-hidden="true" />
            </button>
          </div>

          <label htmlFor={`${titleId}-name`} className="mt-6 block text-[14px] font-semibold leading-5 text-slate-800">
            项目名称
          </label>
          <input
            ref={inputRef}
            id={`${titleId}-name`}
            value={name}
            onChange={(event) => onNameChange(event.target.value)}
            disabled={busy}
            autoComplete="off"
            placeholder="例如：夏季新品口播"
            aria-invalid={Boolean(error)}
            aria-describedby={error ? `${titleId}-error` : descriptionId}
            className="mt-2 h-12 w-full rounded-xl border border-slate-300 bg-white px-4 text-[16px] font-normal leading-6 text-slate-900 outline-none transition placeholder:text-slate-300 focus:border-violet-500 focus:ring-4 focus:ring-violet-100 disabled:cursor-not-allowed disabled:bg-slate-50"
          />
          {error ? (
            <p id={`${titleId}-error`} className="mt-2 text-[12px] font-medium leading-5 text-rose-600" role="alert">
              {error}
            </p>
          ) : null}

          <div className="mt-6 grid grid-cols-2 gap-3">
            <button
              type="button"
              onClick={onCancel}
              disabled={busy}
              className="h-12 rounded-xl border border-slate-200 bg-white px-4 text-[14px] font-semibold leading-5 text-slate-600 transition active:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-45 focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-slate-200"
            >
              取消
            </button>
            <button
              type="submit"
              disabled={busy}
              className="flex h-12 items-center justify-center gap-2 rounded-xl bg-violet-600 px-4 text-[14px] font-semibold leading-5 text-white transition active:bg-violet-700 disabled:cursor-not-allowed disabled:opacity-55 focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-violet-200"
            >
              {busy ? <Loader2 size={17} className="animate-spin motion-reduce:animate-none" aria-hidden="true" /> : <Plus size={17} aria-hidden="true" />}
              {busy ? '创建中...' : '创建项目'}
            </button>
          </div>
        </form>
      </div>
    </ModalPortal>
  )
}

function formatProjectTime(value: string) {
  const date = new Date(String(value || '').replace(' ', 'T'))
  if (!Number.isFinite(date.getTime())) return value || '未知'
  return date.toLocaleString('zh-CN', {
    month: 'numeric',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  })
}

function batchStatusLabel(value: unknown) {
  const status = typeof value === 'string' ? value.trim().toLowerCase() : ''
  const labels: Record<string, string> = {
    queued: '排队中',
    pending: '等待中',
    running: '运行中',
    processing: '处理中',
    paused: '已暂停',
    cancelling: '取消中',
    completed: '已完成',
    failed: '失败',
    cancelled: '已取消',
  }
  return labels[status] || ''
}

function readPersistedError(value: unknown, stepIndex: number) {
  const message = typeof value === 'string' ? value.trim() : ''
  if (!message || stepIndex !== 2) return message
  return friendlyTtsTaskError(message)
}
