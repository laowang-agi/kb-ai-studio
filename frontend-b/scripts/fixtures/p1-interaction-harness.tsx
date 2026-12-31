import { StrictMode, useMemo, useRef, useState } from 'react'
import { createRoot } from 'react-dom/client'

import '../../src/index.css'

import type { CoverStyleDraft } from '../../src/api/cover'
import type { SubtitleTemplateStyle } from '../../src/api/subtitleTemplate'
import {
  TextLayerTransformKernel,
  getTextLayerTargetStyle,
  type TextLayerBounds,
  type TextLayerTransformPatch,
  type TextLayerTransformValues,
} from '../../src/features/interaction/TextLayerTransformKernel'
import { HyperframesCoverEditorCanvas } from '../../src/features/cover/HyperframesCoverEditorCanvas'
import { CoverSettingsPanel } from '../../src/features/cover/CoverSettingsPanel'
import { HyperframesSubtitleEditorLayer } from '../../src/features/subtitle/HyperframesSubtitleEditorLayer'

declare const __P1_CAPTION_HTML__: string
declare const __P1_COVER_HTML__: string

const COMPOSITION_WIDTH = 1080
const COMPOSITION_HEIGHT = 1920
const SCREEN_SCALE = 0.25

type Entry = 'workflow-subtitle' | 'template-subtitle' | 'cover'
type Layer = 'main' | 'title' | 'cover'
type HarnessCommand = {
  reset: () => void
  setMounted: (mounted: boolean) => void
  setLayer: (layer: Layer) => void
  setValues: (patch: TextLayerTransformPatch) => void
  hotUpdate: () => void
}
type SelectionHarnessCommand = {
  reset: () => void
  setEntry: (entry: Exclude<Entry, 'cover'>) => void
  setStyle: (patch: Partial<SubtitleTemplateStyle>) => void
}
type CanonicalVariant = 'portrait-720x1280' | 'landscape-1920x1080'
type CanonicalHarnessCommand = {
  reset: () => void
  setValues: (patch: TextLayerTransformPatch) => void
}
type CoverOwnerHarnessCommand = {
  reset: () => void
  setStyle: (patch: Partial<CoverStyleDraft>) => void
}

declare global {
  interface Window {
    __p1Harness: {
      events: Array<Record<string, unknown>>
      commands: Partial<Record<Entry, HarnessCommand>>
      selection?: SelectionHarnessCommand
      variants: Partial<Record<CanonicalVariant, CanonicalHarnessCommand>>
      coverOwner?: CoverOwnerHarnessCommand
    }
  }
}

window.__p1Harness = { events: [], commands: {}, variants: {} }

const SELECTION_STYLE: SubtitleTemplateStyle = {
  font_name: 'Arial',
  font_size: 96,
  margin_bottom: 0,
  margin_lr: 216,
  font_color: '#ffffff',
  stroke_color: '#111111',
  stroke_width: 4,
  italic: false,
  bold: true,
  keyword_enable: false,
  keywords: [],
  align: 'middle-center',
  position_x: 0,
  position_y: 0,
  angle: 0,
  animation: 'none',
  title_enable: true,
  title_font_name: 'Arial',
  title_font_size: 84,
  title_font_color: '#facc15',
  title_stroke_color: '#111111',
  title_stroke_width: 4,
  title_bold: true,
  title_align: 'middle-center',
  title_position_x: 0,
  title_position_y: 0,
  title_angle: 0,
  title_start_time: 0,
  title_duration: 3,
  title_animation: 'none',
}

const COVER_OWNER_STYLE: CoverStyleDraft = {
  image_blur_strength: 0,
  font: 'arial',
  font_size: 80,
  bottom_margin: 960,
  left_margin: 0,
  align: 'middle-center',
  angle: 0,
  letter_spacing: 2,
  is_vertical: false,
  position_x: 0,
  position_y: 0,
  font_color: '#ffd200',
  stroke_color: '#000000',
  stroke_width: 3,
  shadow_color: '#000000',
  shadow_alpha: 100,
  shadow_depth: 4,
  shadow_blur: 0,
  shadow_angle: 315,
  bg_opacity: 0,
  bg_color: '#000000',
  bg_width_offset: 0,
  bg_height_offset: 0,
  bg_radius: 12,
  italic: false,
  bold: true,
}

const initialValues = (entry: Entry): TextLayerTransformValues => ({
  position_x: entry === 'cover' ? 80 : 0,
  position_y: entry === 'cover' ? -120 : 0,
  angle: 0,
  font_size: entry === 'cover' ? 72 : 60,
  margin_lr: entry === 'cover' ? undefined : 216,
})

// Keep this second text layer separate from the active target. Its horizontal
// gap is exactly 26 composition pixels when the subtitle target is centred,
// so a vertical centre snap produces a non-zero Moveable distance digit that
// the real-browser acceptance smoke can measure.
const ELEMENT_GUIDELINE_BOUNDS: TextLayerBounds = {
  x: 890,
  y: 550,
  width: 120,
  height: 100,
  anchorX: 950,
  anchorY: 600,
  layoutWidth: 120,
  layoutHeight: 100,
  xShiftPercent: -50,
  yShiftPercent: -50,
  angle: 0,
}

function boundsFromValues(entry: Entry, values: TextLayerTransformValues): TextLayerBounds {
  const lineWidth = entry !== 'cover'
  const layoutWidth = lineWidth
    ? Math.max(2, COMPOSITION_WIDTH - 2 * Number(values.margin_lr || 0))
    : 360 * values.font_size / 72
  const layoutHeight = (entry === 'cover' ? 120 : 150) * values.font_size / (entry === 'cover' ? 72 : 60)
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

function emit(entry: Entry, type: string, values: TextLayerTransformValues, patch?: TextLayerTransformPatch) {
  window.__p1Harness.events.push({
    entry,
    type,
    patch: patch ? { ...patch } : null,
    values: { ...values, ...(patch || {}) },
    at: performance.now(),
  })
}

function Fixture({ entry }: { entry: Entry }) {
  const canvasRef = useRef<HTMLDivElement | null>(null)
  const [values, setValues] = useState<TextLayerTransformValues>(() => initialValues(entry))
  const valuesRef = useRef(values)
  const interactionStartRef = useRef(values)
  const [mounted, setMounted] = useState(true)
  const [activeLayer, setActiveLayer] = useState<Layer>(entry === 'cover' ? 'cover' : 'main')
  const bounds = useMemo(() => boundsFromValues(entry, values), [entry, values])
  valuesRef.current = values

  const apply = (patch: TextLayerTransformPatch, type: 'patch' | 'commit') => {
    emit(entry, type, valuesRef.current, patch)
    setValues((current) => ({ ...current, ...patch }))
  }

  window.__p1Harness.commands[entry] = {
    reset: () => {
      const next = initialValues(entry)
      setValues(next)
      setMounted(true)
      setActiveLayer(entry === 'cover' ? 'cover' : 'main')
      emit(entry, 'reset', next)
    },
    setMounted,
    setLayer: (layer) => setActiveLayer(entry === 'cover' ? 'cover' : layer),
    setValues: (patch) => setValues((current) => ({ ...current, ...patch })),
    hotUpdate: () => setValues((current) => ({ ...current, position_y: current.position_y === 7 ? 8 : 7 })),
  }

  return (
    <section data-hf-harness-entry={entry}>
      <h2>{entry}</h2>
      <div className="viewport">
        <div ref={canvasRef} className="canvas" data-hf-harness-canvas={entry}>
          <div
            data-hf-visible-element-guideline={entry}
            aria-hidden="true"
            style={getTextLayerTargetStyle(ELEMENT_GUIDELINE_BOUNDS, COMPOSITION_WIDTH, COMPOSITION_HEIGHT)}
          />
          <div
            data-hf-visible-layer={entry}
            data-hf-visible-selected-layer={activeLayer}
            style={getTextLayerTargetStyle(bounds, COMPOSITION_WIDTH, COMPOSITION_HEIGHT)}
          >
            <span>{activeLayer}</span>
          </div>
          {mounted ? (
            <TextLayerTransformKernel
              canvasRef={canvasRef}
              bounds={bounds}
              compositionWidth={COMPOSITION_WIDTH}
              compositionHeight={COMPOSITION_HEIGHT}
              values={values}
              interactive
              entry={entry}
              activeLayer={activeLayer}
              capabilities={{ drag: true, resize: true, rotate: true, lineWidth: entry !== 'cover' }}
              guidelineBounds={[ELEMENT_GUIDELINE_BOUNDS]}
              onPatch={(patch) => apply(patch, 'patch')}
              onCommit={(patch) => apply(patch, 'commit')}
              onInteractionStart={() => {
                interactionStartRef.current = { ...valuesRef.current }
                emit(entry, 'start', valuesRef.current)
              }}
              onInteractionEnd={(dragged) => emit(entry, dragged ? 'end' : 'cancel-end', valuesRef.current)}
              onCancel={() => {
                emit(entry, 'cancel', valuesRef.current)
                setValues(interactionStartRef.current)
              }}
            />
          ) : null}
        </div>
      </div>
      <output
        data-hf-style-state={entry}
        data-position-x={values.position_x}
        data-position-y={values.position_y}
        data-angle={values.angle}
        data-font-size={values.font_size}
        data-margin-lr={values.margin_lr ?? ''}
        data-active-layer={activeLayer}
      >
        {JSON.stringify(values)}
      </output>
    </section>
  )
}

function SelectionOwnerFixture() {
  const [entry, setEntry] = useState<Exclude<Entry, 'cover'>>('workflow-subtitle')
  const [activeLayer, setActiveLayer] = useState<'main' | 'title'>('main')
  const [selectedLayer, setSelectedLayer] = useState<'main' | 'title' | null>('main')
  const [style, setStyle] = useState<SubtitleTemplateStyle>({ ...SELECTION_STYLE })
  const [ready, setReady] = useState(false)
  const [mountKey, setMountKey] = useState(0)

  const reset = () => {
    setActiveLayer('main')
    setSelectedLayer('main')
    setStyle({ ...SELECTION_STYLE })
    setReady(false)
    setMountKey((current) => current + 1)
  }
  window.__p1Harness.selection = {
    reset,
    setStyle: (patch) => setStyle((current) => ({ ...current, ...patch })),
    setEntry: (nextEntry) => {
      setEntry(nextEntry)
      reset()
    },
  }

  return (
    <section data-hf-selection-harness data-hf-selection-entry={entry}>
      <h2>real selection owner ({entry})</h2>
      <div className="selection-viewport">
        <HyperframesSubtitleEditorLayer
          key={`${entry}-${mountKey}`}
          html={__P1_CAPTION_HTML__}
          width={COMPOSITION_WIDTH}
          height={COMPOSITION_HEIGHT}
          currentTime={1}
          style={style}
          interactive
          activeLayer={activeLayer}
          selectedLayer={selectedLayer}
          entry={entry}
          renderWidth={COMPOSITION_WIDTH}
          renderHeight={COMPOSITION_HEIGHT}
          className="h-full w-full"
          onActiveLayerChange={(layer) => {
            window.__p1Harness.events.push({ entry: `selection-${entry}`, type: 'select', layer, at: performance.now() })
            setActiveLayer(layer)
          }}
          onSelectedLayerChange={(layer) => {
            window.__p1Harness.events.push({ entry: `selection-${entry}`, type: 'selected', layer, at: performance.now() })
            setSelectedLayer(layer)
          }}
          onStyleCommit={(patch) => {
            window.__p1Harness.events.push({ entry: `selection-${entry}`, type: 'commit', patch, at: performance.now() })
            setStyle((current) => ({ ...current, ...patch }))
          }}
          onReadyChange={setReady}
          onError={(message) => {
            window.__p1Harness.events.push({ entry: `selection-${entry}`, type: 'error', message, at: performance.now() })
          }}
        />
      </div>
      <output
        data-hf-selection-state
        data-entry={entry}
        data-ready={ready ? 'true' : 'false'}
        data-active-layer={activeLayer}
        data-selected-layer={selectedLayer ?? 'none'}
        data-position-x={style.position_x ?? 0}
        data-position-y={style.position_y ?? 0}
        data-title-position-x={style.title_position_x ?? 0}
        data-title-position-y={style.title_position_y ?? 0}
        data-margin-lr={style.margin_lr}
        data-font-size={style.font_size}
      >
        {JSON.stringify({ entry, ready, activeLayer, selectedLayer, style })}
      </output>
    </section>
  )
}

function CoverOwnerFixture() {
  const [style, setStyle] = useState<CoverStyleDraft>({ ...COVER_OWNER_STYLE })
  const [ready, setReady] = useState(false)
  const [mountKey, setMountKey] = useState(0)
  window.__p1Harness.coverOwner = {
    setStyle: (patch) => setStyle((current) => ({ ...current, ...patch })),
    reset: () => {
      setStyle({ ...COVER_OWNER_STYLE })
      setReady(false)
      setMountKey((current) => current + 1)
    },
  }

  return (
    <section data-hf-cover-owner-harness>
      <h2>real cover owner</h2>
      <div className="cover-owner-viewport">
        <HyperframesCoverEditorCanvas
          key={mountKey}
          html={__P1_COVER_HTML__}
          width={COMPOSITION_WIDTH}
          height={COMPOSITION_HEIGHT}
          style={style}
          interactive
          showSafeZone={false}
          className="h-full w-full"
          onStyleChange={(patch) => {
            window.__p1Harness.events.push({ entry: 'cover-owner', type: 'change', patch: { ...patch }, at: performance.now() })
            setStyle((current) => ({ ...current, ...patch }))
          }}
          onReadyChange={setReady}
          onError={(message) => {
            window.__p1Harness.events.push({ entry: 'cover-owner', type: 'error', message, at: performance.now() })
          }}
        />
      </div>
      <output
        data-hf-cover-owner-state
        data-ready={ready ? 'true' : 'false'}
        data-position-x={style.position_x}
        data-position-y={style.position_y}
        data-bottom-margin={style.bottom_margin}
        data-left-margin={style.left_margin}
        data-font-size={style.font_size}
        data-angle={style.angle}
      >
        {JSON.stringify(style)}
      </output>
    </section>
  )
}

function CoverSettingsFixture() {
  const [style, setStyle] = useState<CoverStyleDraft>({ ...COVER_OWNER_STYLE })
  return (
    <section className="cover-settings-section" data-hf-cover-settings-harness>
      <h2>real cover settings</h2>
      <CoverSettingsPanel
        variant="styleOnly"
        styleContentScrollable={false}
        hasCustomCover={false}
        customCoverMode="overlay_text"
        onCustomCoverModeChange={() => {}}
        onClearCustomCover={() => {}}
        customCoverName=""
        uploading={false}
        fontList={[]}
        style={style}
        onStyleChange={(key, value) => setStyle((current) => ({ ...current, [key]: value }))}
        onUploadRequested={() => {}}
      />
      <output data-hf-cover-settings-state data-left-margin={style.left_margin}>
        {JSON.stringify({ left_margin: style.left_margin })}
      </output>
    </section>
  )
}

function canonicalVariantBounds(values: TextLayerTransformValues, width: number, height: number): TextLayerBounds {
  const marginPx = Number(values.margin_lr || 0) * width / COMPOSITION_WIDTH
  const layoutWidth = Math.max(2, width - marginPx * 2)
  const layoutHeight = 150 * height / COMPOSITION_HEIGHT
  const anchorX = width / 2 + values.position_x * width / COMPOSITION_WIDTH
  const anchorY = height / 2 + values.position_y * height / COMPOSITION_HEIGHT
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

function CanonicalVariantFixture({ id, width, height }: { id: CanonicalVariant; width: number; height: number }) {
  const canvasRef = useRef<HTMLDivElement | null>(null)
  const initial: TextLayerTransformValues = { position_x: 0, position_y: 0, angle: 0, font_size: 60, margin_lr: 0 }
  const [values, setValues] = useState<TextLayerTransformValues>(initial)
  const valuesRef = useRef(values)
  valuesRef.current = values
  const bounds = useMemo(() => canonicalVariantBounds(values, width, height), [height, values, width])
  const emitVariant = (type: 'patch' | 'commit', patch: TextLayerTransformPatch) => {
    window.__p1Harness.events.push({ entry: id, type, patch: { ...patch }, at: performance.now() })
    setValues((current) => ({ ...current, ...patch }))
  }
  window.__p1Harness.variants[id] = {
    reset: () => setValues({ ...initial }),
    setValues: (patch) => setValues((current) => ({ ...current, ...patch })),
  }

  return (
    <section className={width > height ? 'canonical-landscape' : ''} data-hf-canonical-variant={id}>
      <h2>{id}</h2>
      <div
        ref={canvasRef}
        className="canonical-canvas"
        style={{ width: width * SCREEN_SCALE, height: height * SCREEN_SCALE }}
      >
        <div data-hf-canonical-visible style={getTextLayerTargetStyle(bounds, width, height)} />
        <TextLayerTransformKernel
          canvasRef={canvasRef}
          bounds={bounds}
          compositionWidth={width}
          compositionHeight={height}
          values={values}
          interactive
          entry="workflow-subtitle"
          activeLayer="main"
          capabilities={{ drag: true, resize: true, rotate: false, lineWidth: true }}
          onPatch={(patch) => emitVariant('patch', patch)}
          onCommit={(patch) => emitVariant('commit', patch)}
        />
      </div>
      <output
        data-hf-canonical-state={id}
        data-position-x={values.position_x}
        data-position-y={values.position_y}
        data-margin-lr={values.margin_lr}
        data-font-size={values.font_size}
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
      <SelectionOwnerFixture />
      <CoverOwnerFixture />
      <CoverSettingsFixture />
      <CanonicalVariantFixture id="portrait-720x1280" width={720} height={1280} />
      <CanonicalVariantFixture id="landscape-1920x1080" width={1920} height={1080} />
    </main>
  )
}

const style = document.createElement('style')
style.textContent = `
  * { box-sizing: border-box; }
  html, body { margin: 0; min-width: 1024px; min-height: 720px; background: #111827; color: #e5e7eb; font: 12px/1.4 system-ui, sans-serif; }
  main { display: flex; flex-wrap: wrap; align-items: flex-start; gap: 32px; padding: 24px; }
  section { width: 280px; }
  h2 { height: 22px; margin: 0 0 8px; font-size: 13px; }
  .viewport { position: relative; width: ${COMPOSITION_WIDTH * SCREEN_SCALE}px; height: ${COMPOSITION_HEIGHT * SCREEN_SCALE}px; overflow: visible; background: #030712; box-shadow: 0 0 0 1px #374151; }
  /* Match production: the owner is already screen-sized. The shared kernel
     must create the 1080x1920 scaled design plane itself. */
  .canvas { position: relative; width: ${COMPOSITION_WIDTH * SCREEN_SCALE}px; height: ${COMPOSITION_HEIGHT * SCREEN_SCALE}px; overflow: visible; }
  .selection-viewport { position: relative; width: ${COMPOSITION_WIDTH * SCREEN_SCALE}px; height: ${COMPOSITION_HEIGHT * SCREEN_SCALE}px; overflow: visible; background: #030712; box-shadow: 0 0 0 1px #a78bfa; }
  .cover-owner-viewport { position: relative; width: ${COMPOSITION_WIDTH * SCREEN_SCALE}px; height: ${COMPOSITION_HEIGHT * SCREEN_SCALE}px; overflow: visible; background: #030712; box-shadow: 0 0 0 1px #22c55e; }
  .canonical-canvas { position: relative; overflow: visible; background: #030712; box-shadow: 0 0 0 1px #f59e0b; }
  .canonical-landscape { width: 490px; }
  .cover-settings-section { width: 420px; color: #111827; }
  [data-hf-canonical-visible] { position: absolute; border: 2px solid #f59e0b; background: rgba(245, 158, 11, .12); }
  [data-hf-visible-layer] { position: absolute; display: grid; place-items: center; border: 2px solid #22d3ee; background: rgba(34, 211, 238, .12); color: white; transform-origin: center center; }
  [data-hf-visible-element-guideline] { pointer-events: none; position: absolute; border: 2px dashed #f59e0b; background: rgba(245, 158, 11, .08); transform-origin: center center; }
  [data-hf-visible-layer] span { font-size: 44px; font-weight: 700; }
  output { display: block; width: 270px; margin-top: 8px; overflow: hidden; color: #9ca3af; white-space: nowrap; text-overflow: ellipsis; }
`
document.head.append(style)

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <App />
  </StrictMode>,
)
