import { useCallback, useEffect, useState } from 'react'
import {
  Infinity as InfinityIcon,
  Monitor,
  Music2,
  Radio,
  RefreshCw,
} from 'lucide-react'
import { Link } from 'react-router-dom'

import { listPublishAccounts, type PublishAccount } from '../../api/settings'
import {
  mobilePublishPlatformLabel,
  presentMobilePublishAccountStatus,
} from './mobileDesktopHandoffPresentation'

export default function MobilePublishAccounts() {
  const [accounts, setAccounts] = useState<PublishAccount[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')

  const load = useCallback(async () => {
    setLoading(true)
    setError('')
    try {
      setAccounts(await listPublishAccounts())
    } catch (loadError) {
      setError(loadError instanceof Error ? loadError.message : '发布账号加载失败')
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    void load()
  }, [load])

  return (
    <div className="flex min-h-[calc(100dvh-141px)] flex-col px-6 pb-[60px] pt-6">
      <section className="rounded-xl border border-violet-100 bg-violet-50/55 px-4 py-5">
        <div className="flex items-start gap-[26px]">
          <span className="mt-1 flex h-[72px] w-[72px] shrink-0 items-center justify-center rounded-full bg-violet-100/70 text-violet-600">
            <Monitor size={34} strokeWidth={1.8} aria-hidden="true" />
          </span>
          <div className="min-w-0 flex-1 max-[639px]:max-w-[204px]">
            <h2 className="text-base font-semibold leading-6 text-slate-950">
              发布账号需在电脑端管理
            </h2>
            <p className="mt-1 text-[13px] leading-5 text-slate-500">
              扫码授权、安全验证和平台作品查看需要使用本机网络，手机网页版本不会代替你访问平台账号。
            </p>
            <Link
              to="/download"
              className="mt-5 flex min-h-11 w-full items-center justify-center rounded-lg border border-violet-500 bg-white px-3 text-sm font-semibold text-violet-700 transition active:bg-violet-50"
            >
              打开桌面版下载
            </Link>
          </div>
        </div>
      </section>

      <section className="mt-[30px]" aria-labelledby="mobile-publish-account-list">
        <h2 id="mobile-publish-account-list" className="text-base font-semibold text-slate-950">
          已绑定账号
        </h2>
        <p className="mt-1 text-xs leading-[18px] text-slate-400">
          手机端仅查看服务器已保存的账号状态
        </p>

        {loading ? (
          <div className="mt-4 divide-y divide-slate-100 border-y border-slate-100 bg-white" role="status">
            {Array.from({ length: 3 }, (_, index) => (
              <div key={index} className="flex min-h-[68px] items-center gap-3">
                <span className="h-10 w-10 animate-pulse rounded-xl bg-slate-100" />
                <span className="min-w-0 flex-1">
                  <span className="block h-4 w-20 animate-pulse rounded bg-slate-200" />
                  <span className="mt-2 block h-3 w-28 animate-pulse rounded bg-slate-100" />
                </span>
                <span className="h-4 w-14 animate-pulse rounded bg-slate-100" />
              </div>
            ))}
          </div>
        ) : error ? (
          <div className="mt-4 border-y border-red-100 bg-red-50/60 px-4 py-5 text-center">
            <p className="text-sm leading-6 text-red-700">{error}</p>
            <button
              type="button"
              onClick={() => void load()}
              className="mx-auto mt-3 inline-flex min-h-11 items-center gap-2 rounded-lg px-3 text-sm font-semibold text-red-700"
            >
              <RefreshCw size={16} aria-hidden="true" />
              重新加载
            </button>
          </div>
        ) : accounts.length ? (
          <div className="mt-4 divide-y divide-slate-100 border-y border-slate-100 bg-white">
            {accounts.map((account) => (
              <AccountRow key={account.id} account={account} />
            ))}
          </div>
        ) : (
          <div className="mt-4 flex min-h-[76px] items-center gap-3 border-y border-slate-100 bg-white">
            <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-slate-100 text-slate-400">
              <Monitor size={20} aria-hidden="true" />
            </span>
            <span className="min-w-0">
              <span className="block text-sm font-semibold text-slate-800">尚未绑定账号</span>
              <span className="mt-1 block text-xs text-slate-400">请在电脑端添加并完成平台授权</span>
            </span>
          </div>
        )}
      </section>

      <p className="mt-auto px-4 pb-1 pt-10 text-center text-xs leading-5 text-slate-400">
        请在电脑端完成新增、重新授权和平台验证
      </p>
    </div>
  )
}

function AccountRow({ account }: { account: PublishAccount }) {
  const status = presentMobilePublishAccountStatus(account.status)
  return (
    <div className="flex min-h-[68px] items-center gap-3">
      <PlatformBadge platform={account.platform} />
      <span className="min-w-0 flex-1">
        <span className="block text-[15px] font-semibold leading-5 text-slate-950">
          {mobilePublishPlatformLabel(account.platform)}
        </span>
        <span className="mt-1 block truncate text-xs leading-[18px] text-slate-500">
          {account.account_name || '未填写账号备注'}
        </span>
      </span>
      <span className={`shrink-0 text-xs font-medium ${status.className}`}>
        {status.label}
      </span>
    </div>
  )
}

function PlatformBadge({ platform }: { platform: string }) {
  const normalized = String(platform || '').toLowerCase()
  if (normalized === 'douyin') {
    return (
      <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-slate-950 text-white">
        <Music2 size={21} strokeWidth={2.4} aria-hidden="true" />
      </span>
    )
  }
  if (normalized === 'xiaohongshu' || normalized === 'xhs') {
    return (
      <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-red-500 text-[9px] font-bold text-white">
        小红书
      </span>
    )
  }
  if (normalized === 'shipinhao' || normalized === 'wechat_channels') {
    return (
      <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl border border-slate-100 bg-white text-amber-500">
        <InfinityIcon size={27} strokeWidth={2.1} aria-hidden="true" />
      </span>
    )
  }
  return (
    <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-orange-50 text-orange-500">
      <Radio size={21} aria-hidden="true" />
    </span>
  )
}
