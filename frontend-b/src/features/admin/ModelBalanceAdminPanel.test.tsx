import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it, vi } from 'vitest'

vi.mock('../../api/modelBalances', () => ({
  getAdminModelBalances: vi.fn(),
}))
vi.mock('../feedback/ToastContext', () => ({
  useToast: () => ({
    showSuccess: vi.fn(),
    showError: vi.fn(),
  }),
}))

import type { ModelBalanceProvider, ModelBalancesResponse } from '../../api/modelBalances'
import {
  formatBalance,
  ModelBalanceAdminPanelView,
  providerStatusPresentation,
} from './ModelBalanceAdminPanel'

function provider(patch: Partial<ModelBalanceProvider> = {}): ModelBalanceProvider {
  return {
    provider: 'deepseek',
    provider_name: 'DeepSeek',
    kind: 'text',
    model: 'deepseek-chat',
    configured: true,
    balance_query_supported: true,
    status: 'ok',
    is_available: true,
    balances: [{
      currency: 'CNY',
      total_balance: '128.50',
      granted_balance: '8.50',
      topped_up_balance: '120.00',
    }],
    message: '账户余额查询成功',
    checked_at: '2026-08-11T09:30:00Z',
    console_url: 'https://platform.deepseek.com/usage',
    ...patch,
  }
}

function response(providers: ModelBalanceProvider[], cached = false): ModelBalancesResponse {
  return {
    checked_at: '2026-08-11T09:30:00Z',
    cached,
    providers,
  }
}

function render(options: {
  response?: ModelBalancesResponse | null
  loading?: boolean
  refreshing?: boolean
  error?: string
} = {}) {
  return renderToStaticMarkup(
    <ModelBalanceAdminPanelView
      response={options.response === undefined ? response([provider()]) : options.response}
      loading={options.loading ?? false}
      refreshing={options.refreshing ?? false}
      error={options.error ?? ''}
      onRefresh={vi.fn()}
    />,
  )
}

describe('ModelBalanceAdminPanelView', () => {
  it('shows total, topped-up and granted DeepSeek balances for every currency', () => {
    const deepSeek = provider({
      balances: [
        {
          currency: 'CNY',
          total_balance: '128.50',
          granted_balance: '8.50',
          topped_up_balance: '120.00',
        },
        {
          currency: 'USD',
          total_balance: '6.25',
          granted_balance: '1.00',
          topped_up_balance: '5.25',
        },
      ],
    })
    const html = render({ response: response([deepSeek]) })

    expect(html).toContain('data-provider="deepseek"')
    expect(html).toContain('data-provider-status="ok"')
    expect(html).toContain('账户可用')
    expect(html).toContain('CNY 可用总额')
    expect(html).toContain('¥128.50')
    expect(html).toContain('USD 可用总额')
    expect(html).toContain('$6.25')
    expect(html).toContain('充值余额')
    expect(html).toContain('赠送余额')
  })

  it('states that Youyun balance lookup is unsupported and sends admins to its official console', () => {
    const youyun = provider({
      provider: 'youyun',
      provider_name: '优云智算',
      kind: 'vision',
      model: 'glm-5.3-flash',
      configured: true,
      balance_query_supported: false,
      status: 'unsupported',
      is_available: null,
      balances: [],
      message: 'ModelVerse Key 暂不支持查询账户余额，请前往官方控制台查看。',
      console_url: 'https://console.ucloud.cn/',
    })
    const html = render({ response: response([youyun]) })

    expect(html).toContain('data-provider-status="unsupported"')
    expect(html).toContain('暂不支持接口查询余额')
    expect(html).toContain('ModelVerse Key 暂不支持查询账户余额')
    expect(html).toContain('前往官方控制台查看')
    expect(html).toContain('href="https://console.ucloud.cn/"')
    expect(html).not.toContain('可用总额')
  })

  it('keeps unconfigured and request-error states explicit', () => {
    const unconfigured = provider({
      configured: false,
      status: 'unconfigured',
      is_available: null,
      balances: [],
      message: '',
      console_url: '',
    })
    const unconfiguredHtml = render({ response: response([unconfigured]) })
    expect(unconfiguredHtml).toContain('尚未配置查询密钥')
    expect(unconfiguredHtml).toContain('服务器模型配置')

    const failedHtml = render({ response: null, error: '服务连接超时' })
    expect(failedHtml).toContain('余额查询失败')
    expect(failedHtml).toContain('服务连接超时')
    expect(failedHtml).toContain('重新查询')
  })

  it('shows loading and manual-refresh states without presenting a stale amount as loading', () => {
    const loadingHtml = render({ response: null, loading: true })
    expect(loadingHtml).toContain('正在查询模型余额')
    expect(loadingHtml).not.toContain('¥128.50')

    const refreshingHtml = render({ refreshing: true, response: response([provider()], true) })
    expect(refreshingHtml).toContain('正在刷新')
    expect(refreshingHtml).toContain('disabled=""')
    expect(refreshingHtml).toContain('缓存结果，可手动刷新')
    expect(refreshingHtml).toContain('¥128.50')
  })
})

describe('model balance presentation helpers', () => {
  it('formats supported currencies and maps non-available accounts honestly', () => {
    expect(formatBalance('12.5', 'CNY')).toBe('¥12.50')
    expect(formatBalance('3', 'USD')).toBe('$3.00')
    expect(formatBalance('7.25', 'EUR')).toBe('EUR 7.25')
    expect(formatBalance('12345678901234567890.123456789', 'CNY')).toBe('¥12,345,678,901,234,567,890.123456789')
    expect(providerStatusPresentation('ok', false).label).toBe('账户不可用')
    expect(providerStatusPresentation('error', null).label).toBe('查询失败')
  })
})
