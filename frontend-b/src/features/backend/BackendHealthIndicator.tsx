import { useBackendHealth } from './BackendHealthContext'

type BackendHealthIndicatorProps = {
  className?: string
}

export default function BackendHealthIndicator({ className = '' }: BackendHealthIndicatorProps) {
  const { backendReady, checkingBackend, checkBackendHealth } = useBackendHealth()
  const isHealthy = backendReady !== false
  const dotClass = isHealthy ? 'bg-emerald-500' : 'bg-red-500'
  const label = checkingBackend
    ? '正在重新检测后端状态...'
    : isHealthy
      ? '后端正常，点击可重新检测'
      : '后端断开，点击可重新检测'

  return (
    <button
      type="button"
      onClick={() => void checkBackendHealth()}
      className={`group relative inline-flex h-8 w-8 items-center justify-center rounded-full transition focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-violet-200 ${className}`}
      aria-label={label}
    >
      <span className={`inline-block h-3 w-3 rounded-full shadow-[0_0_0_4px_rgba(255,255,255,0.06)] ${dotClass}`}></span>
      <span className="pointer-events-none absolute right-full mr-3 top-1/2 -translate-y-1/2 whitespace-nowrap rounded-lg border border-white/10 bg-[#161320]/95 px-3 py-2 text-xs font-bold text-white opacity-0 shadow-[0_14px_40px_rgba(0,0,0,0.45)] transition group-hover:opacity-100 group-focus-visible:opacity-100">
        {label}
      </span>
    </button>
  )
}
