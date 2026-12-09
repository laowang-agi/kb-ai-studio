import Moveable, {
  type OnDrag,
  type OnDragEnd,
  type OnResize,
  type OnResizeEnd,
  type OnResizeStart,
  type OnRotate,
  type OnRotateEnd,
  type OnRotateStart,
} from 'moveable'
import {
  useEffect,
  useId,
  useLayoutEffect,
  useRef,
  useState,
  type CSSProperties,
  type MouseEvent as ReactMouseEvent,
  type RefObject,
} from 'react'

export type TextLayerBounds = {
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

export type TextLayerTransformValues = {
  position_x: number
  position_y: number
  angle: number
  font_size: number
  margin_lr?: number
}

export type TextLayerTransformPatch = Partial<TextLayerTransformValues>

export type TextLayerTransformCapabilities = {
  drag?: boolean
  resize?: boolean
  rotate?: boolean
  lineWidth?: boolean
}

type Props = {
  canvasRef: RefObject<HTMLDivElement | null>
  bounds: TextLayerBounds
  compositionWidth: number
  compositionHeight: number
  referenceWidth?: number
  referenceHeight?: number
  values: TextLayerTransformValues
  interactive: boolean
  controlsVisible?: boolean
  entry: 'workflow-subtitle' | 'template-subtitle' | 'cover'
  activeLayer: 'main' | 'title' | 'cover'
  capabilities?: TextLayerTransformCapabilities
  elementGuidelines?: Array<HTMLElement | SVGElement>
  guidelineBounds?: TextLayerBounds[]
  onPatch: (patch: TextLayerTransformPatch) => void
  onCommit: (patch: TextLayerTransformPatch) => void
  onInteractionStart?: () => void
  onInteractionEnd?: (dragged: boolean) => void
  onCancel?: () => void
  onTargetClick?: (event: ReactMouseEvent<HTMLDivElement>) => void
}

type InteractionSnapshot = {
  bounds: TextLayerBounds
  values: TextLayerTransformValues
  scaleX: number
  scaleY: number
  targetWidth: number
  targetHeight: number
}

const EMPTY_GUIDELINES: Array<HTMLElement | SVGElement> = []
const roundStep = (value: number, step = 1) => Math.round(value / step) * step
const clamp = (value: number, min: number, max: number) => Math.max(min, Math.min(max, value))

export function getTextLayerTargetStyle(
  bounds: TextLayerBounds,
  compositionWidth: number,
  compositionHeight: number,
): CSSProperties {
  const safeWidth = Math.max(1, compositionWidth)
  const safeHeight = Math.max(1, compositionHeight)
  return {
    left: `${bounds.anchorX / safeWidth * 100}%`,
    top: `${bounds.anchorY / safeHeight * 100}%`,
    width: `${Math.max(1, bounds.layoutWidth) / safeWidth * 100}%`,
    height: `${Math.max(1, bounds.layoutHeight) / safeHeight * 100}%`,
    transform: `translate(${bounds.xShiftPercent}%, ${bounds.yShiftPercent}%) rotate(${bounds.angle}deg)`,
    transformOrigin: 'center center',
  }
}

export function clampTextLayerDrag(
  bounds: Pick<TextLayerBounds, 'x' | 'y' | 'width' | 'height'>,
  dx: number,
  dy: number,
  compositionWidth: number,
  compositionHeight: number,
) {
  return {
    dx: clamp(dx, -bounds.x, compositionWidth - bounds.x - bounds.width),
    dy: clamp(dy, -bounds.y, compositionHeight - bounds.y - bounds.height),
  }
}

export function getLineWidthControlOffsets(
  bounds: Pick<TextLayerBounds, 'layoutWidth' | 'anchorX' | 'xShiftPercent' | 'angle'>,
  marginLr: number,
  compositionWidth: number,
  referenceWidth = 1080,
  mode: 'caption' | 'symmetric' = 'symmetric',
) {
  const margin = Math.abs(marginLr) * compositionWidth / Math.max(1, referenceWidth)
  let lineWidth = Math.max(1, compositionWidth - margin * 2)
  if (mode === 'caption') {
    if (bounds.xShiftPercent >= -0.5) {
      lineWidth = Math.max(1, compositionWidth - margin - bounds.anchorX)
    } else if (bounds.xShiftPercent <= -99.5) {
      lineWidth = Math.max(1, bounds.anchorX - margin)
    } else {
      lineWidth = Math.max(1, Math.min(
        bounds.anchorX - margin,
        compositionWidth - margin - bounds.anchorX,
      ) * 2)
    }
  }
  // Signed on purpose: backgrounds/padding can make the measured glyph group
  // wider than the CSS max-inline line box, so those handles must move inward.
  const widthGap = lineWidth - bounds.layoutWidth
  const radians = bounds.angle * Math.PI / 180
  const cos = Math.cos(radians)
  const sin = Math.sin(radians)
  const rotate = (distance: number) => ({ x: distance * cos, y: distance * sin })
  return {
    lineWidth,
    west: rotate(widthGap * bounds.xShiftPercent / 100),
    east: rotate(widthGap * (bounds.xShiftPercent + 100) / 100),
  }
}

export function TextLayerTransformKernel({
  canvasRef,
  bounds,
  compositionWidth,
  compositionHeight,
  referenceWidth = 1080,
  referenceHeight = 1920,
  values,
  interactive,
  controlsVisible = true,
  entry,
  activeLayer,
  capabilities = { drag: true, resize: true, rotate: true, lineWidth: false },
  elementGuidelines = EMPTY_GUIDELINES,
  guidelineBounds = [],
  onPatch,
  onCommit,
  onInteractionStart,
  onInteractionEnd,
  onCancel,
  onTargetClick,
}: Props) {
  const controlScopeId = useId()
  const containerRef = useRef<HTMLDivElement | null>(null)
  const targetRef = useRef<HTMLDivElement | null>(null)
  const moveableRef = useRef<Moveable | null>(null)
  const guidelineRefs = useRef<Array<HTMLDivElement | null>>([])
  const snapshotRef = useRef<InteractionSnapshot | null>(null)
  const pendingPatchRef = useRef<TextLayerTransformPatch | null>(null)
  const lastPatchRef = useRef<TextLayerTransformPatch | null>(null)
  const frameRef = useRef<number | null>(null)
  const rectReconcileFrameRef = useRef<number | null>(null)
  const shiftRef = useRef(false)
  const cancellingRef = useRef(false)
  const [observedScale, setObservedScale] = useState<{ scaleX: number; scaleY: number } | null>(null)
  const hasMeasuredScale = observedScale !== null
  const callbacksRef = useRef({ onPatch, onCommit, onInteractionStart, onInteractionEnd, onCancel })
  const latestRef = useRef({ bounds, values })
  callbacksRef.current = { onPatch, onCommit, onInteractionStart, onInteractionEnd, onCancel }
  latestRef.current = { bounds, values }

  const readScale = () => {
    const rect = canvasRef.current?.getBoundingClientRect()
    return {
      scaleX: Math.max(0.0001, (rect?.width || compositionWidth) / Math.max(1, compositionWidth)),
      scaleY: Math.max(0.0001, (rect?.height || compositionHeight) / Math.max(1, compositionHeight)),
    }
  }

  useLayoutEffect(() => {
    let observer: ResizeObserver | null = null
    let retryFrame: number | null = null
    let listening = false
    let disposed = false
    const updateScale = () => {
      if (!canvasRef.current) return
      const next = readScale()
      setObservedScale((current) => (
        current
          && Math.abs(current.scaleX - next.scaleX) < 0.000001
          && Math.abs(current.scaleY - next.scaleY) < 0.000001
          ? current
          : next
      ))
    }
    const attach = () => {
      if (disposed) return
      const canvas = canvasRef.current
      if (!canvas) {
        // A parent host ref is not guaranteed to be populated before a child
        // layout effect. Retry on the next frame instead of keeping the
        // unmeasured kernel at 1:1 forever.
        retryFrame = window.requestAnimationFrame(attach)
        return
      }
      updateScale()
      observer = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(updateScale)
      observer?.observe(canvas)
      window.addEventListener('resize', updateScale)
      listening = true
    }
    attach()
    return () => {
      disposed = true
      if (retryFrame !== null) window.cancelAnimationFrame(retryFrame)
      observer?.disconnect()
      if (listening) window.removeEventListener('resize', updateScale)
    }
  }, [canvasRef, compositionHeight, compositionWidth])

  const flushPatch = () => {
    if (frameRef.current !== null) window.cancelAnimationFrame(frameRef.current)
    frameRef.current = null
    const patch = pendingPatchRef.current
    pendingPatchRef.current = null
    if (!patch) return null
    lastPatchRef.current = patch
    callbacksRef.current.onPatch(patch)
    return patch
  }

  const schedulePatch = (patch: TextLayerTransformPatch) => {
    pendingPatchRef.current = patch
    if (frameRef.current !== null) return
    frameRef.current = window.requestAnimationFrame(() => {
      frameRef.current = null
      const next = pendingPatchRef.current
      pendingPatchRef.current = null
      if (!next) return
      lastPatchRef.current = next
      callbacksRef.current.onPatch(next)
    })
  }

  const scheduleRectReconcile = () => {
    if (rectReconcileFrameRef.current !== null) {
      window.cancelAnimationFrame(rectReconcileFrameRef.current)
    }
    rectReconcileFrameRef.current = window.requestAnimationFrame(() => {
      rectReconcileFrameRef.current = window.requestAnimationFrame(() => {
        rectReconcileFrameRef.current = null
        moveableRef.current?.updateRect('End')
      })
    })
  }

  const begin = () => {
    const targetRect = targetRef.current?.getBoundingClientRect()
    const scale = readScale()
    const latest = latestRef.current
    snapshotRef.current = {
      bounds: { ...latest.bounds },
      values: { ...latest.values },
      ...scale,
      targetWidth: Math.max(1, latest.bounds.layoutWidth || (targetRect?.width || 1) / scale.scaleX),
      targetHeight: Math.max(1, latest.bounds.layoutHeight || (targetRect?.height || 1) / scale.scaleY),
    }
    pendingPatchRef.current = null
    lastPatchRef.current = null
    callbacksRef.current.onInteractionStart?.()
  }

  const end = (dragged: boolean) => {
    if (cancellingRef.current) return
    const finalPatch = flushPatch() || lastPatchRef.current
    if (dragged && finalPatch) callbacksRef.current.onCommit(finalPatch)
    snapshotRef.current = null
    callbacksRef.current.onInteractionEnd?.(dragged)
    scheduleRectReconcile()
  }

  useEffect(() => {
    const container = containerRef.current
    const target = targetRef.current
    const canvas = canvasRef.current
    if (!container || !target || !canvas || !interactive || !hasMeasuredScale) return

    const scale = readScale()
    const moveable = new Moveable(container, {
      target,
      container,
      rootContainer: canvas,
      draggable: capabilities.drag !== false,
      resizable: capabilities.resize === false
        ? false
        : {
            renderDirections: capabilities.lineWidth
              ? ['nw', 'ne', 'sw', 'se', 'w', 'e']
              : ['nw', 'ne', 'sw', 'se'],
          },
      // Keep the vanilla Moveable rotation kernel, but suppress its duplicate
      // corner rotation controls. The pre-P1 canvas exposed one top handle.
      rotatable: capabilities.rotate === false ? false : { renderDirections: false },
      origin: false,
      throttleDrag: 1,
      throttleResize: 1,
      throttleRotate: 1,
      rotationPosition: 'top',
      keepRatio: false,
      checkResizableError: false,
      snappable: true,
      snapDirections: {
        left: true,
        right: true,
        top: true,
        bottom: true,
        center: true,
        middle: true,
      },
      elementSnapDirections: {
        left: true,
        right: true,
        top: true,
        bottom: true,
        center: true,
        middle: true,
      },
      snapThreshold: 5,
      snapRotationThreshold: 5,
      snapRotationDegrees: [0, 90, 180, 270],
      isDisplaySnapDigit: false,
      isDisplayInnerSnapDigit: false,
      verticalGuidelines: [
        60 * compositionWidth / referenceWidth,
        compositionWidth / 2,
        compositionWidth - 60 * compositionWidth / referenceWidth,
      ],
      horizontalGuidelines: [
        100 * compositionHeight / referenceHeight,
        compositionHeight / 2,
        compositionHeight - 100 * compositionHeight / referenceHeight,
      ],
      elementGuidelines: [
        ...elementGuidelines,
        ...guidelineRefs.current.filter((element): element is HTMLDivElement => Boolean(element)),
      ],
      zoom: 1 / Math.min(scale.scaleX, scale.scaleY),
    })
    moveable.getControlBoxElement().setAttribute('data-hf-transform-control-box', controlScopeId)
    moveableRef.current = moveable
    // Moveable is constructed in a passive effect. With an explicit container,
    // its first internal render can precede the control-box ref and leave the
    // controls visibility:hidden until an unrelated owner render. Reconcile
    // immediately and once after paint so a stable preview is interactive on
    // its very first frame as well.
    moveable.updateRect()
    const mountRectFrame = window.requestAnimationFrame(() => {
      if (moveableRef.current === moveable) moveable.updateRect()
    })

    moveable.on('dragStart', () => begin())
    moveable.on('drag', (event: OnDrag) => {
      const snapshot = snapshotRef.current
      if (!snapshot) return
      // rootContainer makes Moveable report composition/design pixels even
      // though the target is displayed in a scaled canvas. Do not compensate
      // a second time here (10 screen px at 25% is already event.dist=40).
      const next = clampTextLayerDrag(
        snapshot.bounds,
        roundStep(event.dist[0]),
        roundStep(event.dist[1]),
        compositionWidth,
        compositionHeight,
      )
      const patch = {
        position_x: roundStep(snapshot.values.position_x + next.dx * referenceWidth / compositionWidth),
        position_y: roundStep(snapshot.values.position_y + next.dy * referenceHeight / compositionHeight),
      }
      schedulePatch(patch)
    })
    moveable.on('dragEnd', (event: OnDragEnd) => end(Boolean(event.isDrag)))

    moveable.on('resizeStart', (event: OnResizeStart) => {
      begin()
      const targetElement = targetRef.current
      if (targetElement) event.set([targetElement.offsetWidth, targetElement.offsetHeight])
      if (event.direction[1] === 0 && Math.abs(event.direction[0]) === 1) {
        // margin_lr is symmetric, so keep the visual center fixed while the
        // dragged side follows the pointer and the opposite side mirrors it.
        event.setFixedDirection([0, 0])
      }
    })
    moveable.on('resize', (event: OnResize) => {
      const snapshot = snapshotRef.current
      if (!snapshot) return
      const sideOnly = event.direction[1] === 0 && Math.abs(event.direction[0]) === 1
      if (sideOnly && capabilities.lineWidth && snapshot.values.margin_lr != null) {
        const marginLr = roundStep(clamp(
          snapshot.values.margin_lr - event.dist[0] / 2 * referenceWidth / compositionWidth,
          0,
          Math.max(0, referenceWidth / 2 - 1),
        ))
        schedulePatch({ margin_lr: marginLr })
        return
      }
      const ratioX = event.width / snapshot.targetWidth
      const ratioY = event.height / snapshot.targetHeight
      const ratio = Math.max(0.05, Math.max(ratioX, ratioY))
      const fontSize = Math.max(1, roundStep(snapshot.values.font_size * ratio))
      schedulePatch({ font_size: fontSize })
    })
    moveable.on('resizeEnd', (event: OnResizeEnd) => end(Boolean(event.isDrag)))

    moveable.on('rotateStart', (event: OnRotateStart) => {
      begin()
      event.set(snapshotRef.current?.values.angle ?? 0)
    })
    moveable.on('rotate', (event: OnRotate) => {
      const step = shiftRef.current ? 15 : 1
      const angle = roundStep(event.rotation, step)
      schedulePatch({ angle })
    })
    moveable.on('rotateEnd', (event: OnRotateEnd) => end(Boolean(event.isDrag)))

    const updateModifier = (event: KeyboardEvent) => {
      shiftRef.current = event.shiftKey
      moveable.throttleRotate = event.shiftKey ? 15 : 1
    }
    const cancelInteraction = (event: KeyboardEvent) => {
      updateModifier(event)
      if (event.key !== 'Escape' || !snapshotRef.current) return
      event.preventDefault()
      if (frameRef.current !== null) window.cancelAnimationFrame(frameRef.current)
      frameRef.current = null
      pendingPatchRef.current = null
      lastPatchRef.current = null
      cancellingRef.current = true
      snapshotRef.current = null
      moveable.stopDrag()
      callbacksRef.current.onCancel?.()
      callbacksRef.current.onInteractionEnd?.(false)
      scheduleRectReconcile()
      cancellingRef.current = false
    }
    const releaseModifier = (event: KeyboardEvent) => updateModifier(event)
    const releaseOutside = () => {
      shiftRef.current = false
      moveable.throttleRotate = 1
    }
    window.addEventListener('keydown', cancelInteraction)
    window.addEventListener('keyup', releaseModifier)
    window.addEventListener('blur', releaseOutside)
    return () => {
      window.cancelAnimationFrame(mountRectFrame)
      window.removeEventListener('keydown', cancelInteraction)
      window.removeEventListener('keyup', releaseModifier)
      window.removeEventListener('blur', releaseOutside)
      shiftRef.current = false
      moveable.throttleRotate = 1
      if (frameRef.current !== null) window.cancelAnimationFrame(frameRef.current)
      frameRef.current = null
      if (rectReconcileFrameRef.current !== null) window.cancelAnimationFrame(rectReconcileFrameRef.current)
      rectReconcileFrameRef.current = null
      moveable.destroy()
      if (moveableRef.current === moveable) moveableRef.current = null
    }
  }, [activeLayer, capabilities.drag, capabilities.lineWidth, capabilities.resize, capabilities.rotate, canvasRef, compositionHeight, compositionWidth, controlScopeId, elementGuidelines, hasMeasuredScale, interactive, referenceHeight, referenceWidth])

  useLayoutEffect(() => {
    const moveable = moveableRef.current
    const canvas = canvasRef.current
    if (!moveable || !canvas) return
    const scale = readScale()
    moveable.zoom = 1 / Math.min(scale.scaleX, scale.scaleY)
    moveable.verticalGuidelines = [
      60 * compositionWidth / referenceWidth,
      compositionWidth / 2,
      compositionWidth - 60 * compositionWidth / referenceWidth,
    ]
    moveable.horizontalGuidelines = [
      100 * compositionHeight / referenceHeight,
      compositionHeight / 2,
      compositionHeight - 100 * compositionHeight / referenceHeight,
    ]
    moveable.elementGuidelines = [
      ...elementGuidelines,
      ...guidelineRefs.current.filter((element): element is HTMLDivElement => Boolean(element)),
    ]
    moveable.updateRect()
  }, [bounds, canvasRef, compositionHeight, compositionWidth, elementGuidelines, guidelineBounds, observedScale, referenceHeight, referenceWidth, values])

  // Do not mount Moveable against a guessed 1:1 plane. On a static scaled
  // canvas there may be no later owner render to correct that first frame.
  // The layout effect above runs before paint, then this measured plane mounts.
  if (!observedScale) return null
  const canvasScale = observedScale
  const lineWidthOffsets = capabilities.lineWidth && values.margin_lr != null
    ? getLineWidthControlOffsets(
        bounds,
        values.margin_lr,
        compositionWidth,
        referenceWidth,
        entry === 'cover' ? 'symmetric' : 'caption',
      )
    : null
  const inverseCanvasScale = 1 / Math.max(0.0001, Math.min(canvasScale.scaleX, canvasScale.scaleY))
  const angleRadians = Number(bounds.angle || 0) * Math.PI / 180
  const angleCos = Math.cos(angleRadians)
  const angleSin = Math.sin(angleRadians)
  const cornerHandleOffsets = {
    nw: { x: (angleCos - angleSin) * inverseCanvasScale, y: (angleSin + angleCos) * inverseCanvasScale },
    ne: { x: (-angleCos - angleSin) * inverseCanvasScale, y: (-angleSin + angleCos) * inverseCanvasScale },
    sw: { x: (angleCos + angleSin) * inverseCanvasScale, y: (angleSin - angleCos) * inverseCanvasScale },
    se: { x: (-angleCos + angleSin) * inverseCanvasScale, y: (-angleSin - angleCos) * inverseCanvasScale },
  }
  return (
    <div
      ref={containerRef}
      data-hf-transform-kernel
      data-hf-controls-visible={controlsVisible ? 'true' : 'false'}
      data-hf-entry={entry}
      data-hf-active-layer={activeLayer}
      data-hf-canvas-scale={Math.min(canvasScale.scaleX, canvasScale.scaleY).toFixed(6)}
      data-hf-margin-lr={values.margin_lr ?? ''}
      data-hf-line-width={lineWidthOffsets?.lineWidth.toFixed(4) ?? ''}
      data-hf-line-west-offset={`${(lineWidthOffsets?.west.x ?? 0).toFixed(4)},${(lineWidthOffsets?.west.y ?? 0).toFixed(4)}`}
      data-hf-line-east-offset={`${(lineWidthOffsets?.east.x ?? 0).toFixed(4)},${(lineWidthOffsets?.east.y ?? 0).toFixed(4)}`}
      className="pointer-events-none absolute left-0 top-0 z-40 overflow-visible"
      style={{
        width: compositionWidth,
        height: compositionHeight,
        transform: `scale(${canvasScale.scaleX}, ${canvasScale.scaleY})`,
        transformOrigin: '0 0',
      }}
    >
      <style>{`
        [data-hf-transform-kernel][data-hf-controls-visible="false"] [data-hf-transform-control-box],
        [data-hf-transform-kernel][data-hf-controls-visible="false"] [data-hf-transform-target] {
          opacity: 0 !important;
        }
        [data-hf-transform-control-box="${controlScopeId}"] .moveable-control.moveable-resizable,
        [data-hf-transform-control-box="${controlScopeId}"] .moveable-rotation-control {
          pointer-events: auto !important;
        }
        [data-hf-transform-control-box="${controlScopeId}"] .moveable-control.moveable-origin {
          display: none !important;
        }
        [data-hf-transform-control-box="${controlScopeId}"] .moveable-control[data-direction="w"] {
          margin-left: calc(-7px + ${lineWidthOffsets?.west.x ?? 0}px) !important;
          margin-top: calc(-7px + ${lineWidthOffsets?.west.y ?? 0}px) !important;
        }
        [data-hf-transform-control-box="${controlScopeId}"] .moveable-control[data-direction="e"] {
          margin-left: calc(-7px + ${lineWidthOffsets?.east.x ?? 0}px) !important;
          margin-top: calc(-7px + ${lineWidthOffsets?.east.y ?? 0}px) !important;
        }
        [data-hf-transform-control-box="${controlScopeId}"] .moveable-control[data-direction="w"],
        [data-hf-transform-control-box="${controlScopeId}"] .moveable-control[data-direction="e"] {
          opacity: 0 !important;
          border-color: transparent !important;
          background: transparent !important;
          box-shadow: none !important;
        }
        [data-hf-transform-control-box="${controlScopeId}"] .moveable-line.moveable-direction:not(.moveable-guideline):not(.moveable-rotation-line) {
          height: 1px !important;
          background: transparent !important;
          box-shadow: none !important;
        }
        [data-hf-transform-control-box="${controlScopeId}"] .moveable-control.moveable-resizable[data-direction="nw"],
        [data-hf-transform-control-box="${controlScopeId}"] .moveable-control.moveable-resizable[data-direction="ne"],
        [data-hf-transform-control-box="${controlScopeId}"] .moveable-control.moveable-resizable[data-direction="sw"],
        [data-hf-transform-control-box="${controlScopeId}"] .moveable-control.moveable-resizable[data-direction="se"] {
          width: 14px !important;
          height: 14px !important;
          border: 2px solid #8b5cf6 !important;
          border-radius: 9999px !important;
          background: #ffffff !important;
          box-shadow: 0 0 4px rgba(0, 0, 0, 0.5) !important;
        }
        [data-hf-transform-control-box="${controlScopeId}"] .moveable-control.moveable-resizable[data-direction="nw"] {
          margin-left: calc(-7px + ${cornerHandleOffsets.nw.x}px) !important;
          margin-top: calc(-7px + ${cornerHandleOffsets.nw.y}px) !important;
        }
        [data-hf-transform-control-box="${controlScopeId}"] .moveable-control.moveable-resizable[data-direction="ne"] {
          margin-left: calc(-7px + ${cornerHandleOffsets.ne.x}px) !important;
          margin-top: calc(-7px + ${cornerHandleOffsets.ne.y}px) !important;
        }
        [data-hf-transform-control-box="${controlScopeId}"] .moveable-control.moveable-resizable[data-direction="sw"] {
          margin-left: calc(-7px + ${cornerHandleOffsets.sw.x}px) !important;
          margin-top: calc(-7px + ${cornerHandleOffsets.sw.y}px) !important;
        }
        [data-hf-transform-control-box="${controlScopeId}"] .moveable-control.moveable-resizable[data-direction="se"] {
          margin-left: calc(-7px + ${cornerHandleOffsets.se.x}px) !important;
          margin-top: calc(-7px + ${cornerHandleOffsets.se.y}px) !important;
        }
        [data-hf-transform-control-box="${controlScopeId}"] .moveable-rotation {
          height: calc(24px * var(--zoom)) !important;
        }
        [data-hf-transform-control-box="${controlScopeId}"] .moveable-rotation-line {
          width: 1px !important;
          height: calc(20px * var(--zoom)) !important;
          background: rgba(167, 139, 250, 0.8) !important;
        }
        [data-hf-transform-control-box="${controlScopeId}"] .moveable-rotation-control {
          display: flex !important;
          align-items: center !important;
          justify-content: center !important;
          width: 16px !important;
          height: 16px !important;
          margin-left: -8px !important;
          margin-top: -8px !important;
          border: 2px solid #8b5cf6 !important;
          border-radius: 9999px !important;
          background: #ffffff !important;
          box-shadow: 0 0 4px rgba(0, 0, 0, 0.5) !important;
          cursor: grab !important;
        }
        [data-hf-transform-control-box="${controlScopeId}"] .moveable-rotation-control:active {
          cursor: grabbing !important;
        }
        [data-hf-transform-control-box="${controlScopeId}"] .moveable-rotation-control::after {
          content: "\\f2f1";
          font-family: "Font Awesome 6 Free";
          color: #7c3aed;
          font-size: 7px;
          font-weight: 900;
          line-height: 1;
        }
        [data-hf-transform-control-box="${controlScopeId}"] .moveable-guideline {
          background: #06b6d4 !important;
          box-shadow: 0 0 6px rgba(6, 182, 212, 0.53) !important;
        }
        [data-hf-transform-control-box="${controlScopeId}"] .moveable-size-value {
          display: none !important;
        }
      `}</style>
      {guidelineBounds.map((guideline, index) => (
        <div
          key={index}
          ref={(element) => { guidelineRefs.current[index] = element }}
          data-hf-element-guideline={index}
          aria-hidden="true"
          className="pointer-events-none absolute opacity-0"
          style={getTextLayerTargetStyle(guideline, compositionWidth, compositionHeight)}
        />
      ))}
      <div
        ref={targetRef}
        data-hf-transform-target
        data-hf-selected-layer={activeLayer}
        className="pointer-events-auto absolute cursor-move bg-transparent"
        style={{
          ...getTextLayerTargetStyle(bounds, compositionWidth, compositionHeight),
          borderRadius: 4 / Math.max(0.0001, Math.min(canvasScale.scaleX, canvasScale.scaleY)),
          boxShadow: `0 0 0 ${2 / Math.max(0.0001, Math.min(canvasScale.scaleX, canvasScale.scaleY))}px rgba(167, 139, 250, 0.9)`,
        }}
        onClick={onTargetClick}
      />
    </div>
  )
}
