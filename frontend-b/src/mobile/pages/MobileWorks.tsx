import { useEffect, useMemo, useState } from 'react'
import {
  Clapperboard,
  Eye,
  Film,
  Loader2,
  MoreHorizontal,
  PencilLine,
  Play,
  Plus,
  RefreshCw,
  Trash2,
} from 'lucide-react'
import { Link, useNavigate } from 'react-router-dom'

import { deleteProject } from '../../api/project'
import {
  getProjectsSummary,
  resolveProjectCoverUrl,
  type ProjectSummary,
} from '../../api/works'
import ConfirmDialogB from '../../features/feedback/ConfirmDialogB'
import ModalPortal from '../../features/feedback/ModalPortal'
import { useToast } from '../../features/feedback/ToastContext'
import { isWorkflowManagedProject } from '../../features/workflows/workflowProjectAccess'
import MobilePrimaryTopBar, {
  mobilePrimaryTopBarActionClassName,
} from '../components/MobilePrimaryTopBar'

type WorksFilter = 'all' | 'unpublished' | 'published'

function isPublished(item: ProjectSummary) {
  return item.status_label === '已发布'
}

export default function MobileWorks() {
  const navigate = useNavigate()
  const { showError, showInfo, showSuccess } = useToast()
  const [items, setItems] = useState<ProjectSummary[]>([])
  const [filter, setFilter] = useState<WorksFilter>('all')
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [reloadKey, setReloadKey] = useState(0)
  const [actionItem, setActionItem] = useState<ProjectSummary | null>(null)
  const [deleteTarget, setDeleteTarget] = useState<ProjectSummary | null>(null)

  useEffect(() => {
    let active = true
    setLoading(true)
    setError('')
    getProjectsSummary()
      .then((projects) => {
        if (!active) return
        setItems(
          projects
            .filter((project) => !isWorkflowManagedProject(project))
            .sort((a, b) => (
              Date.parse(b.updated_at || b.created_at || '') - Date.parse(a.updated_at || a.created_at || '')
            )),
        )
      })
      .catch((loadError) => {
        if (!active) return
        setError(loadError instanceof Error ? loadError.message : '作品加载失败')
      })
      .finally(() => {
        if (active) setLoading(false)
      })
    return () => {
      active = false
    }
  }, [reloadKey])

  const counts = useMemo(() => {
    const published = items.filter(isPublished).length
    return {
      all: items.length,
      unpublished: items.length - published,
      published,
    }
  }, [items])

  const visibleItems = useMemo(() => {
    if (filter === 'published') return items.filter(isPublished)
    if (filter === 'unpublished') return items.filter((item) => !isPublished(item))
    return items
  }, [filter, items])

  const filters: Array<{ value: WorksFilter; label: string }> = [
    { value: 'all', label: counts.all ? `全部作品 ${counts.all}` : '全部' },
    { value: 'unpublished', label: counts.all ? `未发布 ${counts.unpublished}` : '未发布' },
    { value: 'published', label: counts.all ? `已发布 ${counts.published}` : '已发布' },
  ]

  return (
    <>
    <div className="mx-auto min-h-full w-full max-w-3xl bg-[#f8fafc] px-4 pb-8 min-[640px]:px-6">
      <MobilePrimaryTopBar
        page="works"
        title="作品"
        sticky
        className="-mx-4 min-[640px]:-mx-6"
        actions={(
          <>
            <Link
              to="/creation?step=1&new=1"
              aria-label="新建作品"
              className={mobilePrimaryTopBarActionClassName}
            >
              <span className="flex h-8 w-8 items-center justify-center rounded-full bg-violet-600 text-white active:bg-violet-700">
                <Plus size={19} strokeWidth={2.2} aria-hidden="true" />
              </span>
            </Link>
            <button
              type="button"
              aria-label="更多作品操作"
              onClick={() => showInfo('手机端暂不提供批量作品管理，请使用每张作品卡片的三点菜单。')}
              className={mobilePrimaryTopBarActionClassName}
            >
              <MoreHorizontal
                size={20}
                strokeWidth={2.5}
                aria-hidden="true"
              />
            </button>
          </>
        )}
      />

      <p className="pt-3 text-[12px] font-normal leading-[18px] text-slate-500">
        共 {counts.all} 个作品
      </p>
      <div
        className="mt-2 grid h-11 grid-cols-3 rounded-lg border border-slate-200 bg-white"
        role="group"
        aria-label="作品分类"
      >
        {filters.map((item, index) => (
          <button
            key={item.value}
            type="button"
            aria-pressed={filter === item.value}
            onClick={() => setFilter(item.value)}
            className={`relative flex h-11 items-center justify-center px-1 text-[13px] font-medium leading-5 transition ${
              filter === item.value ? 'text-violet-600' : 'text-slate-500 active:bg-slate-50'
            } ${index > 0 ? 'before:absolute before:bottom-[10px] before:left-0 before:top-[10px] before:w-px before:bg-slate-200' : ''}`}
          >
            <span className={`flex h-[27px] w-[calc(100%-8px)] items-center justify-center rounded-md ${
              filter === item.value ? 'bg-violet-50' : ''
            }`}>
              {item.label}
            </span>
          </button>
        ))}
      </div>

      {loading ? (
        <div className="flex min-h-72 items-center justify-center gap-2 text-sm font-medium text-slate-400" role="status">
          <Loader2 size={18} className="animate-spin text-violet-600" aria-hidden="true" />
          正在加载作品...
        </div>
      ) : error ? (
        <div className="mt-8 rounded-xl border border-red-200 bg-red-50 px-5 py-6 text-center">
          <p className="text-sm font-medium leading-6 text-red-700">{error}</p>
          <button
            type="button"
            onClick={() => setReloadKey((value) => value + 1)}
            className="mx-auto mt-4 inline-flex h-11 items-center gap-2 rounded-xl bg-white px-4 text-sm font-semibold text-red-700 ring-1 ring-red-200"
          >
            <RefreshCw size={16} aria-hidden="true" />
            重新加载
          </button>
        </div>
      ) : visibleItems.length ? (
        <div className="mt-4 grid grid-cols-2 gap-x-[14px] gap-y-4">
          {visibleItems.map((item) => (
            <WorkCard
              key={item.project_name}
              item={item}
              onOpenActions={() => setActionItem(item)}
            />
          ))}
        </div>
      ) : (
        <div className="flex flex-col items-center pt-[172px] text-center">
          <span className="relative flex h-[55px] w-[55px] items-center justify-center text-slate-400">
            <Film
              size={55}
              strokeWidth={1.05}
              className="-translate-x-px scale-x-[1.1]"
              aria-hidden="true"
            />
            <Play size={14} strokeWidth={1.75} className="absolute" aria-hidden="true" />
          </span>
          <h2 className="mt-[21px] text-[19px] font-bold leading-7 text-slate-950">
            {filter === 'all' ? '还没有作品' : `暂无${filter === 'published' ? '已发布' : '未发布'}作品`}
          </h2>
          <p className="mt-2.5 max-w-xs text-[13px] font-normal leading-5 text-slate-500">
            新建口播项目后，作品会显示在这里。
          </p>
          <Link
            to="/creation?step=1&new=1"
            className="relative mt-[31px] inline-flex h-11 min-w-[128px] items-center justify-center px-5 text-[14px] font-medium text-white before:absolute before:inset-x-0 before:inset-y-[3px] before:rounded-full before:bg-gradient-to-r before:from-violet-600 before:to-violet-700"
          >
            <span className="relative">去创建口播</span>
          </Link>
        </div>
      )}
    </div>
      <WorkActionSheet
        item={actionItem}
        onClose={() => setActionItem(null)}
        onContinue={(item) => {
          setActionItem(null)
          navigate(creationPath(item))
        }}
        onView={(item) => {
          setActionItem(null)
          navigate(`/works/${encodeURIComponent(item.project_name)}`)
        }}
        onDelete={(item) => {
          setActionItem(null)
          setDeleteTarget(item)
        }}
      />
      <ConfirmDialogB
        open={!!deleteTarget}
        title="删除这个作品？"
        description={deleteTarget
          ? `“${deleteTarget.publish_title.trim() || deleteTarget.project_name}”的项目记录与相关文件将被删除，此操作无法撤销。`
          : ''}
        confirmLabel="删除作品"
        busyLabel="正在删除..."
        cancelLabel="取消"
        tone="danger"
        onCancel={() => setDeleteTarget(null)}
        onConfirm={async () => {
          if (!deleteTarget) return
          try {
            await deleteProject(deleteTarget.project_name)
            setItems((current) => current.filter(
              (item) => item.project_name !== deleteTarget.project_name,
            ))
            setDeleteTarget(null)
            showSuccess('作品已删除')
          } catch (deleteError) {
            showError(deleteError instanceof Error
              ? deleteError.message
              : '删除作品失败，请稍后重试。')
          }
        }}
      />
    </>
  )
}

function WorkCard({
  item,
  onOpenActions,
}: {
  item: ProjectSummary
  onOpenActions: () => void
}) {
  const totalSteps = Math.max(1, item.total_steps || 8)
  const completedSteps = Math.min(totalSteps, Math.max(0, item.completed_steps || 0))

  return (
    <article className="overflow-hidden rounded-[10px] border border-slate-200 bg-white">
      <Link
        to={`/works/${encodeURIComponent(item.project_name)}${item.has_final_video ? '?play=1' : ''}`}
        className="group relative block aspect-[1/1.06] overflow-hidden bg-slate-100"
        aria-label={`${item.has_final_video ? '播放' : '查看'}作品：${item.project_name}`}
      >
        {item.has_cover ? (
          <img
            src={resolveProjectCoverUrl(item.project_name, item.updated_at)}
            alt=""
            loading="lazy"
            className="h-full w-full object-cover transition duration-300 group-active:scale-[1.02]"
          />
        ) : (
          <div className="flex h-full items-center justify-center bg-gradient-to-br from-slate-100 to-slate-200 text-slate-400">
            <Clapperboard size={32} aria-hidden="true" />
          </div>
        )}
        {item.has_final_video && (
          <span className="absolute bottom-3 left-3 flex h-9 w-9 items-center justify-center rounded-full bg-slate-950/70 text-white">
            <Play size={15} fill="currentColor" aria-hidden="true" />
          </span>
        )}
      </Link>

      <div className="px-2.5 py-[7px]">
        <Link
          to={`/works/${encodeURIComponent(item.project_name)}`}
          className="relative block truncate text-[13px] font-semibold leading-5 text-slate-950 before:absolute before:-inset-y-3 before:inset-x-0"
        >
          {item.project_name}
        </Link>

        <div className="mt-1 flex items-center justify-between gap-2">
          <span className={`inline-flex h-[22px] items-center rounded-md px-2 text-[10px] font-medium leading-[14px] ${workStatusClass(item.status_label)}`}>
            {normalizedWorkStatus(item.status_label)}
          </span>
          <span className="text-[11px] leading-4 text-slate-500">{completedSteps}/{totalSteps}</span>
        </div>

        <div className="mt-0.5 flex items-center justify-between gap-2 text-[11px] leading-4 text-slate-500">
          <span className="truncate">{formatWorkDate(item.updated_at || item.created_at)}</span>
          <button
            type="button"
            aria-label={`${item.project_name}更多操作`}
            onClick={onOpenActions}
            className="relative -mr-1.5 flex h-6 w-8 shrink-0 items-center justify-center rounded-lg text-slate-500 before:absolute before:-inset-x-1.5 before:-inset-y-2.5 before:rounded-xl active:bg-slate-100"
          >
            <MoreHorizontal size={18} aria-hidden="true" />
          </button>
        </div>
      </div>
    </article>
  )
}

function WorkActionSheet({
  item,
  onClose,
  onContinue,
  onView,
  onDelete,
}: {
  item: ProjectSummary | null
  onClose: () => void
  onContinue: (item: ProjectSummary) => void
  onView: (item: ProjectSummary) => void
  onDelete: (item: ProjectSummary) => void
}) {
  if (!item) return null
  const displayTitle = item.publish_title.trim() || item.project_name

  return (
    <ModalPortal>
      <div
        className="fixed inset-0 z-[105] flex items-end bg-slate-950/45 px-3 pb-[max(12px,env(safe-area-inset-bottom))]"
        onClick={onClose}
      >
        <section
          role="dialog"
          aria-modal="true"
          aria-label={`${displayTitle}操作`}
          className="w-full overflow-hidden rounded-2xl bg-white p-2 shadow-2xl"
          onClick={(event) => event.stopPropagation()}
        >
          <p className="truncate px-3 pb-2 pt-1 text-center text-xs font-semibold text-slate-400">
            {displayTitle}
          </p>
          <button
            type="button"
            onClick={() => onContinue(item)}
            className="flex min-h-12 w-full items-center gap-3 rounded-xl px-3 text-sm font-bold text-slate-800 active:bg-slate-50"
          >
            <PencilLine size={18} aria-hidden="true" />
            继续制作
          </button>
          <button
            type="button"
            onClick={() => onView(item)}
            className="flex min-h-12 w-full items-center gap-3 rounded-xl px-3 text-sm font-bold text-slate-800 active:bg-slate-50"
          >
            <Eye size={18} aria-hidden="true" />
            查看详情
          </button>
          <button
            type="button"
            onClick={() => onDelete(item)}
            className="flex min-h-12 w-full items-center gap-3 rounded-xl px-3 text-sm font-bold text-red-600 active:bg-red-50"
          >
            <Trash2 size={18} aria-hidden="true" />
            删除作品
          </button>
          <button
            type="button"
            onClick={onClose}
            className="mt-1 flex min-h-12 w-full items-center justify-center rounded-xl bg-slate-100 text-sm font-bold text-slate-700 active:bg-slate-200"
          >
            取消
          </button>
        </section>
      </div>
    </ModalPortal>
  )
}

function creationPath(item: ProjectSummary) {
  const totalSteps = Math.max(1, Number(item.total_steps) || 8)
  const step = Math.max(1, Math.min(totalSteps, Number(item.current_step) || 1))
  const params = new URLSearchParams({
    project: item.project_name,
    step: String(step),
    edit: String(step),
  })
  return `/creation?${params.toString()}`
}

function normalizedWorkStatus(status: string) {
  if (status === '已发布' || status === '待发布' || status === '发布失败') return status
  return '制作中'
}

function workStatusClass(status: string) {
  if (status === '已发布') return 'bg-emerald-50 text-emerald-600'
  if (status === '待发布') return 'bg-amber-50 text-amber-600'
  if (status === '发布失败') return 'bg-red-50 text-red-600'
  return 'bg-blue-50 text-blue-600'
}

function formatWorkDate(value: string) {
  const date = new Date(value)
  if (!Number.isFinite(date.getTime())) return '刚刚更新'
  const now = new Date()
  const delta = now.getTime() - date.getTime()
  if (delta >= 0 && delta < 60 * 60 * 1000) return '刚刚更新'
  if (date.toDateString() === now.toDateString()) {
    return `今天 ${new Intl.DateTimeFormat('zh-CN', {
      hour: '2-digit',
      minute: '2-digit',
      hour12: false,
    }).format(date)}`
  }
  if (date.getFullYear() === now.getFullYear()) return `${date.getMonth() + 1}月${date.getDate()}日`
  return `${date.getFullYear()}年${date.getMonth() + 1}月${date.getDate()}日`
}
