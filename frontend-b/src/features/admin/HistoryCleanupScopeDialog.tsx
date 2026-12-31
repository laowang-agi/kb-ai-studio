import { useEffect, useRef } from 'react'
import { Database, Filter, Loader2, Trash2, X } from 'lucide-react'

import ModalPortal from '../feedback/ModalPortal'

export type HistoryCleanupScope = 'filtered' | 'all'

export default function HistoryCleanupScopeDialog({
  open,
  title,
  description,
  filteredLabel = '清理当前筛选结果',
  filteredDescription,
  filteredDisabled = false,
  allLabel = '清理全部历史记录',
  allDescription,
  busyScope,
  onSelect,
  onClose,
}: {
  open: boolean
  title: string
  description: string
  filteredLabel?: string
  filteredDescription: string
  filteredDisabled?: boolean
  allLabel?: string
  allDescription: string
  busyScope?: HistoryCleanupScope | null
  onSelect: (scope: HistoryCleanupScope) => void | Promise<void>
  onClose: () => void
}) {
  const busy = Boolean(busyScope)
  const dialogRef = useRef<HTMLDivElement>(null)
  const previousFocusRef = useRef<HTMLElement | null>(null)

  useEffect(() => {
    if (!open) return undefined
    previousFocusRef.current = document.activeElement instanceof HTMLElement
      ? document.activeElement
      : null
    const frame = window.requestAnimationFrame(() => {
      dialogRef.current?.querySelector<HTMLElement>('[data-cleanup-autofocus="true"]')?.focus()
    })
    return () => {
      window.cancelAnimationFrame(frame)
      previousFocusRef.current?.focus()
      previousFocusRef.current = null
    }
  }, [open])

  useEffect(() => {
    if (!open) return undefined
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape' && !busy) {
        onClose()
        return
      }
      if (event.key !== 'Tab') return
      const focusable = Array.from(dialogRef.current?.querySelectorAll<HTMLElement>(
        'button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])',
      ) || [])
      if (focusable.length === 0) {
        event.preventDefault()
        dialogRef.current?.focus()
        return
      }
      const first = focusable[0]
      const last = focusable[focusable.length - 1]
      const active = document.activeElement
      if (event.shiftKey && (active === first || !dialogRef.current?.contains(active))) {
        event.preventDefault()
        last.focus()
      } else if (!event.shiftKey && (active === last || !dialogRef.current?.contains(active))) {
        event.preventDefault()
        first.focus()
      }
    }
    window.addEventListener('keydown', handleKeyDown)
    return () => window.removeEventListener('keydown', handleKeyDown)
  }, [busy, onClose, open])

  if (!open) return null

  const option = (
    scope: HistoryCleanupScope,
    label: string,
    detail: string,
  ) => {
    const isAll = scope === 'all'
    const loading = busyScope === scope
    const disabled = busy || (scope === 'filtered' && filteredDisabled)
    const Icon = isAll ? Database : Filter
    return (
      <button
        type="button"
        disabled={disabled}
        data-cleanup-autofocus={scope === (filteredDisabled ? 'all' : 'filtered') ? 'true' : undefined}
        onClick={() => void onSelect(scope)}
        className={`group flex w-full items-start gap-3 rounded-2xl border p-4 text-left transition disabled:cursor-not-allowed disabled:opacity-60 ${
          isAll
            ? 'border-rose-200 bg-rose-50/60 hover:border-rose-300 hover:bg-rose-50'
            : 'border-slate-200 bg-white hover:border-violet-200 hover:bg-violet-50/40'
        }`}
      >
        <span className={`flex h-10 w-10 shrink-0 items-center justify-center rounded-xl ${isAll ? 'bg-rose-100 text-rose-600' : 'bg-violet-100 text-violet-600'}`}>
          {loading ? <Loader2 size={18} className="animate-spin" /> : <Icon size={18} />}
        </span>
        <span className="min-w-0 flex-1">
          <span className={`block text-sm font-extrabold ${isAll ? 'text-rose-700' : 'text-slate-900'}`}>{label}</span>
          <span className="mt-1 block text-xs font-medium leading-5 text-slate-500">{detail}</span>
        </span>
      </button>
    )
  }

  return (
    <ModalPortal>
      <div
        className="fixed inset-0 z-[130] flex items-center justify-center bg-black/40 px-4 backdrop-blur-sm"
        onMouseDown={(event) => {
          if (event.target === event.currentTarget && !busy) onClose()
        }}
      >
        <div ref={dialogRef} tabIndex={-1} role="dialog" aria-modal="true" aria-labelledby="history-cleanup-title" className="w-full max-w-[520px] overflow-hidden rounded-[2rem] border border-white/60 bg-white shadow-2xl outline-none">
          <div className="flex items-start gap-4 px-7 pb-4 pt-7">
            <span className="flex h-12 w-12 shrink-0 items-center justify-center rounded-2xl border border-rose-100 bg-rose-50 text-rose-500 shadow-[0_10px_28px_rgba(244,63,94,0.12)]">
              <Trash2 size={21} />
            </span>
            <div className="min-w-0 flex-1">
              <h3 id="history-cleanup-title" className="text-lg font-extrabold tracking-tight text-slate-900">{title}</h3>
              <p className="mt-2 text-sm leading-6 text-slate-500">{description}</p>
            </div>
            <button type="button" disabled={busy} onClick={onClose} aria-label="关闭" className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl text-slate-400 transition hover:bg-slate-100 hover:text-slate-700 disabled:opacity-40">
              <X size={18} />
            </button>
          </div>
          <div className="space-y-3 px-7 pb-7 pt-2">
            {option('filtered', filteredLabel, filteredDescription)}
            {option('all', allLabel, allDescription)}
          </div>
        </div>
      </div>
    </ModalPortal>
  )
}
