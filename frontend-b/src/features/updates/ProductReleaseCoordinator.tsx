import { type KeyboardEvent, useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  AlertTriangle,
  CheckCircle2,
  Download,
  Loader2,
  RefreshCw,
  Rocket,
  X,
} from 'lucide-react'

import { API_BASE_URL } from '../../api/client'
import {
  getReleaseUpdatePolicy,
  recordDesktopUpdateEvent,
  type DesktopUpdateEventName,
  type ReleaseUpdatePolicyResponse,
} from '../../api/releases'
import {
  checkForDesktopUpdates,
  downloadDesktopUpdate,
  getDesktopCapabilities,
  getDesktopUpdateState,
  installDesktopUpdate,
  resolveDesktopReleaseTarget,
  subscribeDesktopUpdateState,
  type DesktopCapabilities,
  type DesktopUpdateState,
} from '../desktop/desktopBridge'
import ModalPortal from '../feedback/ModalPortal'
import { useToast } from '../feedback/ToastContext'
import {
  clearPendingDesktopInstall,
  getLoadedProductVersion,
  getOrCreateInstallationId,
  queryReleaseReloadGuard,
  readPostponedUpdateKey,
  readPendingDesktopInstall,
  savePendingDesktopInstall,
  postponeUpdateKey,
  setLoadedProductVersion,
  setLocalFeatureUpdateRequired,
} from './releaseUpdateState'
import { deriveProductReleaseViewState, shouldRequireLocalFeatureUpdate } from './releasePolicy'

const POLICY_POLL_MS = 5 * 60 * 1000
const POSTPONE_EXPIRY_POLL_MS = 60 * 1000
const EVENT_MARKER_PREFIX = 'kb_desktop_update_event'

function absoluteDownloadUrl(value: string) {
  try {
    return new URL(value, API_BASE_URL).toString()
  } catch {
    return ''
  }
}

function formatBytes(value: number) {
  if (!Number.isFinite(value) || value <= 0) return '0 B'
  const units = ['B', 'KB', 'MB', 'GB']
  const index = Math.min(Math.floor(Math.log(value) / Math.log(1024)), units.length - 1)
  return `${(value / 1024 ** index).toFixed(index > 1 ? 1 : 0)} ${units[index]}`
}

function eventMarker(event: DesktopUpdateEventName, version: string) {
  return `${EVENT_MARKER_PREFIX}:${event}:${version}`
}

function persistedRequiredPolicy(state: DesktopUpdateState | null): ReleaseUpdatePolicyResponse | null {
  const value = state?.policy
  if (!value?.required || !value.targetDesktopVersion) return null
  return {
    available: true,
    online_update_available: false,
    desktop_update_available: true,
    reason: value.reason || 'persisted_required_policy',
    configured_policy: value.configuredPolicy as ReleaseUpdatePolicyResponse['configured_policy'],
    effective_policy: 'required',
    required: true,
    force_due: value.forceDue,
    force_after: value.forceAfter,
    force_scope: value.forceScope as ReleaseUpdatePolicyResponse['force_scope'],
    min_supported_desktop_version: '',
    below_minimum: value.belowMinimum,
    staging_percentage: value.stagingPercentage,
    staging_eligible: value.stagingEligible,
    target_product_version: '',
    target_desktop_version: value.targetDesktopVersion,
    desktop_release: null,
    current_release: null,
  }
}

function hasEventMarker(event: DesktopUpdateEventName, version: string) {
  try {
    return localStorage.getItem(eventMarker(event, version)) === '1'
  } catch {
    return false
  }
}

function saveEventMarker(event: DesktopUpdateEventName, version: string) {
  try {
    localStorage.setItem(eventMarker(event, version), '1')
  } catch {
    // Update behavior must not depend on telemetry storage.
  }
}

export default function ProductReleaseCoordinator({
  onModalOpenChange,
}: {
  onModalOpenChange?: (open: boolean) => void
}) {
  const toast = useToast()
  const installationIdRef = useRef(getOrCreateInstallationId())
  const loadedProductVersionRef = useRef(getLoadedProductVersion())
  const autoDownloadVersionRef = useRef('')
  const dialogRef = useRef<HTMLElement | null>(null)
  const [capabilities, setCapabilities] = useState<DesktopCapabilities | null>(null)
  const [policy, setPolicy] = useState<ReleaseUpdatePolicyResponse | null>(null)
  const [desktopState, setDesktopState] = useState<DesktopUpdateState | null>(null)
  const [checking, setChecking] = useState(false)
  const [actionBusy, setActionBusy] = useState(false)
  const [installWatchVersion, setInstallWatchVersion] = useState('')
  const [postponedKey, setPostponedKey] = useState(readPostponedUpdateKey)

  const postpone = useCallback((key: string) => {
    setPostponedKey(postponeUpdateKey(key))
  }, [])

  const reportEvent = useCallback(async (
    event: DesktopUpdateEventName,
    toVersion: string,
    fromVersion = capabilities?.version || '',
    errorCode = '',
    errorSummary = '',
  ) => {
    if (!toVersion || hasEventMarker(event, toVersion)) return
    try {
      await recordDesktopUpdateEvent({
        installation_id: installationIdRef.current,
        from_version: fromVersion,
        to_version: toVersion,
        event,
        error_code: errorCode,
        error_summary: errorSummary,
        occurred_at: new Date().toISOString(),
      })
      saveEventMarker(event, toVersion)
    } catch {
      // Telemetry is deliberately best effort and never blocks updating.
    }
  }, [capabilities?.version])

  const refreshPolicy = useCallback(async () => {
    setChecking(true)
    try {
      const nextCapabilities = capabilities || await getDesktopCapabilities()
      if (!capabilities) setCapabilities(nextCapabilities)
      if (nextCapabilities.installationId) installationIdRef.current = nextCapabilities.installationId
      const releaseTarget = resolveDesktopReleaseTarget(nextCapabilities)
      const nextPolicy = await getReleaseUpdatePolicy({
        desktopVersion: nextCapabilities.available ? nextCapabilities.version || '' : '',
        productVersion: loadedProductVersionRef.current,
        installationId: installationIdRef.current,
        platform: releaseTarget.platform,
        architecture: releaseTarget.architecture,
      })

      if (!loadedProductVersionRef.current && nextPolicy.target_product_version) {
        loadedProductVersionRef.current = nextPolicy.target_product_version
        setLoadedProductVersion(nextPolicy.target_product_version)
      }
      setPolicy(nextPolicy)

      setLocalFeatureUpdateRequired(shouldRequireLocalFeatureUpdate(nextPolicy, nextCapabilities))

      if (nextCapabilities.available && nextPolicy.desktop_update_available) {
        void reportEvent('update_detected', nextPolicy.target_desktop_version, nextCapabilities.version || '')
      }
      if (nextCapabilities.autoUpdate) {
        // The native service owns the fail-closed persisted policy. Refresh it
        // even when the backend now says "no update" so a pause/rollback can
        // promptly clear an offline-restored block.
        void checkForDesktopUpdates()
      }
    } catch {
      // Update checks must not turn a temporary network issue into an app outage.
    } finally {
      setChecking(false)
    }
  }, [capabilities, reportEvent])

  useEffect(() => {
    let cancelled = false
    getDesktopCapabilities().then((next) => {
      if (cancelled) return
      setCapabilities(next)
      if (next.installationId) installationIdRef.current = next.installationId
      if (next.autoUpdate) {
        void getDesktopUpdateState().then((state) => {
          if (!cancelled && state) {
            setDesktopState(state)
            setPolicy((current) => current || persistedRequiredPolicy(state))
          }
        })
      }

      const pending = readPendingDesktopInstall()
      if (pending && next.version === pending.toVersion) {
        void reportEvent('install_succeeded', pending.toVersion, pending.fromVersion)
        clearPendingDesktopInstall()
      }
    }).catch(() => {
      if (!cancelled) setCapabilities({ available: false, autoPublish: false, publishAccountLogin: false })
    })
    return () => {
      cancelled = true
    }
  }, [reportEvent])

  useEffect(() => subscribeDesktopUpdateState(setDesktopState), [])

  useEffect(() => {
    const refreshPostponement = () => setPostponedKey(readPostponedUpdateKey())
    const intervalId = window.setInterval(refreshPostponement, POSTPONE_EXPIRY_POLL_MS)
    const onVisible = () => {
      if (document.visibilityState === 'visible') refreshPostponement()
    }
    document.addEventListener('visibilitychange', onVisible)
    return () => {
      window.clearInterval(intervalId)
      document.removeEventListener('visibilitychange', onVisible)
    }
  }, [])

  useEffect(() => {
    void refreshPolicy()
    const initialDelay = 20_000 + Math.floor(Math.random() * 70_000)
    let intervalId = 0
    const startId = window.setTimeout(() => {
      void refreshPolicy()
      intervalId = window.setInterval(() => void refreshPolicy(), POLICY_POLL_MS)
    }, initialDelay)
    const onVisible = () => {
      if (document.visibilityState === 'visible') void refreshPolicy()
    }
    document.addEventListener('visibilitychange', onVisible)
    return () => {
      window.clearTimeout(startId)
      if (intervalId) window.clearInterval(intervalId)
      document.removeEventListener('visibilitychange', onVisible)
    }
  }, [refreshPolicy])

  useEffect(() => {
    if (!policy?.desktop_update_available || !capabilities?.autoUpdate) return
    const target = policy.target_desktop_version
    if (!target || desktopState?.status !== 'available') return
    if (!['recommended', 'required'].includes(policy.effective_policy)) return
    if (autoDownloadVersionRef.current === target) return
    autoDownloadVersionRef.current = target
    void reportEvent('download_started', target)
    void downloadDesktopUpdate().then((result) => {
      if (!result.success) {
        autoDownloadVersionRef.current = ''
        toast.showError(result.message || '桌面更新下载失败，可以稍后重试')
      }
    })
  }, [capabilities?.autoUpdate, desktopState?.status, policy, reportEvent, toast])

  useEffect(() => {
    if (desktopState?.status !== 'downloaded') return
    const target = desktopState.downloadedVersion || policy?.target_desktop_version || ''
    if (target) void reportEvent('download_completed', target)
  }, [desktopState?.downloadedVersion, desktopState?.status, policy?.target_desktop_version, reportEvent])

  useEffect(() => {
    if (!installWatchVersion || desktopState?.status === 'installing') return
    if (!['downloaded', 'error'].includes(desktopState?.status || '')) return
    if (desktopState?.status === 'downloaded' && !desktopState.error) return

    const message = desktopState?.error || '更新安装程序未能启动，请稍后重试。'
    clearPendingDesktopInstall()
    setInstallWatchVersion('')
    setActionBusy(false)
    void reportEvent(
      'install_failed',
      installWatchVersion,
      capabilities?.version || '',
      'UPDATE_INSTALL_ASYNC_FAILED',
      message,
    )
    toast.showError(message)
  }, [capabilities?.version, desktopState?.error, desktopState?.status, installWatchVersion, reportEvent, toast])

  const {
    hasDesktopUpdate,
    hasOnlineUpdate,
    targetVersion,
    required,
    mustBlockClient,
    open,
    canUseNativeUpdater,
    postponeKey,
  } = deriveProductReleaseViewState(policy, capabilities, desktopState, postponedKey)
  const directInstallerUrl = absoluteDownloadUrl(policy?.desktop_release?.installer_url || '')

  useEffect(() => {
    onModalOpenChange?.(open)
    return () => onModalOpenChange?.(false)
  }, [onModalOpenChange, open])

  useEffect(() => {
    if (!open) return
    const dialog = dialogRef.current
    if (!dialog) return
    const previousFocus = document.activeElement instanceof HTMLElement ? document.activeElement : null
    const frame = window.requestAnimationFrame(() => {
      const first = getUpdateDialogFocusableElements(dialog)[0]
      ;(first || dialog).focus()
    })
    return () => {
      window.cancelAnimationFrame(frame)
      window.requestAnimationFrame(() => {
        if (previousFocus?.isConnected) previousFocus.focus()
      })
    }
  }, [open])

  const handleDialogKeyDown = (event: KeyboardEvent<HTMLElement>) => {
    if (event.key === 'Escape') {
      event.preventDefault()
      if (!mustBlockClient) postpone(postponeKey)
      return
    }
    if (event.key !== 'Tab') return
    const dialog = dialogRef.current
    if (!dialog) return
    const focusable = getUpdateDialogFocusableElements(dialog)
    if (!focusable.length) {
      event.preventDefault()
      dialog.focus()
      return
    }
    const first = focusable[0]
    const last = focusable[focusable.length - 1]
    if (event.shiftKey && document.activeElement === first) {
      event.preventDefault()
      last.focus()
    } else if (!event.shiftKey && document.activeElement === last) {
      event.preventDefault()
      first.focus()
    }
  }

  const refreshOnline = () => {
    const guard = queryReleaseReloadGuard()
    if (!guard.allowed) {
      toast.showInfo(guard.reasons[0] || '当前有未保存内容或正在运行的操作，请完成后再刷新')
      return
    }
    if (policy?.target_product_version) setLoadedProductVersion(policy.target_product_version)
    window.location.reload()
  }

  const startDownload = async () => {
    if (!policy?.target_desktop_version) return
    setActionBusy(true)
    void reportEvent('download_started', policy.target_desktop_version)
    try {
      const checkResult = desktopState?.status === 'available'
        ? { success: true }
        : await checkForDesktopUpdates()
      if (!checkResult.success) throw new Error(checkResult.message || '暂时无法检查桌面更新')
      const result = await downloadDesktopUpdate()
      if (!result.success) throw new Error(result.message || '桌面更新下载失败')
    } catch (error) {
      toast.showError(error instanceof Error ? error.message : '桌面更新下载失败')
    } finally {
      setActionBusy(false)
    }
  }

  const installUpdate = async () => {
    if (!policy?.target_desktop_version) return
    setActionBusy(true)
    savePendingDesktopInstall({
      fromVersion: capabilities?.version || '',
      toVersion: policy.target_desktop_version,
      startedAt: new Date().toISOString(),
    })
    try {
      const result = await installDesktopUpdate()
      if (!result.success) {
        clearPendingDesktopInstall()
        if (result.code === 'DESKTOP_BUSY') {
          throw new Error('当前正在扫码授权或自动发布，任务结束后再安装更新')
        }
        void reportEvent(
          'install_failed',
          policy.target_desktop_version,
          capabilities?.version || '',
          result.code || 'UPDATE_INSTALL_FAILED',
          result.message || '',
        )
        throw new Error(result.message || '更新安装程序未能启动')
      }
      // electron-updater starts NSIS asynchronously. Keep watching the native
      // state so a delayed spawn error releases the UI lock and pending marker.
      setInstallWatchVersion(policy.target_desktop_version)
    } catch (error) {
      setInstallWatchVersion('')
      toast.showError(error instanceof Error ? error.message : '更新安装程序未能启动')
      setActionBusy(false)
    }
  }

  const downloadDirectInstaller = () => {
    if (!directInstallerUrl || !policy?.target_desktop_version) {
      toast.showError('最新版安装包地址暂不可用，请稍后重试')
      return
    }
    void reportEvent('download_started', policy.target_desktop_version)
    const anchor = document.createElement('a')
    anchor.href = directInstallerUrl
    anchor.download = ''
    anchor.rel = 'noopener'
    document.body.appendChild(anchor)
    anchor.click()
    anchor.remove()
  }

  const summary = useMemo(() => {
    const release = policy?.current_release
    if (release?.summary) return release.summary
    if (hasDesktopUpdate) return '桌面端有新版本可用，更新不会影响线上项目和已完成作品。'
    return '线上功能已经更新，安全刷新后即可使用。'
  }, [hasDesktopUpdate, policy?.current_release])

  if (!open || !policy) return null

  const downloading = desktopState?.status === 'downloading'
  const downloaded = desktopState?.status === 'downloaded'
  const installing = desktopState?.status === 'installing'
  const progress = desktopState?.progress
  const releaseEntries = (policy.current_release?.entries || []).slice(0, 4)

  return (
    <ModalPortal>
      <div className="fixed inset-0 z-[10060] flex items-center justify-center bg-slate-950/45 px-4 py-6 backdrop-blur-sm">
        <section
          ref={dialogRef}
          role="dialog"
          aria-modal="true"
          aria-labelledby="product-update-title"
          tabIndex={-1}
          onKeyDown={handleDialogKeyDown}
          className="w-full max-w-[620px] overflow-hidden rounded-[2rem] border border-white/60 bg-white shadow-[0_32px_90px_rgba(15,23,42,0.32)]"
        >
          <header className="flex items-start gap-4 border-b border-slate-100 px-7 py-6">
            <div className="flex h-12 w-12 shrink-0 items-center justify-center rounded-2xl bg-violet-600 text-white shadow-lg shadow-violet-200">
              {required ? <AlertTriangle size={22} /> : <Rocket size={22} />}
            </div>
            <div className="min-w-0 flex-1">
              <div className="flex flex-wrap items-center gap-2">
                <h2 id="product-update-title" className="text-xl font-black tracking-tight text-slate-950">
                  {mustBlockClient
                    ? '需要更新后继续使用'
                    : required
                      ? '部分本地功能需要更新'
                      : hasDesktopUpdate
                        ? '桌面端有新版本'
                        : '线上版本已更新'}
                </h2>
                <span className="rounded-full bg-violet-50 px-2.5 py-1 text-[11px] font-black text-violet-700">
                  {targetVersion}
                </span>
              </div>
              <p className="mt-2 text-sm font-medium leading-6 text-slate-500">{summary}</p>
            </div>
            {!mustBlockClient ? (
              <button
                type="button"
                onClick={() => postpone(postponeKey)}
                className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl text-slate-400 transition hover:bg-slate-100 hover:text-slate-700"
                aria-label="稍后处理更新"
              >
                <X size={18} />
              </button>
            ) : null}
          </header>

          <div className="px-7 py-6">
            {releaseEntries.length ? (
              <div className="space-y-3 border-b border-slate-100 pb-5">
                {releaseEntries.map((entry, index) => (
                  <div key={`${entry.title}-${index}`} className="flex items-start gap-3 text-sm">
                    <CheckCircle2 size={16} className="mt-0.5 shrink-0 text-emerald-500" />
                    <div className="min-w-0">
                      <div className="font-bold text-slate-800">{entry.title}</div>
                      {entry.detail ? <div className="mt-1 line-clamp-2 text-xs leading-5 text-slate-500">{entry.detail}</div> : null}
                    </div>
                  </div>
                ))}
              </div>
            ) : null}

            {hasDesktopUpdate && canUseNativeUpdater ? (
              <div className="mt-5">
                <div className="flex items-center justify-between text-xs font-bold text-slate-500">
                  <span>{installing ? '正在启动安装程序' : downloaded ? '安装包已准备好' : downloading ? '正在后台下载' : checking ? '正在检查更新' : '等待下载'}</span>
                  {downloading && progress ? <span>{Math.max(0, Math.min(100, progress.percent)).toFixed(0)}%</span> : null}
                </div>
                <div className="mt-2 h-2 overflow-hidden rounded-full bg-slate-100">
                  <div
                    className={`h-full rounded-full bg-violet-600 transition-all ${checking && !progress ? 'w-1/3 animate-pulse' : ''}`}
                    style={progress ? { width: `${Math.max(0, Math.min(100, progress.percent))}%` } : undefined}
                  />
                </div>
                {downloading && progress ? (
                  <div className="mt-2 flex justify-between text-[11px] font-medium text-slate-400">
                    <span>{formatBytes(progress.transferred)} / {formatBytes(progress.total)}</span>
                    <span>{formatBytes(progress.bytesPerSecond)}/s</span>
                  </div>
                ) : null}
                {desktopState?.installDeferredReason ? (
                  <p className="mt-3 rounded-xl bg-amber-50 px-3 py-2 text-xs font-bold leading-5 text-amber-700">
                    {desktopState.installDeferredReason}
                  </p>
                ) : null}
              </div>
            ) : null}

            {hasDesktopUpdate && !canUseNativeUpdater ? (
              <p className="mt-5 rounded-2xl bg-amber-50 px-4 py-3 text-xs font-bold leading-6 text-amber-700">
                当前桌面版本还不支持应用内更新。下载最新版安装包后直接覆盖原安装路径即可，项目数据不会被删除。
              </p>
            ) : null}
          </div>

          <footer className="flex flex-wrap items-center justify-end gap-2 border-t border-slate-100 bg-slate-50/70 px-7 py-5">
            {!mustBlockClient ? (
              <button
                type="button"
                onClick={() => postpone(postponeKey)}
                className="h-10 rounded-xl border border-slate-200 bg-white px-4 text-xs font-bold text-slate-600 transition hover:border-slate-300 hover:bg-slate-50"
              >
                稍后提醒
              </button>
            ) : null}
            {hasOnlineUpdate && !mustBlockClient ? (
              <button
                type="button"
                onClick={refreshOnline}
                className="inline-flex h-10 items-center gap-2 rounded-xl border border-violet-200 bg-white px-4 text-xs font-bold text-violet-700 transition hover:bg-violet-50"
              >
                <RefreshCw size={15} />
                刷新线上功能
              </button>
            ) : null}
            {hasDesktopUpdate && !canUseNativeUpdater ? (
              <button
                type="button"
                onClick={downloadDirectInstaller}
                className="inline-flex h-10 items-center gap-2 rounded-xl bg-violet-600 px-5 text-xs font-black text-white shadow-lg shadow-violet-200 transition hover:bg-violet-700"
              >
                <Download size={15} />
                下载最新版
              </button>
            ) : null}
            {hasDesktopUpdate && canUseNativeUpdater && !downloaded && !downloading && !installing ? (
              <button
                type="button"
                disabled={actionBusy || checking}
                onClick={() => void startDownload()}
                className="inline-flex h-10 items-center gap-2 rounded-xl bg-violet-600 px-5 text-xs font-black text-white shadow-lg shadow-violet-200 transition hover:bg-violet-700 disabled:cursor-not-allowed disabled:opacity-50"
              >
                {actionBusy || checking ? <Loader2 size={15} className="animate-spin" /> : <Download size={15} />}
                下载更新
              </button>
            ) : null}
            {hasDesktopUpdate && canUseNativeUpdater && downloaded ? (
              <button
                type="button"
                disabled={actionBusy}
                onClick={() => void installUpdate()}
                className="inline-flex h-10 items-center gap-2 rounded-xl bg-violet-600 px-5 text-xs font-black text-white shadow-lg shadow-violet-200 transition hover:bg-violet-700 disabled:cursor-not-allowed disabled:opacity-50"
              >
                {actionBusy ? <Loader2 size={15} className="animate-spin" /> : <RefreshCw size={15} />}
                重启并更新
              </button>
            ) : null}
          </footer>
        </section>
      </div>
    </ModalPortal>
  )
}

function getUpdateDialogFocusableElements(container: HTMLElement) {
  const selector = [
    'a[href]',
    'button:not([disabled])',
    'input:not([disabled])',
    'select:not([disabled])',
    'textarea:not([disabled])',
    '[tabindex]:not([tabindex="-1"])',
  ].join(',')
  return Array.from(container.querySelectorAll<HTMLElement>(selector)).filter((element) => {
    return element.getAttribute('aria-hidden') !== 'true' && element.getClientRects().length > 0
  })
}
