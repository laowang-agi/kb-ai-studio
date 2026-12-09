import type { AuthSessionItem } from '../../api/auth'
import type { ModelProviderSummary } from '../../api/settings'

export type MobileStatusPresentation = {
  label: string
  className: string
}

export function presentMobilePublishAccountStatus(
  value: string,
): MobileStatusPresentation {
  const normalized = String(value || '').trim().toLowerCase()
  if ([
    'active',
    'valid',
    'authorized',
    'success',
    '正常',
    '已授权',
    '已绑定',
  ].includes(normalized)) {
    return { label: '已绑定', className: 'text-emerald-600' }
  }
  if ([
    'expired',
    'invalid',
    'authorization_expired',
    '授权已过期',
  ].includes(normalized)) {
    return { label: '授权已过期', className: 'text-amber-500' }
  }
  if ([
    'pending',
    'incomplete',
    'unauthorized',
    '未授权',
    '未完成授权',
  ].includes(normalized)) {
    return { label: '未完成授权', className: 'text-slate-400' }
  }
  return { label: '状态未知', className: 'text-slate-400' }
}

export function mobilePublishPlatformLabel(value: string) {
  const normalized = String(value || '').toLowerCase()
  if (normalized === 'douyin') return '抖音'
  if (normalized === 'xiaohongshu' || normalized === 'xhs') return '小红书'
  if (normalized === 'kuaishou') return '快手'
  if (normalized === 'shipinhao' || normalized === 'wechat_channels') return '视频号'
  return String(value || '').trim() || '发布平台'
}

export function presentMobileModelStatus(
  summary: ModelProviderSummary,
): MobileStatusPresentation {
  if (summary.available && summary.status === 'ready') {
    return { label: '已连接', className: 'text-emerald-600' }
  }
  if (summary.configured || summary.status === 'incomplete') {
    return { label: '配置不完整', className: 'text-amber-500' }
  }
  return { label: '未配置', className: 'text-slate-400' }
}

export function mobileSessionDeviceLabel(session: AuthSessionItem) {
  const explicit = String(session.device_label || '').trim()
  const platform = String(session.platform || '').trim()
  const browser = String(session.browser || '').trim()
  const candidates = explicit ? [explicit, browser] : [platform, browser]
  const parts = candidates.reduce<string[]>((result, part) => {
    if (!part || part === '未知') return result
    const normalized = part.toLocaleLowerCase().replace(/\s+/g, '')
    const duplicate = result.some((existing) => {
      const normalizedExisting = existing.toLocaleLowerCase().replace(/\s+/g, '')
      return normalizedExisting === normalized
        || normalizedExisting.includes(normalized)
        || normalized.includes(normalizedExisting)
    })
    if (!duplicate) result.push(part)
    return result
  }, [])
  return parts.join(' · ') || '未知设备'
}

export function formatMobileSessionActivity(
  value: string,
  nowMs = Date.now(),
) {
  const date = new Date(value)
  if (!Number.isFinite(date.getTime())) return '最近活动时间未知'

  const elapsedMs = Math.max(0, nowMs - date.getTime())
  const elapsedMinutes = Math.floor(elapsedMs / 60_000)
  if (elapsedMinutes < 1) return '刚刚活跃'
  if (elapsedMinutes < 60) return `${elapsedMinutes} 分钟前`

  const elapsedHours = Math.floor(elapsedMinutes / 60)
  if (elapsedHours < 24) return `${elapsedHours} 小时前`
  if (elapsedHours < 48) {
    return `昨天 ${new Intl.DateTimeFormat('zh-CN', {
      hour: '2-digit',
      minute: '2-digit',
      hour12: false,
    }).format(date)}`
  }

  return new Intl.DateTimeFormat('zh-CN', {
    month: 'numeric',
    day: 'numeric',
  }).format(date)
}
