import { useEffect, useId, useRef, type ReactNode } from 'react'
import type { UploadProgressInfo } from '../../api/client'
import ModalPortal from './ModalPortal'

export type UploadProgressPhase = 'uploading' | 'processing'

export type UploadProgressView = {
  phase: UploadProgressPhase
  loaded: number
  total: number
  percent: number
  speedBytesPerSecond: number
  remainingMs: number | null
}

export const BROWSER_UPLOAD_ACTIVITY_EVENT = 'kb-ai-browser-upload-activity'
let activeBrowserUploadCount = 0

export function hasActiveBrowserUpload() {
  return activeBrowserUploadCount > 0
}

function updateBrowserUploadActivity(delta: 1 | -1) {
  activeBrowserUploadCount = Math.max(0, activeBrowserUploadCount + delta)
  window.dispatchEvent(new CustomEvent(BROWSER_UPLOAD_ACTIVITY_EVENT, {
    detail: { active: hasActiveBrowserUpload(), count: activeBrowserUploadCount },
  }))
}

export function createInitialUploadProgress(files: File[] | FileList): UploadProgressView {
  const list = Array.from(files)
  const total = list.reduce((sum, file) => sum + file.size, 0)
  return createInitialUploadProgressFromSize(total)
}

export function createInitialUploadProgressFromSize(total: number): UploadProgressView {
  return {
    phase: 'uploading',
    loaded: 0,
    total: Math.max(total, 0),
    percent: 0,
    speedBytesPerSecond: 0,
    remainingMs: null,
  }
}

export function toUploadProgressView(progress: UploadProgressInfo): UploadProgressView {
  return {
    phase: 'uploading',
    loaded: progress.loaded,
    total: progress.total,
    percent: progress.percent,
    speedBytesPerSecond: progress.bytesPerSecond,
    remainingMs: progress.remainingMs,
  }
}

export function toUploadProcessingProgress(
  current: UploadProgressView | null,
  files?: File[] | FileList,
): UploadProgressView {
  const fallback = files ? createInitialUploadProgress(files) : createInitialUploadProgressFromSize(0)
  const base = current ?? fallback
  return {
    ...base,
    phase: 'processing',
    loaded: base.total > 0 ? base.total : base.loaded,
    percent: 1,
    speedBytesPerSecond: 0,
    remainingMs: null,
  }
}

export function formatUploadBytes(value: number | null | undefined) {
  const bytes = Number(value || 0)
  if (bytes >= 1024 * 1024 * 1024) return `${(bytes / 1024 / 1024 / 1024).toFixed(2)} GB`
  if (bytes >= 1024 * 1024) return `${(bytes / 1024 / 1024).toFixed(1)} MB`
  if (bytes >= 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${bytes.toFixed(0)} B`
}

export function formatUploadSpeed(value: number | null | undefined) {
  const bytes = Number(value || 0)
  if (bytes >= 1024 * 1024) return `${(bytes / 1024 / 1024).toFixed(2)} MB/s`
  if (bytes >= 1024) return `${(bytes / 1024).toFixed(1)} KB/s`
  return `${bytes.toFixed(0)} B/s`
}

export function formatRemainingTime(value: number | null | undefined) {
  if (value == null || !Number.isFinite(value) || value <= 0) return '--'
  const seconds = Math.max(1, Math.round(value / 1000))
  const minutes = Math.floor(seconds / 60)
  const rest = seconds % 60
  if (minutes <= 0) return `${rest}s`
  if (minutes < 60) return `${minutes}m ${rest}s`
  const hours = Math.floor(minutes / 60)
  const minuteRest = minutes % 60
  return `${hours}h ${minuteRest}m`
}

export function formatCompactUploadBytes(value: number | null | undefined) {
  return formatUploadBytes(value).replace(/\.0 (?=[KMGT]B$)/, ' ')
}

export function formatMobileRemainingTime(value: number | null | undefined) {
  if (value == null || !Number.isFinite(value) || value <= 0) return '--'
  const seconds = Math.max(1, Math.round(value / 1000))
  const minutes = Math.floor(seconds / 60)
  const rest = seconds % 60
  if (minutes <= 0) return `${rest} 秒`
  if (minutes < 60) return `${minutes} 分 ${rest} 秒`
  const hours = Math.floor(minutes / 60)
  const minuteRest = minutes % 60
  return `${hours} 小时 ${minuteRest} 分`
}

export function UploadProgressCard({
  progress,
  title = '上传进度',
  processingLabel = '后端处理中',
  accent = 'purple',
  className = '',
}: {
  progress: UploadProgressView | null
  title?: string
  processingLabel?: string
  accent?: 'purple' | 'pink' | 'emerald'
  className?: string
}) {
  if (!progress) return null
  const isUploading = progress.phase === 'uploading'
  const percent = Math.round(Math.min(1, Math.max(0, progress.percent)) * 100)
  const barClass =
    accent === 'pink'
      ? 'from-pink-500 to-rose-500'
      : accent === 'emerald'
        ? 'from-emerald-500 to-teal-500'
        : 'from-violet-500 to-indigo-500'

  return (
    <div className={`rounded-2xl border border-slate-200 bg-white/90 p-4 shadow-[0_18px_42px_-34px_rgba(15,23,42,0.5)] ${className}`}>
      <div className="mb-2 flex items-center justify-between text-xs font-bold text-slate-500">
        <span>{isUploading ? title : processingLabel}</span>
        {isUploading ? (
          <span className="font-mono text-slate-700">{percent}%</span>
        ) : (
          <span className="text-slate-500">处理中</span>
        )}
      </div>
      <div
        className="relative h-2.5 overflow-hidden rounded-full bg-slate-100"
        role={isUploading ? 'progressbar' : 'status'}
        aria-label={isUploading ? `${title} ${percent}%` : `${processingLabel}，进度由服务器决定`}
        aria-valuemin={isUploading ? 0 : undefined}
        aria-valuemax={isUploading ? 100 : undefined}
        aria-valuenow={isUploading ? percent : undefined}
      >
        {isUploading ? (
          <div
            className={`h-full rounded-full bg-gradient-to-r ${barClass} transition-[width] duration-300 ease-out`}
            style={{ width: `${percent}%` }}
          />
        ) : (
          <div
            className={`absolute inset-y-0 left-0 w-2/5 animate-pulse rounded-full bg-gradient-to-r ${barClass}`}
            aria-hidden="true"
          />
        )}
      </div>
      <div className={`mt-4 grid gap-2 text-[11px] ${isUploading ? 'grid-cols-3' : 'grid-cols-2'}`}>
        <Metric
          label={isUploading ? '已上传' : '已传输文件'}
          value={
            isUploading
              ? `${formatUploadBytes(progress.loaded)} / ${formatUploadBytes(progress.total)}`
              : formatUploadBytes(progress.total || progress.loaded)
          }
        />
        {isUploading ? (
          <>
            <Metric label="当前速度" value={formatUploadSpeed(progress.speedBytesPerSecond)} />
            <Metric label="预计剩余" value={formatRemainingTime(progress.remainingMs)} />
          </>
        ) : (
          <Metric label="服务器状态" value="正在处理，暂无百分比" />
        )}
      </div>
    </div>
  )
}

export function UploadProgressModal({
  open,
  progress,
  title = '正在上传文件',
  description = '文件正在传输到服务器，请保持页面打开。',
  processingTitle = '上传完成，正在处理',
  processingDescription = '后端正在处理文件，请稍候',
  fileLabel = '上传文件',
  accent = 'purple',
  action,
}: {
  open: boolean
  progress: UploadProgressView | null
  title?: string
  description?: string
  processingTitle?: string
  processingDescription?: string
  fileLabel?: string
  accent?: 'purple' | 'pink' | 'emerald'
  action?: ReactNode
}) {
  const dialogRef = useRef<HTMLDivElement | null>(null)
  const overlayRef = useRef<HTMLDivElement | null>(null)
  const historyMarkerRef = useRef(`upload-${Math.random().toString(36).slice(2)}`)
  const historyCleanupTimerRef = useRef<number | null>(null)
  const titleId = useId()
  const descriptionId = useId()
  const modalOpen = open && Boolean(progress)
  const browserUploading = modalOpen && progress?.phase === 'uploading'

  useEffect(() => {
    if (!browserUploading) return
    updateBrowserUploadActivity(1)
    return () => updateBrowserUploadActivity(-1)
  }, [browserUploading])

  useEffect(() => {
    if (!modalOpen) return
    if (historyCleanupTimerRef.current != null) {
      window.clearTimeout(historyCleanupTimerRef.current)
      historyCleanupTimerRef.current = null
    }
    const previousFocus = document.activeElement instanceof HTMLElement
      ? document.activeElement
      : null
    const previousOverflow = document.body.style.overflow
    let previousInert: Array<readonly [HTMLElement, boolean]> = []
    let portalFrameId: number | null = null
    document.body.style.overflow = 'hidden'
    const applyModalIsolation = () => {
      // ModalPortal attaches after this component's first effect pass, so resolve
      // the portal node in the next frame before making the background inert.
      const modalRoot = overlayRef.current
      if (!modalRoot) {
        portalFrameId = window.requestAnimationFrame(applyModalIsolation)
        return
      }
      const inertTargets = modalRoot ? Array.from(document.body.children).filter(
        (element): element is HTMLElement => (
          element instanceof HTMLElement
          && element !== modalRoot
          && !element.contains(modalRoot)
        ),
      ) : []
      previousInert = inertTargets.map((element) => [element, element.inert] as const)
      inertTargets.forEach((element) => {
        element.inert = true
      })
      dialogRef.current?.focus()
    }
    const frameId = window.requestAnimationFrame(applyModalIsolation)
    const marker = historyMarkerRef.current
    const markerKey = '__kbUploadProgressModal'
    if (window.history.state?.[markerKey] !== marker) {
      window.history.pushState(
        { ...(window.history.state ?? {}), [markerKey]: marker },
        '',
        window.location.href,
      )
    }
    const restoreModalHistoryEntry = () => {
      window.history.pushState(
        { ...(window.history.state ?? {}), [markerKey]: marker },
        '',
        window.location.href,
      )
      window.requestAnimationFrame(() => dialogRef.current?.focus())
    }
    const handlePopState = () => restoreModalHistoryEntry()
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.preventDefault()
        dialogRef.current?.focus()
        return
      }
      if (event.key !== 'Tab') return
      const dialog = dialogRef.current
      if (!dialog) return
      const focusable = getFocusableElements(dialog)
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
    window.addEventListener('popstate', handlePopState)
    window.addEventListener('keydown', handleKeyDown)
    return () => {
      window.cancelAnimationFrame(frameId)
      if (portalFrameId != null) window.cancelAnimationFrame(portalFrameId)
      window.removeEventListener('popstate', handlePopState)
      window.removeEventListener('keydown', handleKeyDown)
      document.body.style.overflow = previousOverflow
      previousInert.forEach(([element, inert]) => {
        element.inert = inert
      })
      window.requestAnimationFrame(() => {
        if (previousFocus?.isConnected) previousFocus.focus()
      })
      historyCleanupTimerRef.current = window.setTimeout(() => {
        historyCleanupTimerRef.current = null
        if (window.history.state?.[markerKey] === marker) {
          window.history.back()
        }
      }, 0)
    }
  }, [modalOpen])

  if (!modalOpen || !progress) return null
  const isUploading = progress.phase === 'uploading'
  const spinnerClass =
    accent === 'pink'
      ? 'border-pink-100 border-t-pink-500'
      : accent === 'emerald'
        ? 'border-emerald-100 border-t-emerald-500'
        : 'border-violet-100 border-t-violet-500'
  const percent = Math.round(Math.min(1, Math.max(0, progress.percent)) * 100)
  const barClass =
    accent === 'pink'
      ? 'from-pink-500 to-rose-500'
      : accent === 'emerald'
        ? 'from-emerald-500 to-teal-500'
        : 'from-violet-500 to-violet-700'

  return (
    <ModalPortal>
      <div ref={overlayRef} className="fixed inset-0 z-[170] flex items-center justify-center overflow-y-auto bg-slate-950/[0.12] px-2.5 pb-[max(1rem,env(safe-area-inset-bottom))] pt-[max(1rem,env(safe-area-inset-top))] backdrop-blur-[1px] lg:bg-slate-950/35 lg:px-4 lg:pb-[max(1.5rem,env(safe-area-inset-bottom))] lg:pt-[max(1.5rem,env(safe-area-inset-top))] lg:backdrop-blur-sm">
        <div
          ref={dialogRef}
          role="alertdialog"
          aria-modal="true"
          aria-labelledby={titleId}
          aria-describedby={descriptionId}
          aria-busy="true"
          tabIndex={-1}
          className="mobile-feedback-enter relative top-6 w-full max-w-[370px] rounded-xl bg-white px-6 pb-[19px] pt-4 text-slate-900 shadow-[0_18px_50px_rgba(15,23,42,0.2)] outline-none lg:top-0 lg:max-w-[520px] lg:rounded-[28px] lg:border lg:border-white/80 lg:bg-white/95 lg:p-7 lg:shadow-[0_28px_90px_rgba(15,23,42,0.26)]"
        >
          <div className="text-center lg:flex lg:items-start lg:gap-4 lg:text-left">
            <div className={`mx-auto hidden h-12 w-12 shrink-0 rounded-full border-4 lg:mx-0 lg:mt-1 lg:block ${spinnerClass} animate-spin`} />
            <div className="min-w-0 flex-1">
              <h3 id={titleId} className="text-[16px] font-bold leading-5 text-slate-900 lg:text-xl lg:font-black lg:leading-snug">{isUploading ? title : processingTitle}</h3>
              <p id={descriptionId} className="mt-1 text-[12px] font-medium leading-[18px] text-slate-500 lg:text-sm">{isUploading ? description : processingDescription}</p>
            </div>
          </div>

          <div className="mt-[6px] lg:hidden">
            <div className="flex h-7 items-center gap-2 rounded-md bg-slate-100 px-3 text-[11px] font-medium text-slate-500">
              <i className="fa-solid fa-file shrink-0 text-[12px] text-slate-400" aria-hidden="true" />
              <span className="truncate">{fileLabel}</span>
            </div>
            {isUploading ? (
              <>
                <p className="mt-[9px] text-center text-[18px] font-bold tabular-nums text-violet-600">{percent}%</p>
                <div
                  className="mt-1 h-1 overflow-hidden rounded-full bg-slate-200"
                  role="progressbar"
                  aria-label={`${title} ${percent}%`}
                  aria-valuemin={0}
                  aria-valuemax={100}
                  aria-valuenow={percent}
                >
                  <div
                    className={`h-full rounded-full bg-gradient-to-r ${barClass}`}
                    style={{ width: `${percent}%` }}
                  />
                </div>
                <p className="mt-1.5 text-center text-[11px] font-medium text-slate-500">
                  已上传 {formatCompactUploadBytes(progress.loaded)} / {formatCompactUploadBytes(progress.total)}
                </p>
                <p className="mt-0.5 text-center text-[11px] font-medium text-slate-500">
                  {formatUploadSpeed(progress.speedBytesPerSecond)} · 预计剩余 {formatMobileRemainingTime(progress.remainingMs)}
                </p>
              </>
            ) : (
              <div className="mt-4">
                <div className="h-1 overflow-hidden rounded-full bg-violet-100" role="status" aria-label={`${processingTitle}，进度由服务器决定`}>
                  <div className={`mobile-session-progress h-full w-2/5 rounded-full bg-gradient-to-r ${barClass}`} />
                </div>
                <p className="mt-3 text-center text-[11px] font-medium text-slate-500">服务器正在处理，暂无可靠百分比</p>
              </div>
            )}
          </div>

          <UploadProgressCard progress={progress} accent={accent} className="mt-6 hidden lg:block" />
          {action ? <div className="mt-5 flex justify-center lg:justify-end">{action}</div> : null}
        </div>
      </div>
    </ModalPortal>
  )
}

function Metric({ label, value }: { label: string; value: string }) {
  return (
    <div className="min-w-0 rounded-xl bg-slate-50 px-3 py-2">
      <div className="mb-1 truncate text-slate-400">{label}</div>
      <div className="truncate font-mono font-bold text-slate-700">{value}</div>
    </div>
  )
}

function getFocusableElements(container: HTMLElement) {
  return Array.from(
    container.querySelectorAll<HTMLElement>(
      'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])',
    ),
  ).filter((element) => element.getAttribute('aria-hidden') !== 'true' && element.getClientRects().length > 0)
}
