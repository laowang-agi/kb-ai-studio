import {
  useCallback,
  useEffect,
  useRef,
  useState,
} from 'react'
import {
  useBlocker,
  type BlockerFunction,
  type Location,
} from 'react-router-dom'

type ComparableLocation = Pick<Location, 'pathname' | 'search' | 'hash'>

export function shouldBlockMobileAsyncNavigation(
  shouldFlush: boolean,
  currentLocation: ComparableLocation,
  nextLocation: ComparableLocation,
) {
  if (!shouldFlush) return false
  return (
    currentLocation.pathname !== nextLocation.pathname
    || currentLocation.search !== nextLocation.search
    || currentLocation.hash !== nextLocation.hash
  )
}

type MobileAsyncNavigationGuardOptions = {
  shouldFlush: boolean
  flush: () => Promise<void>
  onFlushError: (error: unknown) => void
}

type MobileAsyncNavigationGuardResult = {
  navigationPending: boolean
  navigateAfterFlush: (navigation: () => void) => Promise<boolean>
}

/**
 * Holds SPA navigation until the latest editor snapshot is durable.
 *
 * Router POP transitions (browser/Android back) are flushed automatically.
 * Explicit header actions should call navigateAfterFlush so their loading state
 * starts immediately and the one successful navigation is not flushed twice.
 */
export default function useMobileAsyncNavigationGuard({
  shouldFlush,
  flush,
  onFlushError,
}: MobileAsyncNavigationGuardOptions): MobileAsyncNavigationGuardResult {
  const bypassNextNavigationRef = useRef(false)
  const blockedFlushRef = useRef(false)
  const explicitFlushRef = useRef(false)
  const mountedRef = useRef(true)
  const shouldFlushRef = useRef(shouldFlush)
  const flushRef = useRef(flush)
  const onFlushErrorRef = useRef(onFlushError)
  const [navigationPending, setNavigationPending] = useState(false)

  shouldFlushRef.current = shouldFlush
  flushRef.current = flush
  onFlushErrorRef.current = onFlushError

  useEffect(() => {
    mountedRef.current = true
    return () => {
      mountedRef.current = false
    }
  }, [])

  const blocker = useBlocker(useCallback<BlockerFunction>(({
    currentLocation,
    nextLocation,
  }) => {
    if (bypassNextNavigationRef.current) {
      bypassNextNavigationRef.current = false
      return false
    }
    return shouldBlockMobileAsyncNavigation(
      shouldFlush,
      currentLocation,
      nextLocation,
    )
  }, [shouldFlush]))

  useEffect(() => {
    if (!shouldFlush) return
    const handleBeforeUnload = (event: BeforeUnloadEvent) => {
      event.preventDefault()
      event.returnValue = ''
    }
    window.addEventListener('beforeunload', handleBeforeUnload)
    return () => window.removeEventListener('beforeunload', handleBeforeUnload)
  }, [shouldFlush])

  useEffect(() => {
    if (blocker.state !== 'blocked' || blockedFlushRef.current) return
    blockedFlushRef.current = true
    setNavigationPending(true)
    const blockedTransition = blocker

    void flushRef.current()
      .then(() => {
        if (blockedTransition.state === 'blocked') blockedTransition.proceed()
      })
      .catch((error) => {
        if (blockedTransition.state === 'blocked') blockedTransition.reset()
        onFlushErrorRef.current(error)
      })
      .finally(() => {
        blockedFlushRef.current = false
        if (mountedRef.current) setNavigationPending(false)
      })
  }, [blocker])

  const navigateAfterFlush = useCallback(async (navigation: () => void) => {
    if (explicitFlushRef.current || blockedFlushRef.current) return false
    explicitFlushRef.current = true
    setNavigationPending(true)
    try {
      if (shouldFlushRef.current) await flushRef.current()
      bypassNextNavigationRef.current = true
      try {
        navigation()
      } finally {
        window.setTimeout(() => {
          bypassNextNavigationRef.current = false
        }, 0)
      }
      return true
    } catch (error) {
      onFlushErrorRef.current(error)
      return false
    } finally {
      explicitFlushRef.current = false
      if (mountedRef.current) setNavigationPending(false)
    }
  }, [])

  return { navigationPending, navigateAfterFlush }
}
