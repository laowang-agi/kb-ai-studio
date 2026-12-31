import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'

import MobileTtsSourceSummary from './MobileTtsSourceSummary'

const LONG_SOURCE_TEXT = '世界杯口播测试文案。'.repeat(40)

describe('MobileTtsSourceSummary', () => {
  it('lets the collapsed source preview absorb spare viewport height safely', () => {
    const markup = renderToStaticMarkup(
      <MobileTtsSourceSummary
        characterCount={368}
        expanded={false}
        sourceText={LONG_SOURCE_TEXT}
        onToggle={() => undefined}
      />,
    )

    expect(markup).toContain('aria-expanded="false"')
    expect(markup).toContain('data-mobile-tts-source-summary="true"')
    expect(markup).toContain('data-mobile-tts-source-text="true"')
    expect(markup).toContain('min-h-[62px]')
    expect(markup).toContain('flex-[1_0_62px]')
    expect(markup).toContain('flex min-h-0 flex-col overflow-hidden')
    expect(markup).toContain('min-h-0 flex-1 overflow-hidden whitespace-pre-wrap break-words')
    expect(markup).toContain('-webkit-mask-image:linear-gradient')
    expect(markup).toContain('mask-image:linear-gradient')
    expect(markup).not.toContain('truncate whitespace-nowrap')
  })

  it('reveals the full wrapped source when expanded', () => {
    const markup = renderToStaticMarkup(
      <MobileTtsSourceSummary
        characterCount={368}
        expanded
        sourceText={LONG_SOURCE_TEXT}
        onToggle={() => undefined}
      />,
    )

    expect(markup).toContain('aria-expanded="true"')
    expect(markup).toContain('min-h-[62px]')
    expect(markup).toContain('flex-[1_0_auto]')
    expect(markup).not.toContain('flex-[1_0_62px]')
    expect(markup).toContain('whitespace-pre-wrap break-words')
    expect(markup).not.toContain('mask-image:linear-gradient')
    expect(markup).not.toContain('flex min-h-0 flex-col overflow-hidden')
  })
})
