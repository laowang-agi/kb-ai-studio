import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  CheckCircle2,
  Clock3,
  FileClock,
  Loader2,
  PackageCheck,
  PauseCircle,
  PlayCircle,
  Plus,
  RefreshCw,
  Rocket,
  Save,
  ShieldCheck,
  Trash2,
  X,
} from 'lucide-react'

import {
  createAdminRelease,
  createValidateAdminReleaseTask,
  deleteAdminRelease,
  getAdminRelease,
  listAdminDesktopUpdateEvents,
  listAdminReleaseAudits,
  listAdminReleases,
  pauseAdminRelease,
  publishAdminRelease,
  removeAdminDesktopArtifact,
  reopenAdminRelease,
  resumeAdminRelease,
  setAdminDesktopArtifact,
  updateAdminRelease,
  updateAdminReleaseRollout,
  type DesktopUpdateEventListResponse,
  type DesktopReleaseArtifact,
  type ProductRelease,
  type ProductReleaseEntry,
  type ReleaseAudit,
  type ReleaseDraftPayload,
  type ReleaseForceScope,
  type ReleaseUpdatePolicy,
} from '../../api/releases'
import { ApiResponseError } from '../../api/client'
import { getTaskResult } from '../../api/tasks'
import ConfirmDialogB from '../feedback/ConfirmDialogB'
import ModalPortal from '../feedback/ModalPortal'
import { useToast } from '../feedback/ToastContext'
import { RangeSliderField } from '../controls/RangeSliderField'
import {
  clearPendingReleaseValidation,
  decideReleaseValidationStart,
  decideReleaseValidationTask,
  readPendingReleaseValidation,
  releaseValidationStorageKey,
  savePendingReleaseValidation,
  type PendingReleaseValidation,
} from './releaseValidationTaskState'

type ViewKey = 'releases' | 'audit' | 'installations'
type ConfirmAction =
  | {
      type: 'validate' | 'publish' | 'pause' | 'resume' | 'reopen' | 'delete' | 'remove-artifact'
      release: ProductRelease
      artifact?: DesktopReleaseArtifact
    }
  | null

type DraftForm = {
  version: string
  displayVersion: string
  title: string
  summary: string
  channel: 'stable' | 'beta'
  updatePolicy: ReleaseUpdatePolicy
  minimumDesktopVersion: string
  forceAfter: string
  forceScope: ReleaseForceScope
  stagingPercentage: number
  onlineCommit: string
  desktopCommit: string
  containsDesktopUpdate: boolean
  entries: ProductReleaseEntry[]
  desktopVersion: string
  installerPath: string
  installerUrl: string
  blockmapPath: string
  blockmapUrl: string
  metadataPath: string
  metadataUrl: string
  macInstallerPath: string
  macInstallerUrl: string
  reason: string
}

const emptyEntry = (): ProductReleaseEntry => ({
  section_title: '更新内容',
  section_type: 'improvement',
  scope: 'all',
  title: '',
  detail: '',
})

const emptyDraft = (): DraftForm => ({
  version: '',
  displayVersion: '',
  title: '',
  summary: '',
  channel: 'stable',
  updatePolicy: 'optional',
  minimumDesktopVersion: '',
  forceAfter: '',
  forceScope: 'local_features',
  stagingPercentage: 100,
  onlineCommit: '',
  desktopCommit: '',
  containsDesktopUpdate: false,
  entries: [emptyEntry()],
  desktopVersion: '',
  installerPath: '',
  installerUrl: '',
  blockmapPath: '',
  blockmapUrl: '',
  metadataPath: '',
  metadataUrl: '',
  macInstallerPath: '',
  macInstallerUrl: '',
  reason: '',
})

function productDisplayVersion(version: string) {
  const normalized = version.trim().split('+', 1)[0]
  return normalized ? `kb-口播-${normalized}` : ''
}

function releaseDisplayVersion(release: Pick<ProductRelease, 'version' | 'display_version'>) {
  if (release.version.includes('+legacy.')) return release.display_version || release.version
  return productDisplayVersion(release.version) || release.display_version || release.version
}

const statusMeta: Record<ProductRelease['status'], { label: string; className: string }> = {
  draft: { label: '草稿', className: 'bg-slate-100 text-slate-600' },
  validated: { label: '已校验', className: 'bg-blue-50 text-blue-700' },
  published: { label: '已发布', className: 'bg-emerald-50 text-emerald-700' },
  paused: { label: '已暂停', className: 'bg-amber-50 text-amber-700' },
  replaced: { label: '历史版本', className: 'bg-slate-100 text-slate-500' },
}

const actionLabels: Record<NonNullable<ConfirmAction>['type'], { title: string; confirm: string; tone?: 'danger' }> = {
  validate: { title: '校验这个发布草稿？', confirm: '开始校验' },
  publish: { title: '正式发布这个版本？', confirm: '确认发布' },
  pause: { title: '暂停这个版本的桌面升级？', confirm: '暂停灰度', tone: 'danger' },
  resume: { title: '恢复这个版本的桌面升级？', confirm: '恢复灰度' },
  reopen: { title: '退回草稿继续修改？', confirm: '退回草稿' },
  delete: { title: '删除这个发布草稿？', confirm: '删除草稿', tone: 'danger' },
  'remove-artifact': { title: '移除已登记的桌面产物？', confirm: '移除产物', tone: 'danger' },
}

export default function ReleaseAdminPanel() {
  const toast = useToast()
  const [view, setView] = useState<ViewKey>('releases')
  const [releases, setReleases] = useState<ProductRelease[]>([])
  const [selectedId, setSelectedId] = useState('')
  const [selected, setSelected] = useState<ProductRelease | null>(null)
  const [audits, setAudits] = useState<ReleaseAudit[]>([])
  const [eventStats, setEventStats] = useState<DesktopUpdateEventListResponse | null>(null)
  const [loading, setLoading] = useState(true)
  const [detailLoading, setDetailLoading] = useState(false)
  const [draftOpen, setDraftOpen] = useState(false)
  const [draftEditingId, setDraftEditingId] = useState('')
  const [draft, setDraft] = useState<DraftForm>(emptyDraft)
  const [saving, setSaving] = useState(false)
  const [confirm, setConfirm] = useState<ConfirmAction>(null)
  const [desktopTrustApproval, setDesktopTrustApproval] = useState('')
  const [pendingValidation, setPendingValidation] = useState<PendingReleaseValidation | null>(
    () => readPendingReleaseValidation(),
  )
  const validationMonitorRef = useRef<{
    taskId: string
    controller: AbortController
    promise: Promise<void>
  } | null>(null)

  const loadList = useCallback(async (preferredId = '') => {
    setLoading(true)
    try {
      const response = await listAdminReleases({ pageSize: 100 })
      setReleases(response.items)
      setSelectedId((current) => preferredId || current || response.items[0]?.id || '')
    } catch (error) {
      toast.showError(error instanceof Error ? error.message : '版本列表加载失败')
    } finally {
      setLoading(false)
    }
  }, [toast])

  const loadDetail = useCallback(async (releaseId: string) => {
    if (!releaseId) {
      setSelected(null)
      return
    }
    setDetailLoading(true)
    try {
      const [release, auditResponse, updateEvents] = await Promise.all([
        getAdminRelease(releaseId),
        listAdminReleaseAudits(releaseId),
        listAdminDesktopUpdateEvents(),
      ])
      setSelected(release)
      setAudits(auditResponse.items)
      setEventStats(updateEvents)
    } catch (error) {
      toast.showError(error instanceof Error ? error.message : '版本详情加载失败')
    } finally {
      setDetailLoading(false)
    }
  }, [toast])

  const monitorValidationTask = useCallback((pending: PendingReleaseValidation, recovered = false) => {
    const active = validationMonitorRef.current
    if (active?.taskId === pending.taskId) return active.promise
    if (active) {
      active.controller.abort()
      validationMonitorRef.current = null
    }

    setPendingValidation(pending)
    const controller = new AbortController()
    const promise = (async () => {
      try {
        const next = await waitForReleaseValidationTask(pending.taskId, controller.signal)
        if (controller.signal.aborted) return
        clearPendingReleaseValidation(pending.taskId)
        setPendingValidation(null)
        await loadList(next.id)
        await loadDetail(next.id)
        toast.showSuccess('发布校验已完成')
      } catch (error) {
        if (controller.signal.aborted) return
        const terminal = error instanceof ReleaseValidationTerminalError
          || (error instanceof ApiResponseError && error.status === 404)
        if (terminal) {
          clearPendingReleaseValidation(pending.taskId)
          setPendingValidation(null)
          toast.showError(error instanceof Error ? error.message : '发布产物校验失败')
          return
        }
        toast.showInfo('发布校验仍在后台运行；连接恢复或重新打开页面后会继续跟踪')
      } finally {
        if (validationMonitorRef.current?.taskId === pending.taskId) {
          validationMonitorRef.current = null
        }
      }
    })()
    validationMonitorRef.current = { taskId: pending.taskId, controller, promise }
    if (recovered) toast.showInfo('已恢复后台发布校验任务，正在继续读取进度')
    return promise
  }, [loadDetail, loadList, toast])

  useEffect(() => { void loadList() }, [loadList])
  useEffect(() => { setDesktopTrustApproval('') }, [confirm])
  useEffect(() => { void loadDetail(selectedId) }, [loadDetail, selectedId])

  useEffect(() => {
    const pending = readPendingReleaseValidation()
    if (pending) void monitorValidationTask(pending, true)
  }, [monitorValidationTask])

  useEffect(() => {
    const resume = () => {
      const pending = readPendingReleaseValidation()
      if (pending) void monitorValidationTask(pending, true)
    }
    const onVisible = () => {
      if (document.visibilityState === 'visible') resume()
    }
    const onStorage = (event: StorageEvent) => {
      if (event.key !== releaseValidationStorageKey) return
      const pending = readPendingReleaseValidation()
      if (pending) {
        void monitorValidationTask(pending, true)
        return
      }
      validationMonitorRef.current?.controller.abort()
      validationMonitorRef.current = null
      setPendingValidation(null)
      void loadList(selectedId)
      if (selectedId) void loadDetail(selectedId)
    }
    window.addEventListener('online', resume)
    window.addEventListener('storage', onStorage)
    document.addEventListener('visibilitychange', onVisible)
    return () => {
      window.removeEventListener('online', resume)
      window.removeEventListener('storage', onStorage)
      document.removeEventListener('visibilitychange', onVisible)
    }
  }, [loadDetail, loadList, monitorValidationTask, selectedId])

  useEffect(() => () => {
    validationMonitorRef.current?.controller.abort()
    validationMonitorRef.current = null
  }, [])

  const openCreate = () => {
    setDraftEditingId('')
    setDraft(emptyDraft())
    setDraftOpen(true)
  }

  const openEdit = () => {
    if (!selected || selected.status !== 'draft') return
    const desktop = selected.desktop_release
    const macDesktop = selected.desktop_releases?.find(
      (artifact) => artifact.platform === 'macos' && artifact.architecture === 'arm64',
    )
    setDraftEditingId(selected.id)
    setDraft({
      version: selected.version,
      displayVersion: releaseDisplayVersion(selected),
      title: selected.title,
      summary: selected.summary || '',
      channel: selected.channel,
      updatePolicy: selected.update_policy,
      minimumDesktopVersion: selected.min_supported_desktop_version || '',
      forceAfter: toLocalInputValue(selected.force_after),
      forceScope: selected.force_scope,
      stagingPercentage: Number(selected.staging_percentage || 0),
      onlineCommit: selected.online_commit || '',
      desktopCommit: selected.desktop_commit || desktop?.desktop_commit || '',
      containsDesktopUpdate: selected.contains_desktop_update,
      entries: selected.entries.length ? selected.entries.map((entry) => ({ ...entry })) : [emptyEntry()],
      desktopVersion: desktop?.desktop_version || macDesktop?.desktop_version || selected.version,
      installerPath: desktop?.installer_path || '',
      installerUrl: desktop?.installer_url || '',
      blockmapPath: desktop?.blockmap_path || '',
      blockmapUrl: desktop?.blockmap_url || '',
      metadataPath: desktop?.metadata_path || '',
      metadataUrl: desktop?.metadata_url || '',
      macInstallerPath: macDesktop?.installer_path || '',
      macInstallerUrl: macDesktop?.installer_url || '',
      reason: '',
    })
    setDraftOpen(true)
  }

  const saveDraft = async () => {
    const entries = draft.entries
      .map((entry, index) => ({ ...entry, title: entry.title.trim(), detail: entry.detail.trim(), entry_order: index }))
      .filter((entry) => entry.title)
    if (!draft.version.trim() || !draft.title.trim() || !entries.length) {
      toast.showError('请填写完整版本号、发布标题，并至少保留一条更新内容')
      return
    }
    if (draft.containsDesktopUpdate && !draft.desktopVersion.trim()) {
      toast.showError('包含桌面端更新时必须填写桌面版本号')
      return
    }
    setSaving(true)
    try {
      const payload: ReleaseDraftPayload = {
        version: draft.version.trim(),
        display_version: productDisplayVersion(draft.version),
        title: draft.title.trim(),
        summary: draft.summary.trim(),
        channel: draft.channel,
        update_policy: draft.updatePolicy,
        min_supported_desktop_version: draft.minimumDesktopVersion.trim(),
        force_after: fromLocalInputValue(draft.forceAfter),
        force_scope: draft.forceScope,
        staging_percentage: Math.max(0, Math.min(100, Number(draft.stagingPercentage || 0))),
        online_commit: draft.onlineCommit.trim(),
        desktop_commit: draft.desktopCommit.trim(),
        contains_desktop_update: draft.containsDesktopUpdate,
        entries,
        actor_type: 'admin',
        reason: draft.reason.trim() || (draftEditingId ? '管理员修改发布草稿' : '管理员创建发布草稿'),
      }
      let release = draftEditingId
        ? await updateAdminRelease(draftEditingId, payload)
        : await createAdminRelease(payload)

      if (draft.containsDesktopUpdate && draft.installerPath.trim()) {
        release = await setAdminDesktopArtifact(release.id, {
          desktop_version: draft.desktopVersion.trim(),
          platform: 'windows',
          architecture: 'x64',
          installer_path: draft.installerPath.trim(),
          installer_url: draft.installerUrl.trim(),
          blockmap_path: draft.blockmapPath.trim(),
          blockmap_url: draft.blockmapUrl.trim(),
          metadata_path: draft.metadataPath.trim(),
          metadata_url: draft.metadataUrl.trim(),
          desktop_commit: draft.desktopCommit.trim(),
          actor_type: 'admin',
          reason: draft.reason.trim() || '管理员登记桌面安装产物',
        })
      }
      if (draft.containsDesktopUpdate && draft.macInstallerPath.trim()) {
        release = await setAdminDesktopArtifact(release.id, {
          desktop_version: draft.desktopVersion.trim(),
          platform: 'macos',
          architecture: 'arm64',
          installer_path: draft.macInstallerPath.trim(),
          installer_url: draft.macInstallerUrl.trim(),
          desktop_commit: draft.desktopCommit.trim(),
          actor_type: 'admin',
          reason: draft.reason.trim() || '管理员登记 macOS arm64 桌面安装产物',
        })
      }

      setDraftOpen(false)
      setSelectedId(release.id)
      await loadList(release.id)
      await loadDetail(release.id)
      toast.showSuccess(draftEditingId ? '发布草稿已保存' : '发布草稿已创建')
    } catch (error) {
      toast.showError(error instanceof Error ? error.message : '发布草稿保存失败')
    } finally {
      setSaving(false)
    }
  }

  const executeConfirmedAction = async () => {
    if (!confirm) return
    const { type, release } = confirm
    const requiresDesktopTrustApproval = releaseNeedsDesktopTrustApproval(confirm)
    const approvedDesktopVersion = requiresDesktopTrustApproval
      ? desktopTrustApproval.trim()
      : ''
    const desktopVersion = release.desktop_release?.desktop_version || ''
    if (requiresDesktopTrustApproval && approvedDesktopVersion !== desktopVersion) {
      toast.showError(`请输入完整桌面版本 ${desktopVersion} 后再继续`)
      return
    }
    try {
      let next: ProductRelease | null = null
      if (type === 'validate') {
        const decision = decideReleaseValidationStart(readPendingReleaseValidation(), release.id)
        if (decision.kind !== 'start') {
          setPendingValidation(decision.pending)
          setConfirm(null)
          if (decision.kind === 'blocked') {
            toast.showInfo('已有另一个版本正在执行发布校验；完成后再校验当前版本')
          } else {
            toast.showInfo('这个版本已有后台校验任务，已继续跟踪原任务')
          }
          void monitorValidationTask(decision.pending, true)
          return
        }
        const task = await createValidateAdminReleaseTask(
          release.id,
          requiresDesktopTrustApproval
            ? `管理员确认未签名桌面版本 ${desktopVersion} 并发起发布前真实产物校验`
            : '管理员发起发布前真实产物校验',
          approvedDesktopVersion,
        )
        const pending: PendingReleaseValidation = {
          taskId: task.task_id,
          releaseId: release.id,
          startedAt: new Date().toISOString(),
        }
        savePendingReleaseValidation(pending)
        setPendingValidation(pending)
        setConfirm(null)
        toast.showInfo('发布校验已提交到后台；刷新或暂时断网都不会重复启动')
        void monitorValidationTask(pending)
        return
      }
      if (type === 'publish') next = await publishAdminRelease(
        release.id,
        requiresDesktopTrustApproval
          ? `管理员再次确认未签名桌面版本 ${desktopVersion} 并批准正式发布`
          : '管理员批准正式发布',
        approvedDesktopVersion,
      )
      if (type === 'pause') next = await pauseAdminRelease(release.id, '管理员暂停灰度发布')
      if (type === 'resume') next = await resumeAdminRelease(release.id, '管理员恢复灰度发布')
      if (type === 'reopen') next = await reopenAdminRelease(release.id, '管理员退回草稿修改')
      if (type === 'remove-artifact') next = await removeAdminDesktopArtifact(
        release.id,
        '管理员移除桌面产物',
        {
          platform: confirm.artifact?.platform || 'windows',
          architecture: confirm.artifact?.architecture || 'x64',
        },
      )
      if (type === 'delete') {
        await deleteAdminRelease(release.id, '管理员删除未发布草稿')
        setSelectedId('')
      }
      setConfirm(null)
      await loadList(next?.id || '')
      if (next) await loadDetail(next.id)
      toast.showSuccess(actionSuccessText(type))
    } catch (error) {
      toast.showError(error instanceof Error ? error.message : '操作失败')
    }
  }

  const saveRollout = async (patch: {
    update_policy: ReleaseUpdatePolicy
    min_supported_desktop_version: string
    force_after: string
    force_scope: ReleaseForceScope
    staging_percentage: number
  }) => {
    if (!selected) return
    try {
      const next = await updateAdminReleaseRollout(selected.id, {
        ...patch,
        reason: '管理员调整灰度和强制更新策略',
      })
      setSelected(next)
      await loadList(next.id)
      toast.showSuccess('更新策略已保存并写入审计记录')
    } catch (error) {
      toast.showError(error instanceof Error ? error.message : '更新策略保存失败')
    }
  }

  const views: Array<{ key: ViewKey; label: string; icon: typeof Rocket }> = [
    { key: 'releases', label: '版本发布', icon: Rocket },
    { key: 'audit', label: '审计记录', icon: FileClock },
    { key: 'installations', label: '更新成效', icon: PackageCheck },
  ]
  const pendingValidationRelease = pendingValidation
    ? releases.find((release) => release.id === pendingValidation.releaseId)
    : null
  const pendingValidationLabel = pendingValidationRelease
    ? releaseDisplayVersion(pendingValidationRelease)
    : pendingValidation?.releaseId || ''
  const refreshReleaseData = async () => {
    await loadList(selectedId)
    if (selectedId) await loadDetail(selectedId)
    const pending = readPendingReleaseValidation()
    if (pending) void monitorValidationTask(pending, true)
  }

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div className="flex flex-wrap items-start justify-between gap-4 border-b border-slate-200 pb-5">
        <div>
          <h2 className="text-xl font-black tracking-tight text-slate-950">版本与更新</h2>
          <p className="mt-1 text-sm font-medium text-slate-500">网页与桌面端共用一条版本记录；发布、暂停和策略调整全部留痕。</p>
        </div>
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => void refreshReleaseData()}
            disabled={loading || detailLoading}
            className="inline-flex h-9 items-center gap-2 rounded-xl border border-slate-200 bg-white px-3 text-xs font-bold text-slate-600 transition hover:border-violet-200 hover:text-violet-700 disabled:opacity-50"
          >
              <RefreshCw size={14} className={loading || detailLoading ? 'animate-spin' : ''} />
            刷新
          </button>
          <button
            type="button"
            onClick={openCreate}
            className="inline-flex h-9 items-center gap-2 rounded-xl bg-violet-600 px-4 text-xs font-black text-white shadow-md shadow-violet-200 transition hover:bg-violet-700"
          >
            <Plus size={15} />
            新建发布
          </button>
        </div>
      </div>

      <div className="mt-4 flex items-center gap-6 border-b border-slate-100">
        {views.map((item) => {
          const Icon = item.icon
          return (
            <button
              key={item.key}
              type="button"
              onClick={() => setView(item.key)}
              className={`flex items-center gap-2 border-b-2 px-1 pb-3 text-sm font-bold transition ${
                view === item.key ? 'border-violet-600 text-violet-700' : 'border-transparent text-slate-400 hover:text-slate-700'
              }`}
            >
              <Icon size={15} />
              {item.label}
            </button>
          )
        })}
      </div>

      {pendingValidation ? (
        <div className="mt-4 flex shrink-0 items-center gap-3 rounded-xl border border-violet-100 bg-violet-50/70 px-4 py-3 text-xs font-bold text-violet-700">
          <Loader2 size={15} className="shrink-0 animate-spin" />
          <span className="min-w-0 flex-1 truncate">
            {pendingValidationLabel} 正在后台执行真实产物校验；刷新页面或网络重连后会自动继续跟踪。
          </span>
        </div>
      ) : null}

      {view === 'releases' ? (
        <div className="mt-5 grid min-h-0 flex-1 grid-cols-[minmax(300px,0.8fr)_minmax(0,1.7fr)] gap-6">
          <div className="min-h-0 overflow-y-auto border-r border-slate-100 pr-5 custom-scrollbar">
            {loading && !releases.length ? <LoadingState label="正在读取版本记录" /> : null}
            {!loading && !releases.length ? <EmptyState label="还没有版本记录，先创建第一条发布草稿。" /> : null}
            <div className="divide-y divide-slate-100">
              {releases.map((release) => (
                <button
                  key={release.id}
                  type="button"
                  onClick={() => setSelectedId(release.id)}
                  className={`w-full px-2 py-4 text-left transition ${selectedId === release.id ? 'bg-violet-50/70' : 'hover:bg-slate-50'}`}
                >
                  <div className="flex items-center gap-2">
                    <span className="min-w-0 flex-1 truncate text-sm font-black text-slate-900">{releaseDisplayVersion(release)}</span>
                    <StatusPill status={release.status} withdrawn={Boolean(release.withdrawn_at)} />
                  </div>
                  <div className="mt-2 line-clamp-1 text-xs font-bold text-slate-600">{release.title}</div>
                  <div className="mt-2 flex items-center justify-between text-[11px] font-medium text-slate-400">
                    <span>{release.contains_desktop_update ? '网页 + 桌面端' : '仅线上更新'}</span>
                    <span>{formatDate(release.published_at || release.updated_at)}</span>
                  </div>
                </button>
              ))}
            </div>
          </div>

          <div className="min-h-0 overflow-y-auto pr-1 custom-scrollbar">
            {detailLoading ? <LoadingState label="正在读取版本详情" /> : selected ? (
              <ReleaseDetail
                release={selected}
                audits={audits}
                onEdit={openEdit}
                onConfirm={setConfirm}
                onSaveRollout={saveRollout}
                validationInProgress={pendingValidation?.releaseId === selected.id}
                validationStartBlocked={Boolean(pendingValidation)}
              />
            ) : <EmptyState label="从左侧选择一个版本查看详情。" />}
          </div>
        </div>
      ) : null}

      {view === 'audit' ? <AuditView audits={audits} selected={selected} /> : null}
      {view === 'installations' ? <InstallationView stats={eventStats} /> : null}

      {draftOpen ? (
        <ReleaseDraftDialog
          draft={draft}
          editing={Boolean(draftEditingId)}
          saving={saving}
          onChange={setDraft}
          onSave={() => void saveDraft()}
          onClose={() => { if (!saving) setDraftOpen(false) }}
        />
      ) : null}

      <ConfirmDialogB
        open={Boolean(confirm)}
        title={confirm ? actionLabels[confirm.type].title : ''}
        description={confirm ? (
          <div>
            <div>{confirmationDescription(confirm)}</div>
            {releaseNeedsDesktopTrustApproval(confirm) ? (
              <label className="mt-4 block rounded-xl border border-amber-200 bg-amber-50 p-3 text-left">
                <span className="block text-xs font-black text-amber-800">
                  {confirm.release.desktop_release?.signature_status === 'unsigned'
                    ? '无 Windows 代码签名版本确认'
                    : '桌面安装产物信任确认'}
                </span>
                <span className="mt-1 block text-xs leading-5 text-amber-700">
                  {confirm.release.desktop_release?.signature_status === 'unsigned'
                    ? '此安装包依靠 Ed25519 更新清单验真，但 Windows 仍可能显示“未知发布者”。'
                    : '安装包尚未完成服务端真实签名校验；若服务器采用无证书模式，本次确认会作为人工批准证据。'}
                  请输入完整桌面版本
                  <strong className="mx-1">{confirm.release.desktop_release?.desktop_version}</strong>
                  以留下本次人工批准记录。
                </span>
                <input
                  value={desktopTrustApproval}
                  onChange={(event) => setDesktopTrustApproval(event.target.value)}
                  placeholder={confirm.release.desktop_release?.desktop_version || ''}
                  autoComplete="off"
                  className="mt-3 h-10 w-full rounded-lg border border-amber-200 bg-white px-3 font-mono text-sm text-slate-800 outline-none focus:border-violet-500 focus:ring-2 focus:ring-violet-500/20"
                />
              </label>
            ) : null}
          </div>
        ) : ''}
        confirmLabel={confirm ? actionLabels[confirm.type].confirm : '确认'}
        tone={confirm && actionLabels[confirm.type].tone ? 'danger' : 'primary'}
        confirmDisabled={Boolean(
          confirm
          && releaseNeedsDesktopTrustApproval(confirm)
          && desktopTrustApproval.trim() !== (confirm.release.desktop_release?.desktop_version || '')
        )}
        onConfirm={executeConfirmedAction}
        onCancel={() => setConfirm(null)}
      />
    </div>
  )
}

function ReleaseDetail({
  release,
  audits,
  onEdit,
  onConfirm,
  onSaveRollout,
  validationInProgress,
  validationStartBlocked,
}: {
  release: ProductRelease
  audits: ReleaseAudit[]
  onEdit: () => void
  onConfirm: (value: ConfirmAction) => void
  validationInProgress: boolean
  validationStartBlocked: boolean
  onSaveRollout: (patch: {
    update_policy: ReleaseUpdatePolicy
    min_supported_desktop_version: string
    force_after: string
    force_scope: ReleaseForceScope
    staging_percentage: number
  }) => Promise<void>
}) {
  const [policy, setPolicy] = useState(release.update_policy)
  const [minimumVersion, setMinimumVersion] = useState(release.min_supported_desktop_version || '')
  const [forceAfter, setForceAfter] = useState(toLocalInputValue(release.force_after))
  const [forceScope, setForceScope] = useState(release.force_scope)
  const [staging, setStaging] = useState(Number(release.staging_percentage || 0))
  const [savingPolicy, setSavingPolicy] = useState(false)
  const desktopArtifacts = release.desktop_releases?.length
    ? release.desktop_releases
    : release.desktop_release ? [release.desktop_release] : []

  useEffect(() => {
    setPolicy(release.update_policy)
    setMinimumVersion(release.min_supported_desktop_version || '')
    setForceAfter(toLocalInputValue(release.force_after))
    setForceScope(release.force_scope)
    setStaging(Number(release.staging_percentage || 0))
  }, [release])

  const historicalDesktop = release.status === 'replaced' && desktopArtifacts.length > 0
  const editableRollout = ['validated', 'published', 'paused'].includes(release.status) || historicalDesktop
  const savePolicy = async () => {
    setSavingPolicy(true)
    try {
      await onSaveRollout({
        update_policy: policy,
        min_supported_desktop_version: minimumVersion.trim(),
        force_after: fromLocalInputValue(forceAfter),
        force_scope: forceScope,
        staging_percentage: Math.max(0, Math.min(100, Number(staging || 0))),
      })
    } finally {
      setSavingPolicy(false)
    }
  }

  return (
    <div className="space-y-7">
      <section>
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div>
            <div className="flex items-center gap-2">
              <h3 className="text-2xl font-black tracking-tight text-slate-950">{releaseDisplayVersion(release)}</h3>
              <StatusPill status={release.status} withdrawn={Boolean(release.withdrawn_at)} />
            </div>
            <p className="mt-2 text-sm font-bold text-slate-700">{release.title}</p>
            <p className="mt-2 max-w-3xl text-sm font-medium leading-6 text-slate-500">{release.summary || '没有填写发布摘要。'}</p>
          </div>
          <ReleaseActions
            release={release}
            onEdit={onEdit}
            onConfirm={onConfirm}
            validationInProgress={validationInProgress}
            validationStartBlocked={validationStartBlocked}
          />
        </div>

        <div className="mt-5 grid grid-cols-2 gap-x-8 gap-y-4 border-y border-slate-100 py-4 text-xs md:grid-cols-4">
          <Info label="发布通道" value={release.channel === 'stable' ? '稳定版' : '测试版'} />
          <Info label="更新范围" value={release.contains_desktop_update ? '网页 + 桌面端' : '仅线上更新'} />
          <Info label="线上提交" value={shortHash(release.online_commit)} mono />
          <Info label="发布时间" value={formatDate(release.published_at || release.updated_at)} />
        </div>
      </section>

      <section>
        <SectionTitle title="更新内容" detail={`${release.entries.length} 项，将同步展示到线上版和桌面版更新日志`} />
        <div className="mt-3 divide-y divide-slate-100 border-y border-slate-100">
          {release.entries.map((entry, index) => (
            <div key={entry.id || `${entry.title}-${index}`} className="py-4">
              <div className="flex items-center gap-2">
                <span className="rounded-md bg-slate-100 px-2 py-1 text-[10px] font-black text-slate-500">{scopeLabel(entry.scope)}</span>
                <span className="text-sm font-black text-slate-800">{entry.title}</span>
              </div>
              {entry.detail ? <p className="mt-2 text-xs font-medium leading-6 text-slate-500">{entry.detail}</p> : null}
            </div>
          ))}
        </div>
      </section>

      <section>
        <SectionTitle title="灰度与强制策略" detail="调整仅影响桌面安装包下发，线上功能更新仍通过安全刷新同步" />
        <div className="mt-4 grid gap-4 md:grid-cols-2">
          <SelectField label="更新级别" value={policy} disabled={!editableRollout} onChange={(value) => setPolicy(value as ReleaseUpdatePolicy)} options={[
            ['optional', '可选更新'], ['recommended', '推荐更新'], ['required', '到期后强制更新'],
          ]} />
          <SelectField label="强制范围" value={forceScope} disabled={!editableRollout} onChange={(value) => setForceScope(value as ReleaseForceScope)} options={[
            ['local_features', '仅限制扫码与自动发布'], ['client', '阻止整个桌面端继续使用'],
          ]} />
          <TextField label="最低支持桌面版本" value={minimumVersion} disabled={!editableRollout} placeholder="例如 1.5.2" onChange={setMinimumVersion} />
          <TextField label="强制生效时间" value={forceAfter} disabled={!editableRollout} type="datetime-local" onChange={setForceAfter} />
          <div className="md:col-span-2">
            <RangeSliderField
              label="灰度比例"
              value={staging}
              min={0}
              max={100}
              step={5}
              defaultValue={100}
              disabled={!editableRollout}
              onChange={setStaging}
              formatValue={(value) => `${value}%`}
              helperText="0% 暂不向普通客户端下发；100% 为全量。低于最低支持版本的客户端仍可优先升级。"
              showFilledTrack
            />
          </div>
        </div>
        {editableRollout ? (
          <div className="mt-4 flex justify-end">
            <button type="button" onClick={() => void savePolicy()} disabled={savingPolicy} className="inline-flex h-9 items-center gap-2 rounded-xl border border-violet-200 bg-violet-50 px-4 text-xs font-black text-violet-700 transition hover:bg-violet-100 disabled:opacity-50">
              {savingPolicy ? <Loader2 size={14} className="animate-spin" /> : <Save size={14} />}
              保存策略
            </button>
          </div>
        ) : null}
      </section>

      <section>
        <SectionTitle title="桌面安装产物" detail="二进制由静态下载服务承载，数据库只保存路径、摘要与校验结果" />
        {desktopArtifacts.length ? (
          <div className="mt-4 divide-y divide-slate-100 border-y border-slate-100">
            {desktopArtifacts.map((artifact) => (
              <div key={`${artifact.platform}/${artifact.architecture}`} className="py-4">
                <div className="mb-4 flex items-center justify-between gap-3">
                  <div>
                    <div className="text-xs font-black text-slate-800">
                      {artifact.platform === 'macos' ? 'macOS' : 'Windows'} · {artifact.architecture}
                    </div>
                    <div className="mt-1 text-[11px] font-medium text-slate-400">
                      {artifact.platform === 'macos' ? '未签名 DMG 手动安装，不参与应用内自动更新' : 'Windows 自动更新制品'}
                    </div>
                  </div>
                  {release.status === 'draft' ? (
                    <button type="button" onClick={() => onConfirm({ type: 'remove-artifact', release, artifact })} disabled={validationInProgress} className="inline-flex h-8 items-center gap-2 rounded-xl border border-rose-200 bg-white px-3 text-xs font-bold text-rose-600 hover:bg-rose-50 disabled:cursor-not-allowed disabled:opacity-40">
                      <Trash2 size={13} />移除产物
                    </button>
                  ) : null}
                </div>
                <div className="grid gap-4 text-xs md:grid-cols-3">
                  <Info label="桌面版本" value={artifact.desktop_version} />
                  <Info label="签名状态" value={signatureLabel(artifact.signature_status, artifact.platform)} />
                  <Info label="安装包大小" value={formatFileSize(artifact.installer_size)} />
                  <Info label="安装包文件" value={artifact.installer_filename || '-'} mono />
                  <Info label="SHA-256" value={shortHash(artifact.installer_sha256)} mono />
                  <Info label="下载地址" value={artifact.installer_url || '-'} mono />
                </div>
              </div>
            ))}
          </div>
        ) : (
          <div className="mt-4 border-y border-dashed border-slate-200 py-6 text-center text-xs font-bold text-slate-400">
            {release.contains_desktop_update ? '尚未登记桌面安装包，不能通过发布前校验。' : '这个版本仅更新线上服务，不需要重新安装桌面端。'}
          </div>
        )}
      </section>

      <section>
        <SectionTitle title="最近操作" detail="审计记录不可修改或删除" />
        <div className="mt-3 divide-y divide-slate-100">
          {audits.slice(0, 5).map((audit) => (
            <div key={audit.id} className="flex items-start gap-3 py-3 text-xs">
              <Clock3 size={14} className="mt-0.5 shrink-0 text-slate-300" />
              <div className="min-w-0 flex-1">
                <div className="font-bold text-slate-700">{auditActionLabel(audit.action)} · {audit.actor_name || audit.actor_type}</div>
                <div className="mt-1 text-slate-400">{audit.reason || '未填写原因'} · {formatDate(audit.created_at)}</div>
              </div>
            </div>
          ))}
        </div>
      </section>
    </div>
  )
}

function ReleaseActions({
  release,
  onEdit,
  onConfirm,
  validationInProgress,
  validationStartBlocked,
}: {
  release: ProductRelease
  onEdit: () => void
  onConfirm: (value: ConfirmAction) => void
  validationInProgress: boolean
  validationStartBlocked: boolean
}) {
  const historicalDesktop = release.status === 'replaced' && Boolean(
    release.desktop_releases?.length || release.desktop_release,
  )
  const historicalDesktopRevoked = historicalDesktop && Boolean(release.paused_at)
  return (
    <div className="flex flex-wrap justify-end gap-2">
      {release.status === 'draft' ? <ActionButton label="编辑" onClick={onEdit} disabled={validationInProgress} /> : null}
      {release.status === 'draft' ? <ActionButton label={validationInProgress ? '校验中' : '校验'} icon={validationInProgress ? <Loader2 size={14} className="animate-spin" /> : <ShieldCheck size={14} />} onClick={() => onConfirm({ type: 'validate', release })} disabled={validationStartBlocked} primary /> : null}
      {release.status === 'draft' ? <ActionButton label="删除" icon={<Trash2 size={14} />} onClick={() => onConfirm({ type: 'delete', release })} disabled={validationInProgress} danger /> : null}
      {release.status === 'validated' ? <ActionButton label="退回草稿" onClick={() => onConfirm({ type: 'reopen', release })} /> : null}
      {release.status === 'validated' ? <ActionButton label="正式发布" icon={<Rocket size={14} />} onClick={() => onConfirm({ type: 'publish', release })} primary /> : null}
      {release.status === 'published' ? <ActionButton label="暂停灰度" icon={<PauseCircle size={14} />} onClick={() => onConfirm({ type: 'pause', release })} danger /> : null}
      {release.status === 'paused' ? <ActionButton label="恢复灰度" icon={<PlayCircle size={14} />} onClick={() => onConfirm({ type: 'resume', release })} primary /> : null}
      {historicalDesktop && !historicalDesktopRevoked ? <ActionButton label="暂停桌面包" icon={<PauseCircle size={14} />} onClick={() => onConfirm({ type: 'pause', release })} danger /> : null}
      {historicalDesktopRevoked ? <ActionButton label="恢复桌面包" icon={<PlayCircle size={14} />} onClick={() => onConfirm({ type: 'resume', release })} primary /> : null}
    </div>
  )
}

function ReleaseDraftDialog({ draft, editing, saving, onChange, onSave, onClose }: {
  draft: DraftForm
  editing: boolean
  saving: boolean
  onChange: (value: DraftForm) => void
  onSave: () => void
  onClose: () => void
}) {
  const patch = <K extends keyof DraftForm>(key: K, value: DraftForm[K]) => onChange({ ...draft, [key]: value })
  const patchVersion = (value: string) => onChange({
    ...draft,
    version: value,
    displayVersion: productDisplayVersion(value),
  })
  const patchEntry = (index: number, value: Partial<ProductReleaseEntry>) => patch('entries', draft.entries.map((entry, current) => current === index ? { ...entry, ...value } : entry))

  return (
    <ModalPortal>
      <div className="fixed inset-0 z-[10070] flex items-center justify-center bg-slate-950/45 px-4 py-6 backdrop-blur-sm" onMouseDown={(event) => { if (event.target === event.currentTarget && !saving) onClose() }}>
        <section role="dialog" aria-modal="true" aria-labelledby="release-draft-title" className="flex max-h-[92vh] w-full max-w-[940px] flex-col overflow-hidden rounded-[2rem] border border-white/60 bg-white shadow-[0_32px_90px_rgba(15,23,42,0.35)]">
          <header className="flex items-start justify-between border-b border-slate-100 px-7 py-5">
            <div>
              <h3 id="release-draft-title" className="text-xl font-black text-slate-950">{editing ? '编辑发布草稿' : '新建发布草稿'}</h3>
              <p className="mt-1 text-xs font-medium text-slate-500">版本日志对线上版与桌面版统一生效；桌面产物仅在本地壳变化时登记。</p>
            </div>
            <button type="button" onClick={onClose} disabled={saving} className="flex h-9 w-9 items-center justify-center rounded-xl text-slate-400 hover:bg-slate-100 hover:text-slate-700 disabled:opacity-50" aria-label="关闭"><X size={18} /></button>
          </header>

          <div className="min-h-0 flex-1 overflow-y-auto px-7 py-6 custom-scrollbar">
            <div className="grid gap-4 md:grid-cols-2">
              <TextField label="产品版本 *" value={draft.version} disabled={editing} placeholder="例如 1.5.2" onChange={patchVersion} />
              <TextField label="显示名称（自动）" value={draft.displayVersion} disabled placeholder="输入产品版本后自动生成" onChange={() => undefined} />
              <div className="md:col-span-2"><TextField label="发布标题 *" value={draft.title} placeholder="一句话说明这次发布" onChange={(value) => patch('title', value)} /></div>
              <div className="md:col-span-2"><TextArea label="发布摘要" value={draft.summary} placeholder="面向用户说明更新价值和注意事项" onChange={(value) => patch('summary', value)} /></div>
              <SelectField label="通道" value={draft.channel} onChange={(value) => patch('channel', value as DraftForm['channel'])} options={[["stable", "稳定版"], ["beta", "测试版"]]} />
              <SelectField label="更新级别" value={draft.updatePolicy} onChange={(value) => patch('updatePolicy', value as ReleaseUpdatePolicy)} options={[["optional", "可选更新"], ["recommended", "推荐更新"], ["required", "到期后强制更新"]]} />
              <TextField label="线上提交哈希" value={draft.onlineCommit} placeholder="Git commit" onChange={(value) => patch('onlineCommit', value)} />
              <TextField label="桌面提交哈希" value={draft.desktopCommit} placeholder="仅桌面壳有改动时填写" onChange={(value) => patch('desktopCommit', value)} />
            </div>

            <div className="mt-7 border-t border-slate-100 pt-6">
              <SectionTitle title="更新内容" detail="至少一条；标题用于列表扫描，详情用于展开阅读" />
              <div className="mt-4 space-y-4">
                {draft.entries.map((entry, index) => (
                  <div key={index} className="grid gap-3 border-b border-slate-100 pb-4 md:grid-cols-[150px_minmax(0,1fr)_40px]">
                    <SelectField label="范围" value={entry.scope} onChange={(value) => patchEntry(index, { scope: value as ProductReleaseEntry['scope'] })} options={scopeOptions} />
                    <div className="space-y-3">
                      <TextField label={`第 ${index + 1} 条标题`} value={entry.title} placeholder="例如：修复桌面扫码授权" onChange={(value) => patchEntry(index, { title: value })} />
                      <TextArea label="详细说明" value={entry.detail} placeholder="说明用户能感知到的变化" onChange={(value) => patchEntry(index, { detail: value })} compact />
                    </div>
                    <button type="button" onClick={() => patch('entries', draft.entries.filter((_, current) => current !== index))} disabled={draft.entries.length <= 1} className="mt-6 flex h-9 w-9 items-center justify-center rounded-xl text-slate-300 hover:bg-rose-50 hover:text-rose-500 disabled:opacity-30" aria-label={`删除第 ${index + 1} 条`}><Trash2 size={15} /></button>
                  </div>
                ))}
              </div>
              <button type="button" onClick={() => patch('entries', [...draft.entries, emptyEntry()])} className="mt-3 inline-flex h-9 items-center gap-2 rounded-xl border border-slate-200 bg-white px-3 text-xs font-bold text-slate-600 hover:border-violet-200 hover:text-violet-700"><Plus size={14} />添加更新内容</button>
            </div>

            <div className="mt-7 border-t border-slate-100 pt-6">
              <label className="flex cursor-pointer items-start gap-3">
                <input
                  type="checkbox"
                  checked={draft.containsDesktopUpdate}
                  onChange={(event) => onChange({
                    ...draft,
                    containsDesktopUpdate: event.target.checked,
                    stagingPercentage: event.target.checked ? 0 : draft.stagingPercentage,
                    minimumDesktopVersion: event.target.checked ? '' : draft.minimumDesktopVersion,
                  })}
                  className="mt-1 h-4 w-4 rounded border-slate-300 text-violet-600 focus:ring-violet-500"
                />
                <span><span className="block text-sm font-black text-slate-800">这次包含桌面端安装包更新</span><span className="mt-1 block text-xs font-medium leading-5 text-slate-500">只有 Electron 壳、本地发布助手、图标或安装逻辑变化时才开启；普通后端和网页更新无需重新安装。</span></span>
              </label>
              {draft.containsDesktopUpdate ? (
                <div className="mt-5 grid gap-4 md:grid-cols-2">
                  <TextField label="桌面版本 *" value={draft.desktopVersion} placeholder={draft.version || '例如 1.5.2'} onChange={(value) => patch('desktopVersion', value)} />
                  <TextField label="签名状态" value="由发布校验自动验签" disabled onChange={() => undefined} />
                  <TextField label="安装包服务器路径" value={draft.installerPath} placeholder="KB-AI-Desktop-Setup-1.5.2.exe" onChange={(value) => patch('installerPath', value)} />
                  <TextField label="安装包下载地址" value={draft.installerUrl} placeholder="/downloads/desktop/windows/update/..." onChange={(value) => patch('installerUrl', value)} />
                  <TextField label="Blockmap 服务器路径" value={draft.blockmapPath} onChange={(value) => patch('blockmapPath', value)} />
                  <TextField label="Blockmap 下载地址" value={draft.blockmapUrl} onChange={(value) => patch('blockmapUrl', value)} />
                  <TextField label="latest.yml 服务器路径" value={draft.metadataPath} onChange={(value) => patch('metadataPath', value)} />
                  <TextField label="latest.yml 下载地址" value={draft.metadataUrl} onChange={(value) => patch('metadataUrl', value)} />
                  <div className="md:col-span-2 rounded-xl bg-amber-50 px-4 py-3 text-xs font-bold leading-6 text-amber-700">后台登记不会上传二进制，也不会相信手填的“签名有效”。请先用统一发布脚本将安装包、blockmap 和 latest.yml 放入专用静态目录，再执行真实哈希与签名校验。</div>
                  <div className="md:col-span-2 mt-2 border-t border-slate-100 pt-5">
                    <div className="text-xs font-black text-slate-800">macOS · Apple Silicon（arm64）</div>
                    <div className="mt-1 text-[11px] font-medium leading-5 text-slate-500">
                      当前只发布未签名 DMG，用户手动下载安装；不登记 ZIP、blockmap 或自动更新元数据。
                    </div>
                  </div>
                  <TextField label="DMG 服务器路径" value={draft.macInstallerPath} placeholder="KB-AI-Desktop-1.6.0-arm64.dmg" onChange={(value) => patch('macInstallerPath', value)} />
                  <TextField label="DMG 下载地址" value={draft.macInstallerUrl} placeholder="/downloads/desktop/macos/arm64/..." onChange={(value) => patch('macInstallerUrl', value)} />
                </div>
              ) : null}
            </div>

            <div className="mt-7 border-t border-slate-100 pt-6"><TextField label="本次操作说明" value={draft.reason} placeholder="可选；将写入不可修改的审计记录" onChange={(value) => patch('reason', value)} /></div>
          </div>

          <footer className="flex justify-end gap-2 border-t border-slate-100 bg-slate-50/70 px-7 py-5">
            <button type="button" onClick={onClose} disabled={saving} className="h-10 rounded-xl border border-slate-200 bg-white px-5 text-xs font-bold text-slate-600 hover:bg-slate-50 disabled:opacity-50">取消</button>
            <button type="button" onClick={onSave} disabled={saving} className="inline-flex h-10 items-center gap-2 rounded-xl bg-violet-600 px-5 text-xs font-black text-white shadow-md shadow-violet-200 hover:bg-violet-700 disabled:opacity-50">{saving ? <Loader2 size={15} className="animate-spin" /> : <Save size={15} />}{saving ? '正在保存' : '保存草稿'}</button>
          </footer>
        </section>
      </div>
    </ModalPortal>
  )
}

function AuditView({ audits, selected }: { audits: ReleaseAudit[]; selected: ProductRelease | null }) {
  return (
    <div className="mt-5 min-h-0 flex-1 overflow-y-auto custom-scrollbar">
      <SectionTitle title="不可修改的审计记录" detail={selected ? `当前筛选：${releaseDisplayVersion(selected)}` : '选择一个版本后查看完整操作链'} />
      {!audits.length ? <EmptyState label="当前没有可展示的审计记录。" /> : (
        <div className="mt-4 divide-y divide-slate-100 border-y border-slate-100">
          {audits.map((audit) => (
            <div key={audit.id} className="grid gap-3 py-4 text-xs md:grid-cols-[180px_150px_minmax(0,1fr)_160px]">
              <div className="font-black text-slate-700">{auditActionLabel(audit.action)}</div>
              <div className="text-slate-500">{audit.actor_name || audit.actor_type}</div>
              <div className="min-w-0"><div className="font-medium text-slate-600">{audit.reason || '未填写原因'}</div><div className="mt-1 truncate font-mono text-[10px] text-slate-300">{audit.git_commit || audit.id}</div></div>
              <div className="text-right text-slate-400">{formatDate(audit.created_at)}</div>
            </div>
          ))}
        </div>
      )}
    </div>
  )
}

function InstallationView({ stats }: { stats: DesktopUpdateEventListResponse | null }) {
  const counts = stats?.counts || {}
  const metrics = [
    ['检测到更新', counts.update_detected || 0],
    ['开始下载', counts.download_started || 0],
    ['下载完成', counts.download_completed || 0],
    ['安装成功', counts.install_succeeded || 0],
    ['安装失败', counts.install_failed || 0],
  ]
  return (
    <div className="mt-5 min-h-0 flex-1 overflow-y-auto custom-scrollbar">
      <SectionTitle title="桌面更新成效" detail="安装标识只保存不可逆摘要，不记录用户文案、项目或设备明文" />
      <div className="mt-5 grid grid-cols-2 gap-x-8 gap-y-5 border-y border-slate-100 py-5 md:grid-cols-5">
        {metrics.map(([label, value]) => <Info key={String(label)} label={String(label)} value={Number(value).toLocaleString('zh-CN')} />)}
      </div>
      <div className="mt-5 flex items-center gap-3 rounded-2xl bg-slate-50 px-5 py-4">
        <CheckCircle2 size={20} className="text-emerald-500" />
        <div><div className="text-sm font-black text-slate-800">安装成功率 {stats?.installation_success_rate == null ? '-' : `${(stats.installation_success_rate * 100).toFixed(1)}%`}</div><div className="mt-1 text-xs font-medium text-slate-500">仅统计已明确上报“安装成功”或“安装失败”的尝试。</div></div>
      </div>
      <div className="mt-5 divide-y divide-slate-100 border-y border-slate-100">
        {(stats?.items || []).map((event) => (
          <div key={event.id} className="grid gap-2 py-3 text-xs md:grid-cols-[150px_150px_180px_minmax(0,1fr)]">
            <div className="font-black text-slate-700">{eventLabel(event.event)}</div>
            <div className="font-mono text-slate-500">{event.from_version || '-'} → {event.to_version || '-'}</div>
            <div className="text-slate-400">{formatDate(event.occurred_at)}</div>
            <div className="truncate text-slate-400">{event.error_summary || event.error_code || '正常'}</div>
          </div>
        ))}
      </div>
    </div>
  )
}

function SectionTitle({ title, detail }: { title: string; detail: string }) { return <div><h4 className="text-sm font-black text-slate-900">{title}</h4><p className="mt-1 text-xs font-medium leading-5 text-slate-400">{detail}</p></div> }
function Info({ label, value, mono = false }: { label: string; value: string; mono?: boolean }) { return <div className="min-w-0"><div className="text-[11px] font-bold text-slate-400">{label}</div><div className={`mt-1 truncate text-xs font-black text-slate-700 ${mono ? 'font-mono' : ''}`} title={value}>{value || '-'}</div></div> }
function StatusPill({ status, withdrawn = false }: { status: ProductRelease['status']; withdrawn?: boolean }) { const meta = withdrawn ? { label: '已撤回', className: 'bg-rose-50 text-rose-600' } : statusMeta[status]; return <span className={`shrink-0 rounded-full px-2.5 py-1 text-[10px] font-black ${meta.className}`}>{meta.label}</span> }
function LoadingState({ label }: { label: string }) { return <div className="flex min-h-[220px] items-center justify-center gap-2 text-xs font-bold text-slate-400"><Loader2 size={16} className="animate-spin text-violet-500" />{label}</div> }
function EmptyState({ label }: { label: string }) { return <div className="flex min-h-[220px] items-center justify-center text-center text-xs font-bold leading-6 text-slate-400">{label}</div> }

function TextField({ label, value, onChange, placeholder = '', type = 'text', disabled = false }: { label: string; value: string; onChange: (value: string) => void; placeholder?: string; type?: string; disabled?: boolean }) {
  return <label className="block"><span className="mb-2 block text-xs font-bold text-slate-600">{label}</span><input type={type} value={value} disabled={disabled} placeholder={placeholder} onChange={(event) => onChange(event.target.value)} className="h-10 w-full rounded-lg border border-slate-200 bg-white px-3 text-sm text-slate-800 outline-none transition placeholder:text-slate-300 focus:border-violet-500 focus:ring-2 focus:ring-violet-500/20 disabled:bg-slate-50 disabled:text-slate-400" /></label>
}
function TextArea({ label, value, onChange, placeholder = '', compact = false }: { label: string; value: string; onChange: (value: string) => void; placeholder?: string; compact?: boolean }) {
  return <label className="block"><span className="mb-2 block text-xs font-bold text-slate-600">{label}</span><textarea value={value} placeholder={placeholder} onChange={(event) => onChange(event.target.value)} className={`${compact ? 'min-h-[72px]' : 'min-h-[92px]'} w-full resize-y rounded-xl border border-slate-200 bg-white px-3 py-2.5 text-sm leading-6 text-slate-800 outline-none transition placeholder:text-slate-300 focus:border-violet-500 focus:ring-2 focus:ring-violet-500/20`} /></label>
}
function SelectField({ label, value, onChange, options, disabled = false }: { label: string; value: string; onChange: (value: string) => void; options: Array<[string, string]>; disabled?: boolean }) {
  return <label className="block"><span className="mb-2 block text-xs font-bold text-slate-600">{label}</span><select value={value} disabled={disabled} onChange={(event) => onChange(event.target.value)} className="h-10 w-full cursor-pointer appearance-none rounded-lg border border-slate-200 bg-white px-3 pr-9 text-sm text-slate-800 outline-none transition focus:border-violet-500 focus:ring-2 focus:ring-violet-500/20 disabled:bg-slate-50 disabled:text-slate-400" style={{ backgroundImage: "url(\"data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='14' height='14' viewBox='0 0 24 24' fill='none' stroke='%2364748b' stroke-width='2'%3E%3Cpath d='m6 9 6 6 6-6'/%3E%3C/svg%3E\")", backgroundRepeat: 'no-repeat', backgroundPosition: 'right 10px center' }}>{options.map(([optionValue, optionLabel]) => <option key={optionValue} value={optionValue}>{optionLabel}</option>)}</select></label>
}
function ActionButton({ label, icon, onClick, primary = false, danger = false, disabled = false }: { label: string; icon?: React.ReactNode; onClick: () => void; primary?: boolean; danger?: boolean; disabled?: boolean }) {
  const tone = primary ? 'border-violet-600 bg-violet-600 text-white hover:bg-violet-700' : danger ? 'border-rose-200 bg-white text-rose-600 hover:bg-rose-50' : 'border-slate-200 bg-white text-slate-600 hover:border-violet-200 hover:text-violet-700'
  return <button type="button" onClick={onClick} disabled={disabled} className={`inline-flex h-9 items-center gap-2 rounded-xl border px-3 text-xs font-bold transition disabled:cursor-not-allowed disabled:opacity-40 ${tone}`}>{icon}{label}</button>
}

const scopeOptions: Array<[string, string]> = [['all', '全部'], ['frontend', '网页'], ['backend', '服务端'], ['desktop', '桌面端'], ['performance', '性能'], ['security', '安全'], ['maintenance', '维护']]
function scopeLabel(scope: string) { return Object.fromEntries(scopeOptions)[scope] || scope }
function signatureLabel(value: string, platform: DesktopReleaseArtifact['platform'] = 'windows') {
  if (platform === 'macos' && value === 'unsigned') return '未签名（手动安装）'
  return ({ valid: '系统签名有效', unsigned: '未签名（Ed25519 更新校验）', invalid: '签名无效', unknown: '待校验' } as Record<string, string>)[value] || value
}
function shortHash(value: string | undefined) { const text = String(value || ''); return text.length > 16 ? `${text.slice(0, 8)}…${text.slice(-6)}` : text || '-' }
function formatDate(value: string) { if (!value) return '-'; const date = new Date(value); return Number.isNaN(date.getTime()) ? value : date.toLocaleString('zh-CN') }
function formatFileSize(value: number) { if (!value) return '-'; return `${(value / 1024 / 1024).toFixed(1)} MB` }
function toLocalInputValue(value: string) { if (!value) return ''; const date = new Date(value); if (Number.isNaN(date.getTime())) return ''; const local = new Date(date.getTime() - date.getTimezoneOffset() * 60_000); return local.toISOString().slice(0, 16) }
function fromLocalInputValue(value: string) { if (!value) return ''; const date = new Date(value); return Number.isNaN(date.getTime()) ? '' : date.toISOString() }
function eventLabel(value: string) { return ({ update_detected: '检测到更新', download_started: '开始下载', download_completed: '下载完成', install_succeeded: '安装成功', install_failed: '安装失败' } as Record<string, string>)[value] || value }
function auditActionLabel(value: string) { return ({ create_draft: '创建草稿', update_draft: '修改草稿', set_desktop_artifact: '登记桌面产物', remove_desktop_artifact: '移除桌面产物', validate_release: '发布前校验', publish_release: '正式发布', pause_release: '暂停灰度', resume_release: '恢复灰度', update_rollout: '调整策略', withdraw_release: '撤回历史记录', reopen_release: '退回草稿', delete_draft: '删除草稿', legacy_import: '迁移历史日志' } as Record<string, string>)[value] || value }
function actionSuccessText(value: NonNullable<ConfirmAction>['type']) { return ({ validate: '发布校验已完成', publish: '版本已正式发布', pause: '桌面更新灰度已暂停', resume: '桌面更新灰度已恢复', reopen: '版本已退回草稿', delete: '发布草稿已删除', 'remove-artifact': '桌面产物已移除' } as Record<string, string>)[value] }
function releaseNeedsDesktopTrustApproval(value: NonNullable<ConfirmAction>) {
  if (!['validate', 'publish'].includes(value.type)) return false
  const desktop = value.release.desktop_release
  return Boolean(value.release.contains_desktop_update && desktop?.unsigned_approval_required)
}
function confirmationDescription(value: NonNullable<ConfirmAction>) { const version = releaseDisplayVersion(value.release); if (value.type === 'publish') return `发布后，${version} 的版本号、更新内容和桌面产物将不可覆盖；后续调整灰度仍会单独留痕。`; if (value.type === 'validate') return `系统会核对 ${version} 的字段、真实文件摘要、更新元数据与签名状态。`; if (value.type === 'delete') return `只允许删除未发布草稿 ${version}，审计记录仍会永久保留。`; return `本次操作将作用于 ${version}，并写入不可修改的审计记录。` }

class ReleaseValidationTerminalError extends Error {}

async function waitForReleaseValidationTask(taskId: string, signal?: AbortSignal): Promise<ProductRelease> {
  const deadline = Date.now() + 5 * 60_000
  let lastConnectionError: unknown = null
  while (Date.now() < deadline) {
    if (signal?.aborted) throw new DOMException('发布校验跟踪已取消', 'AbortError')
    try {
      const task = await getTaskResult<ProductRelease>(taskId, { timeoutMs: 30_000, signal })
      const decision = decideReleaseValidationTask(task)
      if (decision.kind === 'completed') return decision.result
      if (decision.kind === 'failed') throw new ReleaseValidationTerminalError(decision.error)
      lastConnectionError = null
    } catch (error) {
      if (error instanceof ReleaseValidationTerminalError) throw error
      if (error instanceof ApiResponseError && error.status === 404) throw error
      if (signal?.aborted) throw error
      lastConnectionError = error
    }
    await new Promise((resolve) => window.setTimeout(resolve, 1000))
  }
  if (lastConnectionError instanceof Error) throw lastConnectionError
  throw new Error('发布产物校验仍在后台运行，请稍后刷新版本详情')
}
