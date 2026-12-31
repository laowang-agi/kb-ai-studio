import { LoaderCircle, WandSparkles } from 'lucide-react'

export default function MobileSessionCheck({
  state,
  onRetry,
}: {
  state: 'checking' | 'network_error'
  onRetry: () => void
}) {
  const failed = state === 'network_error'

  return (
    <div
      data-mobile-public="true"
      className="fixed inset-0 z-[10060] min-h-[100dvh] overflow-y-auto bg-[#f8fafc] px-[33px] pb-[env(safe-area-inset-bottom)] pt-[env(safe-area-inset-top)] text-slate-950"
    >
      <section className="mx-auto w-full max-w-sm text-center" aria-live="polite" aria-busy={!failed}>
        <div className="absolute inset-x-0 top-[calc(55px+env(safe-area-inset-top))] flex h-7 items-center justify-center gap-2">
          <WandSparkles size={25} strokeWidth={2.2} className="text-violet-600" aria-hidden="true" />
          <span className="text-[20px] font-semibold">KB 口播</span>
        </div>

        <div className="pt-[244px]">
          <div className="relative mx-auto flex h-[120px] w-[120px] items-center justify-center rounded-full bg-violet-50/70">
            <span className="absolute -inset-3 rounded-full bg-violet-100/35 blur-[1px]" />
            <span className="absolute -inset-1 rounded-full border-[7px] border-white/55 bg-violet-50/35" />
            <span className="absolute inset-2 rounded-full border-[6px] border-white/80 bg-violet-100/50" />
            <span className="absolute inset-[19px] rounded-full border-2 border-white bg-violet-100/70" />
            {failed ? (
              <SessionOfflineMark />
            ) : (
              <LoaderCircle size={43} strokeWidth={1.9} className="relative animate-spin text-violet-600 motion-reduce:animate-none" aria-hidden="true" />
            )}
          </div>

          {failed ? (
            <>
              <h1 className="mt-[37px] text-[20px] font-bold leading-8">
                暂时无法确认登录状态
              </h1>
              <p className="mt-0.5 text-[13px] font-normal leading-5 text-slate-500">
                网络连接异常，请检查网络后重试。
              </p>
              <button
                type="button"
                onClick={onRetry}
                className="mt-[70px] inline-flex h-[50px] w-full items-center justify-center rounded-lg bg-gradient-to-r from-violet-600 to-violet-700 px-5 text-[15px] font-semibold text-white shadow-[0_7px_16px_rgba(124,58,237,0.18)] transition active:scale-[0.99] active:from-violet-700 active:to-violet-800 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-violet-300"
              >
                重新检测
              </button>
            </>
          ) : (
            <>
              <h1 className="mt-[37px] text-[20px] font-bold leading-8">
                正在检查登录状态
              </h1>
              <p className="mt-0.5 text-[13px] font-normal leading-5 text-slate-500">
                正在安全连接你的工作台
              </p>
              <div className="mx-auto mt-8 h-1.5 w-32 overflow-hidden rounded-full bg-violet-100" role="status">
                <div className="mobile-session-progress h-full w-1/2 rounded-full bg-violet-600" />
              </div>
            </>
          )}
        </div>
      </section>
    </div>
  )
}

function SessionOfflineMark() {
  return (
    <svg
      viewBox="0 0 56 56"
      className="relative h-14 w-14 text-violet-600"
      fill="none"
      xmlns="http://www.w3.org/2000/svg"
      aria-hidden="true"
    >
      <path
        d="M7.75 21.3C13.1 16.6 20.1 14 27.55 14c7.55 0 14.65 2.7 20.05 7.55"
        stroke="currentColor"
        strokeWidth="3.2"
        strokeLinecap="round"
      />
      <path
        d="M15.25 29.8a19.2 19.2 0 0 1 12.3-4.45c4.85 0 9.25 1.8 12.65 4.75"
        stroke="currentColor"
        strokeWidth="3.2"
        strokeLinecap="round"
      />
      <path
        d="M22.5 37.4a8.35 8.35 0 0 1 10.45.15"
        stroke="currentColor"
        strokeWidth="3.2"
        strokeLinecap="round"
      />
      <circle cx="27.75" cy="45" r="3.8" fill="currentColor" />
      <path
        d="m13.2 12.7 29.6 30.1"
        stroke="#F8FAFC"
        strokeWidth="7"
        strokeLinecap="round"
      />
      <path
        d="m13.2 12.7 29.6 30.1"
        stroke="currentColor"
        strokeWidth="3.2"
        strokeLinecap="round"
      />
    </svg>
  )
}
