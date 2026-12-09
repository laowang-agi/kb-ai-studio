import { StrictMode, useMemo, useRef, useState } from 'react'
import { createRoot } from 'react-dom/client'

import '@fortawesome/fontawesome-free/css/all.min.css'
import '../../src/index.css'

import type { SubtitleTemplateStyle } from '../../src/api/subtitleTemplate'
import {
  TextLayerTransformKernel,
  type TextLayerBounds,
  type TextLayerTransformPatch,
  type TextLayerTransformValues,
} from '../../src/features/interaction/TextLayerTransformKernel'
import SubtitleStyleSettingsPanel from '../../src/features/subtitle/SubtitleStyleSettingsPanel'
import { DEFAULT_SUBTITLE_STYLE } from '../../src/features/subtitle/subtitleShared'

const COMPOSITION_WIDTH = 1080
const COMPOSITION_HEIGHT = 1920
const SCREEN_SCALE = 0.25

declare global {
  interface Window {
    __subtitleVisualHarness: {
      events: Array<{ type: string; patch?: TextLayerTransformPatch }>
      reset: () => void
      setControlsVisible: (visible: boolean) => void
      setAngle: (angle: number) => void
    }
  }
}

window.__subtitleVisualHarness = {
  events: [],
  reset: () => {},
  setControlsVisible: () => {},
  setAngle: () => {},
}

function SubtitleSettingsFixture({ variant }: { variant: 'workflow' | 'template' }) {
  const [activeTab, setActiveTab] = useState<'basic' | 'title' | 'highlight'>('basic')
  const [style, setStyle] = useState<SubtitleTemplateStyle>({ ...DEFAULT_SUBTITLE_STYLE })
  const updateStyle = (field: string, value: unknown) => {
    setStyle((current) => ({ ...current, [field]: value }))
  }
  const applyUpdates = (updates: Partial<SubtitleTemplateStyle>) => {
    setStyle((current) => ({ ...current, ...updates }))
  }
  return (
    <section
      className={`subtitle-settings-section subtitle-settings-${variant}`}
      data-hf-subtitle-settings-harness={variant}
      data-hf-active-tab={activeTab}
    >
      <h2>{variant} real subtitle settings</h2>
      <div className={`subtitle-settings-body subtitle-settings-body-${variant}`}>
        <SubtitleStyleSettingsPanel
          style={style}
          fontList={[]}
          activeTab={activeTab}
          onTabChange={setActiveTab}
          updateDraftStyleInfo={updateStyle}
          applyDraftStyleUpdates={applyUpdates}
        />
      </div>
    </section>
  )
}

function boundsFromValues(values: TextLayerTransformValues): TextLayerBounds {
  const layoutWidth = Math.max(2, COMPOSITION_WIDTH - 2 * Number(values.margin_lr || 0))
  const layoutHeight = 150 * values.font_size / 60
  const anchorX = COMPOSITION_WIDTH / 2 + values.position_x
  const anchorY = COMPOSITION_HEIGHT / 2 + values.position_y
  return {
    x: anchorX - layoutWidth / 2,
    y: anchorY - layoutHeight / 2,
    width: layoutWidth,
    height: layoutHeight,
    anchorX,
    anchorY,
    layoutWidth,
    layoutHeight,
    xShiftPercent: -50,
    yShiftPercent: -50,
    angle: values.angle,
  }
}

function VisualOverlayFixture() {
  const canvasRef = useRef<HTMLDivElement | null>(null)
  const initial: TextLayerTransformValues = {
    position_x: 0,
    position_y: 0,
    angle: 0,
    font_size: 60,
    margin_lr: 216,
  }
  const [values, setValues] = useState<TextLayerTransformValues>({ ...initial })
  const valuesRef = useRef(values)
  const interactionStartRef = useRef(values)
  const [controlsVisible, setControlsVisible] = useState(true)
  valuesRef.current = values
  const bounds = useMemo(() => boundsFromValues(values), [values])

  window.__subtitleVisualHarness.reset = () => {
    window.__subtitleVisualHarness.events.length = 0
    setValues({ ...initial })
    setControlsVisible(true)
  }
  window.__subtitleVisualHarness.setControlsVisible = setControlsVisible
  window.__subtitleVisualHarness.setAngle = (angle) => {
    setValues((current) => ({ ...current, angle }))
  }

  return (
    <section data-hf-visual-overlay-harness>
      <h2>b9 visual overlay target</h2>
      <div className="visual-overlay-viewport">
        <div ref={canvasRef} className="visual-overlay-canvas" data-hf-visual-overlay-canvas>
          <TextLayerTransformKernel
            canvasRef={canvasRef}
            bounds={bounds}
            compositionWidth={COMPOSITION_WIDTH}
            compositionHeight={COMPOSITION_HEIGHT}
            values={values}
            interactive
            controlsVisible={controlsVisible}
            entry="workflow-subtitle"
            activeLayer="main"
            capabilities={{ drag: true, resize: true, rotate: true, lineWidth: true }}
            onPatch={(patch) => setValues((current) => ({ ...current, ...patch }))}
            onCommit={(patch) => window.__subtitleVisualHarness.events.push({ type: 'commit', patch: { ...patch } })}
            onInteractionStart={() => {
              interactionStartRef.current = { ...valuesRef.current }
            }}
            onCancel={() => setValues(interactionStartRef.current)}
          />
        </div>
      </div>
      <output
        data-hf-visual-overlay-state
        data-position-x={values.position_x}
        data-position-y={values.position_y}
        data-angle={values.angle}
        data-font-size={values.font_size}
        data-margin-lr={values.margin_lr}
      >
        {JSON.stringify(values)}
      </output>
    </section>
  )
}

function App() {
  return (
    <main>
      <SubtitleSettingsFixture variant="workflow" />
      <SubtitleSettingsFixture variant="template" />
      <VisualOverlayFixture />
    </main>
  )
}

const style = document.createElement('style')
style.textContent = `
  * { box-sizing: border-box; }
  html, body { margin: 0; min-width: 1024px; min-height: 720px; background: #111827; color: #e5e7eb; font-family: system-ui, sans-serif; }
  main { display: flex; flex-wrap: wrap; align-items: flex-start; gap: 32px; padding: 24px; }
  section { width: 280px; }
  h2 { height: 22px; margin: 0 0 8px; font-size: 13px; }
  .visual-overlay-viewport, .visual-overlay-canvas { position: relative; width: ${COMPOSITION_WIDTH * SCREEN_SCALE}px; height: ${COMPOSITION_HEIGHT * SCREEN_SCALE}px; overflow: visible; background: #030712; }
  .visual-overlay-viewport { box-shadow: 0 0 0 1px #374151; }
  .subtitle-settings-section { color: #111827; }
  .subtitle-settings-workflow { width: 392px; }
  .subtitle-settings-template { width: 520px; }
  .subtitle-settings-body { overflow: visible; border: 1px solid #e2e8f0; background: #ffffff; }
  .subtitle-settings-body-workflow { padding: 12px 16px; }
  .subtitle-settings-body-template { padding: 20px; }
`
document.head.append(style)

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <App />
  </StrictMode>,
)
