import { useEffect, useLayoutEffect, useMemo, useRef } from 'react'
import '@hyperframes/player'

import { API_BASE_URL } from '../../api/client'
import type { CoverStyleDraft, CoverTextLayer } from '../../api/cover'
import {
  DoubleBufferedHyperframesPlayer,
  type BufferedHyperframesPlayerElement,
  type DoubleBufferedHyperframesPlayerHandle,
  type HyperframesPreviewErrorContext,
} from '../hyperframes/DoubleBufferedHyperframesPlayer'

export type HyperframesCoverBounds = {
  x: number
  y: number
  width: number
  height: number
  anchorX: number
  anchorY: number
  layoutWidth: number
  layoutHeight: number
  xShiftPercent: number
  yShiftPercent: number
  angle: number
}

type CoverFrameWindow = Window & {
  __kbApplyCoverStyle?: (style: CoverStyleDraft) => void
  __kbApplyCoverLayers?: (layers: CoverTextLayer[], options?: { imageBlurStrength?: number }) => void
  __kbGetCoverBounds?: (layerId?: string) => HyperframesCoverBounds | null
  __kbGetAllCoverBounds?: () => Record<string, HyperframesCoverLayerBounds>
}

export type HyperframesCoverLayerBounds = {
  id: string
  order: number
  visible: boolean
  locked: boolean
  bounds: HyperframesCoverBounds | null
}

type Props = {
  html: string
  width: number
  height: number
  style: CoverStyleDraft
  textLayers?: CoverTextLayer[]
  imageBlurStrength?: number
  selectedLayerId?: string | null
  className?: string
  onReadyChange?: (ready: boolean) => void
  onStyleApplied?: () => void
  onBoundsChange?: (bounds: HyperframesCoverBounds | null) => void
  onAllBoundsChange?: (bounds: Record<string, HyperframesCoverLayerBounds>) => void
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
  return player?.iframeElement?.contentWindow as CoverFrameWindow | null | undefined
}

export function HyperframesCoverPreview({
  html,
  width,
  height,
  style,
  textLayers,
  imageBlurStrength,
  selectedLayerId,
  className = '',
  onReadyChange,
  onStyleApplied,
  onBoundsChange,
  onAllBoundsChange,
  onError,
  readyTimeoutMs = 10000,
}: Props) {
  const bufferRef = useRef<DoubleBufferedHyperframesPlayerHandle | null>(null)
  const styleRef = useRef(style)
  const textLayersRef = useRef(textLayers)
  const imageBlurStrengthRef = useRef(imageBlurStrength)
  const selectedLayerIdRef = useRef(selectedLayerId)
  const onStyleAppliedRef = useRef(onStyleApplied)
  const onBoundsChangeRef = useRef(onBoundsChange)
  const onAllBoundsChangeRef = useRef(onAllBoundsChange)
  const onErrorRef = useRef(onError)
  const boundsFrameRef = useRef<number | null>(null)
  const preparedStylePlayersRef = useRef(new WeakSet<BufferedHyperframesPlayerElement>())
  const srcdoc = useMemo(() => withApiBase(html), [html])

  styleRef.current = style
  textLayersRef.current = textLayers
  imageBlurStrengthRef.current = imageBlurStrength
  selectedLayerIdRef.current = selectedLayerId
  onStyleAppliedRef.current = onStyleApplied
  onBoundsChangeRef.current = onBoundsChange
  onAllBoundsChangeRef.current = onAllBoundsChange
  onErrorRef.current = onError

  const scheduleBoundsReport = () => {
    if (boundsFrameRef.current !== null) window.cancelAnimationFrame(boundsFrameRef.current)
    boundsFrameRef.current = window.requestAnimationFrame(() => {
      boundsFrameRef.current = null
      const frameWindow = getFrameWindow(bufferRef.current?.getActivePlayer() ?? null)
      onBoundsChangeRef.current?.(frameWindow?.__kbGetCoverBounds?.(selectedLayerIdRef.current || undefined) ?? null)
      onAllBoundsChangeRef.current?.(frameWindow?.__kbGetAllCoverBounds?.() ?? {})
    })
  }

  const applyCurrentStyle = (player: BufferedHyperframesPlayerElement) => {
    const frameWindow = getFrameWindow(player)
    if (textLayersRef.current && frameWindow?.__kbApplyCoverLayers) {
      frameWindow.__kbApplyCoverLayers(textLayersRef.current, { imageBlurStrength: imageBlurStrengthRef.current })
    } else if (frameWindow?.__kbApplyCoverStyle) {
      frameWindow.__kbApplyCoverStyle(styleRef.current)
    } else {
      return false
    }
    preparedStylePlayersRef.current.add(player)
    return true
  }

  const prepareCandidate = (player: BufferedHyperframesPlayerElement) => {
    if (!applyCurrentStyle(player)) throw new Error('HTML 封面预览缺少样式热更新接口')
    player.seek?.(0)
  }

  const handleActiveChange = (player: BufferedHyperframesPlayerElement) => {
    scheduleBoundsReport()
    if (preparedStylePlayersRef.current.has(player)) onStyleAppliedRef.current?.()
  }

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
  }, [style, textLayers, imageBlurStrength, selectedLayerId])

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
        if (!context.hasActive) onBoundsChangeRef.current?.(null)
        if (!context.hasActive) onAllBoundsChangeRef.current?.({})
        onErrorRef.current?.(message, context)
      }}
      initializationErrorMessage="HTML 封面预览初始化失败"
      loadErrorMessage="HTML 封面预览加载失败"
      timeoutErrorMessage="HTML 封面预览加载超时"
    />
  )
}
