import {
  useEffect,
  useRef,
  useState,
  type MouseEvent as ReactMouseEvent,
  type RefObject,
} from 'react'

import type { SubtitleTemplateStyle } from '../../api/subtitleTemplate'
import {
  TextLayerTransformKernel,
  getTextLayerTargetStyle,
  type TextLayerTransformPatch,
} from '../interaction/TextLayerTransformKernel'
import type { HyperframesPreviewErrorContext } from '../hyperframes/DoubleBufferedHyperframesPlayer'
import { HyperframesSubtitlePreview } from './HyperframesSubtitlePreview'
import type {
  HyperframesCaptionBounds,
  HyperframesCaptionLayerBounds,
} from './hyperframesCaptionBounds'

type CaptionLayer = 'main' | 'title'

type Props = {
  html: string
  width: number
  height: number
  currentTime: number
  style: SubtitleTemplateStyle
  playbackVideoRef?: RefObject<HTMLVideoElement | null>
  interactive: boolean
  controlsVisible?: boolean
  activeLayer: CaptionLayer
  selectedLayer?: CaptionLayer | null
  entry: 'workflow-subtitle' | 'template-subtitle'
  renderWidth: number
  renderHeight: number
  className?: string
  onStyleCommit: (patch: Partial<SubtitleTemplateStyle>) => void
  onActiveLayerChange?: (layer: CaptionLayer) => void
  onSelectedLayerChange?: (layer: CaptionLayer | null) => void
  onStyleApplied?: () => void
  onReadyChange?: (ready: boolean) => void
  onError?: (message: string, context?: HyperframesPreviewErrorContext) => void
  readyTimeoutMs?: number
}

function layerStylePatch(layer: CaptionLayer, patch: TextLayerTransformPatch) {
  const prefix = layer === 'title' ? 'title_' : ''
  return Object.fromEntries(
    Object.entries(patch)
      .filter(([, value]) => value != null)
      .map(([key, value]) => [`${prefix}${key}`, value]),
  ) as Partial<SubtitleTemplateStyle>
}

function layerValues(style: SubtitleTemplateStyle, layer: CaptionLayer) {
  const prefix = layer === 'title' ? 'title_' : ''
  const value = (key: string, fallback: number) => {
    const next = Number(style[`${prefix}${key}` as keyof SubtitleTemplateStyle])
    return Number.isFinite(next) ? next : fallback
  }
  return {
    position_x: value('position_x', 0),
    position_y: value('position_y', 0),
    angle: value('angle', 0),
    font_size: value('font_size', layer === 'title' ? 90 : 60),
    margin_lr: layer === 'main' ? value('margin_lr', 0) : undefined,
  }
}

function includesPoint(bounds: HyperframesCaptionLayerBounds, x: number, y: number) {
  return x >= bounds.x && x <= bounds.x + bounds.width && y >= bounds.y && y <= bounds.y + bounds.height
}

export function HyperframesSubtitleEditorLayer({
  html,
  width,
  height,
  currentTime,
  style,
  playbackVideoRef,
  interactive,
  controlsVisible = true,
  activeLayer,
  selectedLayer: controlledSelectedLayer,
  entry,
  renderWidth,
  renderHeight,
  className = '',
  onStyleCommit,
  onActiveLayerChange,
  onSelectedLayerChange,
  onStyleApplied,
  onReadyChange,
  onError,
  readyTimeoutMs,
}: Props) {
  const rootRef = useRef<HTMLDivElement | null>(null)
  const liveStyleRef = useRef(style)
  const onSelectedLayerChangeRef = useRef(onSelectedLayerChange)
  const controlledSelectedLayerRef = useRef(controlledSelectedLayer)
  const skipNextClickRef = useRef(false)
  const skipClickTimerRef = useRef<number | null>(null)
  const [interactionStyle, setInteractionStyle] = useState(style)
  const [interactionActive, setInteractionActive] = useState(false)
  const [bounds, setBounds] = useState<HyperframesCaptionBounds | null>(null)
  const [ready, setReady] = useState(false)
  const [internalSelectedLayer, setInternalSelectedLayer] = useState<CaptionLayer | null>(activeLayer)
  const selectedLayer = controlledSelectedLayer === undefined ? internalSelectedLayer : controlledSelectedLayer
  const renderedStyle = interactionActive ? interactionStyle : style
  onSelectedLayerChangeRef.current = onSelectedLayerChange
  controlledSelectedLayerRef.current = controlledSelectedLayer

  if (!interactionActive) liveStyleRef.current = style

  useEffect(() => {
    setInteractionActive(false)
    const targetLayer = interactive ? activeLayer : null
    if (controlledSelectedLayerRef.current === undefined) {
      setInternalSelectedLayer(targetLayer)
      return
    }
    if (controlledSelectedLayerRef.current !== targetLayer) {
      onSelectedLayerChangeRef.current?.(targetLayer)
    }
  }, [activeLayer, interactive])

  useEffect(() => () => {
    if (skipClickTimerRef.current !== null) window.clearTimeout(skipClickTimerRef.current)
  }, [])

  const selectLayer = (layer: CaptionLayer | null) => {
    setInternalSelectedLayer(layer)
    onSelectedLayerChange?.(layer)
    if (layer) onActiveLayerChange?.(layer)
  }

  const cycleSelectionAtPoint = (event: ReactMouseEvent<HTMLDivElement>) => {
    if (!interactive || !bounds) return
    if ((event.target as HTMLElement).closest('.moveable-control')) return
    if (skipNextClickRef.current) {
      skipNextClickRef.current = false
      return
    }
    const rect = rootRef.current?.getBoundingClientRect()
    if (!rect?.width || !rect.height) return
    const x = (event.clientX - rect.left) / rect.width * renderWidth
    const y = (event.clientY - rect.top) / rect.height * renderHeight
    const candidates = (['main', 'title'] as const).filter((layer) => {
      const layerBounds = bounds[layer]
      return Boolean(layerBounds && includesPoint(layerBounds, x, y))
    })
    if (candidates.length === 0) {
      selectLayer(null)
      return
    }
    const currentIndex = selectedLayer ? candidates.indexOf(selectedLayer) : -1
    selectLayer(candidates[(currentIndex + 1) % candidates.length])
  }

  const selectedBounds = selectedLayer ? bounds?.[selectedLayer] ?? null : null
  const values = selectedLayer ? layerValues(renderedStyle, selectedLayer) : null

  return (
    <div
      ref={rootRef}
      data-hf-caption-editor-layer
      data-hf-selected-layer={selectedLayer ?? 'none'}
      className={`pointer-events-none relative outline-none ${className}`}
      tabIndex={interactive ? 0 : -1}
      onPointerDownCapture={() => rootRef.current?.focus({ preventScroll: true })}
      onClick={cycleSelectionAtPoint}
      onKeyDown={(event) => {
        if (!interactive || !bounds) return
        if (event.key === 'Escape' && !interactionActive) {
          event.preventDefault()
          selectLayer(null)
          return
        }
        if (event.key !== 'Tab') return
        const available = (['main', 'title'] as const).filter((layer) => Boolean(bounds[layer]))
        if (!available.length) return
        event.preventDefault()
        const currentIndex = selectedLayer ? available.indexOf(selectedLayer) : -1
        selectLayer(available[(currentIndex + 1) % available.length])
      }}
    >
      <HyperframesSubtitlePreview
        html={html}
        width={width}
        height={height}
        currentTime={currentTime}
        style={renderedStyle}
        playbackVideoRef={playbackVideoRef}
        interactionActive={interactionActive}
        interactionLayer={selectedLayer ?? activeLayer}
        className="h-full w-full"
        onStyleApplied={onStyleApplied}
        onReadyChange={(next) => {
          setReady(next)
          if (!next) setBounds(null)
          onReadyChange?.(next)
        }}
        onBoundsChange={setBounds}
        onError={(message, context) => {
          onError?.(message, context)
        }}
        readyTimeoutMs={readyTimeoutMs}
      />
      {interactive ? <div className="pointer-events-auto absolute inset-0 z-20" aria-hidden="true" /> : null}
      {interactive && ready && bounds ? (['main', 'title'] as const).map((layer) => {
        const layerBounds = bounds[layer]
        if (!layerBounds || layer === selectedLayer) return null
        return (
          <div
            key={layer}
            data-hf-caption-hit-layer={layer}
            aria-hidden="true"
            className="pointer-events-auto absolute z-30 bg-transparent"
            style={getTextLayerTargetStyle(layerBounds, renderWidth, renderHeight)}
          />
        )
      }) : null}
      {interactive && ready && selectedLayer && selectedBounds && values ? (
        <TextLayerTransformKernel
          canvasRef={rootRef}
          bounds={selectedBounds}
          compositionWidth={renderWidth}
          compositionHeight={renderHeight}
          values={values}
          interactive
          controlsVisible={controlsVisible}
          entry={entry}
          activeLayer={selectedLayer}
          capabilities={{ drag: true, resize: true, rotate: true, lineWidth: selectedLayer === 'main' }}
          guidelineBounds={[
            selectedLayer === 'main' ? bounds?.title : bounds?.main,
          ].filter((value): value is HyperframesCaptionLayerBounds => Boolean(value))}
          onTargetClick={(event) => {
            event.stopPropagation()
            cycleSelectionAtPoint(event)
          }}
          onInteractionStart={() => {
            playbackVideoRef?.current?.pause()
            liveStyleRef.current = style
            setInteractionStyle(style)
            setInteractionActive(true)
          }}
          onPatch={(patch) => {
            const stylePatch = layerStylePatch(selectedLayer, patch)
            const next = { ...liveStyleRef.current, ...stylePatch } as SubtitleTemplateStyle
            liveStyleRef.current = next
            setInteractionStyle(next)
          }}
          onCommit={(patch) => onStyleCommit(layerStylePatch(selectedLayer, patch))}
          onInteractionEnd={(dragged) => {
            skipNextClickRef.current = dragged
            if (skipClickTimerRef.current !== null) window.clearTimeout(skipClickTimerRef.current)
            if (dragged) {
              skipClickTimerRef.current = window.setTimeout(() => {
                skipNextClickRef.current = false
                skipClickTimerRef.current = null
              }, 0)
            }
            setInteractionActive(false)
          }}
          onCancel={() => {
            liveStyleRef.current = style
            setInteractionStyle(style)
            setInteractionActive(false)
          }}
        />
      ) : null}
    </div>
  )
}
