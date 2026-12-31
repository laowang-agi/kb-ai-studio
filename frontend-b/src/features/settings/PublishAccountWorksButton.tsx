import { Eye, Loader2 } from 'lucide-react'

type PublishAccountWorksButtonProps = {
  accountReady: boolean
  busy: boolean
  desktopRuntimeDetected: boolean
  desktopCapabilityChecked: boolean
  desktopViewWorksAvailable: boolean
  localHostBrowserAvailable?: boolean
  onClick: () => void
}

export function resolvePublishAccountWorksButtonState({
  accountReady,
  busy,
  desktopRuntimeDetected,
  desktopCapabilityChecked,
  desktopViewWorksAvailable,
  localHostBrowserAvailable = false,
}: Omit<PublishAccountWorksButtonProps, 'onClick'>) {
  if (!desktopRuntimeDetected && localHostBrowserAvailable) {
    if (!accountReady) {
      return {
        disabled: true,
        title: '账号状态异常，请重新授权后再查看作品',
      }
    }
    return {
      disabled: busy,
      title: busy ? '正在本机打开作品页…' : '在本机查看作品',
    }
  }
  if (!desktopRuntimeDetected) {
    return {
      disabled: true,
      title: 'Web 版不支持查看平台作品，请使用 Windows 或 macOS 桌面版',
    }
  }
  if (!desktopCapabilityChecked) {
    return {
      disabled: true,
      title: '正在确认桌面版查看能力…',
    }
  }
  if (!desktopViewWorksAvailable) {
    return {
      disabled: true,
      title: '当前桌面版本不支持本机查看作品，请先更新桌面版',
    }
  }
  if (!accountReady) {
    return {
      disabled: true,
      title: '账号状态异常，请重新授权后再查看作品',
    }
  }
  return {
    disabled: busy,
    title: busy ? '正在本机打开作品页…' : '在本机查看作品',
  }
}

export default function PublishAccountWorksButton(props: PublishAccountWorksButtonProps) {
  const { busy, onClick } = props
  const state = resolvePublishAccountWorksButtonState(props)

  return (
    <button
      type="button"
      onClick={onClick}
      disabled={state.disabled}
      title={state.title}
      aria-label={state.title}
      className="p-1.5 rounded-lg text-slate-500 hover:text-violet-600 hover:bg-violet-50 transition disabled:opacity-40 disabled:cursor-not-allowed"
    >
      {busy
        ? <Loader2 size={16} className="animate-spin" />
        : <Eye size={16} />}
    </button>
  )
}
