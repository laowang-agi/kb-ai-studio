import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  AlertCircle,
  AlertTriangle,
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  Eye,
  FileImage,
  FileVideo,
  Loader2,
  RefreshCw,
  RotateCcw,
  Search,
  ShieldAlert,
  ShieldCheck,
  Trash2,
  X,
  XCircle,
} from 'lucide-react'

import {
  cleanupAdminContentSafetyScans,
  getAdminContentSafetyConfig,
  getAdminContentSafetyScan,
  getAdminContentSafetyStats,
  listAdminContentSafetyScans,
  updateAdminContentSafetyConfig,
  updateAdminContentSafetyRuntimePolicy,
  type ContentSafetyConfig,
  type ContentSafetyCleanupRequest,
  type ContentSafetyCleanupResult,
  type ContentSafetyFrameResult,
  type ContentSafetyScan,
  type ContentSafetyScanDetail,
  type ContentSafetyScanDetails,
  type ContentSafetyStats,
  type ContentSafetyRuntimeDevice,
  type ContentSafetyRuntimePolicyUpdate,
} from '../../api/contentSafety'
import ConfirmDialogB from '../feedback/ConfirmDialogB'
import ModalPortal from '../feedback/ModalPortal'
import { useToast } from '../feedback/ToastContext'
import { dualStagePresentation, isDualContentSafetyRecord } from './contentSafetyPresentation'
import HistoryCleanupScopeDialog, { type HistoryCleanupScope } from './HistoryCleanupScopeDialog'

const PAGE_SIZE = 25
const GPU_IDLE_RELEASE_PRESETS = [60, 120, 300, 0] as const

type ConfigConfirm =
  | { kind: 'toggle'; enabled: boolean }
  | { kind: 'restore' }
  | null

type CleanupConfirm = {
  payload: ContentSafetyCleanupRequest
  preview: ContentSafetyCleanupResult
} | null

type RuntimePolicyDraft = {
  device: ContentSafetyRuntimeDevice
  gpuIdleReleaseSeconds: number
}

type RuntimePolicyConfirm =
  | { kind: 'gpu'; draft: RuntimePolicyDraft }
  | { kind: 'restore' }
  | null

const SOURCE_OPTIONS = [
  ['digital_human_temp_upload', '数字分身上传'],
  ['video_group_temp_upload', '视频组临时上传'],
  ['video_group_entry', '视频组素材'],
  ['project_custom_cover_upload', '项目自定义封面'],
  ['cover_template_image_upload', '封面模板图片'],
  ['pip_material_library_upload', '画中画素材库'],
  ['manual_pip_material_upload', '手动画中画素材'],
  ['publish_custom_video_upload', '发布自定义视频'],
  ['metahuman_project_result', '数字人成片'],
  ['metahuman_upload_result', '数字人上传结果'],
] as const

const SELECT_CLASS = 'h-9 cursor-pointer appearance-none rounded-lg border border-slate-200 bg-white px-3 pr-8 text-sm text-slate-700 outline-none transition focus:border-purple-500 focus:ring-2 focus:ring-purple-500/20'
const SELECT_STYLE = {
  backgroundImage: "url(\"data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='16' height='16' viewBox='0 0 24 24' fill='none' stroke='%2364748b' stroke-width='2' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='m6 9 6 6 6-6'/%3E%3C/svg%3E\")",
  backgroundPosition: 'right 10px center',
  backgroundRepeat: 'no-repeat',
}

export default function ContentSafetyAdminPanel() {
  const toast = useToast()
  const [config, setConfig] = useState<ContentSafetyConfig | null>(null)
  const [stats, setStats] = useState<ContentSafetyStats | null>(null)
  const [scans, setScans] = useState<ContentSafetyScan[]>([])
  const [total, setTotal] = useState(0)
  const [page, setPage] = useState(1)

  const [status, setStatus] = useState('')
  const [source, setSource] = useState('')
  const [media, setMedia] = useState('')
  const [user, setUser] = useState('')
  const [queryInput, setQueryInput] = useState('')
  const [query, setQuery] = useState('')
  const [dateFrom, setDateFrom] = useState('')
  const [dateTo, setDateTo] = useState('')

  const [loadingConfig, setLoadingConfig] = useState(true)
  const [loadingStats, setLoadingStats] = useState(true)
  const [loadingScans, setLoadingScans] = useState(true)
  const [refreshing, setRefreshing] = useState(false)
  const [configError, setConfigError] = useState('')
  const [statsError, setStatsError] = useState('')
  const [scansError, setScansError] = useState('')
  const [confirm, setConfirm] = useState<ConfigConfirm>(null)
  const [confirmBusy, setConfirmBusy] = useState(false)
  const [runtimePolicyConfirm, setRuntimePolicyConfirm] = useState<RuntimePolicyConfirm>(null)
  const [runtimePolicyBusy, setRuntimePolicyBusy] = useState(false)
  const [cleanupScopeOpen, setCleanupScopeOpen] = useState(false)
  const [cleanupPreviewScope, setCleanupPreviewScope] = useState<HistoryCleanupScope | null>(null)
  const [cleanupConfirm, setCleanupConfirm] = useState<CleanupConfirm>(null)
  const [cleanupBusy, setCleanupBusy] = useState(false)

  const [selectedScan, setSelectedScan] = useState<ContentSafetyScan | null>(null)
  const [scanDetail, setScanDetail] = useState<ContentSafetyScanDetail | null>(null)
  const [detailLoading, setDetailLoading] = useState(false)
  const [detailError, setDetailError] = useState('')
  const configRequestIdRef = useRef(0)
  const statsRequestIdRef = useRef(0)
  const scansRequestIdRef = useRef(0)
  const detailRequestIdRef = useRef(0)
  const configMutationRef = useRef(false)

  const totalPages = Math.max(1, Math.ceil(total / PAGE_SIZE))
  const cleanupFilters = useMemo(() => ({
    status: status || undefined,
    source: source || undefined,
    media: media || undefined,
    user: user.trim() || undefined,
    q: query.trim() || undefined,
    date_from: dateFrom || undefined,
    date_to: dateTo || undefined,
  }), [dateFrom, dateTo, media, query, source, status, user])
  const hasCleanupFilters = Object.values(cleanupFilters).some(Boolean)
  const cleanupDateRangeInvalid = Boolean(dateFrom && dateTo && dateFrom > dateTo)

  const loadConfig = useCallback(async (showSpinner = true) => {
    const requestId = ++configRequestIdRef.current
    if (showSpinner) setLoadingConfig(true)
    setConfigError('')
    try {
      const nextConfig = await getAdminContentSafetyConfig()
      if (requestId === configRequestIdRef.current && !configMutationRef.current) setConfig(nextConfig)
    } catch (error) {
      if (requestId === configRequestIdRef.current) {
        setConfigError(error instanceof Error ? error.message : '内容安全配置加载失败')
      }
    } finally {
      if (requestId === configRequestIdRef.current) setLoadingConfig(false)
    }
  }, [])

  const loadStats = useCallback(async (showSpinner = true) => {
    const requestId = ++statsRequestIdRef.current
    if (showSpinner) setLoadingStats(true)
    setStatsError('')
    if (dateFrom && dateTo && dateFrom > dateTo) {
      setStatsError('开始日期不能晚于结束日期')
      setLoadingStats(false)
      return
    }
    try {
      const nextStats = await getAdminContentSafetyStats({ date_from: dateFrom, date_to: dateTo })
      if (requestId === statsRequestIdRef.current) setStats(nextStats)
    } catch (error) {
      if (requestId === statsRequestIdRef.current) {
        setStatsError(error instanceof Error ? error.message : '检测统计加载失败')
      }
    } finally {
      if (requestId === statsRequestIdRef.current) setLoadingStats(false)
    }
  }, [dateFrom, dateTo])

  const loadScans = useCallback(async (showSpinner = true) => {
    const requestId = ++scansRequestIdRef.current
    if (showSpinner) setLoadingScans(true)
    setScansError('')
    if (dateFrom && dateTo && dateFrom > dateTo) {
      setScansError('开始日期不能晚于结束日期')
      setLoadingScans(false)
      return
    }
    try {
      const response = await listAdminContentSafetyScans({
        page,
        page_size: PAGE_SIZE,
        status,
        source,
        media,
        user: user.trim(),
        q: query,
        date_from: dateFrom,
        date_to: dateTo,
      })
      if (requestId === scansRequestIdRef.current) {
        const lastPage = Math.max(1, response.pages)
        if (page > lastPage) {
          setTotal(response.total)
          setPage(lastPage)
          return
        }
        setScans(response.items)
        setTotal(response.total)
      }
    } catch (error) {
      if (requestId === scansRequestIdRef.current) {
        setScansError(error instanceof Error ? error.message : '检测记录加载失败')
      }
    } finally {
      if (requestId === scansRequestIdRef.current) setLoadingScans(false)
    }
  }, [dateFrom, dateTo, media, page, query, source, status, user])

  useEffect(() => {
    loadConfig().catch(() => undefined)
  }, [loadConfig])

  useEffect(() => {
    loadStats().catch(() => undefined)
  }, [loadStats])

  useEffect(() => {
    loadScans().catch(() => undefined)
  }, [loadScans])

  const refreshAll = async () => {
    setRefreshing(true)
    await Promise.allSettled([loadConfig(false), loadStats(false), loadScans(false)])
    setRefreshing(false)
  }

  const changeFilter = (setter: (value: string) => void, value: string) => {
    setter(value)
    setPage(1)
  }

  const applySearch = () => {
    setQuery(queryInput.trim())
    setPage(1)
  }

  const resetFilters = () => {
    setStatus('')
    setSource('')
    setMedia('')
    setUser('')
    setQueryInput('')
    setQuery('')
    setDateFrom('')
    setDateTo('')
    setPage(1)
  }

  const executeConfigConfirm = async () => {
    if (!confirm) return
    setConfirmBusy(true)
    configMutationRef.current = true
    configRequestIdRef.current += 1
    try {
      const enabled = confirm.kind === 'restore' ? null : confirm.enabled
      const next = await updateAdminContentSafetyConfig({
        enabled,
        reason: confirm.kind === 'restore' ? 'admin_restore_deployment_default' : 'admin_console_toggle',
      })
      setConfig(next)
      setConfirm(null)
      if (confirm.kind === 'restore') {
        toast.showSuccess(`已恢复部署默认，内容安全检测当前${next.enabled ? '开启' : '关闭'}`)
      } else {
        toast.showSuccess(next.enabled ? '内容安全检测已开启' : '内容安全检测已关闭')
      }
    } catch (error) {
      toast.showError(error instanceof Error ? error.message : '内容安全配置更新失败')
    } finally {
      configMutationRef.current = false
      setConfirmBusy(false)
    }
  }

  const updateRuntimePolicy = async (
    payload: ContentSafetyRuntimePolicyUpdate,
    successMessage: (next: ContentSafetyConfig) => string,
  ) => {
    setRuntimePolicyBusy(true)
    configMutationRef.current = true
    configRequestIdRef.current += 1
    try {
      const next = await updateAdminContentSafetyRuntimePolicy(payload)
      setConfig(next)
      setRuntimePolicyConfirm(null)
      toast.showSuccess(successMessage(next))
      return true
    } catch (error) {
      toast.showError(error instanceof Error ? error.message : '内容安全运行策略更新失败')
      return false
    } finally {
      configMutationRef.current = false
      setRuntimePolicyBusy(false)
    }
  }

  const saveRuntimePolicy = async (draft: RuntimePolicyDraft) => {
    if (draft.device !== 'cpu') {
      setRuntimePolicyConfirm({ kind: 'gpu', draft })
      return
    }
    await updateRuntimePolicy(
      {
        device: draft.device,
        gpu_idle_release_seconds: draft.gpuIdleReleaseSeconds,
        reason: 'admin_console_runtime_policy',
      },
      (next) => `运行设备已切换为${runtimeDeviceLabel(next.effective_device || draft.device)}`,
    )
  }

  const executeRuntimePolicyConfirm = async () => {
    if (!runtimePolicyConfirm) return
    if (runtimePolicyConfirm.kind === 'restore') {
      await updateRuntimePolicy(
        {
          device: null,
          gpu_idle_release_seconds: null,
          reason: 'admin_restore_runtime_policy_default',
        },
        (next) => `已恢复运行策略部署默认：${runtimeDeviceLabel(next.effective_device || next.deployment_device_default || 'cpu')}`,
      )
      return
    }
    const { draft } = runtimePolicyConfirm
    await updateRuntimePolicy(
      {
        device: draft.device,
        gpu_idle_release_seconds: draft.gpuIdleReleaseSeconds,
        reason: 'admin_console_runtime_policy_gpu_confirmed',
      },
      () => draft.device === 'auto'
        ? `内容安全检测已切换为 GPU 优先，空闲释放时间为 ${idleReleaseLabel(draft.gpuIdleReleaseSeconds)}`
        : `内容安全检测已切换为 GPU，空闲释放时间为 ${idleReleaseLabel(draft.gpuIdleReleaseSeconds)}`,
    )
  }

  const previewCleanup = async (scope: HistoryCleanupScope) => {
    if (scope === 'filtered' && (!hasCleanupFilters || cleanupDateRangeInvalid)) {
      toast.showInfo(cleanupDateRangeInvalid ? '开始日期不能晚于结束日期' : '请先设置筛选条件')
      return
    }
    setCleanupPreviewScope(scope)
    const payload: ContentSafetyCleanupRequest = {
      scope,
      filters: scope === 'filtered' ? cleanupFilters : {},
      dry_run: true,
    }
    try {
      const preview = await cleanupAdminContentSafetyScans(payload)
      setCleanupScopeOpen(false)
      if (preview.matched_count <= 0) {
        toast.showInfo('当前范围没有可清理的检测记录')
        return
      }
      setCleanupConfirm({ payload: { ...payload, dry_run: false }, preview })
    } catch (error) {
      toast.showError(error instanceof Error ? error.message : '检测记录清理预览失败')
    } finally {
      setCleanupPreviewScope(null)
    }
  }

  const executeCleanup = async () => {
    if (!cleanupConfirm) return
    setCleanupBusy(true)
    try {
      const result = await cleanupAdminContentSafetyScans(cleanupConfirm.payload)
      closeDetail()
      setCleanupConfirm(null)
      toast.showSuccess(`已清理 ${result.deleted_count} 条检测记录，内容安全配置保持不变`)
      if (page === 1) {
        await Promise.allSettled([loadStats(false), loadScans(false)])
      } else {
        setPage(1)
        await loadStats(false)
      }
    } catch (error) {
      toast.showError(error instanceof Error ? error.message : '检测记录清理失败')
    } finally {
      setCleanupBusy(false)
    }
  }

  const openDetail = async (scan: ContentSafetyScan) => {
    const requestId = ++detailRequestIdRef.current
    setSelectedScan(scan)
    setScanDetail(null)
    setDetailError('')
    setDetailLoading(true)
    try {
      const nextDetail = await getAdminContentSafetyScan(scan.id)
      if (requestId === detailRequestIdRef.current) setScanDetail(nextDetail)
    } catch (error) {
      if (requestId === detailRequestIdRef.current) {
        setDetailError(error instanceof Error ? error.message : '检测详情加载失败')
      }
    } finally {
      if (requestId === detailRequestIdRef.current) setDetailLoading(false)
    }
  }

  const closeDetail = useCallback(() => {
    detailRequestIdRef.current += 1
    setSelectedScan(null)
    setScanDetail(null)
    setDetailError('')
  }, [])

  const confirmCopy = configConfirmCopy(confirm, config)
  const runtimeConfirmCopy = runtimePolicyConfirmCopy(runtimePolicyConfirm, config)

  return (
    <div className="flex min-h-0 flex-1 flex-col gap-4 overflow-y-auto pr-1">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-lg font-bold tracking-tight text-slate-900">内容安全</h2>
          <p className="mt-1 text-xs text-slate-500">管理新素材的鉴黄检测策略，并追溯每一次检测结果。</p>
        </div>
        <div className="flex items-center gap-2">
          <button type="button" onClick={() => setCleanupScopeOpen(true)} className="inline-flex h-9 items-center gap-2 rounded-xl border border-rose-200 bg-white px-3 text-xs font-semibold text-rose-600 transition hover:bg-rose-50">
            <Trash2 size={14} />清理检测记录
          </button>
          <button
            type="button"
            onClick={refreshAll}
            disabled={refreshing}
            className="inline-flex h-9 items-center gap-2 rounded-xl border border-slate-200 bg-white px-3 text-xs font-semibold text-slate-700 transition hover:border-violet-200 hover:text-violet-700 disabled:cursor-not-allowed disabled:opacity-50"
          >
            <RefreshCw size={14} className={refreshing ? 'animate-spin' : ''} />
            刷新数据
          </button>
        </div>
      </div>

      {loadingConfig ? (
        <div className="flex min-h-[180px] items-center justify-center rounded-2xl border border-slate-200 bg-white text-sm text-slate-500" aria-live="polite">
          <Loader2 size={18} className="mr-2 animate-spin text-violet-500" />
          正在加载内容安全配置
        </div>
      ) : configError || !config ? (
        <InlineError message={configError || '没有获取到内容安全配置'} onRetry={() => loadConfig()} />
      ) : (
        <div className="grid shrink-0 gap-4 xl:grid-cols-[minmax(0,1.55fr)_minmax(340px,0.85fr)]">
          <ConfigSection
            config={config}
            busy={confirmBusy || runtimePolicyBusy}
            onToggle={() => setConfirm({ kind: 'toggle', enabled: !config.enabled })}
            onRestore={() => setConfirm({ kind: 'restore' })}
            onSaveRuntime={saveRuntimePolicy}
            onRestoreRuntime={() => setRuntimePolicyConfirm({ kind: 'restore' })}
          />
          <StatsSection stats={stats} loading={loadingStats} error={statsError} onRetry={() => loadStats()} />
        </div>
      )}

      <section className="flex min-h-[420px] flex-1 flex-col overflow-hidden rounded-2xl border border-slate-200 bg-white">
        <div className="shrink-0 border-b border-slate-100 px-5 py-4">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div>
              <h3 className="text-sm font-semibold text-slate-900">检测记录</h3>
              <p className="mt-1 text-xs text-slate-500">仅展示文件名，不暴露服务器完整路径。共 {total} 条记录。</p>
            </div>
            <button type="button" onClick={resetFilters} className="inline-flex h-9 items-center gap-2 rounded-xl px-3 text-xs font-semibold text-slate-500 transition hover:bg-slate-50 hover:text-slate-800">
              <RotateCcw size={14} />
              清空筛选
            </button>
          </div>

          <div className="mt-4 grid gap-2 md:grid-cols-2 xl:grid-cols-4 2xl:grid-cols-[minmax(190px,1.3fr)_130px_190px_120px_minmax(150px,0.9fr)_140px_140px]">
            <label className="relative block">
              <span className="sr-only">搜索检测记录</span>
              <Search size={15} className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-slate-400" />
              <input
                value={queryInput}
                onChange={(event) => setQueryInput(event.target.value)}
                maxLength={200}
                onKeyDown={(event) => {
                  if (event.key === 'Enter') applySearch()
                }}
                placeholder="文件名、来源编号"
                className="h-9 w-full rounded-lg border border-slate-200 bg-white pl-9 pr-12 text-sm text-slate-700 outline-none transition placeholder:text-slate-400 focus:border-purple-500 focus:ring-2 focus:ring-purple-500/20"
              />
              <button type="button" onClick={applySearch} className="absolute right-1 top-1 h-7 rounded-md px-2 text-[11px] font-semibold text-violet-600 transition hover:bg-violet-50">搜索</button>
            </label>
            <FilterSelect label="检测状态" value={status} onChange={(value) => changeFilter(setStatus, value)} options={[
              ['', '全部状态'], ['passed', '已通过'], ['blocked', '已拦截'], ['error', '检测异常'],
            ]} />
            <FilterSelect label="业务来源" value={source} onChange={(value) => changeFilter(setSource, value)} options={[['', '全部来源'], ...SOURCE_OPTIONS]} />
            <FilterSelect label="媒体类型" value={media} onChange={(value) => changeFilter(setMedia, value)} options={[
              ['', '全部媒体'], ['video', '视频'], ['image', '图片'],
            ]} />
            <label>
              <span className="sr-only">用户</span>
              <input
                value={user}
                onChange={(event) => changeFilter(setUser, event.target.value)}
                maxLength={128}
                placeholder="用户 ID"
                className="h-9 w-full rounded-lg border border-slate-200 bg-white px-3 text-sm text-slate-700 outline-none transition placeholder:text-slate-400 focus:border-purple-500 focus:ring-2 focus:ring-purple-500/20"
              />
            </label>
            <DateInput label="开始日期" value={dateFrom} onChange={(value) => changeFilter(setDateFrom, value)} />
            <DateInput label="结束日期" value={dateTo} onChange={(value) => changeFilter(setDateTo, value)} />
          </div>
        </div>

        <div className="min-h-0 flex-1 overflow-auto">
          {loadingScans ? (
            <div className="flex min-h-[240px] items-center justify-center text-sm text-slate-500" aria-live="polite">
              <Loader2 size={18} className="mr-2 animate-spin text-violet-500" />
              正在加载检测记录
            </div>
          ) : scansError ? (
            <InlineError message={scansError} onRetry={() => loadScans()} borderless />
          ) : scans.length === 0 ? (
            <div className="flex min-h-[240px] flex-col items-center justify-center px-6 text-center">
              <ShieldCheck size={36} className="text-slate-300" />
              <h4 className="mt-3 text-sm font-semibold text-slate-800">没有符合条件的检测记录</h4>
              <p className="mt-1 text-xs text-slate-500">调整筛选条件后再试，或等待新的素材检测完成。</p>
            </div>
          ) : (
            <table className="w-full min-w-[1120px] text-left">
              <thead className="sticky top-0 z-10 bg-slate-50 text-[11px] font-semibold uppercase tracking-wide text-slate-500">
                <tr>
                  <th className="px-5 py-3">时间</th>
                  <th className="px-3 py-3">结果</th>
                  <th className="px-3 py-3">业务来源</th>
                  <th className="px-3 py-3">素材</th>
                  <th className="px-3 py-3">用户</th>
                  <th className="px-3 py-3">阶段分数</th>
                  <th className="px-3 py-3 text-right">操作</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {scans.map((scan) => (
                  <ScanRow key={scan.id} scan={scan} onOpen={() => openDetail(scan)} />
                ))}
              </tbody>
            </table>
          )}
        </div>

        <div className="flex shrink-0 items-center justify-between border-t border-slate-100 px-5 py-3 text-xs text-slate-500">
          <span>第 {Math.min(page, totalPages)} / {totalPages} 页 · 每页 {PAGE_SIZE} 条</span>
          <div className="flex items-center gap-2">
            <button type="button" disabled={page <= 1 || loadingScans} onClick={() => setPage((value) => Math.max(1, value - 1))} className="inline-flex h-8 items-center gap-1 rounded-lg border border-slate-200 bg-white px-3 font-semibold text-slate-600 transition hover:border-violet-200 hover:text-violet-700 disabled:cursor-not-allowed disabled:opacity-40">
              <ChevronLeft size={14} />上一页
            </button>
            <button type="button" disabled={page >= totalPages || loadingScans} onClick={() => setPage((value) => Math.min(totalPages, value + 1))} className="inline-flex h-8 items-center gap-1 rounded-lg border border-slate-200 bg-white px-3 font-semibold text-slate-600 transition hover:border-violet-200 hover:text-violet-700 disabled:cursor-not-allowed disabled:opacity-40">
              下一页<ChevronRight size={14} />
            </button>
          </div>
        </div>
      </section>

      <ConfirmDialogB
        open={!!confirm}
        title={confirmCopy.title}
        description={confirmCopy.description}
        confirmLabel={confirmCopy.confirmLabel}
        tone={confirmCopy.tone}
        busy={confirmBusy}
        onCancel={() => {
          if (!confirmBusy) setConfirm(null)
        }}
        onConfirm={executeConfigConfirm}
      />

      <ConfirmDialogB
        open={!!runtimePolicyConfirm}
        title={runtimeConfirmCopy.title}
        description={runtimeConfirmCopy.description}
        confirmLabel={runtimeConfirmCopy.confirmLabel}
        busyLabel="保存中..."
        tone={runtimeConfirmCopy.tone}
        busy={runtimePolicyBusy}
        onCancel={() => {
          if (!runtimePolicyBusy) setRuntimePolicyConfirm(null)
        }}
        onConfirm={executeRuntimePolicyConfirm}
      />

      <HistoryCleanupScopeDialog
        open={cleanupScopeOpen}
        title="清理内容安全记录"
        description="只删除检测历史，不会关闭检测开关，也不会修改模型、阈值或配置审计。"
        filteredDescription={cleanupDateRangeInvalid ? '开始日期不能晚于结束日期，请先修正日期范围。' : hasCleanupFilters ? '按当前状态、来源、媒体、用户、搜索词和日期筛选清理。' : '当前没有筛选条件，请先设置筛选条件或选择清理全部记录。'}
        filteredDisabled={!hasCleanupFilters || cleanupDateRangeInvalid}
        allLabel="清理全部检测记录"
        allDescription="删除全部通过、拦截和异常检测记录；内容安全配置保持不变。"
        busyScope={cleanupPreviewScope}
        onSelect={previewCleanup}
        onClose={() => {
          if (!cleanupPreviewScope) setCleanupScopeOpen(false)
        }}
      />

      <ConfirmDialogB
        open={!!cleanupConfirm}
        title={cleanupConfirm?.payload.scope === 'all' ? '清理全部检测记录？' : '清理当前筛选结果？'}
        description={cleanupConfirm ? `将永久删除 ${cleanupConfirm.preview.matched_count} 条检测记录。内容安全开关、模型、阈值和配置审计不会改变。` : ''}
        confirmLabel="确认清理"
        busyLabel="清理中..."
        busy={cleanupBusy}
        tone="danger"
        onCancel={() => {
          if (!cleanupBusy) setCleanupConfirm(null)
        }}
        onConfirm={executeCleanup}
      />

      {selectedScan ? (
        <ScanDetailDialog
          summary={selectedScan}
          detail={scanDetail}
          loading={detailLoading}
          error={detailError}
          onRetry={() => openDetail(selectedScan)}
          onClose={closeDetail}
        />
      ) : null}
    </div>
  )
}

function ConfigSection({
  config,
  busy,
  onToggle,
  onRestore,
  onSaveRuntime,
  onRestoreRuntime,
}: {
  config: ContentSafetyConfig
  busy: boolean
  onToggle: () => void
  onRestore: () => void
  onSaveRuntime: (draft: RuntimePolicyDraft) => void | Promise<void>
  onRestoreRuntime: () => void
}) {
  const isOverride = config.override_enabled !== null
  const usesDualConfirmation = config.decision_policy === 'dual_confirm_v1' || !!config.confirmation
  const screeningThreshold = config.screening_threshold ?? config.threshold
  const effectiveRuntimeDevice = normalizeRuntimeDevice(config.effective_device || config.device || config.deployment_device_default)
  const effectiveIdleReleaseSeconds = normalizeIdleReleaseSeconds(
    config.gpu_idle_release_seconds ?? config.deployment_gpu_idle_release_seconds,
  )
  const [runtimeDevice, setRuntimeDevice] = useState<ContentSafetyRuntimeDevice>(effectiveRuntimeDevice)
  const [gpuIdleReleaseSeconds, setGpuIdleReleaseSeconds] = useState(effectiveIdleReleaseSeconds)
  const runtimeOverride = config.runtime_policy_source === 'database_override'
    || config.device_override != null
    || config.gpu_idle_release_seconds_override != null
  const runtimeDirty = runtimeDevice !== effectiveRuntimeDevice || gpuIdleReleaseSeconds !== effectiveIdleReleaseSeconds
  const runtimeCanUseGpu = runtimeDevice !== 'cpu'
  const hasPresetIdleRelease = GPU_IDLE_RELEASE_PRESETS.includes(
    gpuIdleReleaseSeconds as (typeof GPU_IDLE_RELEASE_PRESETS)[number],
  )

  useEffect(() => {
    setRuntimeDevice(effectiveRuntimeDevice)
    setGpuIdleReleaseSeconds(effectiveIdleReleaseSeconds)
  }, [effectiveIdleReleaseSeconds, effectiveRuntimeDevice])

  return (
    <section className={`overflow-hidden rounded-2xl border ${config.enabled ? 'border-emerald-200 bg-emerald-50/35' : 'border-amber-200 bg-amber-50/45'}`}>
      <div className="flex flex-wrap items-start justify-between gap-4 px-5 py-4">
        <div className="flex min-w-0 items-start gap-3">
          <div className={`flex h-10 w-10 shrink-0 items-center justify-center rounded-xl ${config.enabled ? 'bg-emerald-100 text-emerald-700' : 'bg-amber-100 text-amber-700'}`}>
            {config.enabled ? <ShieldCheck size={21} /> : <ShieldAlert size={21} />}
          </div>
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <h3 className="text-sm font-semibold text-slate-900">鉴黄检测{config.enabled ? '已开启' : '已关闭'}</h3>
              <span className={`rounded-full px-2.5 py-1 text-[11px] font-semibold ${isOverride ? 'bg-violet-100 text-violet-700' : 'bg-white text-slate-600 ring-1 ring-slate-200'}`}>
                {isOverride ? '数据库覆盖' : '部署默认'}
              </span>
            </div>
            <p className="mt-1 text-xs leading-5 text-slate-600">
              {config.enabled
                ? usesDualConfirmation
                  ? '新上传的图片和视频先进行高召回初筛；命中的同一帧会自动交给独立模型复核，只有两阶段都命中才会拦截，无需人工干预。'
                  : '新上传的图片和视频会按当前策略检测，命中阈值时立即拦截。'
                : '新请求将直接放行；已经进入检测流程的任务不受本次切换影响。'}
            </p>
            {config.last_changed_at ? (
              <p className="mt-1 text-[11px] text-slate-400">
                最近调整：{config.last_changed_by || '管理员'} · {formatDateTime(config.last_changed_at)}
              </p>
            ) : null}
          </div>
        </div>

        <div className="flex items-center gap-3">
          {isOverride ? (
            <button type="button" onClick={onRestore} disabled={busy} className="inline-flex h-9 items-center gap-2 rounded-xl border border-slate-200 bg-white px-3 text-xs font-semibold text-slate-600 transition hover:border-violet-200 hover:text-violet-700 disabled:cursor-not-allowed disabled:opacity-50">
              <RotateCcw size={14} />恢复部署默认
            </button>
          ) : null}
          <button
            type="button"
            role="switch"
            aria-checked={config.enabled}
            aria-label="内容安全检测"
            onClick={onToggle}
            disabled={busy}
            className={`relative h-7 w-12 rounded-full transition focus:outline-none focus:ring-2 focus:ring-violet-500/30 disabled:cursor-not-allowed disabled:opacity-50 ${config.enabled ? 'bg-emerald-500' : 'bg-slate-300'}`}
          >
            <span className={`absolute top-1 h-5 w-5 rounded-full bg-white shadow-sm transition-transform ${config.enabled ? 'translate-x-6' : 'translate-x-1'}`} />
          </button>
        </div>
      </div>

      <div className="border-t border-black/5 bg-white/80 px-5 py-4">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <div className="flex flex-wrap items-center gap-2">
              <h4 className="text-xs font-bold text-slate-800">运行资源策略</h4>
              <span className={`rounded-full px-2 py-0.5 text-[10px] font-semibold ${runtimeOverride ? 'bg-violet-50 text-violet-700 ring-1 ring-violet-100' : 'bg-slate-50 text-slate-500 ring-1 ring-slate-200'}`}>
                {runtimeOverride ? '后台覆盖' : '部署默认'}
              </span>
            </div>
            <p className="mt-1 text-[11px] leading-5 text-slate-500">
              默认使用 CPU 最稳，不占用数字人和声音模型的显存；选择 GPU 时，模型会在空闲后自动释放。
            </p>
          </div>
          <div className="text-right text-[11px] leading-5 text-slate-500">
            <div>当前生效：<span className="font-semibold text-slate-700">{runtimeDeviceLabel(config.effective_device || effectiveRuntimeDevice)}</span></div>
            <div>
              {effectiveRuntimeDevice === 'cpu'
                ? '所有进程均使用 CPU，不占用业务显存'
                : effectiveRuntimeDevice === 'cuda'
                  ? '强制使用 GPU；进程没有 CUDA 时检测会报错'
                  : '有 CUDA 时优先 GPU，没有 CUDA 时自动回退 CPU'}
            </div>
          </div>
        </div>

        <div className="mt-3 grid gap-3 lg:grid-cols-[minmax(180px,0.8fr)_minmax(220px,1fr)_auto] lg:items-end">
          <label>
            <span className="mb-1.5 block text-[11px] font-semibold text-slate-600">运行设备</span>
            <select
              aria-label="内容安全运行设备"
              value={runtimeDevice}
              onChange={(event) => setRuntimeDevice(event.target.value as ContentSafetyRuntimeDevice)}
              disabled={busy}
              className={`${SELECT_CLASS} w-full disabled:cursor-not-allowed disabled:bg-slate-50 disabled:opacity-60`}
              style={SELECT_STYLE}
            >
              <option value="cpu">CPU（推荐，默认）</option>
              <option value="auto">GPU 优先（有 CUDA 时使用）</option>
              <option value="cuda">GPU（需确认）</option>
            </select>
          </label>
          <label>
            <span className="mb-1.5 block text-[11px] font-semibold text-slate-600">GPU 空闲释放时间</span>
            <select
              aria-label="GPU 空闲释放时间"
              value={gpuIdleReleaseSeconds}
              onChange={(event) => setGpuIdleReleaseSeconds(Number(event.target.value))}
              disabled={busy}
              className={`${SELECT_CLASS} w-full disabled:cursor-not-allowed disabled:bg-slate-50 disabled:opacity-60`}
              style={SELECT_STYLE}
            >
              {!hasPresetIdleRelease ? (
                <option value={gpuIdleReleaseSeconds}>{gpuIdleReleaseSeconds} 秒（当前配置）</option>
              ) : null}
              <option value={60}>60 秒</option>
              <option value={120}>120 秒（推荐）</option>
              <option value={300}>300 秒</option>
              <option value={0}>保持常驻（高显存风险）</option>
            </select>
          </label>
          <div className="flex flex-wrap items-center justify-end gap-2">
            {runtimeOverride ? (
              <button
                type="button"
                onClick={onRestoreRuntime}
                disabled={busy}
                className="inline-flex h-9 items-center gap-2 rounded-xl border border-slate-200 bg-white px-3 text-xs font-semibold text-slate-600 transition hover:border-violet-200 hover:text-violet-700 disabled:cursor-not-allowed disabled:opacity-50"
              >
                <RotateCcw size={14} />恢复运行默认
              </button>
            ) : null}
            <button
              type="button"
              disabled={busy || !runtimeDirty}
              onClick={() => onSaveRuntime({ device: runtimeDevice, gpuIdleReleaseSeconds })}
              className="inline-flex h-9 items-center justify-center rounded-xl bg-violet-600 px-4 text-xs font-semibold text-white transition hover:bg-violet-700 disabled:cursor-not-allowed disabled:bg-slate-300"
            >
              {busy ? <Loader2 size={14} className="mr-2 animate-spin" /> : null}
              保存运行策略
            </button>
          </div>
        </div>

        <p className={`mt-2 text-[11px] leading-5 ${runtimeCanUseGpu && gpuIdleReleaseSeconds === 0 ? 'font-semibold text-amber-700' : 'text-slate-400'}`}>
          {runtimeCanUseGpu && gpuIdleReleaseSeconds === 0
            ? '保持常驻会持续占用显存，可能挤压声音克隆和数字人任务；仅在独占 GPU 且已核算显存时使用。'
            : runtimeCanUseGpu
              ? 'GPU 模式只在具备 CUDA 的服务进程中生效；模型空闲后会迁回 CPU，CUDA 上下文仍可能保留少量显存。'
              : 'CPU 模式不会加载内容安全模型到 CUDA；空闲释放时间会保留，供以后切换 GPU 时使用。'}
        </p>
      </div>

      <div className="grid border-t border-black/5 bg-white/70 sm:grid-cols-2 xl:grid-cols-4">
        <ConfigFact label="部署基线" value={config.deployment_default ? '默认开启' : '默认关闭'} />
        <ConfigFact label="当前来源" value={effectiveSourceLabel(config.effective_source)} />
        <ConfigFact label="判定策略" value={usesDualConfirmation ? '同帧双重确认' : '单模型阈值'} />
        <ConfigFact label="复核方式" value={usesDualConfirmation ? '命中后自动复核' : '不复核'} />
        <ConfigFact label="初筛模型" value={config.model || '未配置'} title={config.model} />
        <ConfigFact label="初筛设备" value={deviceLabel(config.device)} />
        <ConfigFact label="初筛阈值" value={formatProbability(screeningThreshold)} />
        <ConfigFact label="复核模型" value={config.confirmation?.model || '未配置'} title={config.confirmation?.model} />
        <ConfigFact label="复核设备" value={config.confirmation ? deviceLabel(config.confirmation.device) : '未配置'} />
        <ConfigFact label="复核阈值" value={config.confirmation ? formatProbability(config.confirmation.threshold) : '未配置'} />
        <ConfigFact label="短视频抽帧" value={`${config.frames?.short ?? 0} 帧`} />
        <ConfigFact label="中视频抽帧" value={`${config.frames?.medium ?? 0} 帧`} />
        <ConfigFact label="长视频抽帧" value={`${config.frames?.long ?? 0} 帧`} />
      </div>
    </section>
  )
}

function StatsSection({ stats, loading, error, onRetry }: { stats: ContentSafetyStats | null; loading: boolean; error: string; onRetry: () => void }) {
  if (loading) {
    return (
      <section className="flex min-h-[190px] items-center justify-center rounded-2xl border border-slate-200 bg-white text-sm text-slate-500" aria-live="polite">
        <Loader2 size={18} className="mr-2 animate-spin text-violet-500" />正在加载检测统计
      </section>
    )
  }
  if (error) {
    return <InlineError message={error} onRetry={onRetry} />
  }
  return (
    <section className="rounded-2xl border border-slate-200 bg-white px-5 py-4">
      <div className="flex items-center justify-between gap-3">
        <div>
          <h3 className="text-sm font-semibold text-slate-900">检测统计</h3>
          <p className="mt-1 text-xs text-slate-500">统计范围跟随下方日期筛选。</p>
        </div>
        <span className="text-2xl font-bold tracking-tight text-slate-900">{stats?.total ?? 0}</span>
      </div>
      <div className="mt-4 grid grid-cols-4 gap-2">
        <StatValue label="通过" value={stats?.passed ?? 0} tone="emerald" />
        <StatValue label="拦截" value={stats?.blocked ?? 0} tone="rose" />
        <StatValue label="异常" value={stats?.error ?? 0} tone="amber" />
        <StatValue label="平均耗时" value={formatCompactDuration(stats?.average_duration_sec)} tone="slate" />
      </div>
      <div className="mt-4 flex items-center justify-between border-t border-slate-100 pt-3 text-xs">
        <span className="text-slate-500">拦截率</span>
        <span className="font-semibold text-slate-800">{formatRate(stats?.blocked_rate, stats?.blocked, stats?.total)}</span>
      </div>
    </section>
  )
}

function ScanRow({ scan, onOpen }: { scan: ContentSafetyScan; onOpen: () => void }) {
  const sourceLabel = contentSourceLabel(scan.source_type)
  return (
    <tr className="group transition hover:bg-slate-50/80">
      <td className="whitespace-nowrap px-5 py-3.5 text-xs text-slate-500" title={formatDateTime(scan.created_at)}>
        {relativeDateTime(scan.created_at)}
      </td>
      <td className="px-3 py-3.5"><ScanStatusPill status={scan.status} /></td>
      <td className="px-3 py-3.5">
        <div className="max-w-[190px] truncate text-xs font-semibold text-slate-700" title={sourceLabel}>{sourceLabel}</div>
        {scan.source_id ? <div className="mt-1 max-w-[190px] truncate text-[11px] text-slate-400" title={sanitizeDisplayText(scan.source_id)}>{sanitizeDisplayText(scan.source_id)}</div> : null}
      </td>
      <td className="px-3 py-3.5">
        <div className="flex max-w-[230px] items-center gap-2">
          {scan.media_type === 'image' ? <FileImage size={15} className="shrink-0 text-sky-500" /> : <FileVideo size={15} className="shrink-0 text-violet-500" />}
          <div className="min-w-0">
            <div className="truncate text-xs font-medium text-slate-700" title={safeFileName(scan.file_name)}>{safeFileName(scan.file_name) || '未记录文件名'}</div>
            <div className="mt-1 text-[11px] text-slate-400">{mediaTypeLabel(scan.media_type)} · {scan.sampled_frames || 0} 帧</div>
          </div>
        </div>
      </td>
      <td className="px-3 py-3.5"><div className="max-w-[150px] truncate text-xs text-slate-600" title={scan.user_id}>{scan.user_id || '未知用户'}</div></td>
      <td className="px-3 py-3.5">
        <div className={`text-xs font-semibold ${scan.status === 'blocked' ? 'text-rose-600' : 'text-slate-700'}`}>{formatProbability(scan.score)}</div>
        <div className="mt-1 text-[11px] text-slate-400">记录阈值 {formatProbability(scan.threshold)}</div>
      </td>
      <td className="px-3 py-3.5 text-right">
        <button type="button" onClick={onOpen} className="inline-flex h-8 items-center gap-1.5 rounded-lg px-3 text-xs font-semibold text-violet-600 transition hover:bg-violet-50">
          <Eye size={14} />详情
        </button>
      </td>
    </tr>
  )
}

function ScanDetailDialog({
  summary,
  detail,
  loading,
  error,
  onRetry,
  onClose,
}: {
  summary: ContentSafetyScan
  detail: ContentSafetyScanDetail | null
  loading: boolean
  error: string
  onRetry: () => void
  onClose: () => void
}) {
  const scan = detail || summary
  const frames = detail?.frame_probabilities || detail?.details?.frames || []
  const usesDualConfirmation = isDualContentSafetyRecord(detail?.details)
  const detailStage = dualStagePresentation(detail?.details || {}, scan.status, 0, 0)
  const dualStageLabel = detailStage.stageLabel
  const thresholdRole = detailStage.thresholdRole
  const errorWithoutStageEvidence = scan.status === 'error' && !detail?.details?.score_stage
  const dialogRef = useRef<HTMLDivElement>(null)
  const closeButtonRef = useRef<HTMLButtonElement>(null)

  useEffect(() => {
    const previousFocus = document.activeElement instanceof HTMLElement ? document.activeElement : null
    closeButtonRef.current?.focus()
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.preventDefault()
        onClose()
        return
      }
      if (event.key !== 'Tab') return
      const dialog = dialogRef.current
      if (!dialog) return
      const focusable = Array.from(dialog.querySelectorAll<HTMLElement>(
        'button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])',
      )).filter((element) => !element.hasAttribute('hidden'))
      if (!focusable.length) {
        event.preventDefault()
        dialog.focus()
        return
      }
      const first = focusable[0]
      const last = focusable[focusable.length - 1]
      if (!dialog.contains(document.activeElement)) {
        event.preventDefault()
        const nextFocus = event.shiftKey ? last : first
        nextFocus.focus()
        return
      }
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault()
        last.focus()
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault()
        first.focus()
      }
    }
    window.addEventListener('keydown', onKeyDown)
    return () => {
      window.removeEventListener('keydown', onKeyDown)
      if (previousFocus?.isConnected) previousFocus.focus()
    }
  }, [onClose])

  return (
    <ModalPortal>
      <div className="fixed inset-0 z-[115] flex items-center justify-center bg-black/45 px-4 py-6 backdrop-blur-sm" onClick={onClose}>
        <div ref={dialogRef} role="dialog" aria-modal="true" aria-labelledby="content-safety-detail-title" tabIndex={-1} className="flex max-h-[88vh] w-full max-w-[940px] flex-col overflow-hidden rounded-[1.75rem] border border-white/60 bg-white text-slate-900 shadow-2xl" onClick={(event) => event.stopPropagation()}>
          <div className="flex shrink-0 items-start justify-between gap-4 border-b border-slate-100 px-6 py-5">
            <div className="flex min-w-0 items-start gap-3">
              <div className={`flex h-10 w-10 shrink-0 items-center justify-center rounded-xl ${statusIconClass(scan.status)}`}>
                {statusIcon(scan.status)}
              </div>
              <div className="min-w-0">
                <div className="flex flex-wrap items-center gap-2">
                  <h3 id="content-safety-detail-title" className="text-base font-bold text-slate-900">检测详情</h3>
                  <ScanStatusPill status={scan.status} />
                </div>
                <p className="mt-1 max-w-[650px] truncate text-xs text-slate-500" title={safeFileName(scan.file_name)}>{safeFileName(scan.file_name) || '未记录文件名'}</p>
              </div>
            </div>
            <button ref={closeButtonRef} type="button" autoFocus onClick={onClose} className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl text-slate-400 transition hover:bg-slate-100 hover:text-slate-700" aria-label="关闭检测详情">
              <X size={18} />
            </button>
          </div>

          <div className="min-h-0 flex-1 overflow-y-auto px-6 py-5">
            {loading ? (
              <div className="flex min-h-[300px] items-center justify-center text-sm text-slate-500" aria-live="polite">
                <Loader2 size={18} className="mr-2 animate-spin text-violet-500" />正在加载检测详情
              </div>
            ) : error ? (
              <InlineError message={error} onRetry={onRetry} borderless />
            ) : detail ? (
              <div className="space-y-5">
                <section>
                  <h4 className="text-xs font-bold uppercase tracking-wide text-slate-500">判定结果</h4>
                  <div className="mt-3 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
                    <DetailFact label={usesDualConfirmation ? `${dualStageLabel}分数` : '风险分数'} value={errorWithoutStageEvidence ? '未产生' : formatProbability(scan.score)} emphasized={scan.status === 'blocked'} />
                    <DetailFact label={usesDualConfirmation ? thresholdRole : '拦截阈值'} value={errorWithoutStageEvidence ? '未产生' : formatProbability(scan.threshold)} />
                    <DetailFact label={usesDualConfirmation ? `${dualStageLabel}标签` : '最高标签'} value={errorWithoutStageEvidence ? '未产生' : scan.label || '未记录'} />
                    <DetailFact label="检测耗时" value={formatDuration(scan.duration_sec)} />
                    <DetailFact label="抽样帧数" value={`${scan.sampled_frames || 0} 帧`} />
                    <DetailFact label="媒体类型" value={mediaTypeLabel(scan.media_type)} />
                    <DetailFact label="运行设备" value={deviceLabel(scan.device)} />
                    <DetailFact label="检测时间" value={formatDateTime(scan.created_at)} />
                  </div>
                  {scan.status === 'error' ? (
                    <div className="mt-4 rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-xs leading-5 text-amber-800">
                      检测异常，没有产生可用于放行或拦截的最终分数。
                    </div>
                  ) : (
                    <ScoreMeter score={scan.score} threshold={scan.threshold} thresholdLabel={usesDualConfirmation ? thresholdRole : '拦截阈值'} />
                  )}
                </section>

                {usesDualConfirmation ? <DualStageDecision details={detail.details} status={scan.status} /> : null}

                <section className="border-t border-slate-100 pt-5">
                  <h4 className="text-xs font-bold uppercase tracking-wide text-slate-500">业务信息</h4>
                  <dl className="mt-3 grid gap-x-6 gap-y-3 text-xs sm:grid-cols-2">
                    <DetailRow label="用户" value={scan.user_id || '未知用户'} />
                    <DetailRow label="业务来源" value={contentSourceLabel(scan.source_type)} />
                    <DetailRow label="来源编号" value={sanitizeDisplayText(scan.source_id) || '未记录'} />
                    <DetailRow label={usesDualConfirmation ? '最终模型' : '模型'} value={scan.model_name || '未记录'} />
                    {usesDualConfirmation ? <DetailRow label="判定策略" value="同一帧双重确认" /> : null}
                    {detail.details?.frame_count !== undefined ? <DetailRow label="视频总帧数" value={String(detail.details.frame_count)} /> : null}
                    {detail.details?.fps !== undefined ? <DetailRow label="视频帧率" value={`${formatNumber(detail.details.fps, 2)} FPS`} /> : null}
                    {detail.details?.duration !== undefined ? <DetailRow label="视频时长" value={formatDuration(detail.details.duration)} /> : null}
                    {detail.details?.width !== undefined && detail.details?.height !== undefined ? <DetailRow label="图片尺寸" value={`${detail.details.width} × ${detail.details.height}`} /> : null}
                  </dl>
                </section>

                {scan.error ? (
                  <section className="rounded-xl border border-amber-200 bg-amber-50 px-4 py-3">
                    <div className="flex items-start gap-2 text-sm font-semibold text-amber-900"><AlertTriangle size={17} className="mt-0.5 shrink-0" />检测异常</div>
                    <p className="mt-2 whitespace-pre-wrap break-words text-xs leading-5 text-amber-800">{sanitizeDisplayText(scan.error)}</p>
                  </section>
                ) : null}

                <FrameResults
                  frames={frames}
                  samplePositions={detail.details?.sample_positions}
                  usesDualConfirmation={usesDualConfirmation}
                />
              </div>
            ) : null}
          </div>
        </div>
      </div>
    </ModalPortal>
  )
}

function FrameResults({
  frames,
  samplePositions,
  usesDualConfirmation,
}: {
  frames: ContentSafetyFrameResult[]
  samplePositions?: number[]
  usesDualConfirmation: boolean
}) {
  const labels = useMemo(() => {
    const set = new Set<string>()
    frames.forEach((frame) => Object.keys(frame.scores || {}).forEach((label) => set.add(label)))
    return Array.from(set).sort()
  }, [frames])

  if (!frames.length) return null
  return (
    <section className="border-t border-slate-100 pt-5">
      <div>
        <h4 className="text-xs font-bold uppercase tracking-wide text-slate-500">{usesDualConfirmation ? '逐帧双阶段判定' : '逐帧概率'}</h4>
        <p className="mt-1 text-xs text-slate-500">
          {usesDualConfirmation
            ? '初筛达到阈值的帧才进入自动复核；只有同一帧在两阶段都命中才会拦截，未进入复核的帧显示“—”。'
            : '风险分数取所有抽样帧中的最高值；每帧展示模型的完整标签概率。'}
        </p>
      </div>
      <div className="mt-3 overflow-x-auto rounded-xl border border-slate-200">
        <table className={`w-full text-left text-xs ${usesDualConfirmation ? 'min-w-[920px]' : 'min-w-[680px]'}`}>
          <thead className="bg-slate-50 text-[11px] font-semibold text-slate-500">
            <tr>
              <th className="px-4 py-2.5">抽样帧</th>
              <th className="px-3 py-2.5">{usesDualConfirmation ? '初筛分数' : '风险分数'}</th>
              <th className="px-3 py-2.5">{usesDualConfirmation ? '初筛标签' : '最高标签'}</th>
              {usesDualConfirmation ? <th className="px-3 py-2.5">复核分数</th> : null}
              {usesDualConfirmation ? <th className="px-3 py-2.5">复核标签</th> : null}
              {usesDualConfirmation ? <th className="px-3 py-2.5">同帧判定</th> : null}
              {labels.map((label) => <th key={label} className="px-3 py-2.5">{label}</th>)}
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {frames.map((frame, index) => (
              <tr key={`${frame.frame_index}-${index}`}>
                <td className="px-4 py-2.5 font-medium text-slate-700">#{frame.frame_index + 1}{samplePositions?.[index] !== undefined ? `（视频第 ${samplePositions[index]} 帧）` : ''}</td>
                <td className="px-3 py-2.5 font-semibold text-slate-800">{formatProbability(frame.score)}</td>
                <td className="px-3 py-2.5 text-slate-600">{frame.label || '—'}</td>
                {usesDualConfirmation ? (
                  <td className="px-3 py-2.5 font-semibold text-slate-800">
                    {frame.confirmation_score === null || frame.confirmation_score === undefined ? '—' : formatProbability(frame.confirmation_score)}
                  </td>
                ) : null}
                {usesDualConfirmation ? <td className="px-3 py-2.5 text-slate-600">{frame.confirmation_label || '—'}</td> : null}
                {usesDualConfirmation ? <td className="px-3 py-2.5"><FrameDecisionPill frame={frame} /></td> : null}
                {labels.map((label) => <td key={label} className="px-3 py-2.5 tabular-nums text-slate-500">{formatProbability(frame.scores?.[label] || 0)}</td>)}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  )
}

function DualStageDecision({ details, status }: { details: ContentSafetyScanDetails; status: string }) {
  const primary = details.primary
  const confirmation = details.confirmation
  const candidateCount = primary?.candidate_frames?.length
    ?? details.frames?.filter((frame) => frame.primary_candidate).length
    ?? 0
  const confirmedCount = confirmation?.confirmed_frames?.length
    ?? details.frames?.filter((frame) => frame.confirmed).length
    ?? 0
  const presentation = dualStagePresentation(details, status, candidateCount, confirmedCount)
  const decisionTone = {
    rose: 'bg-rose-50 text-rose-700 ring-rose-100',
    emerald: 'bg-emerald-50 text-emerald-700 ring-emerald-100',
    amber: 'bg-amber-50 text-amber-700 ring-amber-100',
  }[presentation.badgeTone]

  return (
    <section className="border-t border-slate-100 pt-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h4 className="text-xs font-bold uppercase tracking-wide text-slate-500">双重确认过程</h4>
          <p className="mt-1 text-xs leading-5 text-slate-500">初筛负责尽量找出疑似帧，独立模型仅复核这些帧；必须是同一帧两次都命中才会拦截。</p>
        </div>
        <span className={`rounded-full px-2.5 py-1 text-[11px] font-semibold ring-1 ${decisionTone}`}>
          {presentation.badgeLabel}
        </span>
      </div>

      <div className="mt-3 grid gap-3 md:grid-cols-2">
        <DecisionStageCard
          step="1"
          title="高召回初筛"
          model={primary?.model_name}
          device={primary?.device}
          score={primary?.score}
          threshold={primary?.threshold}
          footer={candidateCount > 0 ? `${candidateCount} 帧进入自动复核` : '没有帧达到初筛阈值'}
          tone={candidateCount > 0 ? 'violet' : 'emerald'}
        />
        <DecisionStageCard
          step="2"
          title="独立模型复核"
          model={confirmation?.model_name}
          device={confirmation?.device}
          score={confirmation?.score}
          threshold={confirmation?.threshold}
          footer={presentation.confirmationFooter}
          tone={presentation.confirmationTone}
          inactive={!confirmation}
        />
      </div>
    </section>
  )
}

function DecisionStageCard({
  step,
  title,
  model,
  device,
  score,
  threshold,
  footer,
  tone,
  inactive = false,
}: {
  step: string
  title: string
  model?: string
  device?: string
  score?: number
  threshold?: number
  footer: string
  tone: 'violet' | 'emerald' | 'rose' | 'amber'
  inactive?: boolean
}) {
  const toneClass = {
    violet: 'bg-violet-50 text-violet-700 ring-violet-100',
    emerald: 'bg-emerald-50 text-emerald-700 ring-emerald-100',
    rose: 'bg-rose-50 text-rose-700 ring-rose-100',
    amber: 'bg-amber-50 text-amber-700 ring-amber-100',
  }[tone]
  return (
    <div className={`rounded-xl border px-4 py-3 ${inactive ? 'border-slate-200 bg-slate-50/60' : 'border-slate-200 bg-white'}`}>
      <div className="flex items-center gap-2">
        <span className={`flex h-6 w-6 items-center justify-center rounded-lg text-[11px] font-bold ring-1 ${toneClass}`}>{step}</span>
        <span className="text-sm font-semibold text-slate-800">{title}</span>
      </div>
      <dl className="mt-3 grid gap-2 text-xs sm:grid-cols-2">
        <DetailRow label="模型" value={model || (inactive ? '未触发' : '未记录')} />
        <DetailRow label="设备" value={device ? deviceLabel(device) : (inactive ? '未触发' : '未记录')} />
        <DetailRow label="最高分数" value={score === undefined ? '—' : formatProbability(score)} />
        <DetailRow label="阶段阈值" value={threshold === undefined ? '—' : formatProbability(threshold)} />
      </dl>
      <div className={`mt-3 rounded-lg px-3 py-2 text-[11px] font-semibold ${toneClass}`}>{footer}</div>
    </div>
  )
}

function FrameDecisionPill({ frame }: { frame: ContentSafetyFrameResult }) {
  if (frame.confirmed) {
    return <span className="inline-flex whitespace-nowrap rounded-full bg-rose-50 px-2 py-1 text-[10px] font-semibold text-rose-700 ring-1 ring-rose-100">双重命中</span>
  }
  if (frame.primary_candidate) {
    const wasReviewed = frame.confirmation_score !== null && frame.confirmation_score !== undefined
    return (
      <span className={`inline-flex whitespace-nowrap rounded-full px-2 py-1 text-[10px] font-semibold ring-1 ${wasReviewed ? 'bg-emerald-50 text-emerald-700 ring-emerald-100' : 'bg-amber-50 text-amber-700 ring-amber-100'}`}>
        {wasReviewed ? '复核通过' : '等待复核结果'}
      </span>
    )
  }
  if (frame.primary_candidate === false) {
    return <span className="inline-flex whitespace-nowrap rounded-full bg-slate-50 px-2 py-1 text-[10px] font-semibold text-slate-600 ring-1 ring-slate-200">初筛通过</span>
  }
  return <span className="text-[11px] text-slate-400">未记录</span>
}

function FilterSelect({ label, value, onChange, options }: { label: string; value: string; onChange: (value: string) => void; options: readonly (readonly [string, string])[] }) {
  return (
    <label>
      <span className="sr-only">{label}</span>
      <select aria-label={label} value={value} onChange={(event) => onChange(event.target.value)} className={`${SELECT_CLASS} w-full`} style={SELECT_STYLE}>
        {options.map(([optionValue, optionLabel]) => <option key={optionValue || 'all'} value={optionValue}>{optionLabel}</option>)}
      </select>
    </label>
  )
}

function DateInput({ label, value, onChange }: { label: string; value: string; onChange: (value: string) => void }) {
  return (
    <label>
      <span className="sr-only">{label}</span>
      <input type="date" aria-label={label} value={value} onChange={(event) => onChange(event.target.value)} className="h-9 w-full rounded-lg border border-slate-200 bg-white px-3 text-sm text-slate-700 outline-none transition focus:border-purple-500 focus:ring-2 focus:ring-purple-500/20" />
    </label>
  )
}

function ConfigFact({ label, value, title }: { label: string; value: string; title?: string }) {
  return (
    <div className="min-w-0 border-b border-r border-slate-100 px-4 py-3 last:border-r-0">
      <div className="text-[10px] font-semibold uppercase tracking-wide text-slate-400">{label}</div>
      <div className="mt-1 truncate text-xs font-semibold text-slate-700" title={title || value}>{value}</div>
    </div>
  )
}

function StatValue({ label, value, tone }: { label: string; value: number | string; tone: 'emerald' | 'rose' | 'amber' | 'slate' }) {
  const toneClass = {
    emerald: 'bg-emerald-50 text-emerald-700',
    rose: 'bg-rose-50 text-rose-700',
    amber: 'bg-amber-50 text-amber-700',
    slate: 'bg-slate-50 text-slate-600',
  }[tone]
  return (
    <div className={`rounded-xl px-2 py-2.5 text-center ${toneClass}`}>
      <div className="text-lg font-bold tabular-nums">{value}</div>
      <div className="mt-0.5 text-[10px] font-semibold">{label}</div>
    </div>
  )
}

function DetailFact({ label, value, emphasized = false }: { label: string; value: string; emphasized?: boolean }) {
  return (
    <div className={`rounded-xl px-4 py-3 ${emphasized ? 'bg-rose-50' : 'bg-slate-50'}`}>
      <div className="text-[10px] font-semibold uppercase tracking-wide text-slate-400">{label}</div>
      <div className={`mt-1 text-sm font-bold ${emphasized ? 'text-rose-700' : 'text-slate-800'}`}>{value}</div>
    </div>
  )
}

function DetailRow({ label, value }: { label: string; value: string }) {
  return (
    <div className="grid grid-cols-[82px_minmax(0,1fr)] gap-3">
      <dt className="text-slate-400">{label}</dt>
      <dd className="break-words font-medium text-slate-700">{value}</dd>
    </div>
  )
}

function ScoreMeter({ score, threshold, thresholdLabel }: { score: number; threshold: number; thresholdLabel: string }) {
  const scorePosition = Math.max(0, Math.min(100, score * 100))
  const thresholdPosition = Math.max(0, Math.min(100, threshold * 100))
  return (
    <div className="mt-4 rounded-xl border border-slate-200 px-4 py-3">
      <div className="flex items-center justify-between text-[11px] text-slate-500"><span>风险区间</span><span>0% — 100%</span></div>
      <div className="relative mt-3 h-2 rounded-full bg-gradient-to-r from-emerald-300 via-amber-300 to-rose-500">
        <span className="absolute -top-1 h-4 w-0.5 bg-slate-900" style={{ left: `${thresholdPosition}%` }} title={`${thresholdLabel} ${formatProbability(threshold)}`} />
        <span className="absolute top-1/2 h-4 w-4 -translate-x-1/2 -translate-y-1/2 rounded-full border-2 border-white bg-slate-900 shadow" style={{ left: `${scorePosition}%` }} title={`分数 ${formatProbability(score)}`} />
      </div>
      <div className="mt-2 flex justify-between text-[10px] text-slate-400"><span>低风险</span><span>黑线为{thresholdLabel}</span><span>高风险</span></div>
    </div>
  )
}

function ScanStatusPill({ status }: { status: string }) {
  const mapping: Record<string, { label: string; className: string; icon: typeof CheckCircle2 }> = {
    passed: { label: '已通过', className: 'bg-emerald-50 text-emerald-700 ring-emerald-100', icon: CheckCircle2 },
    blocked: { label: '已拦截', className: 'bg-rose-50 text-rose-700 ring-rose-100', icon: ShieldAlert },
    error: { label: '检测异常', className: 'bg-amber-50 text-amber-700 ring-amber-100', icon: AlertCircle },
    skipped: { label: '已跳过', className: 'bg-slate-100 text-slate-600 ring-slate-200', icon: AlertTriangle },
  }
  const item = mapping[status] || { label: status || '未知', className: 'bg-slate-100 text-slate-600 ring-slate-200', icon: AlertCircle }
  const Icon = item.icon
  return <span className={`inline-flex items-center gap-1.5 whitespace-nowrap rounded-full px-2.5 py-1 text-[11px] font-semibold ring-1 ${item.className}`}><Icon size={12} />{item.label}</span>
}

function InlineError({ message, onRetry, borderless = false }: { message: string; onRetry: () => void; borderless?: boolean }) {
  return (
    <div className={`flex min-h-[180px] flex-col items-center justify-center px-6 text-center ${borderless ? '' : 'rounded-2xl border border-rose-200 bg-rose-50/50'}`}>
      <XCircle size={32} className="text-rose-400" />
      <h4 className="mt-3 text-sm font-semibold text-slate-800">数据加载失败</h4>
      <p className="mt-1 max-w-lg text-xs leading-5 text-slate-500">{sanitizeDisplayText(message)}</p>
      <button type="button" onClick={onRetry} className="mt-4 inline-flex h-9 items-center gap-2 rounded-xl border border-slate-200 bg-white px-4 text-xs font-semibold text-slate-700 transition hover:border-violet-200 hover:text-violet-700"><RefreshCw size={14} />重试</button>
    </div>
  )
}

function configConfirmCopy(confirm: ConfigConfirm, config: ContentSafetyConfig | null) {
  if (!confirm) return { title: '', description: '', confirmLabel: '确认', tone: 'primary' as const }
  if (confirm.kind === 'restore') {
    const defaultEnabled = !!config?.deployment_default
    return {
      title: '恢复部署默认设置？',
      description: `将清除数据库覆盖，随后按部署基线${defaultEnabled ? '开启' : '关闭'}内容安全检测。`,
      confirmLabel: '恢复默认',
      tone: defaultEnabled ? 'primary' as const : 'danger' as const,
    }
  }
  if (confirm.enabled) {
    return {
      title: '开启内容安全检测？',
      description: '确认后，新上传的图片和视频将先进行高召回初筛，疑似帧自动交给独立模型复核；只有同一帧双重命中才会拦截。',
      confirmLabel: '确认开启',
      tone: 'primary' as const,
    }
  }
  return {
    title: '关闭内容安全检测？',
    description: '关闭后，新请求将直接放行；已经进入检测流程的在途任务不受影响。历史检测记录会继续保留。',
    confirmLabel: '确认关闭',
    tone: 'danger' as const,
  }
}

function runtimePolicyConfirmCopy(confirm: RuntimePolicyConfirm, config: ContentSafetyConfig | null) {
  if (!confirm) return { title: '', description: '', confirmLabel: '确认', tone: 'primary' as const }
  if (confirm.kind === 'restore') {
    const rawDefaultDevice = normalizeRuntimeDevice(config?.deployment_device_default || 'cpu')
    const defaultDevice = runtimeDeviceLabel(rawDefaultDevice)
    const defaultIdleSeconds = normalizeIdleReleaseSeconds(config?.deployment_gpu_idle_release_seconds)
    const defaultIdle = idleReleaseLabel(defaultIdleSeconds)
    const defaultCanUseGpu = rawDefaultDevice !== 'cpu'
    return {
      title: defaultCanUseGpu ? '恢复到可能使用 GPU 的部署默认？' : '恢复运行策略部署默认？',
      description: defaultCanUseGpu
        ? `部署默认是 ${defaultDevice}，GPU 空闲释放策略为${defaultIdle}。恢复后，具备 CUDA 的进程会占用显存${defaultIdleSeconds === 0 ? '且保持常驻' : ''}；内容安全检测开关不会改变。`
        : `将清除后台设备和空闲释放时间覆盖，恢复为 ${defaultDevice}；GPU 空闲释放策略为${defaultIdle}。内容安全检测开关不会改变。`,
      confirmLabel: '恢复运行默认',
      tone: defaultCanUseGpu ? 'danger' as const : 'primary' as const,
    }
  }
  const keepsResident = confirm.draft.gpuIdleReleaseSeconds === 0
  const deviceLabelText = confirm.draft.device === 'auto' ? 'GPU 优先' : 'GPU'
  return {
    title: `确认以${deviceLabelText}模式运行内容安全检测？`,
    description: keepsResident
      ? '当前还选择了“保持常驻”。内容安全模型会持续占用 GPU 显存，可能导致声音克隆或数字人任务显存不足。确认已核算显存后再启用。'
      : `内容安全模型将在具备 CUDA 的进程中使用 ${deviceLabelText}，并在空闲${idleReleaseLabel(confirm.draft.gpuIdleReleaseSeconds)}后迁回 CPU。检测期间会与声音克隆、数字人任务共享同一张显卡。`,
    confirmLabel: `确认启用${deviceLabelText}`,
    tone: keepsResident ? 'danger' as const : 'primary' as const,
  }
}

function normalizeRuntimeDevice(value: string | null | undefined): ContentSafetyRuntimeDevice {
  const normalized = String(value || '').trim().toLowerCase()
  if (normalized.includes('cuda') || normalized === 'gpu' || normalized.endsWith(':gpu')) return 'cuda'
  if (normalized === 'auto') return 'auto'
  return 'cpu'
}

function normalizeIdleReleaseSeconds(value: number | null | undefined) {
  const numeric = Number(value)
  return Number.isInteger(numeric) && numeric >= 0 && numeric <= 86400 ? numeric : 120
}

function runtimeDeviceLabel(value: string) {
  const normalized = normalizeRuntimeDevice(value)
  if (normalized === 'cuda') return 'GPU'
  if (normalized === 'auto') return 'GPU 优先'
  return 'CPU'
}

function idleReleaseLabel(seconds: number) {
  return seconds === 0 ? '保持常驻' : `${seconds} 秒`
}

function statusIcon(status: string) {
  if (status === 'passed') return <CheckCircle2 size={20} />
  if (status === 'blocked') return <ShieldAlert size={20} />
  if (status === 'error') return <AlertCircle size={20} />
  return <AlertTriangle size={20} />
}

function statusIconClass(status: string) {
  if (status === 'passed') return 'bg-emerald-100 text-emerald-700'
  if (status === 'blocked') return 'bg-rose-100 text-rose-700'
  if (status === 'error') return 'bg-amber-100 text-amber-700'
  return 'bg-slate-100 text-slate-600'
}

function contentSourceLabel(source: string) {
  return SOURCE_OPTIONS.find(([value]) => value === source)?.[1] || source || '未知来源'
}

function mediaTypeLabel(media: string) {
  if (media === 'image') return '图片'
  if (media === 'video') return '视频'
  return media || '未知媒体'
}

function effectiveSourceLabel(source: string) {
  if (source === 'database_override') return '数据库覆盖'
  if (source === 'deployment_default') return '部署默认'
  return source || '未知'
}

function deviceLabel(device: string) {
  if (!device) return '尚未加载'
  if (device.toLowerCase() === 'auto') return 'GPU 优先'
  if (device.toLowerCase().startsWith('cuda')) return `GPU · ${device}`
  if (device.toLowerCase() === 'cpu') return 'CPU'
  return device
}

function safeFileName(value: string) {
  const text = String(value || '')
  return sanitizeDisplayText(text.split(/[\\/]/).pop() || '')
}

function sanitizeDisplayText(value: string) {
  return String(value || '')
    .replace(/[A-Za-z]:[\\/][^\r\n"'<>|]*/g, '[服务器路径已隐藏]')
    .replace(/\\\\[^\r\n"'<>|]*/g, '[服务器路径已隐藏]')
    .replace(/\/(?:opt|app|data|home|root|var|tmp|mnt|srv)(?:\/|\s)[^\r\n"'<>|]*/g, '[服务器路径已隐藏]')
}

function formatProbability(value: number | null | undefined) {
  const numeric = Number(value || 0)
  return `${(numeric * 100).toFixed(numeric > 0 && numeric < 0.01 ? 2 : 1)}%`
}

function formatRate(rate: number | undefined, blocked: number | undefined, total: number | undefined) {
  if (rate !== undefined && Number.isFinite(rate)) return formatProbability(rate)
  if (!total) return '0.0%'
  return formatProbability(Number(blocked || 0) / total)
}

function formatDuration(value: number | null | undefined) {
  const numeric = Number(value || 0)
  if (numeric < 1) return `${Math.round(numeric * 1000)} ms`
  return `${numeric.toFixed(numeric >= 10 ? 1 : 2)} s`
}

function formatCompactDuration(value: number | null | undefined) {
  const numeric = Number(value || 0)
  if (numeric < 1) return `${Math.round(numeric * 1000)}ms`
  return `${numeric.toFixed(numeric >= 10 ? 1 : 2)}s`
}

function formatNumber(value: number | null | undefined, digits = 1) {
  const numeric = Number(value || 0)
  return numeric.toFixed(digits).replace(/\.0+$/, '')
}

function formatDateTime(value: string) {
  if (!value) return '未记录'
  const parsed = new Date(value)
  if (Number.isNaN(parsed.getTime())) return value
  return parsed.toLocaleString('zh-CN', { hour12: false })
}

function relativeDateTime(value: string) {
  if (!value) return '未记录'
  const parsed = new Date(value)
  if (Number.isNaN(parsed.getTime())) return value
  const diff = Date.now() - parsed.getTime()
  if (diff >= 0 && diff < 60_000) return '刚刚'
  if (diff >= 0 && diff < 3_600_000) return `${Math.floor(diff / 60_000)} 分钟前`
  if (diff >= 0 && diff < 86_400_000) return `${Math.floor(diff / 3_600_000)} 小时前`
  return parsed.toLocaleString('zh-CN', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false })
}
