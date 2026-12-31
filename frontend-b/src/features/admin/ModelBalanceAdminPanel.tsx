import { useCallback, useEffect, useRef, useState } from 'react'
import {
  AlertCircle,
  CheckCircle2,
  CircleDollarSign,
  ExternalLink,
  Gift,
  KeyRound,
  Loader2,
  RefreshCw,
  WalletCards,
} from 'lucide-react'

import {
  getAdminModelBalances,
  type ModelBalanceAmount,
  type ModelBalanceProvider,
  type ModelBalancesResponse,
  type ModelBalanceStatus,
} from '../../api/modelBalances'
import { useToast } from '../feedback/ToastContext'

type ModelBalanceAdminPanelViewProps = {
  response: ModelBalancesResponse | null
  loading: boolean
  refreshing: boolean
  error: string
  onRefresh: () => void
}

type StatusPresentation = {
  label: string
  className: string
}

export default function ModelBalanceAdminPanel() {
  const toast = useToast()
  const [response, setResponse] = useState<ModelBalancesResponse | null>(null)
  const [loading, setLoading] = useState(true)
  const [refreshing, setRefreshing] = useState(false)
  const [error, setError] = useState('')
  const requestIdRef = useRef(0)

  const loadBalances = useCallback(async (forceRefresh: boolean) => {
    const requestId = ++requestIdRef.current
    if (forceRefresh) setRefreshing(true)
    else setLoading(true)
    setError('')

    try {
      const nextResponse = await getAdminModelBalances(forceRefresh)
      if (requestId !== requestIdRef.current) return
      setResponse(nextResponse)
      if (forceRefresh) toast.showSuccess('模型余额已刷新')
    } catch (loadError) {
      if (requestId !== requestIdRef.current) return
      const message = loadError instanceof Error ? loadError.message : '模型余额查询失败'
      setError(message)
      if (forceRefresh) toast.showError(message)
    } finally {
      if (requestId === requestIdRef.current) {
        setLoading(false)
        setRefreshing(false)
      }
    }
  }, [toast])

  useEffect(() => {
    loadBalances(false).catch(() => undefined)
    return () => {
      requestIdRef.current += 1
    }
  }, [loadBalances])

  return (
    <ModelBalanceAdminPanelView
      response={response}
      loading={loading}
      refreshing={refreshing}
      error={error}
      onRefresh={() => loadBalances(true).catch(() => undefined)}
    />
  )
}

export function ModelBalanceAdminPanelView({
  response,
  loading,
  refreshing,
  error,
  onRefresh,
}: ModelBalanceAdminPanelViewProps) {
  return (
    <section className="flex min-h-0 flex-1 flex-col overflow-hidden rounded-2xl border border-slate-200 bg-white">
      <div className="flex flex-wrap items-start justify-between gap-4 border-b border-slate-100 px-6 py-5">
        <div className="flex min-w-0 items-start gap-3">
          <span className="mt-0.5 inline-flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-violet-50 text-violet-600">
            <WalletCards size={20} />
          </span>
          <div className="min-w-0">
            <h2 className="text-lg font-bold text-slate-950">大模型余额</h2>
            <p className="mt-1 text-xs leading-5 text-slate-500">
              查看服务端大模型账号的可用余额；金额由模型平台实时或缓存返回。
            </p>
          </div>
        </div>
        <button
          type="button"
          onClick={onRefresh}
          disabled={loading || refreshing}
          className="inline-flex h-9 items-center gap-2 rounded-xl border border-slate-200 bg-white px-3 text-xs font-semibold text-slate-700 transition hover:border-violet-200 hover:bg-violet-50 hover:text-violet-700 disabled:cursor-not-allowed disabled:opacity-50"
        >
          <RefreshCw size={14} className={refreshing ? 'animate-spin' : ''} />
          {refreshing ? '正在刷新' : '刷新余额'}
        </button>
      </div>

      <div className="custom-scrollbar min-h-0 flex-1 overflow-auto px-6 py-5">
        {error ? (
          <div role="alert" className="mb-4 flex items-start gap-3 rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-800">
            <AlertCircle className="mt-0.5 shrink-0" size={17} />
            <div className="min-w-0">
              <div className="font-semibold">余额查询失败</div>
              <div className="mt-1 break-words text-xs leading-5 text-rose-700">{error}</div>
            </div>
          </div>
        ) : null}

        {loading && !response ? (
          <ModelBalanceLoadingState />
        ) : response ? (
          <div className="space-y-4">
            <BalanceFreshness response={response} />
            {response.providers.length > 0 ? (
              response.providers.map((provider) => (
                <ProviderBalanceSection key={provider.provider} provider={provider} />
              ))
            ) : (
              <div className="rounded-xl border border-dashed border-slate-200 px-5 py-12 text-center">
                <WalletCards className="mx-auto text-slate-300" size={30} />
                <div className="mt-3 text-sm font-semibold text-slate-800">没有可查询的模型平台</div>
                <div className="mt-1 text-xs text-slate-500">请检查服务端模型配置后刷新。</div>
              </div>
            )}
          </div>
        ) : (
          <div className="flex min-h-[300px] flex-col items-center justify-center text-center">
            <AlertCircle className="text-rose-300" size={34} />
            <div className="mt-3 text-sm font-semibold text-slate-900">暂时无法读取模型余额</div>
            <div className="mt-1 max-w-md text-xs leading-5 text-slate-500">请确认后台服务可用后重新查询。</div>
            <button
              type="button"
              onClick={onRefresh}
              disabled={refreshing}
              className="mt-5 inline-flex h-9 items-center gap-2 rounded-xl bg-violet-600 px-4 text-xs font-semibold text-white transition hover:bg-violet-700 disabled:bg-slate-300"
            >
              <RefreshCw size={14} className={refreshing ? 'animate-spin' : ''} />
              重新查询
            </button>
          </div>
        )}
      </div>
    </section>
  )
}

function BalanceFreshness({ response }: { response: ModelBalancesResponse }) {
  return (
    <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 pb-4 text-xs text-slate-500">
      <span>查询时间：{formatCheckedAt(response.checked_at)}</span>
      <span className={`inline-flex items-center gap-1.5 font-medium ${response.cached ? 'text-amber-700' : 'text-emerald-700'}`}>
        <span className={`h-1.5 w-1.5 rounded-full ${response.cached ? 'bg-amber-500' : 'bg-emerald-500'}`} />
        {response.cached ? '缓存结果，可手动刷新' : '平台最新结果'}
      </span>
    </div>
  )
}

function ProviderBalanceSection({ provider }: { provider: ModelBalanceProvider }) {
  const status = providerStatusPresentation(provider.status, provider.is_available)
  const modelLabel = provider.model || modelKindLabel(provider.kind)

  return (
    <article
      data-provider={provider.provider}
      data-provider-status={provider.status}
      className="overflow-hidden rounded-2xl border border-slate-200 bg-slate-50/50"
    >
      <div className="flex flex-wrap items-start justify-between gap-3 border-b border-slate-200 bg-white px-5 py-4">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <h3 className="text-base font-bold text-slate-950">{provider.provider_name || provider.provider}</h3>
            <span className={`inline-flex rounded-full px-2 py-1 text-[11px] font-semibold ${status.className}`}>
              {status.label}
            </span>
          </div>
          <p className="mt-1 text-xs text-slate-500">{modelLabel || '服务端模型账号'}</p>
        </div>
        {provider.status !== 'unsupported' && safeConsoleUrl(provider.console_url) ? (
          <a
            href={provider.console_url}
            target="_blank"
            rel="noreferrer"
            className="inline-flex h-8 items-center gap-1.5 rounded-lg px-2 text-xs font-semibold text-violet-700 transition hover:bg-violet-50"
          >
            官方控制台 <ExternalLink size={13} />
          </a>
        ) : null}
      </div>

      <div className="p-5">
        {provider.status === 'ok' && provider.balances.length > 0 ? (
          <div className="grid gap-4 xl:grid-cols-2">
            {provider.balances.map((balance) => (
              <CurrencyBalance key={`${provider.provider}-${balance.currency}`} balance={balance} />
            ))}
          </div>
        ) : (
          <ProviderUnavailableState provider={provider} />
        )}

        {provider.status === 'ok' && provider.message ? (
          <p className="mt-4 border-t border-slate-200 pt-3 text-xs leading-5 text-slate-500">{provider.message}</p>
        ) : null}
      </div>
    </article>
  )
}

function CurrencyBalance({ balance }: { balance: ModelBalanceAmount }) {
  const currency = String(balance.currency || '').toUpperCase() || '余额'
  return (
    <div className="rounded-xl border border-slate-200 bg-white px-5 py-4 shadow-sm shadow-slate-100/60">
      <div className="flex items-center justify-between gap-3">
        <span className="text-xs font-semibold tracking-wide text-slate-500">{currency} 可用总额</span>
        <CircleDollarSign size={17} className="text-emerald-500" />
      </div>
      <div className="mt-3 break-all text-3xl font-bold tracking-tight text-slate-950">
        {formatBalance(balance.total_balance, currency)}
      </div>
      <div className="mt-5 grid grid-cols-2 divide-x divide-slate-100 border-t border-slate-100 pt-4">
        <div className="pr-4">
          <div className="flex items-center gap-1.5 text-xs text-slate-500">
            <WalletCards size={13} />充值余额
          </div>
          <div className="mt-1.5 break-all text-sm font-bold text-slate-800">
            {formatBalance(balance.topped_up_balance, currency)}
          </div>
        </div>
        <div className="pl-4">
          <div className="flex items-center gap-1.5 text-xs text-slate-500">
            <Gift size={13} />赠送余额
          </div>
          <div className="mt-1.5 break-all text-sm font-bold text-slate-800">
            {formatBalance(balance.granted_balance, currency)}
          </div>
        </div>
      </div>
    </div>
  )
}

function ProviderUnavailableState({ provider }: { provider: ModelBalanceProvider }) {
  const isUnsupported = provider.status === 'unsupported' || !provider.balance_query_supported
  const isUnconfigured = provider.status === 'unconfigured' || !provider.configured
  const Icon = isUnconfigured ? KeyRound : isUnsupported ? ExternalLink : AlertCircle
  const title = isUnconfigured
    ? '尚未配置查询密钥'
    : isUnsupported
      ? '暂不支持接口查询余额'
      : '平台余额查询失败'
  const fallbackMessage = isUnsupported
    ? '当前模型 Key 不能用于查询平台账户余额，请前往官方控制台查看。'
    : isUnconfigured
      ? '请先在服务器模型配置中填写 API Key。'
      : '平台暂时没有返回余额，请稍后手动刷新。'

  return (
    <div className="flex flex-col items-center px-4 py-8 text-center">
      <span className={`inline-flex h-11 w-11 items-center justify-center rounded-full ${isUnsupported ? 'bg-amber-100 text-amber-700' : isUnconfigured ? 'bg-slate-200 text-slate-600' : 'bg-rose-100 text-rose-700'}`}>
        <Icon size={20} />
      </span>
      <div className="mt-3 text-sm font-bold text-slate-900">{title}</div>
      <p className="mt-1 max-w-xl text-xs leading-5 text-slate-500">{provider.message || fallbackMessage}</p>
      {isUnsupported && safeConsoleUrl(provider.console_url) ? (
        <a
          href={provider.console_url}
          target="_blank"
          rel="noreferrer"
          className="mt-4 inline-flex h-9 items-center gap-2 rounded-xl bg-violet-600 px-4 text-xs font-semibold text-white transition hover:bg-violet-700"
        >
          前往官方控制台查看 <ExternalLink size={13} />
        </a>
      ) : null}
    </div>
  )
}

function ModelBalanceLoadingState() {
  return (
    <div aria-label="正在查询模型余额" className="space-y-4">
      <div className="flex items-center gap-2 text-sm font-semibold text-slate-700">
        <Loader2 className="animate-spin text-violet-600" size={17} />
        正在查询模型余额
      </div>
      {[0, 1].map((item) => (
        <div key={item} className="animate-pulse overflow-hidden rounded-2xl border border-slate-200">
          <div className="h-16 border-b border-slate-100 bg-slate-50" />
          <div className="space-y-3 p-5">
            <div className="h-4 w-28 rounded bg-slate-100" />
            <div className="h-10 w-48 rounded bg-slate-100" />
            <div className="h-4 w-full rounded bg-slate-100" />
          </div>
        </div>
      ))}
    </div>
  )
}

export function providerStatusPresentation(status: ModelBalanceStatus, isAvailable: boolean | null): StatusPresentation {
  if (status === 'ok' && isAvailable === true) return { label: '账户可用', className: 'bg-emerald-50 text-emerald-700' }
  if (status === 'ok' && isAvailable === false) return { label: '账户不可用', className: 'bg-amber-50 text-amber-700' }
  if (status === 'ok') return { label: '可用状态未知', className: 'bg-slate-100 text-slate-600' }
  if (status === 'unconfigured') return { label: '未配置', className: 'bg-slate-100 text-slate-600' }
  if (status === 'unsupported') return { label: '需控制台查看', className: 'bg-amber-50 text-amber-700' }
  return { label: '查询失败', className: 'bg-rose-50 text-rose-700' }
}

function modelKindLabel(kind: string) {
  if (kind === 'text') return '文本大模型'
  if (kind === 'vision') return '视觉多模态模型'
  return kind
}

function safeConsoleUrl(value: string) {
  return /^https:\/\//i.test(String(value || '').trim())
}

function formatCheckedAt(value: string) {
  if (!value) return '尚未查询'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return value
  return date.toLocaleString('zh-CN', { hour12: false })
}

export function formatBalance(value: string, currency: string) {
  const raw = String(value ?? '').trim()
  if (!raw) return '--'
  const matched = raw.match(/^([+-]?)(\d+)(?:\.(\d*))?$/)
  const amount = matched
    ? `${matched[1]}${matched[2].replace(/\B(?=(\d{3})+(?!\d))/g, ',')}.${(matched[3] || '').padEnd(2, '0')}`
    : raw
  if (currency === 'CNY') return `¥${amount}`
  if (currency === 'USD') return `$${amount}`
  return `${currency} ${amount}`.trim()
}
