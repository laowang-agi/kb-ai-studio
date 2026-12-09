import { useRef, useState } from 'react'

import type { CoverStyleDraft, CoverTextLayout } from '../../api/cover'
import type { HyperframesPreviewErrorContext } from '../hyperframes/DoubleBufferedHyperframesPlayer'
import {
  TextLayerTransformKernel,
  type TextLayerTransformPatch,
} from '../interaction/TextLayerTransformKernel'
import {
  HyperframesCoverPreview,
  type HyperframesCoverBounds,
  type HyperframesCoverLayerBounds,
} from './HyperframesCoverPreview'

type Props = {
  html: string
  width: number
  height: number
  style: CoverStyleDraft
  textLayout?: CoverTextLayout
  selectedLayerId?: string | null
  interactive?: boolean
  showSafeZone?: boolean
  className?: string
  onStyleChange: (patch: Partial<CoverStyleDraft>) => void
  onSelectedLayerIdChange?: (layerId: string) => void
  onReadyChange?: (ready: boolean) => void
  onError?: (message: string, context?: HyperframesPreviewErrorContext) => void
}

function coverStylePatch(patch: TextLayerTransformPatch): Partial<CoverStyleDraft> {
  const { margin_lr, ...rest } = patch
  return {
    ...rest,
    ...(margin_lr == null ? {} : { left_margin: margin_lr }),
    ...(patch.position_y == null ? {} : { bottom_margin: Math.max(0, 960 - patch.position_y) }),
  }
}

export function HyperframesCoverEditorCanvas({
  html,
  width,
  height,
  style,
  textLayout,
  selectedLayerId,
  interactive = true,
  showSafeZone = true,
  className = '',
  onStyleChange,
  onSelectedLayerIdChange,
  onReadyChange,
  onError,
}: Props) {
  const canvasRef = useRef<HTMLDivElement | null>(null)
  const interactionSnapshotRef = useRef<CoverStyleDraft | null>(null)
  const [bounds, setBounds] = useState<HyperframesCoverBounds | null>(null)
  const [allBounds, setAllBounds] = useState<Record<string, HyperframesCoverLayerBounds>>({})
  const [ready, setReady] = useState(false)
  const [previewError, setPreviewError] = useState('')
  const selectedLayer = textLayout?.layers.find((layer) => layer.id === selectedLayerId) || null

  return (
    <div
      ref={canvasRef}
      data-hf-cover-editor-canvas
      className={`relative overflow-visible bg-black ${className}`}
    >
      <div className="pointer-events-none absolute inset-0 z-0 overflow-hidden">
        <HyperframesCoverPreview
          html={html}
          width={width}
          height={height}
          style={style}
          textLayers={textLayout?.layers}
          imageBlurStrength={textLayout?.canvas.image_blur_strength}
          selectedLayerId={selectedLayerId}
          className="h-full w-full"
          onReadyChange={(next) => {
            setReady(next)
            if (next) setPreviewError('')
            onReadyChange?.(next)
          }}
          onBoundsChange={setBounds}
          onAllBoundsChange={setAllBounds}
          onError={(message, context) => {
            setPreviewError(message)
            onError?.(message, context)
          }}
        />
      </div>
      {!ready ? (
        <div className="pointer-events-none absolute inset-0 z-50 flex flex-col items-center justify-center gap-2 bg-black/45 px-5 text-center text-[11px] font-bold text-white/75">
          <i className={`fa-solid ${previewError ? 'fa-triangle-exclamation text-amber-300' : 'fa-spinner animate-spin text-violet-200'}`} />
          <span>{previewError || '正在准备 HTML 封面预览'}</span>
        </div>
      ) : null}
      {ready && previewError ? (
        <div data-hf-preview-error="true" className="pointer-events-none absolute left-2 top-2 z-50 max-w-[calc(100%-1rem)] rounded bg-amber-500/90 px-2 py-1 text-[9px] font-bold text-white shadow-sm">
          {previewError}
        </div>
      ) : null}
      {showSafeZone ? <div className="pointer-events-none absolute inset-[5%] z-30 border border-dashed border-cyan-400/70" /> : null}
      {interactive && ready && textLayout ? Object.values(allBounds)
        .filter((entry) => entry.visible && entry.bounds && entry.id !== selectedLayerId)
        .sort((a, b) => a.order - b.order)
        .map((entry) => {
          const layerBounds = entry.bounds!
          return (
            <button
              key={entry.id}
              type="button"
              aria-label={`选择文字图层 ${entry.id}`}
              onClick={() => onSelectedLayerIdChange?.(entry.id)}
              className="absolute z-20 border border-transparent bg-transparent p-0 hover:border-violet-300/50"
              style={{
                left: `${(layerBounds.x / width) * 100}%`,
                top: `${(layerBounds.y / height) * 100}%`,
                width: `${(layerBounds.width / width) * 100}%`,
                height: `${(layerBounds.height / height) * 100}%`,
              }}
            />
          )
        }) : null}
      {interactive && ready && bounds && (!selectedLayer || (!selectedLayer.locked && selectedLayer.visible)) ? (
        <TextLayerTransformKernel
          canvasRef={canvasRef}
          bounds={bounds}
          compositionWidth={width}
          compositionHeight={height}
          values={{
            position_x: Number(style.position_x || 0),
            position_y: Number(style.position_y || 0),
            angle: Number(style.angle || 0),
            font_size: Number(style.font_size || 50),
            margin_lr: Number(style.left_margin || 0),
          }}
          interactive
          entry="cover"
          activeLayer="cover"
          capabilities={{ drag: true, resize: true, rotate: true, lineWidth: true }}
          guidelineBounds={Object.values(allBounds)
            .filter((entry) => entry.id !== selectedLayerId && entry.visible && Boolean(entry.bounds))
            .map((entry) => entry.bounds!)}
          onInteractionStart={() => {
            interactionSnapshotRef.current = { ...style }
          }}
          onPatch={(patch) => onStyleChange(coverStylePatch(patch))}
          onCommit={() => {}}
          onCancel={() => {
            const snapshot = interactionSnapshotRef.current
            if (!snapshot) return
            onStyleChange({
              position_x: snapshot.position_x,
              position_y: snapshot.position_y,
              bottom_margin: snapshot.bottom_margin,
              angle: snapshot.angle,
              font_size: snapshot.font_size,
              left_margin: snapshot.left_margin,
            })
          }}
          onInteractionEnd={() => {
            interactionSnapshotRef.current = null
          }}
        />
      ) : null}
    </div>
  )
}
