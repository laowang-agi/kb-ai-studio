import { useState } from 'react'
import { Terminal } from 'lucide-react'

import TaskLogDrawer from './TaskLogDrawer'

type LogOutputButtonProps = {
  onClick: () => void
  className?: string
}

type LogOutputShortcutProps = {
  className?: string
}

export function LogOutputButton({ onClick, className = '' }: LogOutputButtonProps) {
  return (
    <button
      type="button"
      onClick={onClick}
      className={`inline-flex h-6 items-center gap-1 rounded-md border border-slate-200/70 bg-white/70 px-2 text-[10px] font-bold text-slate-400 shadow-[0_4px_12px_rgba(15,23,42,0.04)] transition hover:border-emerald-200 hover:bg-white hover:text-emerald-600 focus:outline-none focus:ring-2 focus:ring-emerald-400/20 ${className}`}
      title="查看详情"
      aria-label="查看详情"
    >
      <Terminal size={11} />
      查看详情
    </button>
  )
}

export default function LogOutputShortcut({ className = 'px-2 pb-1.5 pt-1' }: LogOutputShortcutProps) {
  const [open, setOpen] = useState(false)

  return (
    <>
      <div className={className}>
        <LogOutputButton onClick={() => setOpen(true)} />
      </div>
      {open ? <TaskLogDrawer onClose={() => setOpen(false)} /> : null}
    </>
  )
}
