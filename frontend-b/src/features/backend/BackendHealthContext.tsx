import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { getBackendHealth } from '../../api/health'

type BackendHealthContextValue = {
  backendReady: boolean | null
  checkingBackend: boolean
  disconnectModalOpen: boolean
  checkBackendHealth: () => Promise<boolean>
  closeDisconnectModal: () => void
}

const BackendHealthContext = createContext<BackendHealthContextValue | null>(null)

type HealthCheckOptions = {
  silent?: boolean
}

export const BACKEND_CONNECTION_RESTORED_EVENT = 'kb-ai-backend-connection-restored'
const HEALTH_FAILURE_THRESHOLD = 3

async function runHealthCheck(): Promise<boolean> {
  try {
    return await getBackendHealth()
  } catch {
    return false
  }
}

export function BackendHealthProvider({ children }: { children: ReactNode }) {
  const [backendReady, setBackendReady] = useState<boolean | null>(null)
  const [checkingBackend, setCheckingBackend] = useState(false)
  const [disconnectModalOpen, setDisconnectModalOpen] = useState(false)
  const lastBackendReadyRef = useRef<boolean | null>(null)
  const disconnectModalOpenRef = useRef(false)
  const consecutiveFailuresRef = useRef(0)
  const checkingRef = useRef(false)

  const updateBackendReady = useCallback((nextReady: boolean) => {
    if (lastBackendReadyRef.current !== nextReady) {
      setBackendReady(nextReady)
    }
    lastBackendReadyRef.current = nextReady
  }, [])

  const updateDisconnectModalOpen = useCallback((open: boolean) => {
    if (disconnectModalOpenRef.current === open) return
    disconnectModalOpenRef.current = open
    setDisconnectModalOpen(open)
  }, [])

  const runBackendHealthCheck = useCallback(async ({ silent = false }: HealthCheckOptions = {}) => {
    if (checkingRef.current) {
      return lastBackendReadyRef.current === true
    }

    checkingRef.current = true
    if (!silent) {
      setCheckingBackend(true)
    }
    try {
      const ok = await runHealthCheck()

      if (ok) {
        consecutiveFailuresRef.current = 0
      } else {
        consecutiveFailuresRef.current += 1
      }

      const failureThresholdReached = consecutiveFailuresRef.current >= HEALTH_FAILURE_THRESHOLD

      if (!ok && failureThresholdReached) {
        updateDisconnectModalOpen(true)
      }

      if (ok) {
        const recoveredFromVisibleDisconnect = disconnectModalOpenRef.current
        updateDisconnectModalOpen(false)
        updateBackendReady(true)
        if (recoveredFromVisibleDisconnect) {
          window.dispatchEvent(new Event(BACKEND_CONNECTION_RESTORED_EVENT))
        }
      } else if (lastBackendReadyRef.current !== true || failureThresholdReached) {
        updateBackendReady(false)
      }

      return ok
    } finally {
      checkingRef.current = false
      if (!silent) {
        setCheckingBackend(false)
      }
    }
  }, [updateBackendReady, updateDisconnectModalOpen])

  const checkBackendHealth = useCallback(() => runBackendHealthCheck({ silent: false }), [runBackendHealthCheck])
  const closeDisconnectModal = useCallback(() => updateDisconnectModalOpen(false), [updateDisconnectModalOpen])

  useEffect(() => {
    void runBackendHealthCheck({ silent: false })
    const timer = window.setInterval(() => { void runBackendHealthCheck({ silent: true }) }, 5000)
    return () => window.clearInterval(timer)
  }, [runBackendHealthCheck])

  useEffect(() => {
    const handleOffline = () => {
      consecutiveFailuresRef.current = HEALTH_FAILURE_THRESHOLD
      updateBackendReady(false)
      updateDisconnectModalOpen(true)
    }
    const handleOnline = () => {
      void runBackendHealthCheck({ silent: false })
    }
    window.addEventListener('offline', handleOffline)
    window.addEventListener('online', handleOnline)
    return () => {
      window.removeEventListener('offline', handleOffline)
      window.removeEventListener('online', handleOnline)
    }
  }, [runBackendHealthCheck, updateBackendReady, updateDisconnectModalOpen])

  const value = useMemo(
    () => ({
      backendReady,
      checkingBackend,
      disconnectModalOpen,
      checkBackendHealth,
      closeDisconnectModal,
    }),
    [backendReady, checkingBackend, disconnectModalOpen, checkBackendHealth, closeDisconnectModal],
  )

  return <BackendHealthContext.Provider value={value}>{children}</BackendHealthContext.Provider>
}

export function useBackendHealth() {
  const context = useContext(BackendHealthContext)
  if (!context) {
    throw new Error('useBackendHealth must be used within BackendHealthProvider')
  }
  return context
}
