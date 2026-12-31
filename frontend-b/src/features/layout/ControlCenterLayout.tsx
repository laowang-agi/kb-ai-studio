import { useEffect, useState, type ReactNode } from 'react'
import { Terminal } from 'lucide-react'
import BackendHealthIndicator from '../backend/BackendHealthIndicator'
import SidebarEngineStatus from '../backend/SidebarEngineStatus'
import BusyOverlay from '../feedback/BusyOverlay'
import ModalPortal from '../feedback/ModalPortal'
import LogOutputShortcut from '../tasks/LogOutputShortcut'
import TaskLogDrawer from '../tasks/TaskLogDrawer'

export type ControlCenterNavItem = {
  key: string
  label: string
  icon?: string
  iconNode?: ReactNode
  activeClassName?: string
}

type ControlCenterLayoutProps = {
  title: string
  subtitle: string
  menuTitle: string
  backLabel?: string
  navItems: ControlCenterNavItem[]
  activeKey: string
  onBack: () => void
  onSelect: (key: string) => void
  children: ReactNode
  busy?: boolean
  busyTitle?: string
  busyDetail?: string
  busyMessage?: string
  busyNextMessage?: string
  busyProgress?: number | null
  busyProgressVisible?: boolean
  busyLogMode?: 'current' | 'recent'
  busyTaskId?: string | null
  busyFullScreen?: boolean
  showHeader?: boolean
  maxWidth?: 'default' | 'wide'
}

type TaskLogContext = {
  mode: 'current' | 'recent'
  taskId: string | null
}

export default function ControlCenterLayout({
  title,
  subtitle,
  menuTitle,
  backLabel = '返回首页',
  navItems,
  activeKey,
  onBack,
  onSelect,
  children,
  busy = false,
  busyTitle = '生成中',
  busyDetail = '正在处理中，请稍候...',
  busyMessage,
  busyNextMessage,
  busyProgress = null,
  busyProgressVisible = true,
  busyLogMode = 'recent',
  busyTaskId = null,
  busyFullScreen = false,
  showHeader = true,
  maxWidth = 'default',
}: ControlCenterLayoutProps) {
  const [taskLogContext, setTaskLogContext] = useState<TaskLogContext | null>(null)
  const shellMaxWidthClassName = maxWidth === 'wide' ? 'max-w-[1760px]' : 'max-w-[1400px]'

  useEffect(() => {
    if (!busyTaskId) return
    setTaskLogContext((current) => {
      if (current?.mode !== 'current' || current.taskId) return current
      return { ...current, taskId: busyTaskId }
    })
  }, [busyTaskId])

  const busyOverlay = (
    <BusyOverlay
      className={busyFullScreen ? 'fixed inset-0 z-[120]' : 'absolute inset-0 z-30'}
      title={busyTitle}
      detail={busyDetail}
      message={busyMessage}
      nextMessage={busyNextMessage}
      progress={busyProgress}
      progressVisible={busyProgressVisible}
      variant={busyFullScreen ? 'bar' : 'card'}
      action={
        <button
          type="button"
          onClick={() => setTaskLogContext({
            mode: busyLogMode,
            taskId: busyLogMode === 'current' ? busyTaskId : null,
          })}
          className="inline-flex h-9 items-center gap-2 rounded-xl border border-violet-100 bg-violet-50 px-3 text-xs font-semibold text-violet-700 transition hover:border-violet-200 hover:bg-violet-100 focus:outline-none focus:ring-2 focus:ring-violet-400/20"
        >
          <Terminal size={14} />
          查看详情
        </button>
      }
    />
  )

  return (
    <div className={`${showHeader ? 'min-h-screen flex flex-col pt-10 px-4 pb-12' : `w-full ${shellMaxWidthClassName} mx-auto pb-12`} relative z-10 animate-fade-in`}>
      {showHeader ? (
        <div className="max-w-6xl mx-auto w-full flex items-center justify-between mb-8 shrink-0 relative z-50">
          <button onClick={onBack} disabled={busy} className="flex items-center gap-3 text-gray-400 hover:text-white transition font-bold group disabled:opacity-50 disabled:cursor-not-allowed">
            <div className="w-8 h-8 rounded-full bg-gray-800 border border-gray-700 shadow-sm flex items-center justify-center group-hover:bg-purple-600 group-hover:border-purple-500 transition">
              <i className="fa-solid fa-arrow-left text-sm text-white"></i>
            </div>
            <span>{backLabel}</span>
          </button>
          <div className="text-center">
            <h2 className="text-lg font-black text-white">{title}</h2>
            <p className="mt-1 text-xs font-bold text-purple-400">{subtitle}</p>
          </div>
          <BackendHealthIndicator />
        </div>
      ) : null}

      <div className={`relative w-full bg-white text-gray-900 flex flex-col overflow-hidden shrink-0 flex-1 ${
        showHeader
          ? `${shellMaxWidthClassName} mx-auto rounded-2xl border border-gray-200 shadow-[0_20px_50px_rgba(0,0,0,0.5),0_0_30px_rgba(168,85,247,0.15)] h-[calc(100vh-9.5rem)] min-h-[650px] max-h-[850px]`
          : 'rounded-3xl border border-slate-200 shadow-[0_8px_40px_rgba(31,38,135,0.06)] h-[calc(100vh-15rem)] min-h-[700px] max-h-[760px]'
      }`}>
        <div className="flex flex-1 min-h-0">
          <aside className={`${
            showHeader
              ? 'w-64 bg-slate-50 border-r border-gray-200 p-5'
              : 'w-56 bg-slate-50/60 border-r border-slate-200 p-3'
          } flex flex-col shrink-0`}>
            <div className="flex-1 space-y-1">
              {navItems.map((item) => {
                const isActive = activeKey === item.key
                return (
                  <button
                    key={item.key}
                    onClick={() => {
                      if (busy) return
                      onSelect(item.key)
                    }}
                    disabled={busy}
                    className={`group relative w-full text-left px-4 py-3 rounded-xl text-sm font-bold transition flex items-center gap-3 ${
                      isActive
                        ? 'bg-white text-violet-700 shadow-[0_2px_10px_rgba(0,0,0,0.04)] border border-slate-200'
                        : 'text-slate-500 hover:bg-white/70 hover:text-slate-800 border border-transparent'
                    } disabled:opacity-60 disabled:cursor-not-allowed`}
                  >
                    {isActive ? (
                      <span className="absolute left-0 top-1/2 -translate-y-1/2 w-1 h-5 bg-violet-500 rounded-r-full" />
                    ) : null}
                    <span className={`flex w-5 items-center justify-center text-center ${isActive ? 'text-violet-500' : 'text-slate-400'}`}>
                      {item.iconNode ?? <i className={`fa-solid ${item.icon} w-5 text-center`}></i>}
                    </span>
                    <span className="tracking-wide flex-1">{item.label}</span>
                  </button>
                )
              })}
            </div>
            {!showHeader ? (
              <>
                <LogOutputShortcut />
                <div className="border-t border-slate-200/70 px-2 pt-3">
                  <SidebarEngineStatus />
                </div>
              </>
            ) : null}
          </aside>

          <div className={`flex-1 bg-white p-8 min-h-0 flex flex-col ${busy ? 'overflow-hidden' : 'overflow-y-auto custom-scrollbar'}`}>
            {children}
          </div>
        </div>
        {busy && !busyFullScreen ? busyOverlay : null}
      </div>
      {busy && busyFullScreen ? <ModalPortal>{busyOverlay}</ModalPortal> : null}
      {taskLogContext ? (
        <TaskLogDrawer
          mode={taskLogContext.mode}
          taskId={taskLogContext.taskId}
          awaitingTask={taskLogContext.mode === 'current' && !taskLogContext.taskId && busy}
          onClose={() => setTaskLogContext(null)}
        />
      ) : null}
    </div>
  )
}
