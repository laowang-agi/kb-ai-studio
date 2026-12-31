import { useEffect, useId, useRef, useState, type ReactNode } from 'react'
import { AlertTriangle, CircleAlert, Loader2, PencilLine } from 'lucide-react'
import ModalPortal from './ModalPortal'

export type ConfirmDialogBTone = 'primary' | 'danger'

export type ConfirmDialogBProps = {
  open: boolean
  title: string
  description?: ReactNode
  confirmLabel?: string
  busyLabel?: string
  busy?: boolean
  confirmDisabled?: boolean
  cancelLabel?: string
  secondaryAction?: {
    label: ReactNode
    onClick: () => void
  }
  tone?: ConfirmDialogBTone
  presentation?: 'standard' | 'unsaved'
  zIndexClassName?: string
  onConfirm: () => void | Promise<void>
  onCancel: () => void
}

export default function ConfirmDialogB({
  open,
  title,
  description,
  confirmLabel = '确认',
  busyLabel,
  busy: controlledBusy = false,
  confirmDisabled = false,
  cancelLabel = '取消',
  secondaryAction,
  tone = 'primary',
  presentation = 'standard',
  zIndexClassName = 'z-[120]',
  onConfirm,
  onCancel,
}: ConfirmDialogBProps) {
  const [internalBusy, setInternalBusy] = useState(false)
  const dialogRef = useRef<HTMLDivElement | null>(null)
  const overlayRef = useRef<HTMLDivElement | null>(null)
  const cancelButtonRef = useRef<HTMLButtonElement | null>(null)
  const historyMarkerRef = useRef(`confirm-${Math.random().toString(36).slice(2)}`)
  const historyCleanupTimerRef = useRef<number | null>(null)
  const busyRef = useRef(false)
  const onCancelRef = useRef(onCancel)
  const titleId = useId()
  const descriptionId = useId()
  const busy = controlledBusy || internalBusy
  busyRef.current = busy
  onCancelRef.current = onCancel

  useEffect(() => {
    if (!open) {
      setInternalBusy(false)
    }
  }, [open])

  useEffect(() => {
    if (!open) return
    const previousFocus = document.activeElement instanceof HTMLElement
      ? document.activeElement
      : null
    const previousOverflow = document.body.style.overflow
    let previousInert: Array<readonly [HTMLElement, boolean]> = []
    let portalFrameId: number | null = null
    document.body.style.overflow = 'hidden'
    const applyModalIsolation = () => {
      // ModalPortal is mounted by its own effect. Resolve it here so the app
      // behind the dialog is reliably removed from keyboard/touch navigation.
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
      cancelButtonRef.current?.focus()
    }
    const frameId = window.requestAnimationFrame(applyModalIsolation)
    return () => {
      window.cancelAnimationFrame(frameId)
      if (portalFrameId != null) window.cancelAnimationFrame(portalFrameId)
      document.body.style.overflow = previousOverflow
      previousInert.forEach(([element, inert]) => {
        element.inert = inert
      })
      window.requestAnimationFrame(() => {
        if (previousFocus?.isConnected) previousFocus.focus()
      })
    }
  }, [open])

  useEffect(() => {
    if (!open) return
    if (historyCleanupTimerRef.current != null) {
      window.clearTimeout(historyCleanupTimerRef.current)
      historyCleanupTimerRef.current = null
    }
    const marker = historyMarkerRef.current
    const markerKey = '__kbConfirmDialog'
    const markerState = { ...(window.history.state ?? {}), [markerKey]: marker }
    if (window.history.state?.[markerKey] !== marker) {
      window.history.pushState(markerState, '', window.location.href)
    }
    const handlePopState = () => {
      if (busyRef.current) {
        window.history.pushState(
          { ...(window.history.state ?? {}), [markerKey]: marker },
          '',
          window.location.href,
        )
        window.requestAnimationFrame(() => dialogRef.current?.focus())
        return
      }
      onCancelRef.current()
    }
    window.addEventListener('popstate', handlePopState)
    return () => {
      window.removeEventListener('popstate', handlePopState)
      historyCleanupTimerRef.current = window.setTimeout(() => {
        historyCleanupTimerRef.current = null
        if (window.history.state?.[markerKey] === marker) {
          window.history.back()
        }
      }, 0)
    }
  }, [open])

  useEffect(() => {
    if (!open) return
    const handleKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape' && !busy) {
        event.preventDefault()
        onCancel()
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
    window.addEventListener('keydown', handleKey)
    return () => {
      window.removeEventListener('keydown', handleKey)
    }
  }, [open, busy, onCancel])

  if (!open) return null

  const handleConfirm = async () => {
    if (busy || confirmDisabled) return
    setInternalBusy(true)
    try {
      await onConfirm()
    } finally {
      setInternalBusy(false)
    }
  }

  const isDanger = tone === 'danger'
  const isUnsaved = presentation === 'unsaved'
  const mobileButtonSizeClasses = isUnsaved
    ? "relative min-h-9 after:absolute after:-inset-y-1 after:inset-x-0 after:content-[''] lg:after:hidden"
    : "relative min-h-8 after:absolute after:-inset-y-1.5 after:inset-x-0 after:content-[''] lg:after:hidden"
  const confirmClasses = isDanger
    ? 'bg-gradient-to-r from-rose-500 to-red-500 text-white lg:bg-gradient-to-br lg:shadow-[0_8px_20px_rgba(244,63,94,0.22)] lg:hover:opacity-90'
    : 'bg-gradient-to-r from-violet-500 to-violet-700 text-white lg:bg-gradient-to-br lg:to-indigo-600 lg:shadow-[0_8px_20px_rgba(124,58,237,0.22)] lg:hover:opacity-90'
  const iconWrapper = isDanger
    ? 'border-rose-100 bg-rose-50 text-rose-500 lg:shadow-[0_10px_28px_rgba(244,63,94,0.12)]'
    : 'border-violet-100 bg-violet-50 text-violet-600 lg:text-violet-500 lg:shadow-[0_10px_28px_rgba(124,58,237,0.12)]'

  return (
    <ModalPortal>
      <div
        ref={overlayRef}
        className={`fixed inset-0 flex items-center justify-center bg-slate-950/60 px-4 pb-[max(1rem,env(safe-area-inset-bottom))] pt-[max(1rem,env(safe-area-inset-top))] lg:bg-black/40 lg:backdrop-blur-sm ${zIndexClassName}`}
        onClick={() => {
          if (!busy) onCancel()
        }}
      >
        <div
          ref={dialogRef}
          role="alertdialog"
          aria-modal="true"
          aria-labelledby={titleId}
          aria-describedby={description ? descriptionId : undefined}
          aria-busy={busy}
          tabIndex={-1}
          className={`relative w-full overflow-hidden bg-white text-slate-900 shadow-[0_18px_50px_rgba(15,23,42,0.18)] ${
            isUnsaved
              ? 'top-[7px] min-h-[265px] max-w-[247px] rounded-[12px]'
              : '-top-1 max-w-[278px] rounded-[12px] lg:top-0 lg:max-w-[460px] lg:rounded-[2rem] lg:border lg:border-white/50 lg:bg-white/95 lg:shadow-2xl lg:backdrop-blur-xl'
          }`}
          onClick={(event) => event.stopPropagation()}
        >
          <div className={`px-5 text-center ${
            isUnsaved ? 'pb-4 pt-6' : 'pb-[19px] pt-5 lg:flex lg:items-start lg:gap-4 lg:px-7 lg:pb-4 lg:pt-7 lg:text-left'
          }`}>
            {isUnsaved ? (
              <div className="relative mx-auto flex h-12 w-12 scale-[1.08] items-center justify-center rounded-full border border-amber-100 bg-amber-50 text-slate-800">
                <PencilLine size={23} strokeWidth={2.2} aria-hidden="true" />
                <span className="absolute -bottom-0.5 -right-0.5 flex h-4 w-4 items-center justify-center rounded-full border-2 border-white bg-amber-500 text-[10px] font-bold text-white">
                  !
                </span>
              </div>
            ) : (
              <div className={`mx-auto flex h-10 w-10 shrink-0 items-center justify-center rounded-full border max-[1023px]:border-transparent max-[1023px]:bg-transparent max-[1023px]:shadow-none lg:mx-0 lg:h-12 lg:w-12 lg:rounded-2xl ${iconWrapper}`}>
                <CircleAlert size={27} className="-translate-y-[7px] lg:hidden" aria-hidden="true" />
                <AlertTriangle size={22} className="hidden lg:block" aria-hidden="true" />
              </div>
            )}
            <div className={isUnsaved ? 'mt-4' : 'mt-0 min-w-0 flex-1 lg:mt-0'}>
              <h3
                id={titleId}
                className={`${
                  isUnsaved
                    ? 'text-[14px] leading-5 tracking-normal'
                    : 'text-[14px] leading-snug tracking-tight lg:text-lg lg:font-extrabold'
                } font-semibold text-slate-900`}
              >
                {isDanger && !isUnsaved ? title.replace(/[？?]$/, '') : title}
              </h3>
              {description && (
                <div
                  id={descriptionId}
                  className={`${isUnsaved ? 'mx-auto mt-[7px] max-w-[190px] text-[10.5px] leading-4' : 'mt-0.5 text-[11px] leading-4 lg:mt-2 lg:text-sm lg:leading-6'} text-slate-500`}
                >
                  {description}
                </div>
              )}
            </div>
          </div>
          <div className={`px-5 pb-5 ${
            isUnsaved
              ? 'flex flex-col gap-2'
              : 'grid grid-cols-2 gap-3 lg:flex lg:justify-end lg:px-7 lg:pb-7 lg:pt-3'
          }`}>
            <button
              ref={cancelButtonRef}
              type="button"
              onClick={() => {
                if (!busy) onCancel()
              }}
              disabled={busy}
              className={`${isUnsaved ? 'order-1 border-transparent bg-gradient-to-r from-violet-500 to-violet-700 text-white focus-visible:ring-violet-500' : isDanger ? 'border-rose-400 bg-white text-rose-500 focus-visible:ring-rose-400 lg:border-slate-200 lg:text-slate-600 lg:focus-visible:ring-slate-400' : 'border-slate-300 bg-white text-slate-600 focus-visible:ring-violet-500 lg:border-slate-200'} ${mobileButtonSizeClasses} flex items-center justify-center rounded-lg border px-4 ${isUnsaved ? 'text-[11.5px]' : 'text-[13px]'} font-semibold transition focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-offset-2 disabled:cursor-not-allowed disabled:opacity-50 lg:h-auto lg:min-h-0 lg:rounded-xl lg:px-5 lg:py-2.5 lg:text-xs lg:font-bold lg:hover:border-slate-300 lg:hover:bg-slate-50`}
            >
              {cancelLabel}
            </button>
            {secondaryAction && !isUnsaved ? (
              <button
                type="button"
                onClick={() => {
                  if (!busy) secondaryAction.onClick()
                }}
                disabled={busy}
                className={`${mobileButtonSizeClasses} col-span-2 order-first flex items-center justify-center gap-1.5 rounded-lg border border-violet-200 bg-violet-50 px-4 text-[13px] font-semibold text-violet-700 transition hover:border-violet-300 hover:bg-violet-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-violet-500 focus-visible:ring-offset-2 disabled:cursor-not-allowed disabled:opacity-50 lg:order-none lg:col-span-1 lg:h-auto lg:min-h-0 lg:rounded-xl lg:px-4 lg:py-2.5 lg:text-xs lg:font-bold`}
              >
                {secondaryAction.label}
              </button>
            ) : null}
            <button
              type="button"
              onClick={handleConfirm}
              disabled={busy || confirmDisabled}
              className={`${mobileButtonSizeClasses} flex items-center justify-center rounded-lg px-4 ${isUnsaved ? 'text-[11.5px]' : 'text-[13px]'} font-semibold transition focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-offset-2 disabled:cursor-not-allowed disabled:opacity-50 lg:h-auto lg:min-h-0 lg:rounded-xl lg:px-5 lg:py-2.5 lg:text-xs lg:font-bold ${
                isUnsaved ? 'order-2 border border-violet-600 bg-white text-violet-600 focus-visible:ring-violet-500' : `${confirmClasses} ${isDanger ? 'focus-visible:ring-rose-500' : 'focus-visible:ring-violet-500'}`
              }`}
            >
              {busy && <Loader2 size={16} className="animate-spin mr-2" />}
              {busy ? busyLabel ?? confirmLabel : confirmLabel}
            </button>
          </div>
        </div>
      </div>
    </ModalPortal>
  )
}

function getFocusableElements(container: HTMLElement) {
  return Array.from(
    container.querySelectorAll<HTMLElement>(
      'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])',
    ),
  ).filter((element) => element.getAttribute('aria-hidden') !== 'true' && element.getClientRects().length > 0)
}
