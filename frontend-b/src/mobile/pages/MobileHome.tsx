import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  AlertCircle,
  ArrowRight,
  CheckCircle2,
  Clapperboard,
  ClipboardList,
  Clock3,
  Play,
  Plus,
} from 'lucide-react'
import { useNavigate } from 'react-router-dom'

import {
  getProjectsSummary,
  resolveProjectCoverUrl,
  type ProjectSummary,
} from '../../api/works'
import { listMyTasks, type TaskResult } from '../../api/tasks'
import {
  selectHomeActiveTask,
  taskPrimaryMessage,
  taskProgressPercent,
  taskStatusLabel,
  taskStepLabel,
  taskTypeLabel,
} from '../mobileTaskPresentation'

type HomeData = {
  projects: ProjectSummary[]
  tasks: TaskResult<unknown>[]
}

const EMPTY_HOME_DATA: HomeData = {
  projects: [],
  tasks: [],
}

function timestamp(value: string | null | undefined) {
  const parsed = Date.parse(String(value || ''))
  return Number.isFinite(parsed) ? parsed : 0
}

function sortProjects(items: ProjectSummary[]) {
  return [...items].sort((left, right) => (
    timestamp(right.updated_at || right.created_at) - timestamp(left.updated_at || left.created_at)
  ))
}

function isEditableProject(item: ProjectSummary) {
  return !item.batch_running && item.project_status !== 'batch_running'
}

function errorMessage(error: unknown, fallback: string) {
  return error instanceof Error && error.message ? error.message : fallback
}

function creationPath(project: ProjectSummary) {
  const totalSteps = Math.max(1, Number(project.total_steps) || 8)
  const step = Math.max(1, Math.min(totalSteps, Number(project.current_step) || 1))
  const params = new URLSearchParams({
    project: project.project_name,
    step: String(step),
    edit: String(step),
  })
  return `/creation?${params.toString()}`
}

export default function MobileHome() {
  const navigate = useNavigate()
  const requestVersion = useRef(0)
  const [data, setData] = useState<HomeData>(EMPTY_HOME_DATA)
  const [loading, setLoading] = useState(true)
  const [projectError, setProjectError] = useState('')
  const [taskError, setTaskError] = useState('')

  const loadHome = useCallback(async () => {
    const version = ++requestVersion.current
    setLoading(true)
    setProjectError('')
    setTaskError('')

    const [projectsResult, tasksResult] = await Promise.allSettled([
      getProjectsSummary(),
      listMyTasks({ limit: 100 }),
    ])
    if (version !== requestVersion.current) return

    setData({
      projects: projectsResult.status === 'fulfilled' ? projectsResult.value : [],
      tasks: tasksResult.status === 'fulfilled' ? tasksResult.value.tasks ?? [] : [],
    })
    if (projectsResult.status === 'rejected') {
      setProjectError(errorMessage(projectsResult.reason, '项目加载失败，请稍后重试。'))
    }
    if (tasksResult.status === 'rejected') {
      setTaskError(errorMessage(tasksResult.reason, '任务状态加载失败，请稍后重试。'))
    }
    setLoading(false)
  }, [])

  useEffect(() => {
    void loadHome()
    return () => {
      requestVersion.current += 1
    }
  }, [loadHome])

  const projects = useMemo(
    () => sortProjects(data.projects.filter(isEditableProject)),
    [data.projects],
  )
  const continuableProject = useMemo(
    () => (
      projects.find((item) => item.completed_steps < item.total_steps || !item.has_final_video)
      ?? projects[0]
      ?? null
    ),
    [projects],
  )
  const recentWorks = useMemo(
    () => projects.filter((item) => item.has_final_video).slice(0, 4),
    [projects],
  )
  const activeTask = useMemo(() => selectHomeActiveTask(data.tasks), [data.tasks])

  return (
    <div className="mx-auto w-full max-w-3xl px-[17px] pb-7 pt-[10px] min-[640px]:px-6 min-[640px]:pt-5">
      <section aria-labelledby="home-active-task">
        <h2 id="home-active-task" className="sr-only">当前后台任务</h2>

        {loading ? (
          <ActiveTaskSkeleton />
        ) : taskError ? (
          <InlineError
            message={taskError}
            actionLabel="重新加载"
            onAction={() => void loadHome()}
          />
        ) : activeTask ? (
          <ActiveTask task={activeTask} onOpen={() => navigate(`/tasks/${encodeURIComponent(activeTask.task_id)}`)} />
        ) : (
          <button
            type="button"
            onClick={() => navigate('/tasks')}
            className="flex min-h-[58px] w-full items-center gap-3 rounded-xl border border-slate-200 bg-white px-3 text-left"
          >
            <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-slate-100 text-slate-400">
              <CheckCircle2 size={19} aria-hidden="true" />
            </span>
            <span className="min-w-0 flex-1">
              <span className="block text-[14px] font-semibold text-slate-800">暂无正在处理的任务</span>
              <span className="mt-0.5 block text-[11px] font-medium text-slate-500">新任务开始后会显示在这里</span>
            </span>
            <span className="text-[13px] font-semibold text-violet-600">查看</span>
          </button>
        )}
      </section>

      <section className="mt-[21px]" aria-labelledby="home-continue">
        <h2 id="home-continue" className="text-[20.75px] font-[550] leading-[30px] text-slate-950">继续创作</h2>

        {loading ? (
          <ProjectSkeleton />
        ) : projectError ? (
          <div className="mt-4">
            <InlineError
              message={projectError}
              actionLabel="重新加载"
              onAction={() => void loadHome()}
            />
          </div>
        ) : continuableProject ? (
          <ContinueProject
            project={continuableProject}
            onContinue={() => navigate(creationPath(continuableProject))}
          />
        ) : (
          <div className="mt-4 rounded-xl border border-dashed border-slate-300 bg-white px-5 py-7 text-center">
            <Clapperboard size={26} className="mx-auto text-slate-300" aria-hidden="true" />
            <p className="mt-3 text-sm font-semibold text-slate-800">还没有可继续的项目</p>
            <p className="mt-1 text-xs font-medium leading-5 text-slate-500">新建口播后，草稿会自动保存在这里。</p>
          </div>
        )}

        <button
          type="button"
          onClick={() => navigate('/creation?step=1&new=1')}
          className="mt-3.5 flex h-[47px] w-full items-center justify-center gap-2 rounded-lg bg-gradient-to-r from-violet-600 to-violet-700 px-5 text-[16px] font-[550] text-white shadow-[0_6px_16px_rgba(124,58,237,0.18)] transition active:scale-[0.985] focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-violet-200"
        >
          <Plus size={20} aria-hidden="true" />
          新建口播
        </button>
      </section>

      <section className="mt-1" aria-labelledby="home-recent-works">
        <div className="flex items-end justify-between gap-3">
          <h2 id="home-recent-works" className="text-[18px] font-semibold leading-6 text-slate-950">最近作品</h2>
          <button
            type="button"
            onClick={() => navigate('/works')}
            className="flex min-h-11 items-center gap-1 px-1 text-[13px] font-semibold text-violet-600 transition active:scale-[0.97] focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-violet-100"
          >
            查看全部
            <ArrowRight size={14} aria-hidden="true" />
          </button>
        </div>

        {loading ? (
          <div className="mt-4 grid grid-cols-2 gap-3 min-[640px]:grid-cols-4">
            {[0, 1, 2, 3].map((item) => (
              <div key={item} className="animate-pulse">
                <div className="aspect-square rounded-lg bg-slate-200" />
                <div className="mt-3 h-4 w-4/5 rounded bg-slate-200" />
              </div>
            ))}
          </div>
        ) : projectError ? (
          <p className="mt-4 text-sm font-semibold text-slate-500">项目恢复后即可查看最近作品。</p>
        ) : recentWorks.length ? (
          <div className="mt-3 grid grid-cols-2 gap-x-3 gap-y-6 min-[640px]:grid-cols-4 min-[640px]:gap-4">
            {recentWorks.slice(0, 2).map((project) => (
              <RecentWork
                key={project.project_name}
                project={project}
                onOpen={() => navigate(`/works/${encodeURIComponent(project.project_name)}`)}
              />
            ))}
          </div>
        ) : (
          <div className="mt-4 border-y border-slate-200 py-8 text-center">
            <Play size={25} className="mx-auto text-slate-300" aria-hidden="true" />
            <p className="mt-3 text-sm font-normal text-slate-700">完成的作品会出现在这里</p>
          </div>
        )}
      </section>
    </div>
  )
}

function ActiveTask({
  task,
  onOpen,
}: {
  task: TaskResult<unknown>
  onOpen: () => void
}) {
  const progress = taskProgressPercent(task)
  const step = taskStepLabel(task.step_key)
  const status = String(task.status).toLowerCase()

  return (
    <button
      type="button"
      onClick={onOpen}
      className="group w-full rounded-xl border border-slate-200 bg-white px-3 py-2.5 text-left transition active:scale-[0.99] focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-violet-100"
    >
      <div className="flex items-center gap-3">
        <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-violet-50 text-violet-600">
          {['pending', 'queued', 'paused'].includes(status)
            ? <Clock3 size={18} aria-hidden="true" />
            : <ClipboardList size={18} aria-hidden="true" />}
        </span>
        <span className="min-w-0 flex-1">
          <span className="flex items-center gap-2">
            <span className="block truncate text-[14px] font-semibold text-slate-950">
              {taskPrimaryMessage(task) || step || taskTypeLabel(task.task_type)}
            </span>
            <span className="text-[13px] font-medium text-slate-500">
              · {progress === null ? taskStatusLabel(task) : `${progress}%`}
            </span>
          </span>

          <span className="mt-2 flex items-center gap-3">
            <span
              className="mr-4 block h-1.5 flex-1 overflow-hidden rounded-full bg-slate-100"
              role={progress === null ? undefined : 'progressbar'}
              aria-label={progress === null ? undefined : '任务处理进度'}
              aria-valuemin={progress === null ? undefined : 0}
              aria-valuemax={progress === null ? undefined : 100}
              aria-valuenow={progress ?? undefined}
            >
              <span
                className={`block h-full rounded-full bg-violet-600 ${
                  progress === null ? 'mobile-session-progress w-1/3' : 'transition-[width] duration-500'
                }`}
                style={progress === null ? undefined : { width: `${progress}%` }}
              />
            </span>
          </span>
        </span>
        <span className="shrink-0 text-[14px] font-semibold text-violet-600">查看</span>
      </div>
    </button>
  )
}

function ContinueProject({
  project,
  onContinue,
}: {
  project: ProjectSummary
  onContinue: () => void
}) {
  const totalSteps = Math.max(1, Number(project.total_steps) || 8)
  const currentStep = Math.max(1, Math.min(totalSteps, Number(project.current_step) || 1))

  return (
    <div className="mt-[13px] rounded-xl border border-slate-200 bg-white px-[10px] pb-[13px] pt-[10px]">
      <div className="grid min-h-[224px] grid-cols-[1.28fr_1fr] gap-[15px]">
        <ProjectCover project={project} className="h-[224px] w-full rounded-lg" />
        <div className="flex min-w-0 translate-y-1.5 flex-col justify-center py-4 pr-3">
          <p className="-translate-y-1 truncate whitespace-nowrap text-[16px] font-semibold leading-6 text-slate-950">
            {project.publish_title || project.project_name}
          </p>
          <p className="mt-3 -translate-y-1 text-[14px] font-medium text-slate-500">
            第 {currentStep}/{totalSteps} 步
            {project.status_label ? ` · ${project.status_label}` : ''}
          </p>
          <button
            type="button"
            onClick={onContinue}
            className="relative mt-[29px] flex h-11 w-[124px] max-w-full items-center justify-center px-3 text-[15px] font-semibold text-white transition before:absolute before:inset-x-0 before:inset-y-[3px] before:rounded-lg before:bg-violet-600 active:scale-[0.98] focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-violet-200"
          >
            <span className="relative">继续创作</span>
          </button>
        </div>
      </div>
    </div>
  )
}

function RecentWork({
  project,
  onOpen,
}: {
  project: ProjectSummary
  onOpen: () => void
}) {
  const completed = project.status_label === '已完成'
    || project.completed_steps >= project.total_steps

  return (
    <button
      type="button"
      onClick={onOpen}
      className="group min-h-11 min-w-0 text-left focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-violet-100"
    >
      <ProjectCover
        project={project}
        className="aspect-[1.04/1] w-full overflow-hidden rounded-lg transition group-active:scale-[0.985]"
      />
      <span className="mt-2 block truncate text-[14px] font-semibold text-slate-900">
        {project.publish_title || project.project_name}
      </span>
      <span className={`mt-1 flex items-center gap-1.5 text-[12px] font-medium ${
        completed ? 'text-emerald-600' : 'text-blue-600'
      }`}>
        {completed
          ? <CheckCircle2 size={14} aria-hidden="true" />
          : <Clock3 size={14} aria-hidden="true" />}
        {completed ? '已完成' : '制作中'}
      </span>
    </button>
  )
}

function ProjectCover({
  project,
  className,
}: {
  project: ProjectSummary
  className: string
}) {
  const [failed, setFailed] = useState(false)

  useEffect(() => {
    setFailed(false)
  }, [project.project_name, project.updated_at])

  if (!project.has_cover || failed) {
    return (
      <div className={`flex items-center justify-center bg-slate-100 text-slate-300 ${className}`}>
        <Clapperboard size={34} strokeWidth={1.6} aria-hidden="true" />
      </div>
    )
  }

  return (
    <img
      src={resolveProjectCoverUrl(project.project_name, project.updated_at)}
      alt=""
      loading="lazy"
      onError={() => setFailed(true)}
      className={`object-cover ${className}`}
    />
  )
}

function ActiveTaskSkeleton() {
  return (
    <div className="animate-pulse rounded-xl border border-slate-200 bg-white px-3 py-3">
      <div className="flex items-center gap-3">
        <div className="h-9 w-9 rounded-lg bg-slate-200" />
        <div className="flex-1">
          <div className="h-3.5 w-2/3 rounded bg-slate-200" />
          <div className="mt-2 h-1.5 w-full rounded bg-slate-200" />
        </div>
      </div>
    </div>
  )
}

function ProjectSkeleton() {
  return (
    <div className="mt-4 grid min-h-[248px] animate-pulse grid-cols-2 gap-4 rounded-xl border border-slate-200 bg-white p-3">
      <div className="rounded-lg bg-slate-200" />
      <div className="flex flex-col justify-center px-4">
        <div className="h-5 w-full rounded bg-slate-200" />
        <div className="mt-3 h-3 w-2/3 rounded bg-slate-200" />
        <div className="mt-5 h-11 rounded-xl bg-slate-200" />
      </div>
    </div>
  )
}

function InlineError({
  message,
  actionLabel,
  onAction,
}: {
  message: string
  actionLabel: string
  onAction: () => void
}) {
  return (
    <div className="flex min-h-28 items-center gap-3 rounded-2xl border border-rose-200 bg-rose-50/80 px-4 py-4">
      <AlertCircle size={21} className="shrink-0 text-rose-500" aria-hidden="true" />
      <div className="min-w-0 flex-1">
        <p className="line-clamp-2 text-sm font-semibold leading-5 text-rose-800">{message}</p>
        <button
          type="button"
          onClick={onAction}
          className="mt-2 min-h-11 rounded-xl px-1 text-sm font-semibold text-rose-700 underline decoration-rose-300 underline-offset-4 focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-rose-100"
        >
          {actionLabel}
        </button>
      </div>
    </div>
  )
}
