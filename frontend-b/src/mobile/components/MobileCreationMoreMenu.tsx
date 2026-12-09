import {
  ClipboardList,
  ListChecks,
  X,
} from 'lucide-react'
import {
  useEffect,
  type ReactNode,
} from 'react'
import { createPortal } from 'react-dom'

export const MOBILE_CREATION_MORE_MENU_COPY = Object.freeze({
  title: '更多操作',
  allStepsLabel: '查看全部步骤',
  allStepsDescription: '返回创作流程总览，当前项目内容会保留。',
  tasksLabel: '查看任务中心',
  tasksDescription: '查看后台处理状态、结果与失败原因。',
  closeLabel: '取消',
})

type MobileCreationMoreMenuProps = {
  open: boolean
  onClose: () => void
  onShowAllSteps: () => void
  onOpenTasks: () => void
}

export default function MobileCreationMoreMenu({
  open,
  onClose,
  onShowAllSteps,
  onOpenTasks,
}: MobileCreationMoreMenuProps) {
  useEffect(() => {
    if (!open) return undefined
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') onClose()
    }
    window.addEventListener('keydown', handleKeyDown)
    return () => window.removeEventListener('keydown', handleKeyDown)
  }, [onClose, open])

  if (!open || typeof document === 'undefined') return null

  const runAction = (action: () => void) => {
    onClose()
    action()
  }

  return createPortal(
    <div
      className="fixed inset-0 z-[180] flex items-end justify-center bg-slate-950/40"
      role="dialog"
      aria-modal="true"
      aria-labelledby="mobile-creation-more-title"
    >
      <button
        type="button"
        className="absolute inset-0"
        aria-label="关闭更多操作"
        onClick={onClose}
      />
      <section className="relative z-10 w-full max-w-[430px] rounded-t-3xl bg-white px-4 pb-[max(1rem,env(safe-area-inset-bottom))] pt-3 shadow-2xl">
        <div className="mx-auto h-1 w-10 rounded-full bg-slate-200" />
        <div className="mt-3 flex min-h-11 items-center">
          <h2 id="mobile-creation-more-title" className="text-lg font-semibold text-slate-950">
            {MOBILE_CREATION_MORE_MENU_COPY.title}
          </h2>
          <button
            type="button"
            onClick={onClose}
            className="ml-auto flex h-11 w-11 items-center justify-center rounded-full text-slate-500 active:bg-slate-100"
            aria-label="关闭更多操作"
          >
            <X size={20} aria-hidden="true" />
          </button>
        </div>

        <div className="mt-1 overflow-hidden rounded-2xl border border-slate-200">
          <MenuAction
            icon={<ListChecks size={20} aria-hidden="true" />}
            label={MOBILE_CREATION_MORE_MENU_COPY.allStepsLabel}
            description={MOBILE_CREATION_MORE_MENU_COPY.allStepsDescription}
            onClick={() => runAction(onShowAllSteps)}
          />
          <MenuAction
            icon={<ClipboardList size={20} aria-hidden="true" />}
            label={MOBILE_CREATION_MORE_MENU_COPY.tasksLabel}
            description={MOBILE_CREATION_MORE_MENU_COPY.tasksDescription}
            onClick={() => runAction(onOpenTasks)}
          />
        </div>

        <button
          type="button"
          onClick={onClose}
          className="mt-3 h-12 w-full rounded-xl border border-slate-200 bg-white text-sm font-semibold text-slate-700 active:bg-slate-50"
        >
          {MOBILE_CREATION_MORE_MENU_COPY.closeLabel}
        </button>
      </section>
    </div>,
    document.body,
  )
}

function MenuAction({
  icon,
  label,
  description,
  onClick,
}: {
  icon: ReactNode
  label: string
  description: string
  onClick: () => void
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      className="flex min-h-[68px] w-full items-center gap-3 border-b border-slate-100 px-3 text-left last:border-b-0 active:bg-slate-50"
    >
      <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-full bg-violet-50 text-violet-700">
        {icon}
      </span>
      <span className="min-w-0">
        <span className="block text-sm font-semibold text-slate-900">{label}</span>
        <span className="mt-1 block text-xs font-medium leading-5 text-slate-500">{description}</span>
      </span>
    </button>
  )
}
