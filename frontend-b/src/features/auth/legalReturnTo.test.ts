import { describe, expect, it } from 'vitest'

import { legalDocumentHref, sanitizeLegalReturnTo } from './legalReturnTo'

describe('sanitizeLegalReturnTo', () => {
  it('keeps internal application paths and query strings', () => {
    expect(sanitizeLegalReturnTo('/auth?mode=register')).toBe('/auth?mode=register')
    expect(sanitizeLegalReturnTo('/creation?project=%E6%B5%8B%E8%AF%95&step=3')).toBe(
      '/creation?project=%E6%B5%8B%E8%AF%95&step=3',
    )
  })

  it.each([
    'https://evil.example/path',
    '//evil.example/path',
    '/\\evil.example/path',
    '/%5cevil.example/path',
    '/%2f%2fevil.example/path',
    'javascript:alert(1)',
    '/%250d%250aLocation%3A%2520https%3A%2F%2Fevil.example',
  ])('rejects unsafe return target %s', (value) => {
    expect(sanitizeLegalReturnTo(value)).toBe('/home')
  })

  it('builds a legal document link with a safe encoded return path', () => {
    expect(legalDocumentHref('terms', '/auth?mode=register')).toBe(
      '/legal/terms?returnTo=%2Fauth%3Fmode%3Dregister',
    )
  })
})
