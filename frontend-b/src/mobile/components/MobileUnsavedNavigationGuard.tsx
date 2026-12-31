import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react'
import {
  useBlocker,
  type BlockerFunction,
  type Location,
} from 'react-router-dom'

import ConfirmDialogB from '../../features/feedback/ConfirmDialogB'

type ComparableLocation = Pick<Location, 'pathname' | 'search' | 'hash'>

export const MOBILE_UNSAVED_LEAVE_COPY = {
  title: '放弃未保存的修改？',
  description: '当前页面还有未保存的内容，离开后这些修改将丢失。',
  cancelLabel: '继续编辑',
  confirmLabel: '放弃修改并离开',
} as const

export function shouldBlockUnsavedNavigation(
  dirty: boolean,
  currentLocation: ComparableLocation,
  nextLocation: ComparableLocation,
) {
  if (!dirty) return false
  return (
    currentLocation.pathname !== nextLocation.pathname
    || currentLocation.search !== nextLocation.search
    || currentLocation.hash !== nextLocation.hash
  )
}

export default function useMobileUnsavedNavigationGuard(dirty: boolean): {
  dialog: ReactNode
  navigateWithoutBlocking: (navigation: () => void) => void
  requestNavigation: (navigation: () => void) => void
} {
  const bypassNextNavigationRef = useRef(false)
  const bypassCleanupTimerRef = useRef<number | null>(null)
  const pendingNavigationRef = useRef<(() => void) | null>(null)
  const [manualPromptOpen, setManualPromptOpen] = useState(false)
  const blocker = useBlocker(useCallback<BlockerFunction>(({
    currentLocation,
    nextLocation,
  }) => {
    if (bypassNextNavigationRef.current) {
      bypassNextNavigationRef.current = false
      if (bypassCleanupTimerRef.current !== null) {
        window.clearTimeout(bypassCleanupTimerRef.current)
        bypassCleanupTimerRef.current = null
      }
      return false
    }
    return shouldBlockUnsavedNavigation(dirty, currentLocation, nextLocation)
  }, [dirty]))

  useEffect(() => {
    if (!dirty) return
    const handleBeforeUnload = (event: BeforeUnloadEvent) => {
      event.preventDefault()
      event.returnValue = ''
    }
    window.addEventListener('beforeunload', handleBeforeUnload)
    return () => window.removeEventListener('beforeunload', handleBeforeUnload)
  }, [dirty])

  const navigateWithoutBlocking = useCallback((navigation: () => void) => {
    if (bypassCleanupTimerRef.current !== null) {
      window.clearTimeout(bypassCleanupTimerRef.current)
    }
    bypassNextNavigationRef.current = true
    navigation()
    // POP navigations notify the router asynchronously. Keep the one-shot
    // bypass alive long enough for that callback, while still clearing it
    // when a same-location navigation is ignored before the blocker runs.
    bypassCleanupTimerRef.current = window.setTimeout(() => {
      bypassNextNavigationRef.current = false
      bypassCleanupTimerRef.current = null
    }, 500)
  }, [])

  const requestNavigation = useCallback((navigation: () => void) => {
    if (!dirty) {
      navigation()
      return
    }
    pendingNavigationRef.current = navigation
    setManualPromptOpen(true)
  }, [dirty])

  useEffect(() => {
    if (dirty) return
    pendingNavigationRef.current = null
    setManualPromptOpen(false)
  }, [dirty])

  useEffect(() => () => {
    if (bypassCleanupTimerRef.current !== null) {
      window.clearTimeout(bypassCleanupTimerRef.current)
    }
  }, [])

  const dialog = (
    <ConfirmDialogB
      open={manualPromptOpen || blocker.state === 'blocked'}
      title={MOBILE_UNSAVED_LEAVE_COPY.title}
      description={MOBILE_UNSAVED_LEAVE_COPY.description}
      cancelLabel={MOBILE_UNSAVED_LEAVE_COPY.cancelLabel}
      confirmLabel={MOBILE_UNSAVED_LEAVE_COPY.confirmLabel}
      tone="primary"
      presentation="unsaved"
      zIndexClassName="z-[180]"
      onConfirm={() => {
        if (manualPromptOpen) {
          const navigation = pendingNavigationRef.current
          pendingNavigationRef.current = null
          setManualPromptOpen(false)
          if (navigation) {
            // ConfirmDialogB owns a temporary history entry while open so the
            // browser Back button dismisses the modal. Let that marker clean
            // itself up before running a requested POP navigation; otherwise
            // navigate(-1) would only remove the dialog marker and leave the
            // editor open.
            window.setTimeout(() => navigateWithoutBlocking(navigation), 50)
          }
          return
        }
        if (blocker.state === 'blocked') blocker.proceed()
      }}
      onCancel={() => {
        if (manualPromptOpen) {
          pendingNavigationRef.current = null
          setManualPromptOpen(false)
          return
        }
        if (blocker.state === 'blocked') blocker.reset()
      }}
    />
  )

  return { dialog, navigateWithoutBlocking, requestNavigation }
}
