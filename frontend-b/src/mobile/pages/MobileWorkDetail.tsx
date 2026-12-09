import { useEffect, useState } from 'react'
import {
  AlertCircle,
  Check,
  Ellipsis,
  Loader2,
  RefreshCw,
  Trash2,
} from 'lucide-react'
import { Link, useNavigate, useParams, useSearchParams } from 'react-router-dom'

import { deleteProject } from '../../api/project'
import {
  getProjectsSummary,
  resolveProjectCoverUrl,
  resolveProjectFinalVideoUrl,
  type ProjectSummary,
} from '../../api/works'
import ConfirmDialogB from '../../features/feedback/ConfirmDialogB'
import ModalPortal from '../../features/feedback/ModalPortal'
import { useToast } from '../../features/feedback/ToastContext'
import MobileVideoPreview from '../components/MobileVideoPreview'

const stepKeys = [
  ['step1_copywriting', '创意文案'],
  ['step2_tts', 'TTS 配音'],
  ['step3_metahuman', '生成口播'],
  ['step4_smart_edit', '智能剪辑'],
  ['step5_subtitle', '添加字幕'],
  ['step6_bgm', '背景音乐'],
  ['step7_cover', '封面设置'],
  ['step8_publish', '视频发布'],
] as const

export default function MobileWorkDetail() {
  const { projectName = '' } = useParams()
  const [searchParams] = useSearchParams()
  const navigate = useNavigate()
  const { showError, showSuccess } = useToast()
  const decodedName = decodeProjectName(projectName)
  const [item, setItem] = useState<ProjectSummary | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [moreOpen, setMoreOpen] = useState(false)
  const [deleteOpen, setDeleteOpen] = useState(false)
  const [reloadKey, setReloadKey] = useState(0)
  const autoPlayRequested = searchParams.get('play') === '1'

  useEffect(() => {
    let active = true
    setLoading(true)
    setError('')
    getProjectsSummary()
      .then((items) => {
        if (!active) return
        const match = items.find((candidate) => candidate.project_name === decodedName)
        if (!match) {
          setError('没有找到这个作品，它可能已经被删除。')
          return
        }
        setItem(match)
      })
      .catch((loadError) => {
        if (active) setError(loadError instanceof Error ? loadError.message : '作品详情加载失败')
      })
      .finally(() => {
        if (active) setLoading(false)
      })
    return () => {
      active = false
    }
  }, [decodedName, reloadKey])

  if (loading) {
    return (
      <div className="flex min-h-[65dvh] items-center justify-center gap-2 text-sm font-bold text-slate-400" role="status">
        <Loader2 size={18} className="animate-spin text-violet-600" aria-hidden="true" />
        正在加载作品详情...
      </div>
    )
  }

  if (error || !item) {
    return (
      <div className="px-4 py-10 text-center min-[640px]:px-6">
        <AlertCircle size={36} className="mx-auto text-red-400" aria-hidden="true" />
        <p className="mx-auto mt-4 max-w-sm text-sm font-bold leading-6 text-red-700">{error}</p>
        <button
          type="button"
          onClick={() => setReloadKey((value) => value + 1)}
          className="mt-5 inline-flex h-11 items-center gap-2 rounded-xl bg-white px-4 text-sm font-black text-slate-700 ring-1 ring-slate-200"
        >
          <RefreshCw size={16} aria-hidden="true" />
          重新加载
        </button>
      </div>
    )
  }

  const targetStep = Math.min(8, Math.max(1, item.current_step || 1))
  const completedSteps = Math.min(item.total_steps || 8, Math.max(0, item.completed_steps || 0))
  const totalSteps = Math.max(1, item.total_steps || 8)
  const progress = Math.min(100, Math.round((completedSteps / totalSteps) * 100))
  const publishPending = item.status_label === '待发布' || item.status_label === '发布失败'
  const publishCompleted = item.status_label === '已发布'
  const canPublish = item.has_final_video && !publishCompleted && (
    publishPending || targetStep >= 8 || completedSteps >= Math.min(7, totalSteps)
  )
  const editStep = publishPending ? 8 : targetStep
  const creationUrl = `/creation?project=${encodeURIComponent(item.project_name)}&step=${editStep}`
  const displayTitle = item.publish_title.trim() || item.project_name
  const statusTone = getStatusTone(item.status_label)
  const dateLine = formatDateLine(item.created_at, item.updated_at)

  return (
    <>
      <ModalPortal>
        <button
          type="button"
          aria-label="更多作品操作"
          aria-expanded={moreOpen}
          onClick={() => setMoreOpen((value) => !value)}
          className="fixed right-3 top-[calc(env(safe-area-inset-top)+6px)] z-20 flex h-11 w-11 items-center justify-center rounded-full text-slate-900 transition active:bg-slate-100 min-[640px]:right-6"
        >
          <Ellipsis size={22} strokeWidth={2.2} aria-hidden="true" />
        </button>
      </ModalPortal>

      {moreOpen ? (
        <ModalPortal>
          <button
            type="button"
            aria-label="关闭作品操作菜单"
            className="fixed inset-0 z-[21] cursor-default"
            onClick={() => setMoreOpen(false)}
          />
          <div className="fixed right-4 top-[calc(env(safe-area-inset-top)+52px)] z-[22] w-36 overflow-hidden rounded-xl border border-slate-200 bg-white p-1.5 shadow-[0_14px_34px_rgba(15,23,42,0.16)]">
            <button
              type="button"
              onClick={() => {
                setMoreOpen(false)
                setDeleteOpen(true)
              }}
              className="flex min-h-11 w-full items-center gap-2 rounded-lg px-3 text-left text-sm font-bold text-red-600 active:bg-red-50"
            >
              <Trash2 size={17} aria-hidden="true" />
              删除作品
            </button>
          </div>
        </ModalPortal>
      ) : null}

      <div className="min-h-[100dvh] bg-white px-[19px] pb-0 pt-[7px] min-[640px]:px-6">
        <MobileVideoPreview
          videoUrl={item.has_final_video ? resolveProjectFinalVideoUrl(item.project_name) : ''}
          mediaKey={`${item.project_name}:work:${item.updated_at}`}
          posterUrl={item.has_cover ? resolveProjectCoverUrl(item.project_name, item.updated_at) : undefined}
          fallbackLabel={item.has_cover ? '当前作品只有封面，成片完成后可播放' : '成片完成后可在这里预览'}
          statusLabel={item.has_final_video ? '成片已就绪' : undefined}
          statusClassName="bg-emerald-500 text-white"
          assetName={displayTitle}
          mediaLabel="作品成片"
          fullscreenTitle="作品成片预览"
          durationHint={item.final_video_duration_seconds || undefined}
          canPlay={item.has_final_video}
          autoPlay={autoPlayRequested}
          onFailed={() => showError('成片已生成，但当前浏览器暂时无法预览')}
        />

        <section className="flex flex-col items-start pb-2 pt-3.5">
          <span className={`inline-flex h-5 items-center rounded-lg px-2 text-[10.5px] font-medium ${statusTone}`}>
            {item.status_label}
          </span>
          <h2 className="mt-px break-words text-[18px] font-semibold leading-7 tracking-tight text-slate-950">
            {displayTitle}
          </h2>
          <p className="mt-1 truncate text-[13px] font-normal leading-5 text-slate-600">项目：{item.project_name}</p>
          {dateLine ? <p className="mt-1 text-[11px] font-normal leading-4 text-slate-400">{dateLine}</p> : null}
        </section>

        <section className="border-t border-slate-200 pb-1 pt-3">
          <div className="flex items-end justify-between gap-3">
            <h3 className="text-[13px] font-semibold text-slate-950">制作进度</h3>
            <span className="text-[13px] font-semibold leading-5 tabular-nums text-violet-600">
              {completedSteps}/{totalSteps} · {progress}%
            </span>
          </div>
          <div className="mt-2.5 h-[3px] overflow-hidden rounded-full bg-violet-100">
            <div className="h-full rounded-full bg-violet-600" style={{ width: `${progress}%` }} />
          </div>

          <div className="mt-2.5">
            {stepKeys.map(([key, label], index) => {
              const completed = !!item.step_statuses[key]
              const current = !completed && index + 1 === targetStep
              const isLast = index === stepKeys.length - 1
              return (
                <div key={key} className="relative flex min-h-[27px] items-center gap-2 pl-6">
                  {!isLast ? (
                    <span className={`absolute left-[4px] top-1/2 h-full w-px ${
                      completed ? 'bg-violet-500' : 'bg-slate-200'
                    }`} aria-hidden="true" />
                  ) : null}
                  <span className={`absolute left-0 flex h-2.5 w-2.5 items-center justify-center rounded-full border-2 bg-white ${
                    current ? 'border-orange-500' : completed ? 'border-violet-600' : 'border-slate-300'
                  }`} aria-hidden="true" />
                  <span className={`min-w-0 flex-1 border-b py-1 text-[11px] font-medium leading-5 ${
                    isLast ? 'border-transparent' : 'border-slate-100'
                  } ${current ? 'text-slate-900' : completed ? 'text-slate-700' : 'text-slate-400'}`}>
                    {label}
                  </span>
                  {completed ? (
                    <span className="flex h-4 w-4 shrink-0 items-center justify-center rounded-full bg-violet-600 text-white">
                      <Check size={10} strokeWidth={3} aria-hidden="true" />
                    </span>
                  ) : current ? (
                    <span className="shrink-0 text-[11px] font-medium leading-5 text-orange-500">{item.status_label}</span>
                  ) : null}
                </div>
              )
            })}
          </div>
        </section>

        {item.publish_tags.length ? (
          <section className="border-t border-slate-200 py-3">
            <h3 className="text-[14px] font-semibold text-slate-950">话题标签</h3>
            <div className="mt-2 flex flex-wrap gap-2">
              {item.publish_tags.map((tag) => (
                <span key={tag} className="rounded-md bg-violet-50 px-2 py-1 text-[11px] font-semibold text-violet-500">
                  #{tag.replace(/^#/, '')}
                </span>
              ))}
            </div>
          </section>
        ) : null}

        <div className={`fixed inset-x-0 bottom-[env(safe-area-inset-bottom)] z-10 grid gap-3 border-t border-slate-200 bg-white/96 px-[19px] pb-3 pt-3 backdrop-blur min-[640px]:px-6 ${
          canPublish ? 'grid-cols-2' : 'grid-cols-1'
        }`}>
          <Link
            to={creationUrl}
            className="relative flex h-11 items-center justify-center text-[14px] font-semibold leading-5 text-violet-600 before:absolute before:inset-x-0 before:inset-y-0.5 before:rounded-lg before:border before:border-violet-600 before:bg-white active:before:bg-violet-50"
          >
            <span className="relative">{publishPending || publishCompleted ? '继续编辑' : '继续制作'}</span>
          </Link>
          {canPublish ? (
            <Link
              to={`/creation?project=${encodeURIComponent(item.project_name)}&step=8`}
              className="relative flex h-11 items-center justify-center text-[14px] font-semibold leading-5 text-white active:opacity-90 before:absolute before:inset-x-0 before:inset-y-0.5 before:rounded-lg before:bg-gradient-to-r before:from-violet-600 before:to-indigo-600 before:shadow-sm"
            >
              <span className="relative">去发布</span>
            </Link>
          ) : null}
        </div>
      </div>

      <ConfirmDialogB
        open={deleteOpen}
        title="删除这个作品？"
        description={`“${displayTitle}”的项目记录与相关文件将被删除，此操作无法撤销。`}
        confirmLabel="删除作品"
        busyLabel="正在删除..."
        cancelLabel="取消"
        tone="danger"
        onCancel={() => setDeleteOpen(false)}
        onConfirm={async () => {
          try {
            await deleteProject(item.project_name)
            showSuccess('作品已删除')
            navigate('/works', { replace: true })
          } catch (deleteError) {
            showError(deleteError instanceof Error ? deleteError.message : '删除作品失败，请稍后重试。')
          }
        }}
      />
    </>
  )
}

function getStatusTone(status: string) {
  if (status.includes('失败')) return 'bg-red-50 text-red-600'
  if (status.includes('发布')) return 'bg-orange-50 text-orange-600'
  if (status.includes('完成') || status.includes('就绪')) return 'bg-emerald-50 text-emerald-700'
  return 'bg-violet-50 text-violet-700'
}

function formatDateLine(createdAt: string, updatedAt: string) {
  const created = formatDateTime(createdAt)
  const updated = formatDateTime(updatedAt)
  const updatedDate = new Date(updatedAt)
  const updatedRecently = Number.isFinite(updatedDate.getTime())
    && Math.abs(Date.now() - updatedDate.getTime()) <= 10 * 60 * 1000
  if (!created && !updated) return ''
  if (created && updated && created === updated) return `创建于 ${created}`
  if (created && updatedRecently) return `创建于 ${created} · 刚刚更新`
  if (created && updated) return `创建于 ${created} · 更新于 ${updated}`
  return created ? `创建于 ${created}` : `更新于 ${updated}`
}

function formatDateTime(value: string) {
  const date = new Date(value)
  if (!Number.isFinite(date.getTime())) return ''
  const parts = new Intl.DateTimeFormat('zh-CN', {
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  }).formatToParts(date)
  const get = (type: Intl.DateTimeFormatPartTypes) => parts.find((part) => part.type === type)?.value ?? ''
  return `${get('year')}/${get('month')}/${get('day')} ${get('hour')}:${get('minute')}`
}

function decodeProjectName(value: string) {
  try {
    return decodeURIComponent(value)
  } catch {
    return value
  }
}
