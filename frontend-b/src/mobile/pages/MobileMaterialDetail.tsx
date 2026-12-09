import {
  AlertCircle,
  CheckCircle2,
  Film,
  Loader2,
  MoreHorizontal,
  RefreshCw,
  Trash2,
} from 'lucide-react'
import {
  useCallback,
  useEffect,
  useState,
  type ReactNode,
} from 'react'
import {
  Link,
  useLocation,
  useNavigate,
  useParams,
  useSearchParams,
} from 'react-router-dom'

import { getMe } from '../../api/auth'
import {
  analyzeMaterialTask,
  deleteMaterial,
  listMaterials,
  resolveMaterialFileUrl,
  type MaterialItem,
} from '../../api/settings'
import BusyOverlay from '../../features/feedback/BusyOverlay'
import ConfirmDialogB from '../../features/feedback/ConfirmDialogB'
import ModalPortal from '../../features/feedback/ModalPortal'
import { useToast } from '../../features/feedback/ToastContext'
import {
  clearFeature,
  MOBILE_RECOVERY_CONTEXT_VERSION,
  read,
  write,
} from '../../features/tasks/mobileRecoveryContext'
import {
  formatTaskPollErrorDetail,
  useTaskPolling,
} from '../../features/tasks/useTaskPolling'
import {
  findMaterialById,
  presentMobileMaterial,
  type MobileMaterialStatus,
} from './mobileSettingsPresentation'
import {
  buildMaterialRecoveryDraftId,
  parseMaterialRecoveryDraftId,
  presentMobileMaterialAnalysis,
  visibleTaskProgressPercent,
} from './mobileMaterialAnalysis'
import MobileVideoPreview from '../components/MobileVideoPreview'

function errorText(error: unknown, fallback: string) {
  return error instanceof Error && error.message.trim()
    ? error.message
    : fallback
}

function resolveMaterialId(
  params: Readonly<Record<string, string | undefined>>,
  pathname: string,
) {
  const parts = pathname.split('/').filter(Boolean)
  return params.assetId ?? params.materialId ?? parts[2] ?? ''
}

export default function MobileMaterialDetail() {
  const params = useParams()
  const location = useLocation()
  const navigate = useNavigate()
  const [searchParams] = useSearchParams()
  const { showError, showInfo, showSuccess } = useToast()
  const libraryName = searchParams.get('library')?.trim() ?? ''
  const materialId = resolveMaterialId(params, location.pathname)
  const recoveryDraftId = buildMaterialRecoveryDraftId(libraryName, materialId)

  const [material, setMaterial] = useState<MaterialItem | null>(null)
  const [loading, setLoading] = useState(true)
  const [notFound, setNotFound] = useState(false)
  const [error, setError] = useState('')
  const [menuOpen, setMenuOpen] = useState(false)
  const [submitting, setSubmitting] = useState(false)
  const [taskId, setTaskId] = useState('')
  const [taskMessage, setTaskMessage] = useState('')
  const [taskProgressPercent, setTaskProgressPercent] = useState<number | null>(null)
  const [userId, setUserId] = useState('')
  const [confirmDelete, setConfirmDelete] = useState(false)
  const [deleting, setDeleting] = useState(false)

  const load = useCallback(async (background = false) => {
    if (!libraryName || !materialId) {
      setLoading(false)
      return
    }
    if (!background) {
      setLoading(true)
      setError('')
    }
    setNotFound(false)
    try {
      const materials = await listMaterials(libraryName)
      const found = findMaterialById(materials, materialId)
      if (!found) {
        setMaterial(null)
        setNotFound(true)
      } else {
        setMaterial(found)
      }
    } catch (loadError) {
      if (!background) {
        setError(errorText(loadError, '加载素材详情失败，请稍后重试。'))
        setMaterial(null)
      }
    } finally {
      if (!background) setLoading(false)
    }
  }, [libraryName, materialId])

  useEffect(() => {
    void load()
  }, [load])

  useEffect(() => {
    let cancelled = false
    void getMe()
      .then((response) => {
        if (cancelled || !response.authenticated || !response.user) return
        const nextUserId = response.user.user_id || response.user.id
        setUserId(nextUserId)
        const recovery = read(nextUserId, 'material')
        const recoveryTarget = parseMaterialRecoveryDraftId(recovery?.draft_id)
        if (
          recovery?.phase === 'processing'
          && recovery.task_id
          && recoveryTarget?.libraryName === libraryName
          && recoveryTarget.materialId === materialId
        ) {
          setTaskId(recovery.task_id)
          setTaskMessage('正在恢复后台解析任务状态')
          setTaskProgressPercent(null)
        }
      })
      .catch(() => {
        // The protected page can still load; recovery persistence is best effort.
      })
    return () => {
      cancelled = true
    }
  }, [libraryName, materialId])

  const clearOwnRecovery = useCallback((
    resolvedUserId = userId,
    expectedTaskId = '',
  ) => {
    if (!resolvedUserId) return
    const current = read(resolvedUserId, 'material')
    const currentTarget = parseMaterialRecoveryDraftId(current?.draft_id)
    if (
      currentTarget?.libraryName === libraryName
      && currentTarget.materialId === materialId
      && (!expectedTaskId || current?.task_id === expectedTaskId)
    ) {
      clearFeature(resolvedUserId, 'material')
    }
  }, [libraryName, materialId, userId])

  useTaskPolling<{ success: boolean; message?: string }>({
    taskId,
    intervalMs: 2200,
    onTask: async (task) => {
      if (task.status === 'pending' || task.status === 'running') {
        setTaskMessage(task.message || '后台正在解析画面、关键词与 OCR')
        setTaskProgressPercent(
          visibleTaskProgressPercent(task.progress, task.progress_visible),
        )
        return
      }

      setTaskId('')
      setTaskMessage('')
      setTaskProgressPercent(null)
      clearOwnRecovery(task.user_id || userId, task.task_id)
      if (task.status === 'completed') {
        showSuccess('素材解析已完成')
        await load()
      } else {
        showError(`素材解析失败${task.error ? `：${task.error}` : ''}`)
        await load()
      }
    },
    onNoticeablePollError: (pollError) => {
      showError(`解析任务状态查询暂时失败，系统仍会继续重试${formatTaskPollErrorDetail(pollError)}`)
    },
  })

  useEffect(() => {
    if (
      taskId
      || !material
      || presentMobileMaterial(material).status !== 'analyzing'
    ) return
    const timer = window.setInterval(() => void load(true), 3000)
    return () => window.clearInterval(timer)
  }, [load, material, taskId])

  const startAnalysis = async () => {
    if (!libraryName || !materialId || taskId) return
    setSubmitting(true)
    try {
      const task = await analyzeMaterialTask(libraryName, materialId)
      setTaskId(task.task_id)
      setTaskMessage('后台正在准备解析素材')
      setTaskProgressPercent(null)

      let resolvedUserId = userId
      if (!resolvedUserId) {
        try {
          const response = await getMe()
          resolvedUserId = response.user?.user_id || response.user?.id || ''
          if (resolvedUserId) setUserId(resolvedUserId)
        } catch {
          // Task execution is independent from local recovery persistence.
        }
      }
      if (resolvedUserId) {
        write({
          version: MOBILE_RECOVERY_CONTEXT_VERSION,
          user_id: resolvedUserId,
          feature: 'material',
          phase: 'processing',
          task_id: task.task_id,
          draft_id: recoveryDraftId,
          step_key: 'material_reanalysis',
          updated_at: new Date().toISOString(),
        })
      }
      showInfo('解析任务已提交，离开此页不会取消后台任务。')
    } catch (analysisError) {
      showError(errorText(analysisError, '提交解析任务失败，请稍后重试。'))
    } finally {
      setSubmitting(false)
    }
  }

  const remove = async () => {
    if (!libraryName || !materialId || taskId) return
    setDeleting(true)
    try {
      await deleteMaterial(libraryName, materialId)
      clearOwnRecovery()
      showSuccess('素材已删除')
      const query = new URLSearchParams({ library: libraryName })
      navigate(`/settings/materials?${query.toString()}`, { replace: true })
    } catch (deleteError) {
      showError(errorText(deleteError, '删除素材失败，请稍后重试。'))
    } finally {
      setDeleting(false)
    }
  }

  if (!libraryName || !materialId) {
    return (
      <PageMessage
        tone="error"
        title="缺少素材定位信息"
        message="请从画中画素材库进入详情，以便同时确认素材库和素材编号。"
        action={<BackToLibraries />}
      />
    )
  }
  if (loading) return <DetailLoading />
  if (error) {
    return (
      <PageMessage
        tone="error"
        title="暂时无法加载素材详情"
        message={error}
        action={(
          <button
            type="button"
            onClick={() => void load()}
            className="mt-5 inline-flex min-h-11 items-center gap-2 rounded-xl border border-slate-300 bg-white px-4 text-sm font-black text-slate-700"
          >
            <RefreshCw size={17} aria-hidden="true" />
            重新加载
          </button>
        )}
      />
    )
  }
  if (notFound || !material) {
    return (
      <PageMessage
        tone="empty"
        title="这个素材已不存在"
        message="它可能已在其他设备被删除，返回素材库可以查看当前列表。"
        action={<BackToLibraries libraryName={libraryName} />}
      />
    )
  }

  const view = presentMobileMaterial(material)
  const metadata = [
    view.resolution,
    view.duration,
    view.fileSize,
  ].filter(Boolean)
  const analysis = presentMobileMaterialAnalysis({
    status: view.status,
    taskActive: Boolean(taskId),
    submitting,
  })
  const processing = analysis.state === 'processing'

  return (
    <>
      <ModalPortal>
        <div className="pointer-events-none fixed inset-x-0 top-[max(20px,env(safe-area-inset-top))] z-20 mx-auto h-14 w-full max-w-[1023px]">
          <button
            type="button"
            aria-label="更多素材操作"
            onClick={() => setMenuOpen((current) => !current)}
            className="pointer-events-auto absolute right-3 top-0 flex h-14 w-12 items-center justify-center text-slate-900"
          >
            <MoreHorizontal size={24} strokeWidth={2.2} aria-hidden="true" />
          </button>
          {menuOpen && (
            <div className="pointer-events-auto absolute right-4 top-12 w-36 overflow-hidden rounded-lg border border-slate-200 bg-white py-1 shadow-xl">
              <button
                type="button"
                onClick={() => {
                  setMenuOpen(false)
                  void startAnalysis()
                }}
                disabled={processing || submitting || deleting}
                className="flex h-11 w-full items-center gap-2 px-3 text-left text-[13px] font-medium text-slate-700 active:bg-slate-50 disabled:opacity-40"
              >
                <RefreshCw size={16} className="text-violet-600" aria-hidden="true" />
                {analysis.actionLabel}
              </button>
              <button
                type="button"
                onClick={() => {
                  setMenuOpen(false)
                  setConfirmDelete(true)
                }}
                disabled={processing || deleting}
                className="flex h-11 w-full items-center gap-2 px-3 text-left text-[13px] font-medium text-rose-600 active:bg-rose-50 disabled:opacity-40"
              >
                <Trash2 size={16} aria-hidden="true" />
                删除素材
              </button>
            </div>
          )}
        </div>
      </ModalPortal>

      <div className="-mt-1 px-[18px] pb-8 min-[640px]:px-6">
        <MobileVideoPreview
          videoUrl={resolveMaterialFileUrl(libraryName, materialId)}
          mediaKey={`${libraryName}:${materialId}`}
          fallbackLabel="视频预览暂不可用，解析信息仍可正常查看和管理"
          statusLabel={analysis.displayStatus === 'ready' ? '素材已就绪' : undefined}
          statusClassName="bg-emerald-500 text-white"
          assetName={view.name}
          mediaLabel="素材视频"
          fullscreenTitle="素材视频预览"
          durationHint={Number.parseFloat(material.duration || '') || undefined}
          onFailed={() => showError('视频预览暂不可用，解析信息仍可正常查看和管理')}
        />

        <section className="pb-2 pt-4">
          <div className="flex items-start justify-between gap-4">
            <div className="min-w-0">
              <h2 className="break-words text-[16px] font-semibold text-slate-950">
                {view.name}
              </h2>
              <div className="mt-1">
                <StatusBadge
                  status={analysis.displayStatus}
                  label={analysis.statusLabel}
                />
              </div>
            </div>
          </div>
          {metadata.length > 0 && (
            <p className="mt-2 text-[11px] font-medium tabular-nums text-slate-400">
              {metadata.join(' · ')}
            </p>
          )}
        </section>

        {processing && (
          <section
            role="status"
            aria-live="polite"
            className="mb-3 flex items-start gap-2 rounded-lg border border-violet-200 bg-violet-50 px-3 py-2.5"
          >
            <Loader2 size={16} className="mt-0.5 shrink-0 animate-spin text-violet-600" aria-hidden="true" />
            <div>
              <p className="text-[13px] font-semibold text-violet-900">后台正在解析素材</p>
              <p className="mt-0.5 text-[11px] font-medium leading-5 text-violet-700">
                {taskMessage || '正在识别画面、关键词与 OCR。没有可靠百分比时不会显示虚假进度。'}
              </p>
              {taskProgressPercent !== null && (
                <div className="mt-2 flex items-center gap-2">
                  <div
                    role="progressbar"
                    aria-label="素材解析进度"
                    aria-valuemin={0}
                    aria-valuemax={100}
                    aria-valuenow={taskProgressPercent}
                    className="h-1 flex-1 overflow-hidden rounded-full bg-violet-200"
                  >
                    <span
                      className="block h-full rounded-full bg-violet-600 transition-[width] duration-300"
                      style={{ width: `${taskProgressPercent}%` }}
                    />
                  </div>
                  <span className="text-[11px] font-semibold tabular-nums text-violet-700">
                    {taskProgressPercent}%
                  </span>
                </div>
              )}
            </div>
          </section>
        )}

        <DetailSection title="画面关键词">
          {view.keywords.length > 0 ? (
            <div className="flex flex-wrap gap-2">
              {view.keywords.map((keyword) => (
                <span
                  key={keyword}
                  className="inline-flex h-[25px] items-center rounded-md border border-slate-200 bg-white px-2.5 text-[11px] font-medium text-slate-700"
                >
                  {keyword}
                </span>
              ))}
            </div>
          ) : (
            <EmptyFieldText processing={processing || view.status === 'analyzing'}>
              暂无画面关键词
            </EmptyFieldText>
          )}
        </DetailSection>

        <DetailSection title="画面描述">
          {view.description ? (
            <p className="whitespace-pre-wrap text-[12px] font-medium leading-5 text-slate-600">
              {view.description}
            </p>
          ) : (
            <EmptyFieldText processing={processing || view.status === 'analyzing'}>
              暂无画面描述
            </EmptyFieldText>
          )}
        </DetailSection>

        <DetailSection title="OCR 文字">
          {view.textOcr ? (
            <p className="whitespace-pre-wrap text-[12px] font-medium leading-5 text-slate-600">
              {view.textOcr}
            </p>
          ) : (
            <EmptyFieldText processing={processing || view.status === 'analyzing'}>
              未识别到画面文字
            </EmptyFieldText>
          )}
        </DetailSection>

        {view.error && (
          <DetailSection title="解析错误">
            <p className="rounded-lg bg-rose-50 px-3 py-2 text-[12px] font-medium leading-5 text-rose-700">
              {view.error}
            </p>
          </DetailSection>
        )}

        <div className="mt-7 grid gap-1">
          <button
            type="button"
            onClick={() => void startAnalysis()}
            disabled={analysis.actionDisabled || deleting}
            className="group flex h-11 items-center justify-center text-[14px] font-medium text-violet-600 disabled:cursor-not-allowed disabled:text-slate-400"
          >
            <span className="flex h-10 w-full items-center justify-center gap-2 rounded-md border border-violet-500 bg-white px-5 transition group-active:bg-violet-50 group-disabled:border-slate-200">
              {processing || submitting
                ? <Loader2 size={18} className="animate-spin" aria-hidden="true" />
                : <RefreshCw size={18} aria-hidden="true" />}
              {analysis.actionLabel}
            </span>
          </button>
          <button
            type="button"
            onClick={() => setConfirmDelete(true)}
            disabled={processing || deleting}
            className="flex h-11 items-center justify-center px-4 text-[13px] font-medium text-rose-500 disabled:cursor-not-allowed disabled:text-slate-300"
          >
            删除素材
          </button>
          {processing && (
            <p className="text-center text-xs font-medium leading-5 text-slate-400">
              为避免状态冲突，解析完成前暂不可删除。
            </p>
          )}
        </div>
      </div>

      {submitting && (
        <BusyOverlay
          variant="bar"
          title="正在提交解析任务"
          detail="正在把素材交给后台任务，请稍候..."
          progressVisible={false}
          className="fixed inset-0 z-[110]"
        />
      )}
      <ConfirmDialogB
        open={confirmDelete}
        title="删除素材"
        description={(
          <>
            确定删除 <span className="font-black text-slate-800">“{view.name}”</span> 吗？
            视频、关键词、OCR 和解析记录都会一并删除，且不可恢复。
          </>
        )}
        confirmLabel="确认删除"
        busyLabel="删除中"
        busy={deleting}
        tone="danger"
        onConfirm={remove}
        onCancel={() => {
          if (!deleting) setConfirmDelete(false)
        }}
      />
    </>
  )
}

function StatusBadge({
  status,
  label,
}: {
  status: MobileMaterialStatus
  label: string
}) {
  const className = status === 'ready'
    ? 'text-emerald-600'
    : status === 'analyzing'
      ? 'text-violet-600'
      : status === 'failed'
        ? 'text-rose-600'
        : status === 'pending'
          ? 'text-amber-500'
          : 'text-slate-500'
  return (
    <span className={`inline-flex items-center gap-1 text-[11px] font-medium ${className}`}>
      {status === 'ready' ? (
        <CheckCircle2 size={13} aria-hidden="true" />
      ) : status === 'analyzing' ? (
        <Loader2 size={13} className="animate-spin" aria-hidden="true" />
      ) : (
        <span className="h-2 w-2 rounded-full border border-current" aria-hidden="true" />
      )}
      {label}
    </span>
  )
}

function DetailSection({
  title,
  children,
}: {
  title: string
  children: ReactNode
}) {
  return (
    <section className="border-t border-slate-200 py-3">
      <h3 className="mb-2 text-[13px] font-semibold text-slate-950">
        {title}
      </h3>
      {children}
    </section>
  )
}

function EmptyFieldText({
  processing,
  children,
}: {
  processing: boolean
  children: ReactNode
}) {
  return (
    <p className="text-[12px] font-medium leading-5 text-slate-400">
      {processing ? '解析完成后会在这里更新。' : children}
    </p>
  )
}

function BackToLibraries({ libraryName = '' }: { libraryName?: string }) {
  const query = libraryName
    ? `?${new URLSearchParams({ library: libraryName }).toString()}`
    : ''
  return (
    <Link
      to={`/settings/materials${query}`}
      className="mt-5 inline-flex min-h-11 items-center rounded-xl bg-violet-600 px-4 text-sm font-black text-white"
    >
      返回素材库
    </Link>
  )
}

function DetailLoading() {
  return (
    <div className="px-[18px] pb-8 pt-4 min-[640px]:px-6" aria-label="正在加载素材详情">
      <div className="aspect-[354/309] animate-pulse rounded-[9px] bg-slate-200" />
      <div className="mt-5 h-7 w-2/3 animate-pulse rounded bg-slate-200" />
      <div className="mt-3 h-4 w-1/3 animate-pulse rounded bg-slate-100" />
      <div className="mt-8 space-y-3 border-t border-slate-200 pt-5">
        <div className="h-4 w-24 animate-pulse rounded bg-slate-200" />
        <div className="h-4 w-full animate-pulse rounded bg-slate-100" />
        <div className="h-4 w-4/5 animate-pulse rounded bg-slate-100" />
      </div>
    </div>
  )
}

function PageMessage({
  tone,
  title,
  message,
  action,
}: {
  tone: 'error' | 'empty'
  title: string
  message: string
  action?: ReactNode
}) {
  const Icon = tone === 'error' ? AlertCircle : Film
  return (
    <section
      role={tone === 'error' ? 'alert' : undefined}
      className="flex min-h-[54dvh] flex-col items-center justify-center px-6 text-center"
    >
      <span className={`flex h-14 w-14 items-center justify-center rounded-2xl ${
        tone === 'error'
          ? 'bg-rose-50 text-rose-600'
          : 'bg-violet-50 text-violet-600'
      }`}>
        <Icon size={26} aria-hidden="true" />
      </span>
      <h2 className="mt-4 text-lg font-black text-slate-950">{title}</h2>
      <p className="mt-2 max-w-sm text-sm font-medium leading-6 text-slate-500">{message}</p>
      {action}
    </section>
  )
}
