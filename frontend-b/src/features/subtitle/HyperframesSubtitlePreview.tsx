import { useEffect, useLayoutEffect, useMemo, useRef, type RefObject } from 'react'
import '@hyperframes/player'
import { API_BASE_URL } from '../../api/client'
import type { SubtitleTemplateStyle } from '../../api/subtitleTemplate'
import {
  DoubleBufferedHyperframesPlayer,
  type BufferedHyperframesPlayerElement,
  type DoubleBufferedHyperframesPlayerHandle,
  type HyperframesPreviewErrorContext,
} from '../hyperframes/DoubleBufferedHyperframesPlayer'
import type { HyperframesCaptionBounds } from './hyperframesCaptionBounds'
import { bindHyperframesVideoFrameSync } from './hyperframesVideoSync'

type CaptionFrameWindow = Window & {
  __kbApplyCaptionStyle?: (style: SubtitleTemplateStyle) => void
  __kbPatchCaptionInteraction?: (style: SubtitleTemplateStyle, layer: 'main' | 'title') => void
  __kbGetCaptionBounds?: () => HyperframesCaptionBounds
}

type Props = {
  html: string
  width: number
  height: number
  currentTime: number
  style: SubtitleTemplateStyle
  playbackVideoRef?: RefObject<HTMLVideoElement | null>
  interactionActive?: boolean
  interactionLayer?: 'main' | 'title'
  className?: string
  onReadyChange?: (ready: boolean) => void
  onStyleApplied?: () => void
  onBoundsChange?: (bounds: HyperframesCaptionBounds | null) => void
  onError?: (message: string, context?: HyperframesPreviewErrorContext) => void
  readyTimeoutMs?: number
}

function escapeHtmlAttribute(value: string) {
  return value.replace(/&/g, '&amp;').replace(/"/g, '&quot;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
}

function withApiBase(html: string) {
  if (!html || /<base\s/i.test(html)) return html
  const base = `${API_BASE_URL.replace(/\/$/, '')}/`
  return html.replace(/<head([^>]*)>/i, `<head$1><base href="${escapeHtmlAttribute(base)}" />`)
}

function getFrameWindow(player: BufferedHyperframesPlayerElement | null) {
  return player?.iframeElement?.contentWindow as CaptionFrameWindow | null | undefined
}

export function HyperframesSubtitlePreview({
  html,
  width,
  height,
  currentTime,
  style,
  playbackVideoRef,
  interactionActive = false,
  interactionLayer = 'main',
  className = '',
  onReadyChange,
  onStyleApplied,
  onBoundsChange,
  onError,
  readyTimeoutMs = 10000,
}: Props) {
  const bufferRef = useRef<DoubleBufferedHyperframesPlayerHandle | null>(null)
  const currentTimeRef = useRef(currentTime)
  const styleRef = useRef(style)
  const interactionActiveRef = useRef(interactionActive)
  const interactionLayerRef = useRef(interactionLayer)
  const onStyleAppliedRef = useRef(onStyleApplied)
  const onBoundsChangeRef = useRef(onBoundsChange)
  const onErrorRef = useRef(onError)
  const boundsFrameRef = useRef<number | null>(null)
  const lastBoundsKeyRef = useRef('')
  const preparedStylePlayersRef = useRef(new WeakSet<BufferedHyperframesPlayerElement>())
  const srcdoc = useMemo(() => withApiBase(html), [html])

  currentTimeRef.current = currentTime
  styleRef.current = style
  interactionActiveRef.current = interactionActive
  interactionLayerRef.current = interactionLayer
  onStyleAppliedRef.current = onStyleApplied
  onBoundsChangeRef.current = onBoundsChange
  onErrorRef.current = onError

  const scheduleBoundsReport = () => {
    if (boundsFrameRef.current !== null) window.cancelAnimationFrame(boundsFrameRef.current)
    boundsFrameRef.current = window.requestAnimationFrame(() => {
      boundsFrameRef.current = null
      const frameWindow = getFrameWindow(bufferRef.current?.getActivePlayer() ?? null)
      const bounds = frameWindow?.__kbGetCaptionBounds?.() ?? null
      const nextKey = JSON.stringify(bounds)
      if (nextKey === lastBoundsKeyRef.current) return
      lastBoundsKeyRef.current = nextKey
      onBoundsChangeRef.current?.(bounds)
    })
  }

  const applyCurrentStyle = (player: BufferedHyperframesPlayerElement) => {
    const frameWindow = getFrameWindow(player)
    if (interactionActiveRef.current && frameWindow?.__kbPatchCaptionInteraction) {
      frameWindow.__kbPatchCaptionInteraction(styleRef.current, interactionLayerRef.current)
      preparedStylePlayersRef.current.add(player)
      return true
    }
    if (!frameWindow?.__kbApplyCaptionStyle) return false
    frameWindow.__kbApplyCaptionStyle(styleRef.current)
    preparedStylePlayersRef.current.add(player)
    return true
  }

  const prepareCandidate = (player: BufferedHyperframesPlayerElement) => {
    const playbackVideo = playbackVideoRef?.current
    const readyTime = playbackVideo && !playbackVideo.paused
      ? playbackVideo.currentTime
      : currentTimeRef.current
    if (!applyCurrentStyle(player)) throw new Error('HTML 字幕预览缺少样式热更新接口')
    // HyperFrames seek is synchronous. The shared buffer switches on the next
    // animation frame, after this latest style+time pair has been committed.
    player.seek?.(Math.max(0, readyTime || 0))
  }

  const handleActiveChange = (player: BufferedHyperframesPlayerElement) => {
    lastBoundsKeyRef.current = ''
    scheduleBoundsReport()
    if (preparedStylePlayersRef.current.has(player)) onStyleAppliedRef.current?.()
  }

  useEffect(() => {
    const video = playbackVideoRef?.current
    if (!video) return
    return bindHyperframesVideoFrameSync(video, (mediaTime) => {
      bufferRef.current?.forEachLivePlayer((player) => {
        try {
          player.seek?.(mediaTime)
        } catch {
          // The candidate's ready preparation or next decoded video frame will
          // resynchronize it before it can become visible.
        }
      })
    })
  }, [playbackVideoRef, srcdoc])

  useLayoutEffect(() => {
    const activePlayer = bufferRef.current?.getActivePlayer() ?? null
    let activeApplied = false
    bufferRef.current?.forEachLivePlayer((player) => {
      const applied = applyCurrentStyle(player)
      if (player === activePlayer && applied) activeApplied = true
    })
    if (activeApplied) {
      scheduleBoundsReport()
      onStyleAppliedRef.current?.()
    }
  }, [interactionActive, interactionLayer, style])

  useLayoutEffect(() => {
    const playbackVideo = playbackVideoRef?.current
    if (playbackVideo && !playbackVideo.paused && !playbackVideo.ended) return
    bufferRef.current?.forEachLivePlayer((player) => {
      try {
        player.seek?.(Math.max(0, currentTime || 0))
      } catch {
        // The candidate is always sought once more after it reports ready.
      }
    })
    scheduleBoundsReport()
  }, [currentTime, playbackVideoRef])

  useEffect(() => () => {
    if (boundsFrameRef.current !== null) window.cancelAnimationFrame(boundsFrameRef.current)
  }, [])

  return (
    <DoubleBufferedHyperframesPlayer
      ref={bufferRef}
      srcdoc={srcdoc}
      width={width}
      height={height}
      className={className}
      readyTimeoutMs={readyTimeoutMs}
      prepareCandidate={prepareCandidate}
      onActiveChange={handleActiveChange}
      onReadyChange={onReadyChange}
      onError={(message, context) => {
        if (!context.hasActive) {
          lastBoundsKeyRef.current = ''
          onBoundsChangeRef.current?.(null)
        }
        onErrorRef.current?.(message, context)
      }}
      initializationErrorMessage="HTML 字幕预览初始化失败"
      loadErrorMessage="HTML 字幕预览加载失败"
      timeoutErrorMessage="HTML 字幕预览加载超时，请稍后重试"
    />
  )
}
