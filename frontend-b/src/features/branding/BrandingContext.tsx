import { createContext, useContext, useEffect, useMemo, useState, type ReactNode } from 'react'
import {
  DEFAULT_PRODUCT_BRAND,
  getAppBranding,
  type AppBranding,
} from '../../api/settings'
import { useBackendHealth } from '../backend/BackendHealthContext'

type BrandingContextValue = {
  productBrand: string
  copyrightText: string
}

const currentYear = new Date().getFullYear()
const fallbackBranding: BrandingContextValue = {
  productBrand: DEFAULT_PRODUCT_BRAND,
  copyrightText: `© ${currentYear} ${DEFAULT_PRODUCT_BRAND} · 老王讲AI · AI实战圈`,
}

const BrandingContext = createContext<BrandingContextValue>(fallbackBranding)

function normalizeBranding(data: Partial<AppBranding> | null | undefined): BrandingContextValue {
  const productBrand = String(data?.product_brand || DEFAULT_PRODUCT_BRAND).trim() || DEFAULT_PRODUCT_BRAND
  const copyrightText = String(data?.copyright_text || '').trim() || `© ${currentYear} ${productBrand} · 老王讲AI · AI实战圈`
  return { productBrand, copyrightText }
}

export function BrandingProvider({ children }: { children: ReactNode }) {
  const { backendReady } = useBackendHealth()
  const [branding, setBranding] = useState<BrandingContextValue>(fallbackBranding)

  useEffect(() => {
    if (backendReady !== true) return undefined

    let cancelled = false
    getAppBranding()
      .then((data) => {
        if (!cancelled) setBranding(normalizeBranding(data))
      })
      .catch(() => {
        if (!cancelled) setBranding(fallbackBranding)
      })

    return () => {
      cancelled = true
    }
  }, [backendReady])

  const value = useMemo(() => branding, [branding])
  return <BrandingContext.Provider value={value}>{children}</BrandingContext.Provider>
}

export function useBranding() {
  return useContext(BrandingContext)
}
