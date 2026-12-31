import { useEffect, useState } from 'react'

export const MOBILE_LAYOUT_MEDIA_QUERY = '(max-width: 1023px)'

export function mobileUiEnabled() {
  const configured = String(import.meta.env.VITE_MOBILE_UI_ENABLED ?? 'true').trim().toLowerCase()
  return !['0', 'false', 'no', 'off'].includes(configured)
}

function readMobileLayout() {
  if (!mobileUiEnabled() || typeof window === 'undefined' || typeof window.matchMedia !== 'function') {
    return false
  }
  return window.matchMedia(MOBILE_LAYOUT_MEDIA_QUERY).matches
}

export function useMobileLayout() {
  const [mobileLayout, setMobileLayout] = useState(readMobileLayout)

  useEffect(() => {
    if (!mobileUiEnabled()) {
      setMobileLayout(false)
      return
    }
    const media = window.matchMedia(MOBILE_LAYOUT_MEDIA_QUERY)
    const update = () => setMobileLayout(media.matches)
    update()
    if (typeof media.addEventListener === 'function') {
      media.addEventListener('change', update)
      return () => media.removeEventListener('change', update)
    }
    media.addListener(update)
    return () => media.removeListener(update)
  }, [])

  return mobileLayout
}
