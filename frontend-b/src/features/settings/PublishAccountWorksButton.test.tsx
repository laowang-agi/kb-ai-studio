import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it, vi } from 'vitest'
import PublishAccountWorksButton, {
  resolvePublishAccountWorksButtonState,
} from './PublishAccountWorksButton'

describe('publish account works button', () => {
  it('keeps the Web control disabled with an explicit desktop-only explanation', () => {
    const html = renderToStaticMarkup(
      <PublishAccountWorksButton
        accountReady
        busy={false}
        desktopRuntimeDetected={false}
        desktopCapabilityChecked
        desktopViewWorksAvailable={false}
        onClick={vi.fn()}
      />,
    )

    expect(html).toContain('disabled=""')
    expect(html).toContain('Web 版不支持查看平台作品，请使用 Windows 或 macOS 桌面版')
  })

  it('fails closed until a desktop build confirms the local capability', () => {
    expect(resolvePublishAccountWorksButtonState({
      accountReady: true,
      busy: false,
      desktopRuntimeDetected: true,
      desktopCapabilityChecked: false,
      desktopViewWorksAvailable: false,
    })).toEqual({
      disabled: true,
      title: '正在确认桌面版查看能力…',
    })

    expect(resolvePublishAccountWorksButtonState({
      accountReady: true,
      busy: false,
      desktopRuntimeDetected: true,
      desktopCapabilityChecked: true,
      desktopViewWorksAvailable: false,
    })).toEqual({
      disabled: true,
      title: '当前桌面版本不支持本机查看作品，请先更新桌面版',
    })
  })

  it('enables a ready account only when the desktop capability is confirmed', () => {
    const html = renderToStaticMarkup(
      <PublishAccountWorksButton
        accountReady
        busy={false}
        desktopRuntimeDetected
        desktopCapabilityChecked
        desktopViewWorksAvailable
        onClick={vi.fn()}
      />,
    )

    expect(html).not.toContain('disabled=""')
    expect(html).toContain('在本机查看作品')
  })

  it('shows a spinner and disables repeat clicks while opening', () => {
    const html = renderToStaticMarkup(
      <PublishAccountWorksButton
        accountReady
        busy
        desktopRuntimeDetected
        desktopCapabilityChecked
        desktopViewWorksAvailable
        onClick={vi.fn()}
      />,
    )

    expect(html).toContain('disabled=""')
    expect(html).toContain('正在本机打开作品页…')
    expect(html).toContain('animate-spin')
  })

  it('enables viewing works directly in web browser when localHostBrowserAvailable is true', () => {
    const html = renderToStaticMarkup(
      <PublishAccountWorksButton
        accountReady
        busy={false}
        desktopRuntimeDetected={false}
        desktopCapabilityChecked
        desktopViewWorksAvailable={false}
        localHostBrowserAvailable
        onClick={vi.fn()}
      />,
    )

    expect(html).not.toContain('disabled=""')
    expect(html).toContain('在本机查看作品')
  })
})
