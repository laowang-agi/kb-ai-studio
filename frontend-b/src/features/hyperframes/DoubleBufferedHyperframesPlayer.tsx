import {
  forwardRef,
  useEffect,
  useImperativeHandle,
  useRef,
  type CSSProperties,
} from 'react'

export type BufferedHyperframesPlayerElement = HTMLElement & {
  iframeElement?: HTMLIFrameElement
  pause?: () => void
  seek?: (time: number) => void
}

export type DoubleBufferedHyperframesPlayerHandle = {
  getActivePlayer: () => BufferedHyperframesPlayerElement | null
  getCandidatePlayer: () => BufferedHyperframesPlayerElement | null
  forEachLivePlayer: (visitor: (player: BufferedHyperframesPlayerElement) => void) => void
}

export type HyperframesPreviewErrorContext = {
  hasActive: boolean
}

type Props = {
  srcdoc: string
  width: number
  height: number
  className?: string
  readyTimeoutMs: number
  prepareCandidate: (player: BufferedHyperframesPlayerElement) => void | Promise<void>
  onActiveChange?: (player: BufferedHyperframesPlayerElement) => void
  onReadyChange?: (ready: boolean) => void
  onError?: (message: string, context: HyperframesPreviewErrorContext) => void
  initializationErrorMessage: string
  loadErrorMessage: string
  timeoutErrorMessage: string
}

type CallbackSnapshot = Pick<
  Props,
  | 'prepareCandidate'
  | 'onActiveChange'
  | 'onReadyChange'
  | 'onError'
  | 'initializationErrorMessage'
  | 'loadErrorMessage'
  | 'timeoutErrorMessage'
>

const playerStyle: CSSProperties = {
  position: 'absolute',
  inset: 0,
  display: 'block',
  width: '100%',
  height: '100%',
  minHeight: 0,
  background: 'transparent',
  pointerEvents: 'none',
}

function isLivePlayer(player: BufferedHyperframesPlayerElement | null) {
  return Boolean(player?.isConnected)
}

export function neutralizeRendererDisplayMessage(value: string) {
  return String(value || '')
    .replace(/HyperFrames/gi, '渲染服务')
    .replace(/\bHF\b/gi, '渲染服务')
}

/**
 * Owns only the HyperFrames player lifecycle. Subtitle and cover keep their
 * separate style/seek/bounds APIs and prepare a candidate through callbacks.
 *
 * A structural srcdoc change is loaded behind the current player. The new
 * iframe waits for HyperFrames ready, document fonts, the caller's latest
 * hot-style patch and seek, then becomes visible on the following animation
 * frame. Showing the candidate and removing the previous player happen in the
 * same JavaScript task, so the browser cannot paint an empty intermediate
 * frame.
 */
export const DoubleBufferedHyperframesPlayer = forwardRef<DoubleBufferedHyperframesPlayerHandle, Props>(
  function DoubleBufferedHyperframesPlayer({
    srcdoc,
    width,
    height,
    className = '',
    readyTimeoutMs,
    prepareCandidate,
    onActiveChange,
    onReadyChange,
    onError,
    initializationErrorMessage,
    loadErrorMessage,
    timeoutErrorMessage,
  }, ref) {
    const hostRef = useRef<HTMLDivElement | null>(null)
    const activePlayerRef = useRef<BufferedHyperframesPlayerElement | null>(null)
    const candidatePlayerRef = useRef<BufferedHyperframesPlayerElement | null>(null)
    const generationRef = useRef(0)
    const callbacksRef = useRef<CallbackSnapshot>({
      prepareCandidate,
      onActiveChange,
      onReadyChange,
      onError,
      initializationErrorMessage,
      loadErrorMessage,
      timeoutErrorMessage,
    })

    callbacksRef.current = {
      prepareCandidate,
      onActiveChange,
      onReadyChange,
      onError,
      initializationErrorMessage,
      loadErrorMessage,
      timeoutErrorMessage,
    }

    useImperativeHandle(ref, () => ({
      getActivePlayer: () => activePlayerRef.current,
      getCandidatePlayer: () => candidatePlayerRef.current,
      forEachLivePlayer: (visitor) => {
        const active = activePlayerRef.current
        const candidate = candidatePlayerRef.current
        if (isLivePlayer(active)) visitor(active!)
        if (candidate !== active && isLivePlayer(candidate)) visitor(candidate!)
      },
    }), [])

    useEffect(() => {
      const host = hostRef.current
      const generation = ++generationRef.current
      if (!host || !srcdoc) {
        if (!isLivePlayer(activePlayerRef.current)) callbacksRef.current.onReadyChange?.(false)
        return
      }

      let disposed = false
      let settled = false
      let initializing = false
      let loadListenersAttached = false
      let activationFrame: number | null = null
      let readyTimer: number | null = null
      const player = document.createElement('hyperframes-player') as BufferedHyperframesPlayerElement

      candidatePlayerRef.current = player
      player.dataset.hfBufferRole = 'candidate'
      player.dataset.hfBufferGeneration = String(generation)
      player.setAttribute('aria-hidden', 'true')
      player.setAttribute('width', String(width || 1080))
      player.setAttribute('height', String(height || 1920))
      player.setAttribute('muted', '')
      player.setAttribute('audio-locked', '')
      player.removeAttribute('controls')
      Object.assign(player.style, playerStyle, {
        visibility: 'hidden',
        opacity: '0',
      })
      host.appendChild(player)

      if (!isLivePlayer(activePlayerRef.current)) callbacksRef.current.onReadyChange?.(false)

      const detachLoadListeners = () => {
        if (!loadListenersAttached) return
        loadListenersAttached = false
        player.removeEventListener('ready', handleReady)
        player.removeEventListener('error', handleError)
        player.dataset.hfLoadListenerCount = '0'
        if (readyTimer !== null) {
          window.clearTimeout(readyTimer)
          readyTimer = null
        }
      }

      const removeCandidate = () => {
        if (candidatePlayerRef.current === player) candidatePlayerRef.current = null
        player.remove()
      }

      const fail = (message: string) => {
        if (disposed || settled) return
        settled = true
        detachLoadListeners()
        if (activationFrame !== null) {
          window.cancelAnimationFrame(activationFrame)
          activationFrame = null
        }
        removeCandidate()
        const hasActive = isLivePlayer(activePlayerRef.current)
        // Replacement failure is reported, but the last known-good frame and
        // ready=true remain authoritative. Only an initial failure lowers the
        // ready state because it has no fallback frame.
        if (!hasActive) {
          callbacksRef.current.onReadyChange?.(false)
        }
        callbacksRef.current.onError?.(neutralizeRendererDisplayMessage(message), { hasActive })
      }

      async function handleReady() {
        if (disposed || settled || initializing || candidatePlayerRef.current !== player) return
        initializing = true
        try {
          player.pause?.()
          const iframe = player.iframeElement
          if (iframe) {
            iframe.style.background = 'transparent'
            iframe.setAttribute('allowtransparency', 'true')
            await iframe.contentDocument?.fonts?.ready
          }
          if (disposed || settled || candidatePlayerRef.current !== player) return
          player.shadowRoot?.querySelectorAll<HTMLElement>('[part="container"], .container, iframe').forEach((element) => {
            element.style.background = 'transparent'
          })
          // The business callback reads refs at execution time, therefore a
          // style/currentTime update made while fonts load is included here.
          await callbacksRef.current.prepareCandidate(player)
          if (disposed || settled || candidatePlayerRef.current !== player) return
          detachLoadListeners()
          activationFrame = window.requestAnimationFrame(() => {
            activationFrame = null
            if (disposed || settled || candidatePlayerRef.current !== player) return
            settled = true
            const previous = activePlayerRef.current
            player.style.visibility = 'visible'
            player.style.opacity = '1'
            player.dataset.hfBufferRole = 'active'
            activePlayerRef.current = player
            candidatePlayerRef.current = null
            // Both DOM mutations occur before the next paint: the candidate is
            // already visible when the old iframe is destroyed.
            if (previous && previous !== player) previous.remove()
            callbacksRef.current.onActiveChange?.(player)
            callbacksRef.current.onReadyChange?.(true)
          })
        } catch (error) {
          initializing = false
          fail(error instanceof Error ? error.message : callbacksRef.current.initializationErrorMessage)
        }
      }

      function handleError(event: Event) {
        const detail = (event as CustomEvent<{ message?: string }>).detail
        fail(detail?.message || callbacksRef.current.loadErrorMessage)
      }

      player.addEventListener('ready', handleReady)
      player.addEventListener('error', handleError)
      loadListenersAttached = true
      player.dataset.hfLoadListenerCount = '2'
      player.setAttribute('srcdoc', srcdoc)
      readyTimer = window.setTimeout(
        () => fail(callbacksRef.current.timeoutErrorMessage),
        Math.max(1000, readyTimeoutMs),
      )

      return () => {
        disposed = true
        detachLoadListeners()
        if (activationFrame !== null) window.cancelAnimationFrame(activationFrame)
        if (candidatePlayerRef.current === player) removeCandidate()
      }
    }, [height, readyTimeoutMs, srcdoc, width])

    useEffect(() => () => {
      generationRef.current += 1
      candidatePlayerRef.current?.remove()
      activePlayerRef.current?.remove()
      candidatePlayerRef.current = null
      activePlayerRef.current = null
    }, [])

    return (
      <div
        ref={hostRef}
        data-hf-double-buffer
        className={`pointer-events-none relative overflow-hidden ${className}`}
        style={{ width: '100%', height: '100%', minHeight: 0, background: 'transparent' }}
      />
    )
  },
)
