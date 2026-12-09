import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { setApiErrorHandler } from '../../api/client'

type ToastType = 'success' | 'error' | 'info'

type ToastItem = {
  id: string
  type: ToastType
  text: string
  durationMs: number
}

type ToastContextValue = {
  showSuccess: (text: string) => void
  showError: (text: string) => void
  showInfo: (text: string) => void
  dismissToast: (id: string) => void
}

const SUCCESS_DURATION_MS = 5000
const ERROR_DURATION_MS = 10000
const INFO_DURATION_MS = 5000
const DUPLICATE_TOAST_SUPPRESS_MS = 1200

const ToastContext = createContext<ToastContextValue | null>(null)

export function ToastProvider({ children }: { children: ReactNode }) {
  const [toasts, setToasts] = useState<ToastItem[]>([])
  const timersRef = useRef<Map<string, number>>(new Map())
  const recentToastRef = useRef<Map<string, number>>(new Map())

  const dismissToast = useCallback((id: string) => {
    const timerId = timersRef.current.get(id)
    if (timerId) {
      window.clearTimeout(timerId)
      timersRef.current.delete(id)
    }
    setToasts((current) => current.filter((item) => item.id !== id))
  }, [])

  const pushToast = useCallback((type: ToastType, text: string, durationMs: number) => {
    if (!text.trim()) return
    const normalizedText = text.trim()
    const duplicateKey = `${type}:${normalizedText}`
    const now = Date.now()
    const recentAt = recentToastRef.current.get(duplicateKey) ?? 0
    if (now - recentAt < DUPLICATE_TOAST_SUPPRESS_MS) return
    recentToastRef.current.set(duplicateKey, now)

    const id = `${Date.now()}_${Math.random().toString(36).slice(2, 8)}`
    setToasts((current) => [...current, { id, type, text: normalizedText, durationMs }])
    const timerId = window.setTimeout(() => {
      dismissToast(id)
    }, durationMs)
    timersRef.current.set(id, timerId)
  }, [dismissToast])

  const value = useMemo<ToastContextValue>(() => ({
    showSuccess: (text) => pushToast('success', text, SUCCESS_DURATION_MS),
    showError: (text) => pushToast('error', text, ERROR_DURATION_MS),
    showInfo: (text) => pushToast('info', text, INFO_DURATION_MS),
    dismissToast,
  }), [dismissToast, pushToast])

  useEffect(() => {
    setApiErrorHandler(value.showError)
    return () => setApiErrorHandler(null)
  }, [value.showError])

  useEffect(() => () => {
    timersRef.current.forEach((timerId) => window.clearTimeout(timerId))
    timersRef.current.clear()
  }, [])

  return (
    <ToastContext.Provider value={value}>
      {children}
      <ToastViewport toasts={toasts} onDismiss={dismissToast} />
    </ToastContext.Provider>
  )
}

export function useToast() {
  const context = useContext(ToastContext)
  if (!context) {
    throw new Error('useToast must be used within ToastProvider')
  }
  return context
}

function ToastViewport({
  toasts,
  onDismiss,
}: {
  toasts: ToastItem[]
  onDismiss: (id: string) => void
}) {
  return (
    <div
      className="pointer-events-none fixed inset-x-0 top-[calc(env(safe-area-inset-top)+61px)] z-[10040] px-[17px] lg:top-24 lg:px-4"
      aria-label="操作通知"
    >
      <div className="mx-auto flex w-full max-w-[1400px] justify-center lg:justify-end lg:px-2">
        <div className="flex w-full max-w-[356px] flex-col gap-[5px] lg:max-w-sm lg:gap-3">
          {toasts.map((toast) => (
            <ToastCard key={toast.id} toast={toast} onDismiss={onDismiss} />
          ))}
        </div>
      </div>
    </div>
  )
}

function ToastCard({
  toast,
  onDismiss,
}: {
  toast: ToastItem
  onDismiss: (id: string) => void
}) {
  const toneClass =
    toast.type === 'success'
      ? 'border-emerald-200 bg-emerald-50 lg:bg-white/95 lg:text-emerald-700 lg:shadow-[0_18px_40px_rgba(16,185,129,0.18)]'
      : toast.type === 'error'
        ? 'border-red-200 bg-red-50 lg:bg-white/95 lg:text-red-600 lg:shadow-[0_18px_40px_rgba(239,68,68,0.18)]'
        : 'border-violet-200 bg-violet-50 lg:border-blue-200 lg:bg-white/95 lg:text-blue-700 lg:shadow-[0_18px_40px_rgba(59,130,246,0.18)]'
  const iconClass =
    toast.type === 'success'
      ? 'text-emerald-600'
      : toast.type === 'error'
        ? 'text-red-500'
        : 'text-violet-600 lg:text-blue-700'
  const icon =
    toast.type === 'success'
      ? 'fa-circle-check'
      : toast.type === 'error'
        ? 'fa-circle-exclamation'
        : 'fa-circle-info'

  return (
    <div
      role={toast.type === 'error' ? 'alert' : 'status'}
      aria-live={toast.type === 'error' ? 'assertive' : 'polite'}
      aria-atomic="true"
      className={`mobile-feedback-enter pointer-events-auto overflow-visible rounded-lg border text-slate-800 lg:overflow-hidden lg:rounded-2xl lg:backdrop-blur-md ${toneClass}`}
    >
      <div className="flex h-9 items-center gap-2 pl-3 pr-0 lg:h-auto lg:items-start lg:gap-3 lg:px-4 lg:py-3.5">
        <div className={`flex h-4 w-4 shrink-0 items-center justify-center text-[15px] lg:mt-0.5 lg:h-8 lg:w-8 lg:rounded-full lg:bg-black/5 lg:text-base ${iconClass}`}>
          <i className={`fa-solid ${icon}`} aria-hidden="true"></i>
        </div>
        <div className="min-w-0 flex-1">
          <div className="break-words text-[11px] font-semibold leading-4 lg:text-sm lg:font-bold lg:leading-6">{toast.text}</div>
        </div>
        <button
          type="button"
          onClick={() => onDismiss(toast.id)}
          aria-label={`关闭通知：${toast.text}`}
          title="关闭通知"
          className="relative flex h-9 w-9 shrink-0 items-center justify-center rounded-full text-slate-400 transition after:absolute after:-inset-1 after:content-[''] hover:bg-black/5 hover:text-slate-700 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-current lg:mr-0 lg:mt-0.5 lg:h-7 lg:w-7 lg:after:hidden"
        >
          <i className="fa-solid fa-xmark text-xs" aria-hidden="true"></i>
        </button>
      </div>
    </div>
  )
}
