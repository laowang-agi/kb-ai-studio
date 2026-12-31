import { useEffect, useMemo, useState } from 'react'
import { API_BASE_URL, getAuthHeaders } from '../../api/client'
import {
  getSubtitleFallbackFontFamily,
  type FontFileInfo,
  type FontInfo,
  type SubtitleTemplateStyle,
} from '../../api/subtitleTemplate'

const DEFAULT_LOAD_WEIGHTS = [400]
const FONT_SAMPLE_TEXT = '字幕预览 Aa123'

const loadedFaces = new Set<string>()
const loadingFaces = new Map<string, Promise<void>>()

export type SubtitlePreviewFontRequest = {
  family: string
  weight: number
}

export class SubtitleFontLoadError extends Error {
  readonly failedFamilies: string[]

  constructor(failedFamilies: string[]) {
    const uniqueFamilies = dedupeFontNames(failedFamilies)
    super(`字体加载失败: ${uniqueFamilies.join('、')}`)
    this.name = 'SubtitleFontLoadError'
    this.failedFamilies = uniqueFamilies
  }
}

function normalizeFontName(value: unknown): string {
  return String(value || '').trim()
}

function normalizeFontKey(value: unknown): string {
  return normalizeFontName(value).toLowerCase()
}

export function getFontFamily(font?: FontInfo | null): string {
  return normalizeFontName(font?.family || font?.file_name || font?.display_name)
}

export type SubtitleFontFileMatch = {
  font: FontInfo
  file: FontFileInfo
}

export function findSubtitleFontFileMatch(
  fontList: FontInfo[],
  requestedFont: string | undefined | null,
): SubtitleFontFileMatch | null {
  const normalized = normalizeFontKey(requestedFont)
  if (!normalized) return null
  for (const font of fontList) {
    const file = (font.files || []).find((candidate) => normalizeFontKey(candidate.id) === normalized)
    if (file) return { font, file }
  }
  for (const font of fontList) {
    const file = (font.files || []).find((candidate) => normalizeFontKey(candidate.display_name) === normalized)
    if (file) return { font, file }
  }
  return null
}

export function resolveSubtitleFontIdentifier(
  fontList: FontInfo[],
  requestedFont: string | undefined | null,
  fallbackFont: string | undefined | null,
  bold = false,
): string {
  const targetWeight = bold ? 700 : 400
  const resolveKnownFont = (value: string) => {
    const normalized = normalizeFontKey(value)
    if (!normalized) return ''

    for (const font of fontList) {
      const files = font.files || []
      const exactFile = files.find((file) => normalizeFontKey(file.id) === normalized)
      if (exactFile?.id) return exactFile.id

      const displayMatches = files.filter((file) => normalizeFontKey(file.display_name) === normalized)
      const displayFile = selectFilesForWeights(displayMatches, [targetWeight])[0]
      if (displayFile?.id) return displayFile.id
    }

    const family = fontList.find((font) => [
      font.file_name,
      font.display_name,
      font.family,
    ].some((candidate) => normalizeFontKey(candidate) === normalized))
    if (!family) return ''

    const representative = selectFilesForWeights(family.files || [], [targetWeight])[0]
    return representative?.id || getFontFamily(family)
  }

  const requested = normalizeFontName(requestedFont)
  const fallback = normalizeFontName(fallbackFont)
  return resolveKnownFont(requested) || resolveKnownFont(fallback) || fallback || requested
}

export function resolveSubtitleFontDisplayName(
  fontList: FontInfo[],
  requestedFont: string | undefined | null,
  bold = false,
): string {
  const requested = normalizeFontName(requestedFont)
  const identifier = resolveSubtitleFontIdentifier(fontList, requested, requested, bold)
  const match = findSubtitleFontFileMatch(fontList, identifier)
  return normalizeFontName(match?.file.display_name) || normalizeFontName(match?.file.id) || requested
}

export function normalizeSubtitleStyleFontIdentifiers(
  style: SubtitleTemplateStyle,
  fontList: FontInfo[],
  fallbackStyle?: Partial<SubtitleTemplateStyle> | null,
): SubtitleTemplateStyle {
  const fallbackMain = normalizeFontName(fallbackStyle?.font_name) || getSubtitleFallbackFontFamily()
  const fallbackTitle = normalizeFontName(fallbackStyle?.title_font_name) || fallbackMain
  const fallbackKeyword = normalizeFontName(fallbackStyle?.keyword_font_name) || fallbackMain
  return {
    ...style,
    font_name: resolveSubtitleFontIdentifier(fontList, style.font_name, fallbackMain, Boolean(style.bold)),
    title_font_name: resolveSubtitleFontIdentifier(
      fontList,
      style.title_font_name,
      fallbackTitle,
      Boolean(style.title_bold),
    ),
    keyword_font_name: resolveSubtitleFontIdentifier(
      fontList,
      style.keyword_font_name,
      fallbackKeyword,
      Boolean(style.keyword_bold ?? style.bold),
    ),
  }
}

export function dedupeFontNames(fontNames: string[]) {
  const seen = new Set<string>()
  return fontNames.filter((fontName) => {
    const normalized = normalizeFontKey(fontName)
    if (!normalized || seen.has(normalized)) return false
    seen.add(normalized)
    return true
  })
}

export function findSubtitleFontInfo(fontList: FontInfo[], requestedFont: string | undefined | null): FontInfo | null {
  const raw = normalizeFontName(requestedFont)
  if (!raw) return null
  const normalized = normalizeFontKey(raw)

  const fileMatch = findSubtitleFontFileMatch(fontList, raw)
  if (fileMatch) return fileMatch.font

  return fontList.find((font) => {
    const values = [
      font.file_name,
      font.display_name,
      font.family,
      ...(font.files || []).map((file) => file.id),
      ...(font.files || []).map((file) => file.display_name),
    ].map(normalizeFontKey)
    return values.includes(normalized)
  }) || null
}

export function containsCjkText(text: string): boolean {
  return Array.from(String(text || '')).some((char) => {
    const cp = char.codePointAt(0) || 0
    return (
      (cp >= 0x3400 && cp <= 0x4dbf) ||
      (cp >= 0x4e00 && cp <= 0x9fff) ||
      (cp >= 0xf900 && cp <= 0xfaff)
    )
  })
}

export type EffectiveSubtitleFont = {
  requestedFamily: string
  family: string
  fallbackFamily: string
  fontInfo: FontInfo | null
  usedFallback: boolean
  message: string
  fontStack: string
}

export function resolveEffectiveSubtitleFont(
  fontList: FontInfo[],
  requestedFont: string | undefined | null,
  text = '',
): EffectiveSubtitleFont {
  const fallbackFamily = getSubtitleFallbackFontFamily()
  const requestedFamily = normalizeFontName(requestedFont) || fallbackFamily
  const requestedFileMatch = findSubtitleFontFileMatch(fontList, requestedFamily)
  const requestedInfo = requestedFileMatch?.font || findSubtitleFontInfo(fontList, requestedFamily)
  const requestedResolvedFamily = normalizeFontName(requestedFileMatch?.file.id)
    || getFontFamily(requestedInfo)
    || requestedFamily
  const needsFallback = containsCjkText(text) && requestedInfo?.supports_cjk === false
  const family = needsFallback ? fallbackFamily : requestedResolvedFamily
  const fontInfo = findSubtitleFontInfo(fontList, family) || requestedInfo
  const usedFallback = normalizeFontKey(family) !== normalizeFontKey(requestedResolvedFamily)
  const message = usedFallback ? `所选字体不含中文字形，将以${fallbackFamily}显示` : ''
  const fontStack = usedFallback || normalizeFontKey(family) === normalizeFontKey(fallbackFamily)
    ? `"${family}", sans-serif`
    : `"${family}", "${fallbackFamily}", sans-serif`

  return {
    requestedFamily: requestedResolvedFamily,
    family,
    fallbackFamily,
    fontInfo,
    usedFallback,
    message,
    fontStack,
  }
}

function resolveFontFileUrl(file: FontFileInfo): string {
  const rawUrl = normalizeFontName(file.url)
  const path = rawUrl || `/subtitle/fonts/${encodeURIComponent(file.id)}/file`
  if (/^https?:\/\//i.test(path)) return path
  return `${API_BASE_URL}${path.startsWith('/') ? path : `/${path}`}`
}

function normalizeFontWeight(value: unknown): number {
  const parsed = Number(value)
  return Number.isFinite(parsed) ? Math.min(1000, Math.max(1, Math.round(parsed))) : 400
}

function selectFilesForWeights(files: FontFileInfo[], weights: number[]) {
  if (!files.length) return []
  const selected = new Map<string, FontFileInfo>()
  for (const targetWeight of weights) {
    const match = [...files].sort((left, right) => {
      const leftDistance = Math.abs(Number(left.weight || 400) - targetWeight)
      const rightDistance = Math.abs(Number(right.weight || 400) - targetWeight)
      return leftDistance - rightDistance || String(left.id).localeCompare(String(right.id))
    })[0]
    if (match?.id) selected.set(match.id, match)
  }
  return [...selected.values()]
}

async function loadFontFile(family: string, file: FontFileInfo) {
  if (typeof document === 'undefined' || typeof FontFace === 'undefined' || !document.fonts) return
  const fontKey = `${family}|${file.id}|${file.weight || 400}|${file.style || 'normal'}`
  if (loadedFaces.has(fontKey)) return

  let promise = loadingFaces.get(fontKey)
  if (!promise) {
    promise = (async () => {
      let face: FontFace | null = null
      try {
        const response = await fetch(resolveFontFileUrl(file), {
          headers: getAuthHeaders(),
          credentials: 'include',
        })
        if (!response.ok) throw new Error(`字体加载失败: ${file.id}`)
        const buffer = await response.arrayBuffer()
        face = new FontFace(family, buffer, {
          weight: String(file.weight || 400),
          style: file.style || 'normal',
        })
        document.fonts.add(face)
        await face.load()
        loadedFaces.add(fontKey)
      } catch (error) {
        // A failed FontFace left in the set can keep the requested family in an
        // error state and prevent CSS from falling through to the fallback.
        if (face) document.fonts.delete(face)
        throw error
      }
    })().finally(() => {
      loadingFaces.delete(fontKey)
    })
    loadingFaces.set(fontKey, promise)
  }

  await promise
}

async function loadFontFamily(
  fontList: FontInfo[],
  familyName: string,
  weights: number[],
  text: string,
) {
  const fileMatch = findSubtitleFontFileMatch(fontList, familyName)
  const font = fileMatch?.font || findSubtitleFontInfo(fontList, familyName)
  const family = normalizeFontName(fileMatch?.file.id) || getFontFamily(font) || familyName
  const files = Array.isArray(font?.files) ? font.files.filter((file) => file.id) : []
  const normalizedWeights = [...new Set(weights.map(normalizeFontWeight))]
  const filesToLoad = fileMatch ? [fileMatch.file] : selectFilesForWeights(files, normalizedWeights)
  if (filesToLoad.length) {
    await Promise.all(filesToLoad.map((file) => loadFontFile(family, file)))
  }
  await Promise.all(normalizedWeights.map((weight) =>
    document.fonts.load(`${weight} 16px "${family}"`, text),
  ))
}

async function loadFontRequestMap(
  fontList: FontInfo[],
  familyWeights: Map<string, Set<number>>,
  text: string,
) {
  const requests = [...familyWeights.entries()]
  const results = await Promise.allSettled(requests.map(([family, weights]) =>
    loadFontFamily(fontList, family, [...weights], text),
  ))
  const failedFamilies = results.flatMap((result, index) =>
    result.status === 'rejected' ? [requests[index][0]] : [],
  )
  if (failedFamilies.length) throw new SubtitleFontLoadError(failedFamilies)
}

export async function ensureFontsLoaded(
  fontList: FontInfo[],
  families: string[],
  options?: { text?: string; weights?: number[] },
) {
  if (typeof document === 'undefined' || !document.fonts) return
  const requestedFamilies = dedupeFontNames([
    ...families,
    getSubtitleFallbackFontFamily(),
  ])
  const weights = (options?.weights?.length ? options.weights : DEFAULT_LOAD_WEIGHTS).map(normalizeFontWeight)
  const familyWeights = new Map(requestedFamilies.map((family) => [family, new Set(weights)]))
  await loadFontRequestMap(fontList, familyWeights, options?.text || FONT_SAMPLE_TEXT)
}

export async function ensureSubtitlePreviewFontRequestsLoaded(
  fontList: FontInfo[],
  requests: SubtitlePreviewFontRequest[],
  sampleText = FONT_SAMPLE_TEXT,
) {
  if (typeof document === 'undefined' || !document.fonts) return
  const familyWeights = new Map<string, Set<number>>()
  const addRequest = (family: string, weight: number) => {
    const normalizedFamily = normalizeFontName(family)
    if (!normalizedFamily) return
    const current = familyWeights.get(normalizedFamily) || new Set<number>()
    current.add(normalizeFontWeight(weight))
    familyWeights.set(normalizedFamily, current)
  }

  for (const request of requests) {
    const decision = resolveEffectiveSubtitleFont(fontList, request.family, sampleText)
    addRequest(decision.family, request.weight)
    addRequest(decision.fallbackFamily, request.weight)
  }

  if (!familyWeights.size) return
  await loadFontRequestMap(fontList, familyWeights, sampleText)
}

export function collectSubtitleStyleFontRequests(style?: Partial<SubtitleTemplateStyle> | null) {
  if (!style) return []

  const mainFamily = normalizeFontName(style.font_name)
  const requests: SubtitlePreviewFontRequest[] = [
    { family: mainFamily, weight: style.bold ? 700 : 400 },
  ]
  if (style.title_enable) {
    requests.push({
      family: normalizeFontName(style.title_font_name) || mainFamily,
      weight: style.title_bold ? 700 : 400,
    })
  }
  if (style.keyword_enable) {
    requests.push({
      family: normalizeFontName(style.keyword_font_name) || mainFamily,
      weight: (style.keyword_bold ?? style.bold) ? 700 : 400,
    })
  }

  const seen = new Set<string>()
  return requests.filter((request) => {
    const key = `${normalizeFontKey(request.family)}|${request.weight}`
    if (!request.family || seen.has(key)) return false
    seen.add(key)
    return true
  })
}

export function collectSubtitleStyleFontNames(style?: Partial<SubtitleTemplateStyle> | null) {
  return dedupeFontNames(collectSubtitleStyleFontRequests(style).map((request) => request.family))
}

export function useSubtitlePreviewFontFaces(
  fontList: FontInfo[],
  requests: SubtitlePreviewFontRequest[],
  sampleText = FONT_SAMPLE_TEXT,
) {
  const requestedFontKey = requests.map((request) => `${request.family}:${request.weight}`).join('|')
  const fontKey = useMemo(
    () => fontList.map((font) => `${getFontFamily(font)}:${font.files?.map((file) => `${file.id}:${file.weight || 400}:${file.style || 'normal'}`).join(',')}`).join('|'),
    [fontList],
  )
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<SubtitleFontLoadError | null>(null)

  useEffect(() => {
    if (!fontList.length || typeof document === 'undefined') {
      setLoading(false)
      setError(null)
      return
    }

    let cancelled = false
    if (!requests.length) {
      setLoading(false)
      setError(null)
      return
    }

    setLoading(true)
    setError(null)
    ensureSubtitlePreviewFontRequestsLoaded(fontList, requests, sampleText)
      .then(() => {
        if (!cancelled) setLoading(false)
      })
      .catch((loadError: unknown) => {
        if (cancelled) return
        const normalizedError = loadError instanceof SubtitleFontLoadError
          ? loadError
          : new SubtitleFontLoadError(requests.map((request) => request.family))
        setError(normalizedError)
        setLoading(false)
      })

    return () => {
      cancelled = true
    }
  }, [fontList, fontKey, requestedFontKey, sampleText])

  return {
    ready: !loading,
    loading,
    error,
    failedFamilies: error?.failedFamilies || [],
  }
}
