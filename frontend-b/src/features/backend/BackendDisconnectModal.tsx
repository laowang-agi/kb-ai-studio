import { useEffect, useId, useRef } from 'react'
import { CircleCheck } from 'lucide-react'
import { useBackendHealth } from './BackendHealthContext'

export default function BackendDisconnectModal() {
  const {
    backendReady,
    checkingBackend,
    disconnectModalOpen,
    checkBackendHealth,
    closeDisconnectModal,
  } = useBackendHealth()
  const dialogRef = useRef<HTMLDivElement | null>(null)
  const retryButtonRef = useRef<HTMLButtonElement | null>(null)
  const titleId = useId()
  const descriptionId = useId()

  useEffect(() => {
    if (!disconnectModalOpen) return
    const previousFocus = document.activeElement instanceof HTMLElement
      ? document.activeElement
      : null
    const previousOverflow = document.body.style.overflow
    document.body.style.overflow = 'hidden'
    const frameId = window.requestAnimationFrame(() => dialogRef.current?.focus())
    const handleKeyDown = (event: KeyboardEvent) => {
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
    window.addEventListener('keydown', handleKeyDown)
    return () => {
      window.cancelAnimationFrame(frameId)
      window.removeEventListener('keydown', handleKeyDown)
      document.body.style.overflow = previousOverflow
      window.requestAnimationFrame(() => {
        if (previousFocus?.isConnected) previousFocus.focus()
      })
    }
  }, [disconnectModalOpen])

  if (!disconnectModalOpen) {
    return null
  }

  const recovered = backendReady === true
  const statusTone = recovered
      ? {
        iconClass: 'border-emerald-100 bg-emerald-50 text-emerald-500 shadow-[0_10px_28px_rgba(16,185,129,0.12)]',
        badgeClass: 'border-emerald-100 bg-emerald-50 text-emerald-600',
        dotClass: 'bg-emerald-500',
        title: '后端连接已恢复',
        badge: '已恢复',
        description: '连接已经恢复，系统正在同步页面和后台任务的最新状态。',
        mobileDescriptionLines: ['连接已经恢复，系统正在同步页面与后台任务的最新状态。'],
        result: '检测结果：服务连接正常',
      }
      : {
        iconClass: 'border-transparent bg-rose-100 text-rose-500',
        badgeClass: 'border-rose-100 bg-rose-50 text-rose-600',
        dotClass: 'bg-rose-500',
        title: '暂时无法连接服务',
        badge: '已断开',
        description: '网络或服务暂时不可用，当前无法读取或保存数据。已提交的后台任务不会因此自动取消。',
        mobileDescriptionLines: [
          '网络或服务器连接异常，暂时无法读取或保存数据。',
          '已提交的任务不会因页面断开而自动取消。',
        ],
        result: '检测结果：服务仍然不可用',
      }

  return (
    <div className="fixed inset-0 z-[120] flex items-center justify-center overflow-y-auto bg-slate-950/60 px-[15px] pb-[max(1rem,env(safe-area-inset-bottom))] pt-[max(1rem,env(safe-area-inset-top))] lg:bg-black/40 lg:px-4 lg:backdrop-blur-sm">
      <div
        ref={dialogRef}
        data-mobile-dialog="true"
        role="alertdialog"
        aria-modal="true"
        aria-labelledby={titleId}
        aria-describedby={descriptionId}
        tabIndex={-1}
        className="mobile-feedback-enter relative top-[10px] w-full max-w-[360px] overflow-hidden rounded-[14px] bg-white text-slate-900 shadow-[0_18px_50px_rgba(15,23,42,0.2)] outline-none lg:top-0 lg:max-w-[500px] lg:rounded-[2rem] lg:border lg:border-white/60 lg:bg-white/95 lg:shadow-[0_24px_80px_rgba(15,23,42,0.22)] lg:backdrop-blur-xl"
      >
        <div className="px-4 pb-2 pt-5 lg:px-7 lg:pb-5 lg:pt-7">
          <div className="flex flex-col items-center text-center lg:flex-row lg:items-start lg:gap-4 lg:text-left">
            <div className={`flex h-16 w-16 shrink-0 items-center justify-center rounded-full border lg:h-12 lg:w-12 lg:rounded-2xl ${statusTone.iconClass}`}>
              {recovered ? (
                <CircleCheck size={28} strokeWidth={2.2} aria-hidden="true" />
              ) : (
                <ServiceDisconnectedIcon />
              )}
            </div>
            <div className="mt-2.5 min-w-0 flex-1 lg:mt-0">
              <div className="flex flex-wrap items-center justify-center gap-2.5 lg:justify-start">
                <h3 id={titleId} className="text-[17px] font-bold leading-snug tracking-tight text-slate-900 lg:text-lg lg:font-extrabold">{statusTone.title}</h3>
                <span className={`hidden rounded-full border px-2.5 py-1 text-[11px] font-bold lg:inline-flex ${statusTone.badgeClass}`}>
                  {statusTone.badge}
                </span>
              </div>
              <p id={descriptionId} className="mt-2 text-[11px] leading-5 text-slate-500 lg:mt-2 lg:text-sm lg:leading-6">
                <span className="lg:hidden">
                  {statusTone.mobileDescriptionLines.map((line) => (
                    <span key={line} className="block">{line}</span>
                  ))}
                </span>
                <span className="hidden lg:inline">{statusTone.description}</span>
              </p>
            </div>
          </div>

          <div className="mt-2.5 flex items-center justify-center gap-2 text-[11px] font-medium leading-[18px] text-slate-500 lg:hidden" role="status" aria-live="polite">
            {recovered ? (
              <i className="fa-solid fa-circle-check text-emerald-500" aria-hidden="true"></i>
            ) : (
              <span className="h-4 w-4 shrink-0 animate-spin rounded-full border-2 border-violet-200 border-t-violet-600" aria-hidden="true"></span>
            )}
            <span>
              {checkingBackend ? '正在重新检测…' : recovered ? '连接已恢复' : '正在自动重连…'}
            </span>
          </div>

          <div className="mt-6 hidden rounded-2xl border border-slate-200 bg-slate-50/80 px-4 py-3 text-xs leading-6 text-slate-500 lg:block">
            <div className="flex items-center gap-2 font-bold text-slate-700">
              <span className={`inline-block h-2 w-2 rounded-full ${checkingBackend ? 'animate-pulse bg-amber-400' : statusTone.dotClass}`}></span>
              <span>{checkingBackend ? '正在重新检测后端状态...' : statusTone.result}</span>
            </div>
            <div className="mt-2">系统会持续自动重连；恢复后将重新同步当前页面和任务状态。</div>
          </div>
        </div>

        <div className="grid grid-cols-2 gap-3 bg-white px-[14px] pb-3 lg:flex lg:justify-end lg:border-t lg:border-slate-100 lg:px-7 lg:py-4">
          {recovered && (
            <button
              type="button"
              onClick={closeDisconnectModal}
              className="min-h-11 rounded-lg border border-slate-200 bg-white px-5 py-2.5 text-sm font-bold text-slate-600 transition hover:border-slate-300 hover:bg-slate-50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-violet-500 focus-visible:ring-offset-2 lg:rounded-xl lg:text-xs"
            >
              关闭
            </button>
          )}
            <button
              ref={retryButtonRef}
              type="button"
              onClick={() => void checkBackendHealth()}
              disabled={checkingBackend}
              className={`${recovered ? '' : 'col-span-2'} relative min-h-11 rounded-lg bg-transparent px-5 py-2.5 text-[13px] font-semibold text-white before:absolute before:inset-x-0 before:inset-y-1 before:rounded-md before:bg-gradient-to-r before:from-violet-600 before:to-violet-700 before:content-[''] hover:opacity-90 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-violet-500 focus-visible:ring-offset-2 disabled:cursor-not-allowed disabled:opacity-60 lg:rounded-xl lg:bg-gradient-to-br lg:to-indigo-600 lg:text-xs lg:before:hidden`}
            >
              <span className="relative">{checkingBackend ? '重新检测中...' : '重新检测'}</span>
            </button>
        </div>
      </div>
    </div>
  )
}

function ServiceDisconnectedIcon() {
  return (
    <svg
      viewBox="0 0 32 32"
      className="h-10 w-10"
      fill="none"
      aria-hidden="true"
    >
      <path
        d="M10 4v7m12-7v7M7 11h18v3h3M7 11v4a9 9 0 0 0 7.5 8.87V28h3v-4.13A9 9 0 0 0 25 15v-4"
        fill="currentColor"
        stroke="currentColor"
        strokeWidth="2.5"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
      <path d="M4.5 5 27 27.5" stroke="white" strokeWidth="5" strokeLinecap="round" />
      <path d="M4.5 5 27 27.5" stroke="currentColor" strokeWidth="3" strokeLinecap="round" />
    </svg>
  )
}

function getFocusableElements(container: HTMLElement) {
  return Array.from(
    container.querySelectorAll<HTMLElement>(
      'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])',
    ),
  ).filter((element) => element.getAttribute('aria-hidden') !== 'true' && element.getClientRects().length > 0)
}
