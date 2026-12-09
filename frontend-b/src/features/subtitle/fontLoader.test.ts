import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { FontInfo, SubtitleTemplateStyle } from '../../api/subtitleTemplate'

vi.stubGlobal('window', {
  location: {
    port: '',
    origin: 'http://localhost',
    protocol: 'http:',
    hostname: 'localhost',
  },
})
vi.stubGlobal('localStorage', {
  getItem: () => null,
  removeItem: () => undefined,
})

const {
  SubtitleFontLoadError,
  collectSubtitleStyleFontRequests,
  ensureSubtitlePreviewFontRequestsLoaded,
  normalizeSubtitleStyleFontIdentifiers,
  resolveSubtitleFontIdentifier,
} = await import('./fontLoader')
const { buildFontDropdownOptions, resolveFontDropdownOption } = await import('./SubtitleStyleEditor')

const FALLBACK_FAMILY = 'Alibaba PuHuiTi 3.0'

function makeFont(family: string, idPrefix: string): FontInfo {
  return {
    display_name: family,
    file_name: family,
    family,
    source: 'project',
    supports_cjk: true,
    files: [400, 700].map((weight) => ({
      id: `${idPrefix}-${weight}`,
      weight,
      style: 'normal',
      url: `/fonts/${idPrefix}-${weight}`,
    })),
  }
}

describe('subtitle preview font loading', () => {
  let fontSet: {
    add: ReturnType<typeof vi.fn>
    delete: ReturnType<typeof vi.fn>
    load: ReturnType<typeof vi.fn>
  }
  let failedFamily: string

  beforeEach(() => {
    failedFamily = ''
    fontSet = {
      add: vi.fn(),
      delete: vi.fn(() => true),
      load: vi.fn(async () => []),
    }
    vi.stubGlobal('document', { fonts: fontSet })
    vi.stubGlobal('FontFace', class MockFontFace {
      family: string
      source: ArrayBuffer
      descriptors: FontFaceDescriptors

      constructor(family: string, source: ArrayBuffer, descriptors: FontFaceDescriptors) {
        this.family = family
        this.source = source
        this.descriptors = descriptors
      }

      async load() {
        if (this.family === failedFamily) throw new Error('invalid font file')
        return this
      }
    })
    vi.stubGlobal('fetch', vi.fn(async () => ({
      ok: true,
      arrayBuffer: async () => new ArrayBuffer(8),
    })))
  })

  it('collects only the weights used by main, title, and keyword text', () => {
    const style = {
      font_name: 'Shared Family',
      bold: false,
      title_enable: true,
      title_font_name: 'Shared Family',
      title_bold: true,
      keyword_enable: true,
      keyword_font_name: 'Keyword Family',
      keyword_bold: true,
    } as SubtitleTemplateStyle

    expect(collectSubtitleStyleFontRequests(style)).toEqual([
      { family: 'Shared Family', weight: 400 },
      { family: 'Shared Family', weight: 700 },
      { family: 'Keyword Family', weight: 700 },
    ])
  })

  it('loads only the requested weight and keeps loaded faces cached', async () => {
    const family = 'Exact Weight Family'
    const fontList = [
      makeFont(family, 'exact-weight'),
      makeFont(FALLBACK_FAMILY, 'exact-fallback'),
    ]

    await ensureSubtitlePreviewFontRequestsLoaded(fontList, [{ family, weight: 700 }], '字幕')
    await ensureSubtitlePreviewFontRequestsLoaded(fontList, [{ family, weight: 700 }], '字幕')

    const requestedUrls = vi.mocked(fetch).mock.calls.map(([url]) => String(url))
    expect(requestedUrls).toEqual([
      'http://localhost/fonts/exact-weight-700',
      'http://localhost/fonts/exact-fallback-700',
    ])
    expect(fontSet.load).toHaveBeenCalledTimes(4)
    expect(fontSet.load.mock.calls.every(([descriptor]) => String(descriptor).startsWith('700 '))).toBe(true)
  })

  it('loads an explicitly selected file even when the bold switch requests another weight', async () => {
    const family = 'Exact File Family'
    const fontList = [
      makeFont(family, 'exact-file'),
      makeFont(FALLBACK_FAMILY, 'exact-file-fallback'),
    ]

    await ensureSubtitlePreviewFontRequestsLoaded(fontList, [{ family: 'exact-file-700', weight: 400 }], '字幕')

    expect(vi.mocked(fetch).mock.calls.map(([url]) => String(url))).toEqual([
      'http://localhost/fonts/exact-file-700',
      'http://localhost/fonts/exact-file-fallback-400',
    ])
  })

  it('waits for the fallback and reports the failed family instead of swallowing the error', async () => {
    const family = 'Broken Preview Family'
    failedFamily = family
    const fontList = [
      makeFont(family, 'broken-preview'),
      makeFont(FALLBACK_FAMILY, 'working-fallback'),
    ]

    const result = ensureSubtitlePreviewFontRequestsLoaded(fontList, [{ family, weight: 400 }], '字幕')

    await expect(result).rejects.toEqual(expect.objectContaining({
      name: 'SubtitleFontLoadError',
      failedFamilies: [family],
    }))
    await expect(result).rejects.toBeInstanceOf(SubtitleFontLoadError)
    expect(vi.mocked(fetch).mock.calls.map(([url]) => String(url))).toContain(
      'http://localhost/fonts/working-fallback-400',
    )
    expect(fontSet.delete).toHaveBeenCalledTimes(1)
  })

  it('shows every font file and maps family values to the regular file', () => {
    const font = makeFont('Weight Summary Family', 'weight-summary')
    const options = buildFontDropdownOptions([font])

    expect(options.map(({ value, label }) => ({ value, label }))).toEqual([
      { value: 'weight-summary-400', label: 'weight-summary-400' },
      { value: 'weight-summary-700', label: 'weight-summary-700' },
    ])
    expect(resolveFontDropdownOption(options, 'Weight Summary Family')?.value).toBe('weight-summary-400')
    expect(resolveFontDropdownOption(buildFontDropdownOptions([font], true), 'Weight Summary Family')?.value).toBe('weight-summary-700')
    expect(resolveFontDropdownOption(buildFontDropdownOptions([font], true), 'weight-summary-400')?.value).toBe('weight-summary-400')
  })

  it('shows the localized library name while preserving the exact font file id', () => {
    const font: FontInfo = {
      display_name: 'AaManYuShouXieTi',
      file_name: 'AaManYuShouXieTi',
      family: 'AaManYuShouXieTi',
      source: 'project',
      supports_cjk: true,
      files: [{ id: 'mayushouxie', display_name: 'Aa漫语手写体', weight: 400, style: 'normal' }],
    }

    expect(buildFontDropdownOptions([font])).toEqual([
      expect.objectContaining({ value: 'mayushouxie', label: 'Aa漫语手写体' }),
    ])
    expect(resolveSubtitleFontIdentifier([font], 'Aa漫语手写体', '', false)).toBe('mayushouxie')
  })

  it('keeps exact file ids and maps legacy family values by requested weight', () => {
    const font = makeFont('Weight Summary Family', 'weight-summary')

    expect(resolveSubtitleFontIdentifier([font], 'weight-summary-400', '', true)).toBe('weight-summary-400')
    expect(resolveSubtitleFontIdentifier([font], 'Weight Summary Family', '', false)).toBe('weight-summary-400')
    expect(resolveSubtitleFontIdentifier([font], 'Weight Summary Family', '', true)).toBe('weight-summary-700')
  })

  it('normalizes every subtitle text role to the exact selected file', () => {
    const font = makeFont('Weight Summary Family', 'weight-summary')
    const style = {
      font_name: 'Weight Summary Family',
      bold: true,
      title_font_name: 'Weight Summary Family',
      title_bold: false,
      keyword_font_name: 'Weight Summary Family',
      keyword_bold: true,
    } as SubtitleTemplateStyle

    const normalized = normalizeSubtitleStyleFontIdentifiers(style, [font])

    expect(normalized.font_name).toBe('weight-summary-700')
    expect(normalized.title_font_name).toBe('weight-summary-400')
    expect(normalized.keyword_font_name).toBe('weight-summary-700')
  })
})
