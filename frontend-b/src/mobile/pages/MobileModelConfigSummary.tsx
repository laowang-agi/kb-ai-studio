import { useCallback, useEffect, useState } from 'react'
import type { ComponentType } from 'react'
import {
  AlertCircle,
  Image,
  Info,
  Monitor,
  RefreshCw,
  type LucideProps,
} from 'lucide-react'
import { Link } from 'react-router-dom'

import {
  getGeneralSettingsSummary,
  type GeneralSettingsSummary,
  type ModelProviderSummary,
} from '../../api/settings'
import { presentMobileModelStatus } from './mobileDesktopHandoffPresentation'

type SummarySectionProps = {
  title: string
  summary: ModelProviderSummary
  Icon: ComponentType<LucideProps>
}

function TextModelIcon({
  size = 21,
  strokeWidth = 2,
  ...props
}: LucideProps) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={strokeWidth}
      strokeLinecap="round"
      strokeLinejoin="round"
      {...props}
    >
      <rect x="3" y="3" width="18" height="18" rx="2" />
      <path d="M8 8h8M12 8v8" />
    </svg>
  )
}

function loadErrorMessage(error: unknown) {
  return error instanceof Error && error.message.trim()
    ? error.message
    : '模型配置摘要加载失败，请稍后重试。'
}

function SummarySection({
  title,
  summary,
  Icon,
}: SummarySectionProps) {
  const status = presentMobileModelStatus(summary)

  return (
    <section className="overflow-hidden rounded-lg border border-slate-200 bg-white">
      <div className="flex h-[53px] items-center gap-3 px-4">
        <Icon size={21} className="text-violet-600" strokeWidth={2} aria-hidden="true" />
        <h2 className="text-base font-semibold text-slate-950">{title}</h2>
      </div>

      <dl className="divide-y divide-slate-100 px-4">
        <SummaryRow label="服务商" value={summary.provider_name || '未选择'} />
        <SummaryRow label="默认模型" value={summary.model || '未选择'} />
        <div className="flex min-h-12 items-center justify-between gap-4">
          <dt className="text-[13px] text-slate-500">状态</dt>
          <dd className={`min-w-0 truncate text-right text-[13px] font-medium ${status.className}`}>
            {status.label}
          </dd>
        </div>
      </dl>
    </section>
  )
}

function SummaryRow({ label, value }: { label: string; value: string }) {
  return (
    <div className="flex min-h-12 items-center justify-between gap-4">
      <dt className="text-[13px] text-slate-500">{label}</dt>
      <dd className="min-w-0 truncate text-right text-[13px] font-medium text-slate-800" title={value}>
        {value}
      </dd>
    </div>
  )
}

function SummarySkeleton() {
  return (
    <div aria-label="正在加载模型配置摘要" className="space-y-4">
      {Array.from({ length: 2 }, (_, index) => (
        <div key={index} className="overflow-hidden rounded-lg border border-slate-200 bg-white">
          <div className="flex h-[53px] items-center gap-3 px-4">
            <div className="h-5 w-5 animate-pulse rounded bg-violet-100" />
            <div className="h-4 w-20 animate-pulse rounded bg-slate-200" />
          </div>
          <div className="divide-y divide-slate-100 px-4">
            {Array.from({ length: 3 }, (_, row) => (
              <div key={row} className="flex min-h-12 items-center justify-between">
                <div className="h-3 w-14 animate-pulse rounded bg-slate-100" />
                <div className="h-3 w-24 animate-pulse rounded bg-slate-200" />
              </div>
            ))}
          </div>
        </div>
      ))}
    </div>
  )
}

export default function MobileModelConfigSummary() {
  const [summary, setSummary] = useState<GeneralSettingsSummary | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')

  const load = useCallback(async () => {
    setLoading(true)
    setError('')
    try {
      setSummary(await getGeneralSettingsSummary())
    } catch (loadError) {
      setSummary(null)
      setError(loadErrorMessage(loadError))
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    void load()
  }, [load])

  return (
    <div className="px-6 pb-6 pt-4">
      <div className="flex items-center gap-2 text-xs leading-[18px] text-slate-500">
        <Info size={16} className="shrink-0 text-slate-500" aria-hidden="true" />
        <span>手机端仅查看当前生效配置</span>
      </div>

      <div className="mt-[19px]">
        {loading ? (
          <SummarySkeleton />
        ) : error || !summary ? (
          <section
            aria-live="polite"
            className="flex min-h-52 flex-col items-center justify-center rounded-lg border border-slate-200 bg-white px-6 text-center"
          >
            <AlertCircle size={24} className="text-red-500" aria-hidden="true" />
            <h2 className="mt-3 text-base font-semibold text-slate-900">暂时无法读取模型配置</h2>
            <p className="mt-2 text-sm leading-6 text-slate-500">
              {error || '模型配置摘要暂不可用。'}
            </p>
            <button
              type="button"
              onClick={() => void load()}
              className="mt-4 inline-flex min-h-11 items-center gap-2 rounded-lg border border-slate-200 px-4 text-sm font-semibold text-slate-700"
            >
              <RefreshCw size={16} aria-hidden="true" />
              重新加载
            </button>
          </section>
        ) : (
          <div className="space-y-4">
            <SummarySection
              title="文本生成"
              summary={summary.text}
              Icon={TextModelIcon}
            />
            <SummarySection
              title="视觉理解"
              summary={summary.vision}
              Icon={Image}
            />
          </div>
        )}
      </div>

      <section className="mt-[18px] rounded-xl border border-violet-100 bg-violet-50/55 p-4">
        <div className="flex items-start gap-4">
          <span className="flex h-[72px] w-[72px] shrink-0 items-center justify-center rounded-full bg-violet-100/70 text-violet-600">
            <Monitor size={34} strokeWidth={1.8} aria-hidden="true" />
          </span>
          <div className="min-w-0 flex-1">
            <h2 className="text-sm font-semibold leading-5 text-slate-950">
              密钥与连接测试需在电脑端完成
            </h2>
            <p className="mt-1 text-[13px] leading-5 text-slate-500">
              为避免在手机上暴露敏感配置，API Key、Base URL、模型切换和连接测试仅在桌面版提供。
            </p>
            <Link
              to="/download"
              className="group mt-4 flex h-11 w-full items-center justify-center text-sm font-semibold text-violet-700"
            >
              <span className="flex h-10 w-full items-center justify-center rounded-md border border-violet-500 bg-white px-3 transition group-active:bg-violet-50">
                打开桌面版下载
              </span>
            </Link>
          </div>
        </div>
      </section>
    </div>
  )
}
