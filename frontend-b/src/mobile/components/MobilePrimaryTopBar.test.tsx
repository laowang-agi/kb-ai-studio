import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'

import MobilePrimaryTopBar, {
  MOBILE_PRIMARY_TOP_BAR_CONTENT_HEIGHT,
  mobilePrimaryTopBarActionClassName,
} from './MobilePrimaryTopBar'

describe('MobilePrimaryTopBar', () => {
  it('locks the shared primary header geometry and touch target', () => {
    const markup = renderToStaticMarkup(
      <MobilePrimaryTopBar
        page="tasks"
        title="任务中心"
        actions={<button type="button">刷新</button>}
      />,
    )

    expect(MOBILE_PRIMARY_TOP_BAR_CONTENT_HEIGHT).toBe(56)
    expect(mobilePrimaryTopBarActionClassName).toContain('h-11')
    expect(mobilePrimaryTopBarActionClassName).toContain('w-11')
    expect(markup).toContain('data-mobile-primary-header="tasks"')
    expect(markup).toContain('data-mobile-top-bar="primary"')
    expect(markup).toContain('data-mobile-top-bar-content-height="56"')
    expect(markup).toContain('h-14')
    expect(markup).toContain('px-3')
    expect(markup).toContain('min-[360px]:px-4')
    expect(markup).toContain('relative shrink-0')
    expect(markup).not.toContain('sticky top-0')
    expect(markup).toContain('text-[18px]')
    expect(markup).toContain('data-mobile-primary-header-actions')
  })

  it('uses the same geometry for sticky page-owned headers', () => {
    const markup = renderToStaticMarkup(
      <MobilePrimaryTopBar page="works" title="作品" sticky />,
    )

    expect(markup).toContain('sticky top-0')
    expect(markup).not.toContain('relative shrink-0')
    expect(markup).not.toContain('data-mobile-primary-header-actions')
  })

  it('keeps the home brand as the only title-size variant', () => {
    const markup = renderToStaticMarkup(
      <MobilePrimaryTopBar page="home" title="KB 口播" titleTone="brand" />,
    )

    expect(markup).toContain('text-[19px]')
    expect(markup).not.toContain('text-[18px]')
  })
})
