import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import LazyThumb from './LazyThumb'

describe('LazyThumb', () => {
  it('renders a standard lazy image element when src is provided', () => {
    const html = renderToStaticMarkup(
      <LazyThumb src="/api/digital-humans/demo/thumb" alt="演示分身" className="h-24 w-24 object-cover" />,
    )

    expect(html).toContain('<img')
    expect(html).toContain('src="/api/digital-humans/demo/thumb"')
    expect(html).toContain('alt="演示分身"')
    expect(html).not.toContain('data-lazy-thumb-fallback="true"')
  })

  it('renders a clean placeholder instead of a broken image when src is empty', () => {
    const html = renderToStaticMarkup(
      <LazyThumb
        src=""
        alt="缺失缩略图"
        className="h-24 w-24 object-cover group-hover:scale-105"
        fallbackLabel="暂无画面"
      />,
    )

    expect(html).not.toContain('<img')
    expect(html).toContain('data-lazy-thumb-fallback="true"')
    expect(html).toContain('aria-label="缺失缩略图"')
    expect(html).toContain('暂无画面')
    expect(html).not.toContain('object-cover')
    expect(html).not.toContain('group-hover:scale-105')
  })
})
