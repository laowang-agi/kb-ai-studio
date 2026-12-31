const FALLBACK_RETURN_TO = '/home'
const MAX_RETURN_TO_LENGTH = 2048
const BASE_ORIGIN = 'https://kb-mobile.invalid'

function decodeForValidation(value: string) {
  let current = value
  for (let index = 0; index < 2; index += 1) {
    try {
      const decoded = decodeURIComponent(current)
      if (decoded === current) break
      current = decoded
    } catch {
      return ''
    }
  }
  return current
}

function isUnsafeCandidate(value: string) {
  if (!value || value.length > MAX_RETURN_TO_LENGTH) return true
  if (!value.startsWith('/') || value.startsWith('//')) return true
  if (value.includes('\\') || /[\u0000-\u001f\u007f]/.test(value)) return true
  const decoded = decodeForValidation(value)
  if (!decoded || !decoded.startsWith('/') || decoded.startsWith('//')) return true
  if (decoded.includes('\\') || /[\u0000-\u001f\u007f]/.test(decoded)) return true
  return false
}

export function sanitizeLegalReturnTo(
  value: string | null | undefined,
  fallback = FALLBACK_RETURN_TO,
) {
  const candidate = String(value || '').trim()
  if (isUnsafeCandidate(candidate)) return fallback
  try {
    const url = new URL(candidate, BASE_ORIGIN)
    if (url.origin !== BASE_ORIGIN || url.username || url.password) return fallback
    return `${url.pathname}${url.search}${url.hash}`
  } catch {
    return fallback
  }
}

export function legalDocumentHref(documentKey: string, returnTo: string) {
  const params = new URLSearchParams()
  params.set('returnTo', sanitizeLegalReturnTo(returnTo))
  return `/legal/${encodeURIComponent(documentKey)}?${params.toString()}`
}
