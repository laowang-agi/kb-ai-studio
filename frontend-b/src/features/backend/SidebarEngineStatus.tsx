import { useEffect, useState } from 'react'
import { getChangelog } from '../../api/changelog'
import { useBackendHealth } from './BackendHealthContext'

const APP_VERSION_LABEL = 'kb-口播-1.0'

export default function SidebarEngineStatus() {
  const { backendReady, checkingBackend, checkBackendHealth } = useBackendHealth()
  const [versionLabel, setVersionLabel] = useState(APP_VERSION_LABEL)
  const stateClass = checkingBackend ? 'text-slate-500' : backendReady === false ? 'text-rose-600' : 'text-emerald-600'
  const iconClass = checkingBackend ? 'fa-spinner fa-spin' : backendReady === false ? 'fa-circle-xmark' : 'fa-circle-check'
  const label = checkingBackend ? '检测中' : backendReady === false ? '引擎未连接' : '引擎已连接'

  useEffect(() => {
    if (backendReady !== true) return undefined

    let cancelled = false
    getChangelog()
      .then((data) => {
        if (!cancelled && data.version) setVersionLabel(data.version)
      })
      .catch(() => {
        if (!cancelled) setVersionLabel(APP_VERSION_LABEL)
      })

    return () => {
      cancelled = true
    }
  }, [backendReady])

  return (
    <div className="flex w-full min-w-0 items-center justify-between gap-2">
      <button
        type="button"
        onClick={() => void checkBackendHealth()}
        className={`inline-flex shrink-0 items-center gap-1.5 rounded-lg px-1 py-1 transition hover:bg-white/80 ${stateClass}`}
        title="点击重新检测引擎连接状态"
      >
        <i className={`fa-solid ${iconClass} text-xs`}></i>
        <span className="text-[11px] font-bold tracking-wide">{label}</span>
      </button>
      <span
        className="min-w-0 select-none truncate text-right text-[10px] font-medium tracking-wide text-slate-300/70 opacity-70"
        title={versionLabel}
      >
        {versionLabel}
      </span>
    </div>
  )
}
