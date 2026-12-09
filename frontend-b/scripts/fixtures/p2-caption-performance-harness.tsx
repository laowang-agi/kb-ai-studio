import { StrictMode, useState } from 'react'
import { createRoot } from 'react-dom/client'

import '../../src/index.css'

import type { SubtitleTemplateStyle } from '../../src/api/subtitleTemplate'
import { HyperframesSubtitleEditorLayer } from '../../src/features/subtitle/HyperframesSubtitleEditorLayer'

declare const __P2_CAPTION_HTML__: string

const COMPOSITION_WIDTH = 1080
const COMPOSITION_HEIGHT = 1920
const CURRENT_TIME = 120.25

const INITIAL_STYLE: SubtitleTemplateStyle = {
  font_name: 'Arial',
  font_size: 72,
  margin_bottom: 0,
  margin_lr: 180,
  font_color: '#ffffff',
  stroke_color: '#111111',
  stroke_width: 8,
  italic: false,
  bold: true,
  underline: false,
  keyword_enable: true,
  keywords: ['performance'],
  keyword_font_color: '#facc15',
  keyword_bg_color: '#7c3aed',
  keyword_bg_opacity: 70,
  keyword_bg_width_offset: 2,
  keyword_bg_height_offset: 1,
  keyword_bg_radius: 8,
  align: 'middle-center',
  position_x: 0,
  position_y: 0,
  angle: 0,
  line_spacing: 1.45,
  smart_wrap: true,
  animation: 'none',
  title_enable: false,
}

declare global {
  interface Window {
    __p2PerformanceHarness: {
      events: Array<Record<string, unknown>>
      reset: () => void
    }
  }
}

window.__p2PerformanceHarness = { events: [], reset: () => {} }

function PerformanceFixture() {
  const [style, setStyle] = useState<SubtitleTemplateStyle>({ ...INITIAL_STYLE })
  const [ready, setReady] = useState(false)
  const [selectedLayer, setSelectedLayer] = useState<'main' | 'title' | null>('main')
  const [mountKey, setMountKey] = useState(0)

  window.__p2PerformanceHarness.reset = () => {
    window.__p2PerformanceHarness.events.length = 0
    setStyle({ ...INITIAL_STYLE })
    setSelectedLayer('main')
    setReady(false)
    setMountKey((current) => current + 1)
  }

  return (
    <main>
      <section data-hf-p2-performance-harness>
        <h1>P2.6 production incremental caption performance</h1>
        <div className="performance-viewport">
          <HyperframesSubtitleEditorLayer
            key={mountKey}
            html={__P2_CAPTION_HTML__}
            width={COMPOSITION_WIDTH}
            height={COMPOSITION_HEIGHT}
            currentTime={CURRENT_TIME}
            style={style}
            interactive
            activeLayer="main"
            selectedLayer={selectedLayer}
            entry="workflow-subtitle"
            renderWidth={COMPOSITION_WIDTH}
            renderHeight={COMPOSITION_HEIGHT}
            className="h-full w-full"
            onSelectedLayerChange={setSelectedLayer}
            onStyleCommit={(patch) => {
              window.__p2PerformanceHarness.events.push({
                type: 'commit',
                patch: { ...patch },
                at: performance.now(),
              })
              setStyle((current) => ({ ...current, ...patch }))
            }}
            onStyleApplied={() => {
              window.__p2PerformanceHarness.events.push({ type: 'style-applied', at: performance.now() })
            }}
            onReadyChange={setReady}
            onError={(message) => {
              window.__p2PerformanceHarness.events.push({ type: 'error', message, at: performance.now() })
            }}
          />
        </div>
        <output
          data-hf-p2-performance-state
          data-ready={ready ? 'true' : 'false'}
          data-selected-layer={selectedLayer ?? 'none'}
          data-position-x={style.position_x ?? 0}
          data-position-y={style.position_y ?? 0}
        >
          {JSON.stringify({ ready, selectedLayer, style })}
        </output>
      </section>
    </main>
  )
}

const style = document.createElement('style')
style.textContent = `
  * { box-sizing: border-box; }
  html, body { margin: 0; min-width: 720px; min-height: 640px; background: #111827; color: #e5e7eb; font: 12px/1.4 system-ui, sans-serif; }
  main { padding: 24px; }
  section { width: 360px; }
  h1 { margin: 0 0 12px; font-size: 14px; }
  .performance-viewport {
    position: relative;
    width: 270px;
    height: 480px;
    overflow: visible;
    background: #030712;
    box-shadow: 0 0 0 1px #a78bfa;
  }
  output { display: block; width: 340px; margin-top: 12px; overflow: hidden; color: #9ca3af; white-space: nowrap; text-overflow: ellipsis; }
`
document.head.append(style)

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <PerformanceFixture />
  </StrictMode>,
)
