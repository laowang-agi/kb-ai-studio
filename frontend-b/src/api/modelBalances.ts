import api from './client'

export type ModelBalanceStatus = 'ok' | 'unconfigured' | 'unsupported' | 'error'

export type ModelBalanceAmount = {
  currency: string
  total_balance: string
  granted_balance: string
  topped_up_balance: string
}

export type ModelBalanceProvider = {
  provider: string
  provider_name: string
  kind: 'text' | 'vision'
  model: string
  configured: boolean
  balance_query_supported: boolean
  status: ModelBalanceStatus
  is_available: boolean | null
  balances: ModelBalanceAmount[]
  message: string
  checked_at: string
  console_url: string
}

export type ModelBalancesResponse = {
  checked_at: string
  cached: boolean
  providers: ModelBalanceProvider[]
}

export async function getAdminModelBalances(forceRefresh = false) {
  return api.get<ModelBalancesResponse>(
    `/api/admin/model-balances?force_refresh=${forceRefresh ? 'true' : 'false'}`,
    {
      forceRefresh: true,
      cacheTtlMs: 0,
      silentError: true,
    },
  )
}
