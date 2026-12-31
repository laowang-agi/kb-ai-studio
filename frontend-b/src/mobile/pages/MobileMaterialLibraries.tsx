import {
  AlertCircle,
  CheckCircle2,
  Clock3,
  Film,
  FolderPlus,
  Image as ImageIcon,
  Loader2,
  MoreHorizontal,
  Play,
  Plus,
  RefreshCw,
  Search,
  Trash2,
  X,
} from 'lucide-react'
import {
  useCallback,
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
} from 'react'
import { Link, useSearchParams } from 'react-router-dom'

import { getMe } from '../../api/auth'
import {
  analyzeMaterialTask,
  createMaterialLibrary,
  deleteMaterialLibrary,
  listMaterialLibraries,
  listMaterialsWithStats,
  resolveMaterialFileUrl,
  uploadMaterial,
  type MaterialItem,
  type MaterialLimits,
  type MaterialStats,
} from '../../api/settings'
import ConfirmDialogB from '../../features/feedback/ConfirmDialogB'
import ModalPortal from '../../features/feedback/ModalPortal'
import { useToast } from '../../features/feedback/ToastContext'
import {
  createInitialUploadProgress,
  toUploadProcessingProgress,
  toUploadProgressView,
  UploadProgressModal,
  type UploadProgressView,
} from '../../features/feedback/UploadProgress'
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
  MATERIAL_LIBRARY_MAX_ITEMS,
  MATERIAL_VIDEO_MAX_SECONDS,
  isMaterialLibraryFull,
  materialLibraryCountLabel,
  materialUploadErrorMessage,
  validateMaterialUploadSelection,
} from '../../features/settings/materialUploadValidation'
import {
  buildMaterialRecoveryDraftId,
  getUploadedMaterialId,
  parseMaterialRecoveryDraftId,
  presentMobileMaterialAnalysis,
  visibleTaskProgressPercent,
  type MobileMaterialRecoveryTarget,
} from './mobileMaterialAnalysis'
import {
  buildMobileMaterialDetailPath,
  presentMobileMaterial,
  type MobileMaterialStatus,
} from './mobileSettingsPresentation'

function errorText(error: unknown, fallback: string) {
  return error instanceof Error && error.message.trim()
    ? error.message
    : fallback
}

export default function MobileMaterialLibraries() {
  const { showError, showInfo, showSuccess } = useToast()
  const [searchParams, setSearchParams] = useSearchParams()
  const requestedLibrary = searchParams.get('library')?.trim() ?? ''
  const [libraries, setLibraries] = useState<string[]>([])
  const [activeLibrary, setActiveLibrary] = useState('')
  const [materials, setMaterials] = useState<MaterialItem[]>([])
  const [stats, setStats] = useState<MaterialStats | null>(null)
  const [limits, setLimits] = useState<MaterialLimits | null>(null)
  const [query, setQuery] = useState('')
  const [loadingLibraries, setLoadingLibraries] = useState(true)
  const [loadingMaterials, setLoadingMaterials] = useState(false)
  const [libraryError, setLibraryError] = useState('')
  const [materialError, setMaterialError] = useState('')
  const [createOpen, setCreateOpen] = useState(false)
  const [manageOpen, setManageOpen] = useState(false)
  const [createBusy, setCreateBusy] = useState(false)
  const [deleteLibrary, setDeleteLibrary] = useState('')
  const [deleteBusy, setDeleteBusy] = useState(false)
  const [uploadProgress, setUploadProgress] = useState<UploadProgressView | null>(null)
  const [uploadFileName, setUploadFileName] = useState('')
  const [validatingUpload, setValidatingUpload] = useState(false)
  const [userId, setUserId] = useState('')
  const [taskId, setTaskId] = useState('')
  const [taskTarget, setTaskTarget] = useState<MobileMaterialRecoveryTarget | null>(null)
  const [taskFileName, setTaskFileName] = useState('')
  const [taskMessage, setTaskMessage] = useState('')
  const [taskProgressPercent, setTaskProgressPercent] = useState<number | null>(null)
  const uploadInputRef = useRef<HTMLInputElement | null>(null)
  const uploadInputId = useId()

  const loadLibraries = useCallback(async (preferred = requestedLibrary) => {
    setLoadingLibraries(true)
    setLibraryError('')
    try {
      const next = await listMaterialLibraries()
      setLibraries(next)
      const selected = preferred && next.includes(preferred)
        ? preferred
        : activeLibrary && next.includes(activeLibrary)
          ? activeLibrary
          : next[0] ?? ''
      setActiveLibrary(selected)
      if (selected && selected !== requestedLibrary) {
        setSearchParams({ library: selected }, { replace: true })
      }
      if (!selected) {
        if (requestedLibrary) setSearchParams({}, { replace: true })
        setMaterials([])
        setStats(null)
        setLimits(null)
      }
    } catch (loadError) {
      setLibraryError(errorText(loadError, '加载素材库失败，请稍后重试。'))
    } finally {
      setLoadingLibraries(false)
    }
  }, [activeLibrary, requestedLibrary, setSearchParams])

  const loadMaterials = useCallback(async (
    libraryName: string,
    background = false,
  ) => {
    if (!libraryName) return
    if (!background) {
      setLoadingMaterials(true)
      setMaterialError('')
    }
    try {
      const result = await listMaterialsWithStats(libraryName)
      setMaterials(result.materials)
      setStats(result.stats)
      setLimits(result.limits)
    } catch (loadError) {
      if (!background) {
        setMaterialError(errorText(loadError, '加载当前库素材失败，请稍后重试。'))
        setMaterials([])
        setStats(null)
        setLimits(null)
      }
    } finally {
      if (!background) setLoadingMaterials(false)
    }
  }, [])

  const persistMaterialRecovery = useCallback(async (
    nextTaskId: string,
    target: MobileMaterialRecoveryTarget,
    stepKey: 'material_auto_analysis' | 'material_reanalysis',
  ) => {
    let resolvedUserId = userId
    if (!resolvedUserId) {
      try {
        const response = await getMe()
        resolvedUserId = response.user?.user_id || response.user?.id || ''
        if (resolvedUserId) setUserId(resolvedUserId)
      } catch {
        // The server task remains valid when local recovery storage is unavailable.
      }
    }
    if (!resolvedUserId) return
    write({
      version: MOBILE_RECOVERY_CONTEXT_VERSION,
      user_id: resolvedUserId,
      feature: 'material',
      phase: 'processing',
      task_id: nextTaskId,
      draft_id: buildMaterialRecoveryDraftId(
        target.libraryName,
        target.materialId,
      ),
      step_key: stepKey,
      updated_at: new Date().toISOString(),
    })
  }, [userId])

  const clearTrackedRecovery = useCallback((
    completedTaskId: string,
    resolvedUserId = userId,
  ) => {
    if (!resolvedUserId) return
    const current = read(resolvedUserId, 'material')
    if (current?.task_id === completedTaskId) {
      clearFeature(resolvedUserId, 'material')
    }
  }, [userId])

  useEffect(() => {
    void loadLibraries()
    // The initial query string selects the first library; later changes are handled below.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  useEffect(() => {
    if (!requestedLibrary || !libraries.includes(requestedLibrary)) return
    setActiveLibrary(requestedLibrary)
  }, [libraries, requestedLibrary])

  useEffect(() => {
    if (activeLibrary) void loadMaterials(activeLibrary)
  }, [activeLibrary, loadMaterials])

  useEffect(() => {
    let cancelled = false
    void getMe()
      .then((response) => {
        if (cancelled || !response.authenticated || !response.user) return
        const nextUserId = response.user.user_id || response.user.id
        setUserId(nextUserId)
        const recovery = read(nextUserId, 'material')
        const target = parseMaterialRecoveryDraftId(recovery?.draft_id)
        if (
          recovery?.phase === 'processing'
          && recovery.task_id
          && target
        ) {
          setTaskId(recovery.task_id)
          setTaskTarget(target)
          setTaskMessage('正在恢复后台解析任务状态')
          setTaskProgressPercent(null)
        }
      })
      .catch(() => {
        // The protected list remains usable; recovery persistence is best effort.
      })
    return () => {
      cancelled = true
    }
  }, [])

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

      const completedTaskId = taskId
      const completedTarget = taskTarget
      clearTrackedRecovery(task.task_id || completedTaskId, task.user_id || userId)
      setTaskId('')
      setTaskTarget(null)
      setTaskFileName('')
      setTaskMessage('')
      setTaskProgressPercent(null)

      if (task.status === 'completed') {
        showSuccess('素材解析已完成')
      } else {
        showError(`素材解析失败${task.error ? `：${task.error}` : ''}`)
      }

      const libraryToRefresh = completedTarget?.libraryName === activeLibrary
        ? completedTarget.libraryName
        : activeLibrary
      if (libraryToRefresh) await loadMaterials(libraryToRefresh)
    },
    onNoticeablePollError: (pollError) => {
      showError(`解析任务状态查询暂时失败，系统仍会继续重试${formatTaskPollErrorDetail(pollError)}`)
    },
  })

  useEffect(() => {
    if (taskId || !materials.some((material) =>
      presentMobileMaterial(material).status === 'analyzing')) return
    const timer = window.setInterval(() => {
      if (activeLibrary) void loadMaterials(activeLibrary, true)
    }, 3000)
    return () => window.clearInterval(timer)
  }, [activeLibrary, loadMaterials, materials, taskId])

  const selectLibrary = (libraryName: string) => {
    if (libraryName === activeLibrary) return
    setQuery('')
    setMaterials([])
    setStats(null)
    setLimits(null)
    setActiveLibrary(libraryName)
    setSearchParams({ library: libraryName }, { replace: true })
  }

  const parsedMaterials = useMemo(
    () => materials
      .map((material) => {
        const view = presentMobileMaterial(material)
        const taskMatches = Boolean(
          taskId
          && taskTarget
          && taskTarget.libraryName === activeLibrary
          && taskTarget.materialId === view.id,
        )
        const analysis = presentMobileMaterialAnalysis({
          status: view.status,
          taskActive: taskMatches,
        })
        return {
          ...view,
          status: analysis.displayStatus,
          statusLabel: analysis.statusLabel,
        }
      })
      .filter((item) => item.id),
    [activeLibrary, materials, taskId, taskTarget],
  )
  const normalizedQuery = query.trim().toLocaleLowerCase()
  const visibleMaterials = useMemo(() => {
    if (!normalizedQuery) return parsedMaterials
    return parsedMaterials.filter((item) =>
      [
        item.name,
        item.description,
        item.textOcr,
        ...item.keywords,
      ].some((value) => value.toLocaleLowerCase().includes(normalizedQuery)),
    )
  }, [normalizedQuery, parsedMaterials])
  const visibleTaskFileName = taskFileName || (
    taskTarget?.libraryName === activeLibrary
      ? parsedMaterials.find((material) => material.id === taskTarget.materialId)?.name
      : ''
  ) || '当前素材'
  const materialLimit = limits?.maxCount ?? MATERIAL_LIBRARY_MAX_ITEMS
  const currentMaterialCount = limits?.currentCount ?? stats?.total ?? materials.length
  const materialDurationLimit = limits?.maxDurationSeconds ?? MATERIAL_VIDEO_MAX_SECONDS
  const materialLibraryFull = isMaterialLibraryFull(currentMaterialCount, materialLimit)

  const createLibrary = async (name: string) => {
    const trimmed = name.trim()
    if (!trimmed) return
    if (libraries.includes(trimmed)) {
      showError('已存在同名素材库。')
      return
    }
    setCreateBusy(true)
    try {
      await createMaterialLibrary(trimmed)
      showSuccess('素材库已创建')
      setCreateOpen(false)
      await loadLibraries(trimmed)
    } catch (createError) {
      showError(errorText(createError, '创建素材库失败，请稍后重试。'))
    } finally {
      setCreateBusy(false)
    }
  }

  const removeLibrary = async () => {
    const target = deleteLibrary
    if (!target) return
    setDeleteBusy(true)
    try {
      await deleteMaterialLibrary(target)
      showSuccess('素材库已删除')
      setDeleteLibrary('')
      if (activeLibrary === target) {
        setActiveLibrary('')
        setMaterials([])
        setStats(null)
        setLimits(null)
      }
      await loadLibraries('')
    } catch (deleteError) {
      showError(errorText(deleteError, '删除素材库失败，请稍后重试。'))
    } finally {
      setDeleteBusy(false)
    }
  }

  const uploadSelectedMaterial = async (file: File) => {
    if (!activeLibrary || uploadProgress || taskId || validatingUpload) {
      if (taskId) showInfo('请等待当前素材解析完成后再上传下一个素材。')
      return
    }
    if (materialLibraryFull) {
      showError(`当前素材库已有 ${currentMaterialCount} 个视频，已达到 ${materialLimit} 个上限。请先删除不需要的素材后再上传。`)
      if (uploadInputRef.current) uploadInputRef.current.value = ''
      return
    }

    setValidatingUpload(true)
    let validation
    try {
      validation = await validateMaterialUploadSelection([file], currentMaterialCount, {
        maxCount: materialLimit,
        maxDurationSeconds: materialDurationLimit,
      })
    } catch {
      validation = {
        ok: false as const,
        message: '无法读取视频时长。请确认文件完整，并选择可正常播放的 MP4 或 MOV 视频。',
      }
    } finally {
      setValidatingUpload(false)
    }
    if (!validation.ok) {
      showError(validation.message)
      if (uploadInputRef.current) uploadInputRef.current.value = ''
      return
    }

    setUploadFileName(file.name)
    setUploadProgress(createInitialUploadProgress([file]))
    try {
      const uploadResult = await uploadMaterial(activeLibrary, file, {
        onUploadProgress: (progress) => {
          setUploadProgress(toUploadProgressView(progress))
        },
        silentError: true,
      })
      setUploadProgress((current) => toUploadProcessingProgress(current, [file]))

      const materialId = getUploadedMaterialId(uploadResult.material)
      await loadMaterials(activeLibrary)
      if (!materialId) {
        showError('素材已上传，但服务器未返回素材编号，无法自动启动解析。请进入素材详情点击“开始解析”。')
        return
      }

      const target = {
        libraryName: activeLibrary,
        materialId,
      }
      try {
        const task = await analyzeMaterialTask(activeLibrary, materialId)
        setTaskId(task.task_id)
        setTaskTarget(target)
        setTaskFileName(file.name)
        setTaskMessage('后台正在准备解析素材')
        setTaskProgressPercent(null)
        await persistMaterialRecovery(
          task.task_id,
          target,
          'material_auto_analysis',
        )
        showSuccess('素材已上传，后台解析任务已启动')
      } catch (analysisError) {
        showError(
          `素材已上传，但自动解析未启动：${errorText(analysisError, '提交任务失败')}。可进入素材详情点击“开始解析”。`,
        )
      }
      await loadMaterials(activeLibrary)
    } catch (uploadError) {
      showError(materialUploadErrorMessage(uploadError, '上传素材失败，请检查文件后重试。'))
      await loadMaterials(activeLibrary, true)
    } finally {
      setUploadProgress(null)
      setUploadFileName('')
      if (uploadInputRef.current) uploadInputRef.current.value = ''
    }
  }

  if (loadingLibraries) {
    return <LibraryLoading />
  }
  if (libraryError) {
    return (
      <PageMessage
        tone="error"
        title="暂时无法加载素材库"
        message={libraryError}
        action={(
          <button
            type="button"
            onClick={() => void loadLibraries()}
            className="mt-5 inline-flex min-h-11 items-center gap-2 rounded-xl border border-slate-300 bg-white px-4 text-sm font-black text-slate-700"
          >
            <RefreshCw size={17} aria-hidden="true" />
            重新加载
          </button>
        )}
      />
    )
  }

  return (
    <>
      <ModalPortal>
        <div className="pointer-events-none fixed inset-x-0 top-[max(20px,env(safe-area-inset-top))] z-20 mx-auto h-14 w-full max-w-[1023px]">
          <button
            type="button"
            aria-controls={uploadInputId}
            aria-label={activeLibrary
              ? materialLibraryFull
                ? `${activeLibrary}已达到${materialLimit}个视频上限`
                : `上传视频到${activeLibrary}`
              : '建立素材库后上传视频'}
            disabled={Boolean(uploadProgress || taskId || validatingUpload || (activeLibrary && materialLibraryFull))}
            onClick={() => {
              if (activeLibrary) uploadInputRef.current?.click()
              else setCreateOpen(true)
            }}
            className="pointer-events-auto absolute right-3 top-0 flex h-14 items-center gap-1 px-1 text-[14px] font-medium text-violet-600 transition active:scale-95 disabled:text-slate-400"
          >
            <span className="flex h-[18px] w-[18px] items-center justify-center rounded-full bg-violet-600 text-white">
              {taskId || validatingUpload ? (
                <Loader2 size={13} className="animate-spin" aria-hidden="true" />
              ) : (
                <Plus size={14} strokeWidth={2.6} aria-hidden="true" />
              )}
            </span>
            {taskId ? '解析中' : validatingUpload ? '检查中' : materialLibraryFull ? '已满' : '上传'}
          </button>
        </div>
      </ModalPortal>

      <input
        id={uploadInputId}
        ref={uploadInputRef}
        type="file"
        accept="video/mp4,video/quicktime,.mp4,.mov"
        tabIndex={-1}
        aria-hidden="true"
        disabled={Boolean(uploadProgress || taskId || validatingUpload || materialLibraryFull)}
        className="hidden"
        onChange={(event) => {
          const file = event.currentTarget.files?.[0]
          if (file) void uploadSelectedMaterial(file)
        }}
      />

      <div className="flex min-h-[calc(100dvh-141px)] flex-col px-4 pb-0 pt-0 min-[640px]:px-6">

        {libraries.length === 0 ? (
          <PageMessage
            tone="empty"
            title="还没有画中画素材库"
            message="先建立一个素材库，再通过素材上传流程添加视频。"
            action={(
              <button
                type="button"
                onClick={() => setCreateOpen(true)}
                className="mt-5 inline-flex min-h-11 items-center gap-2 rounded-xl bg-violet-600 px-4 text-sm font-black text-white"
              >
                <FolderPlus size={18} aria-hidden="true" />
                建立第一个素材库
              </button>
            )}
          />
        ) : (
          <>
            <section className="relative">
              <div className="flex min-w-0 items-center gap-2">
                <div className="-mx-0.5 flex min-w-0 flex-1 gap-2 overflow-x-auto px-0.5 py-0.5">
                {libraries.map((libraryName) => {
                  const active = libraryName === activeLibrary
                  return (
                    <button
                      key={libraryName}
                      type="button"
                      onClick={() => selectLibrary(libraryName)}
                      className="group flex h-11 max-w-[126px] shrink-0 items-start justify-center truncate text-[12px] font-medium focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-violet-200"
                    >
                      <span className={`flex h-7 max-w-full items-center gap-1.5 truncate rounded-[5px] border px-2.5 transition ${
                        active
                          ? 'border-violet-300 bg-violet-50 text-violet-700'
                          : 'border-slate-200 bg-white text-slate-600 group-active:bg-slate-50'
                      }`}>
                        <span className="truncate">{libraryName}</span>
                        {active ? (
                          <span className={`shrink-0 rounded px-1 text-[10px] tabular-nums ${
                            materialLibraryFull
                              ? 'bg-rose-100 text-rose-600'
                              : 'bg-violet-100 text-violet-600'
                          }`}>
                            {materialLibraryCountLabel(currentMaterialCount, materialLimit)}
                          </span>
                        ) : null}
                      </span>
                    </button>
                  )
                })}
                </div>
                <button
                  type="button"
                  onClick={() => setManageOpen((current) => !current)}
                  className="flex h-11 shrink-0 items-center px-1 text-[12px] font-medium text-violet-600"
                >
                  管理素材库
                </button>
              </div>

              {manageOpen && (
                <div className="absolute right-0 top-10 z-30 w-40 overflow-hidden rounded-lg border border-slate-200 bg-white py-1 shadow-xl">
                  <button
                    type="button"
                    onClick={() => {
                      setManageOpen(false)
                      setCreateOpen(true)
                    }}
                    className="flex h-11 w-full items-center gap-2 px-3 text-left text-[13px] font-medium text-slate-700 active:bg-slate-50"
                  >
                    <FolderPlus size={16} className="text-violet-600" aria-hidden="true" />
                    新建素材库
                  </button>
                  <button
                    type="button"
                    onClick={() => {
                      setManageOpen(false)
                      setDeleteLibrary(activeLibrary)
                    }}
                    disabled={
                      !activeLibrary
                      || taskTarget?.libraryName === activeLibrary
                      || Boolean(uploadProgress)
                    }
                    className="flex h-11 w-full items-center gap-2 px-3 text-left text-[13px] font-medium text-rose-600 active:bg-rose-50 disabled:opacity-40"
                  >
                    <Trash2 size={16} aria-hidden="true" />
                    删除当前库
                  </button>
                </div>
              )}
            </section>

            <label className="relative mt-px block h-11">
              <span className="sr-only">搜索当前素材库</span>
              <Search
                size={17}
                className="pointer-events-none absolute left-3 top-[8.5px] text-slate-400"
                aria-hidden="true"
              />
              <input
                type="search"
                value={query}
                onChange={(event) => setQuery(event.target.value)}
                placeholder="搜索当前库素材"
                className="h-[34px] w-full rounded-md border border-slate-200 bg-white pl-9 pr-3 text-[13px] text-slate-900 outline-none placeholder:text-slate-400 focus:border-violet-400 focus:ring-2 focus:ring-violet-500/10"
              />
            </label>

            <p className={`-mt-1 mb-1 text-[11px] font-medium ${materialLibraryFull ? 'text-rose-500' : 'text-slate-400'}`}>
              当前 {materialLibraryCountLabel(currentMaterialCount, materialLimit)}；单个 MP4/MOV 不超过 {materialDurationLimit} 秒、200MB
            </p>

            {taskId && taskTarget && (
              <MaterialAnalysisTaskBanner
                target={taskTarget}
                fileName={visibleTaskFileName}
                message={taskMessage}
                progressPercent={taskProgressPercent}
              />
            )}

            {loadingMaterials ? (
              <MaterialGridSkeleton />
            ) : materialError ? (
              <PageMessage
                tone="error"
                title="暂时无法加载当前库"
                message={materialError}
                action={(
                  <button
                    type="button"
                    onClick={() => void loadMaterials(activeLibrary)}
                    className="mt-5 inline-flex min-h-11 items-center gap-2 rounded-xl border border-slate-300 bg-white px-4 text-sm font-black text-slate-700"
                  >
                    <RefreshCw size={17} aria-hidden="true" />
                    重试
                  </button>
                )}
              />
            ) : visibleMaterials.length === 0 ? (
              <PageMessage
                tone="empty"
                title={normalizedQuery ? '没有匹配的素材' : '当前素材库为空'}
                message={normalizedQuery
                  ? '换一个素材名、关键词或 OCR 文字试试。'
                  : '上传完成后素材会先进入列表；后台解析任务成功启动后再更新关键词、描述与 OCR。'}
              />
            ) : (
              <div className="mt-3 grid grid-cols-2 gap-x-[13px] gap-y-4 min-[640px]:grid-cols-3 min-[640px]:gap-x-4">
                {visibleMaterials.map((material) => (
                  <Link
                    key={material.id}
                    to={buildMobileMaterialDetailPath(activeLibrary, material.id)}
                    className="overflow-hidden rounded-lg border border-slate-200 bg-white transition active:scale-[0.985]"
                  >
                    <div className="relative aspect-square overflow-hidden bg-slate-100">
                      <div className="absolute inset-0 flex items-center justify-center text-slate-300">
                        <ImageIcon size={34} aria-hidden="true" />
                      </div>
                      <video
                        src={resolveMaterialFileUrl(activeLibrary, material.id)}
                        muted
                        playsInline
                        preload="metadata"
                        className="relative h-full w-full object-cover"
                      />
                      <span className="absolute bottom-2 left-2 flex h-6 w-6 items-center justify-center rounded-full bg-black/75 text-white">
                        <Play size={11} fill="currentColor" className="ml-0.5" aria-hidden="true" />
                      </span>
                      {material.duration && (
                        <span className="absolute bottom-2 right-2 rounded bg-slate-950/75 px-1.5 py-0.5 text-[10px] font-medium text-white">
                          {material.duration}
                        </span>
                      )}
                    </div>
                    <div className="min-w-0 px-2.5 pb-2 pt-2">
                      <div className="flex items-center gap-1">
                        <h4 className="min-w-0 flex-1 truncate text-[12px] font-semibold text-slate-950">
                          {material.name}
                        </h4>
                        <MoreHorizontal size={17} className="shrink-0 text-slate-400" aria-hidden="true" />
                      </div>
                      <div className="mt-1">
                        <MaterialStatusBadge status={material.status} label={material.statusLabel} />
                      </div>
                    </div>
                  </Link>
                ))}
              </div>
            )}

            <p className="mt-auto flex min-h-12 items-center justify-center pt-2 text-center text-[11px] font-medium text-slate-400">
              每个库最多 {materialLimit} 个视频；上传成功后会启动后台解析
            </p>
          </>
        )}
      </div>

      <UploadProgressModal
        open={Boolean(uploadProgress)}
        progress={uploadProgress}
        title="正在上传素材"
        description="文件正在传输到服务器，请保持页面打开"
        processingTitle="上传完成，正在启动解析"
        processingDescription="服务器正在保存视频并创建后台解析任务"
        fileLabel={uploadFileName || '画中画素材'}
      />

      <CreateLibraryDialog
        open={createOpen}
        busy={createBusy}
        onCreate={createLibrary}
        onClose={() => {
          if (!createBusy) setCreateOpen(false)
        }}
      />
      <ConfirmDialogB
        open={Boolean(deleteLibrary)}
        title="删除素材库"
        description={(
          <>
            确定删除素材库 <span className="font-black text-slate-800">“{deleteLibrary}”</span> 吗？
            库内所有素材和解析结果都会一并删除，且不可恢复。
          </>
        )}
        confirmLabel="确认删除"
        busyLabel="删除中"
        busy={deleteBusy}
        tone="danger"
        onConfirm={removeLibrary}
        onCancel={() => {
          if (!deleteBusy) setDeleteLibrary('')
        }}
      />
    </>
  )
}

function CreateLibraryDialog({
  open,
  busy,
  onCreate,
  onClose,
}: {
  open: boolean
  busy: boolean
  onCreate: (name: string) => Promise<void>
  onClose: () => void
}) {
  const [name, setName] = useState('')
  const inputRef = useRef<HTMLInputElement | null>(null)
  const titleId = useId()

  useEffect(() => {
    if (!open) {
      setName('')
      return
    }
    const frame = window.requestAnimationFrame(() => inputRef.current?.focus())
    return () => window.cancelAnimationFrame(frame)
  }, [open])

  if (!open) return null

  return (
    <ModalPortal>
      <div
        className="fixed inset-0 z-[120] flex items-end bg-black/45 px-4 pb-[max(1rem,env(safe-area-inset-bottom))] pt-16 backdrop-blur-sm min-[640px]:items-center min-[640px]:justify-center"
        onClick={() => {
          if (!busy) onClose()
        }}
      >
        <form
          role="dialog"
          aria-modal="true"
          aria-labelledby={titleId}
          onSubmit={(event) => {
            event.preventDefault()
            if (name.trim() && !busy) void onCreate(name)
          }}
          onClick={(event) => event.stopPropagation()}
          className="w-full max-w-md rounded-[2rem] bg-white px-5 pb-6 pt-5 shadow-2xl"
        >
          <div className="flex items-center justify-between gap-3">
            <h2 id={titleId} className="text-lg font-black text-slate-950">新建素材库</h2>
            <button
              type="button"
              aria-label="关闭"
              onClick={onClose}
              disabled={busy}
              className="flex h-11 w-11 items-center justify-center rounded-full text-slate-500 active:bg-slate-100 disabled:opacity-50"
            >
              <X size={20} aria-hidden="true" />
            </button>
          </div>
          <label className="mt-5 block">
            <span className="mb-2 block text-sm font-black text-slate-900">素材库名称</span>
            <input
              ref={inputRef}
              value={name}
              onChange={(event) => setName(event.target.value)}
              maxLength={80}
              placeholder="例如：产品展示"
              disabled={busy}
              className="h-12 w-full rounded-xl border border-slate-300 bg-white px-4 text-base text-slate-900 outline-none placeholder:text-slate-400 focus:border-violet-500 focus:ring-4 focus:ring-violet-500/10 disabled:bg-slate-100"
            />
          </label>
          <div className="mt-6 grid grid-cols-2 gap-3">
            <button
              type="button"
              onClick={onClose}
              disabled={busy}
              className="min-h-12 rounded-xl border border-slate-300 bg-white px-4 text-sm font-black text-slate-600 disabled:opacity-50"
            >
              取消
            </button>
            <button
              type="submit"
              disabled={!name.trim() || busy}
              className="flex min-h-12 items-center justify-center gap-2 rounded-xl bg-violet-600 px-4 text-sm font-black text-white disabled:bg-slate-300"
            >
              {busy && <Loader2 size={17} className="animate-spin" aria-hidden="true" />}
              {busy ? '创建中' : '创建素材库'}
            </button>
          </div>
        </form>
      </div>
    </ModalPortal>
  )
}

function MaterialAnalysisTaskBanner({
  target,
  fileName,
  message,
  progressPercent,
}: {
  target: MobileMaterialRecoveryTarget
  fileName: string
  message: string
  progressPercent: number | null
}) {
  return (
    <section
      role="status"
      aria-live="polite"
      className="mt-3 rounded-lg border border-violet-200 bg-violet-50 px-3 py-2.5"
    >
      <div className="flex items-center gap-2.5">
        <Loader2
          size={17}
          className="shrink-0 animate-spin text-violet-600"
          aria-hidden="true"
        />
        <div className="min-w-0 flex-1">
          <p className="truncate text-[13px] font-semibold text-violet-950">
            {fileName}
          </p>
          <p className="mt-0.5 text-[11px] font-medium leading-5 text-violet-700">
            {message || '后台正在解析画面、关键词与 OCR'}
          </p>
        </div>
        {progressPercent !== null && (
          <span className="shrink-0 text-[12px] font-semibold tabular-nums text-violet-700">
            {progressPercent}%
          </span>
        )}
      </div>
      {progressPercent !== null && (
        <div
          role="progressbar"
          aria-label="素材解析进度"
          aria-valuemin={0}
          aria-valuemax={100}
          aria-valuenow={progressPercent}
          className="mt-2 h-1 overflow-hidden rounded-full bg-violet-200"
        >
          <span
            className="block h-full rounded-full bg-violet-600 transition-[width] duration-300"
            style={{ width: `${progressPercent}%` }}
          />
        </div>
      )}
      <Link
        to={buildMobileMaterialDetailPath(
          target.libraryName,
          target.materialId,
        )}
        className="mt-1 flex min-h-11 items-center justify-end text-[12px] font-semibold text-violet-700"
      >
        查看解析详情
      </Link>
    </section>
  )
}

function MaterialStatusBadge({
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
      ) : status === 'pending' ? (
        <Clock3 size={13} aria-hidden="true" />
      ) : status === 'failed' ? (
        <AlertCircle size={13} aria-hidden="true" />
      ) : (
        <span className="h-2 w-2 rounded-full border border-current" aria-hidden="true" />
      )}
      {label}
    </span>
  )
}

function LibraryLoading() {
  return (
    <div className="px-4 pb-8 pt-5 min-[640px]:px-6" aria-label="正在加载素材库">
      <div className="flex gap-2">
        {Array.from({ length: 3 }, (_, index) => (
          <div key={index} className="h-7 w-20 animate-pulse rounded-md bg-slate-200" />
        ))}
      </div>
      <div className="mt-4 h-9 animate-pulse rounded-lg bg-slate-100" />
      <MaterialGridSkeleton />
    </div>
  )
}

function MaterialGridSkeleton() {
  return (
    <div className="mt-3 grid grid-cols-2 gap-3 min-[640px]:grid-cols-3" aria-label="正在加载素材">
      {Array.from({ length: 4 }, (_, index) => (
        <div key={index} className="overflow-hidden rounded-lg border border-slate-200 bg-white">
          <div className="aspect-square animate-pulse bg-slate-200" />
          <div className="space-y-2 p-3">
            <div className="h-4 w-3/4 animate-pulse rounded bg-slate-200" />
            <div className="h-3 w-full animate-pulse rounded bg-slate-100" />
          </div>
        </div>
      ))}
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
  action?: React.ReactNode
}) {
  const Icon = tone === 'error' ? AlertCircle : Film
  return (
    <section
      role={tone === 'error' ? 'alert' : undefined}
      className="flex min-h-64 flex-col items-center justify-center px-6 py-8 text-center"
    >
      <span className={`flex h-14 w-14 items-center justify-center rounded-2xl ${
        tone === 'error'
          ? 'bg-rose-50 text-rose-600'
          : 'bg-violet-50 text-violet-600'
      }`}>
        <Icon size={26} aria-hidden="true" />
      </span>
      <h3 className="mt-4 text-lg font-black text-slate-950">{title}</h3>
      <p className="mt-2 max-w-sm text-sm font-medium leading-6 text-slate-500">{message}</p>
      {action}
    </section>
  )
}
