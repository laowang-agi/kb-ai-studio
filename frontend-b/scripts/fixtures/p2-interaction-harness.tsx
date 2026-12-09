import { StrictMode, useMemo, useRef, useState } from 'react'
import { createRoot } from 'react-dom/client'

import '../../src/index.css'

import {
  TextLayerTransformKernel,
  getTextLayerTargetStyle,
  type TextLayerBounds,
  type TextLayerTransformPatch,
  type TextLayerTransformValues,
} from '../../src/features/interaction/TextLayerTransformKernel'

const WIDTH = 1080
const HEIGHT = 1920
const SCALE = 0.25

type Entry = 'workflow-subtitle' | 'template-subtitle' | 'cover'

declare global {
  interface Window {
    __p2Harness: {
      events: Array<Record<string, unknown>>
      commands: Partial<Record<Entry, { reset: () => void }>>
    }
  }
}

window.__p2Harness = {
  events: [],
  commands: {},
}

const initialValues = (): TextLayerTransformValues => ({
  position_x: 0,
  position_y: 0,
  angle: 0,
  font_size: 60,
  margin_lr: 216,
})

function boundsFromValues(values: TextLayerTransformValues): TextLayerBounds {
  const fontRatio = values.font_size / 60
  const layoutWidth = 420 * fontRatio
  const layoutHeight = 150 * fontRatio
  const anchorX = WIDTH / 2 + values.position_x
  const anchorY = HEIGHT / 2 + values.position_y
  const radians = values.angle * Math.PI / 180
  const width = Math.abs(layoutWidth * Math.cos(radians)) + Math.abs(layoutHeight * Math.sin(radians))
  const height = Math.abs(layoutWidth * Math.sin(radians)) + Math.abs(layoutHeight * Math.cos(radians))
  return {
    x: anchorX - width / 2,
    y: anchorY - height / 2,
    width,
    height,
    anchorX,
    anchorY,
    layoutWidth,
    layoutHeight,
    xShiftPercent: -50,
    yShiftPercent: -50,
    angle: values.angle,
  }
}

function Fixture({ entry }: { entry: Entry }) {
  const canvasRef = useRef<HTMLDivElement | null>(null)
  const [values, setValues] = useState<TextLayerTransformValues>(initialValues)
  const valuesRef = useRef(values)
  const interactionStartRef = useRef(values)
  const bounds = useMemo(() => boundsFromValues(values), [values])
  valuesRef.current = values

  const emit = (type: string, patch?: TextLayerTransformPatch) => {
    window.__p2Harness.events.push({
      entry,
      type,
      patch: patch ? { ...patch } : null,
      values: { ...valuesRef.current, ...(patch || {}) },
      at: performance.now(),
    })
  }
  const apply = (patch: TextLayerTransformPatch, type: 'patch' | 'commit') => {
    emit(type, patch)
    setValues((current) => ({ ...current, ...patch }))
  }

  window.__p2Harness.commands[entry] = {
    reset: () => {
      const next = initialValues()
      valuesRef.current = next
      setValues(next)
      window.__p2Harness.events = []
      emit('reset')
    },
  }

  return (
    <section data-hf-p2-entry={entry}>
      <h2>{entry}</h2>
      <div className="viewport">
        <div ref={canvasRef} className="canvas" data-hf-p2-canvas={entry}>
          <div
            data-hf-p2-visible={entry}
            style={getTextLayerTargetStyle(bounds, WIDTH, HEIGHT)}
          >
            {entry}
          </div>
          <TextLayerTransformKernel
            canvasRef={canvasRef}
            bounds={bounds}
            compositionWidth={WIDTH}
            compositionHeight={HEIGHT}
            values={values}
            interactive
            entry={entry}
            activeLayer={entry === 'cover' ? 'cover' : 'main'}
            capabilities={{ drag: true, resize: true, rotate: true, lineWidth: true }}
            onPatch={(patch) => apply(patch, 'patch')}
            onCommit={(patch) => apply(patch, 'commit')}
            onInteractionStart={() => {
              interactionStartRef.current = { ...valuesRef.current }
              emit('start')
            }}
            onInteractionEnd={(dragged) => emit(dragged ? 'end' : 'cancel-end')}
            onCancel={() => {
              const snapshot = { ...interactionStartRef.current }
              valuesRef.current = snapshot
              setValues(snapshot)
              emit('cancel')
            }}
          />
        </div>
      </div>
      <output
        data-hf-p2-state={entry}
        data-position-x={values.position_x}
        data-position-y={values.position_y}
        data-angle={values.angle}
        data-font-size={values.font_size}
        data-margin-lr={values.margin_lr}
        data-bound-x={bounds.x}
        data-bound-y={bounds.y}
        data-bound-width={bounds.width}
        data-bound-height={bounds.height}
      >
        {JSON.stringify(values)}
      </output>
    </section>
  )
}

function App() {
  return (
    <main>
      <Fixture entry="workflow-subtitle" />
      <Fixture entry="template-subtitle" />
      <Fixture entry="cover" />
    </main>
  )
}

const style = document.createElement('style')
style.textContent = `
  * { box-sizing: border-box; }
  html, body { margin: 0; min-width: 1024px; min-height: 720px; background: #111827; color: #e5e7eb; font: 12px/1.4 system-ui, sans-serif; }
  main { display: flex; align-items: flex-start; gap: 48px; padding: 24px; }
  section { width: ${WIDTH * SCALE}px; }
  h2 { margin: 0 0 8px; font-size: 13px; }
  .viewport, .canvas { position: relative; width: ${WIDTH * SCALE}px; height: ${HEIGHT * SCALE}px; overflow: visible; }
  .viewport { background: #030712; box-shadow: 0 0 0 1px #475569; }
  [data-hf-p2-visible] {
    position: absolute;
    display: grid;
    place-items: center;
    transform-origin: center center;
    border: 2px solid #22d3ee;
    background: rgba(34, 211, 238, .14);
    color: white;
    font-weight: 700;
  }
  output { display: block; margin-top: 8px; overflow: hidden; color: #94a3b8; white-space: nowrap; text-overflow: ellipsis; }
`
document.head.append(style)

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <App />
  </StrictMode>,
)
