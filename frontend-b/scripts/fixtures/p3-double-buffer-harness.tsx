import { StrictMode, useEffect, useRef, useState } from 'react'
import { createRoot } from 'react-dom/client'

import type { CoverStyleDraft } from '../../src/api/cover'
import type { SubtitleTemplateStyle } from '../../src/api/subtitleTemplate'
import { HyperframesCoverPreview, type HyperframesCoverBounds } from '../../src/features/cover/HyperframesCoverPreview'
import type { HyperframesPreviewErrorContext } from '../../src/features/hyperframes/DoubleBufferedHyperframesPlayer'
import { HyperframesSubtitlePreview } from '../../src/features/subtitle/HyperframesSubtitlePreview'
import type { HyperframesCaptionBounds } from '../../src/features/subtitle/hyperframesCaptionBounds'

declare const __P3_CAPTION_HTMLS__: string[]
declare const __P3_COVER_HTMLS__: string[]

type Kind = 'caption' | 'cover'
type LoadMode = 'normal' | 'slow' | 'timeout'
type PreviewBounds = HyperframesCaptionBounds | HyperframesCoverBounds | null
type HarnessEvent = {
  kind: Kind
  type: 'ready' | 'error' | 'style' | 'bounds'
  value?: unknown
  at: number
}
type RafSample = {
  frame: number
  kind: Kind
  activeCount: number
  candidateCount: number
  playerCount: number
  iframeCount: number
  marker: string
  visibleInk: boolean
  blank: boolean
}
type HarnessCommand = {
  replace: (index: number, mode?: LoadMode) => void
  setStyle: (patch: Record<string, unknown>) => void
  setCurrentTime: (time: number) => void
  getSourceIndex: () => number
}

declare global {
  interface Window {
    __p3DoubleBuffer: {
      events: HarnessEvent[]
      rafSamples: RafSample[]
      latestBounds: Record<Kind, PreviewBounds>
      sourceIndices: Record<Kind, number>
      listenerAdds: number
      listenerRemoves: number
      commands: Partial<Record<Kind, HarnessCommand>>
      resetSamples: () => void
    }
  }
}

window.__p3DoubleBuffer = {
  events: [],
  rafSamples: [],
  latestBounds: { caption: null, cover: null },
  sourceIndices: { caption: 0, cover: 0 },
  listenerAdds: 0,
  listenerRemoves: 0,
  commands: {},
  resetSamples: () => { window.__p3DoubleBuffer.rafSamples.length = 0 },
}

const nativeAddEventListener = EventTarget.prototype.addEventListener
const nativeRemoveEventListener = EventTarget.prototype.removeEventListener
EventTarget.prototype.addEventListener = function trackedAdd(type, listener, options) {
  if (this instanceof HTMLElement && this.dataset.hfBufferGeneration && (type === 'ready' || type === 'error')) {
    window.__p3DoubleBuffer.listenerAdds += 1
  }
  return nativeAddEventListener.call(this, type, listener, options)
}
EventTarget.prototype.removeEventListener = function trackedRemove(type, listener, options) {
  if (this instanceof HTMLElement && this.dataset.hfBufferGeneration && (type === 'ready' || type === 'error')) {
    window.__p3DoubleBuffer.listenerRemoves += 1
  }
  return nativeRemoveEventListener.call(this, type, listener, options)
}

const CAPTION_STYLE: SubtitleTemplateStyle = {
  font_name: 'Arial',
  font_size: 86,
  margin_bottom: 0,
  margin_lr: 120,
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
  title_enable: false,
  smart_wrap: true,
}

const COVER_STYLE: CoverStyleDraft = {
  image_blur_strength: 0,
  font: 'arial',
  font_size: 82,
  bottom_margin: 960,
  left_margin: 0,
  align: 'middle-center',
  angle: 0,
  letter_spacing: 2,
  is_vertical: false,
  position_x: 0,
  position_y: 0,
  font_color: '#fff4a3',
  stroke_color: '#000000',
  stroke_width: 4,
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

function gatedHtml(html: string, kind: Kind, index: number, mode: LoadMode) {
  if (mode === 'normal') return html
  const gate = mode === 'slow' ? '__p3_slow-font.ttf' : '__p3_timeout-font.ttf'
  const family = `P3Gate-${kind}-${index}-${performance.now()}`
  const gateUrl = `${window.location.origin}/${gate}?kind=${kind}&index=${index}&nonce=${performance.now()}`
  return html.replace('</head>', `<style>
    @font-face { font-family: "${family}"; src: url("${gateUrl}") format("truetype"); }
    body::after { content: "font gate"; position: absolute; left: -100px; top: -100px; font: 12px "${family}"; color: transparent; }
  </style><script>document.fonts.load('12px "${family}"');</script></head>`)
}

function emit(kind: Kind, type: HarnessEvent['type'], value?: unknown) {
  window.__p3DoubleBuffer.events.push({ kind, type, value, at: performance.now() })
}

function PreviewCase({ kind }: { kind: Kind }) {
  const htmls = kind === 'caption' ? __P3_CAPTION_HTMLS__ : __P3_COVER_HTMLS__
  const [source, setSource] = useState({ index: 0, html: htmls[0], timeout: 10000 })
  const [style, setStyle] = useState<SubtitleTemplateStyle | CoverStyleDraft>(
    kind === 'caption' ? CAPTION_STYLE : COVER_STYLE,
  )
  const [currentTime, setCurrentTime] = useState(1)
  const [replacementError, setReplacementError] = useState('')
  const sourceIndexRef = useRef(0)

  useEffect(() => {
    const command: HarnessCommand = {
      replace: (index, mode = 'normal') => {
        const timeout = mode === 'slow' ? 12000 : mode === 'timeout' ? 1200 : 10000
        sourceIndexRef.current = index
        window.__p3DoubleBuffer.sourceIndices[kind] = index
        setSource({ index, html: gatedHtml(htmls[index], kind, index, mode), timeout })
      },
      setStyle: (patch) => {
        setStyle((current) => ({ ...current, ...patch }))
      },
      setCurrentTime,
      getSourceIndex: () => sourceIndexRef.current,
    }
    window.__p3DoubleBuffer.commands[kind] = command
    return () => { delete window.__p3DoubleBuffer.commands[kind] }
  }, [htmls, kind])

  const onBoundsChange = (bounds: PreviewBounds) => {
    window.__p3DoubleBuffer.latestBounds[kind] = bounds
    emit(kind, 'bounds', bounds)
  }
  const onError = (message: string, context?: HyperframesPreviewErrorContext) => {
    setReplacementError(message)
    emit(kind, 'error', { message, hasActive: Boolean(context?.hasActive), sourceIndex: source.index })
    // This is the production consumer contract: only an initial error may
    // clear its source/bounds. A failed replacement keeps both intact.
    if (!context?.hasActive) window.__p3DoubleBuffer.latestBounds[kind] = null
  }

  return (
    <section data-p3-preview={kind} className="preview-shell">
      {kind === 'caption' ? (
        <HyperframesSubtitlePreview
          html={source.html}
          width={1080}
          height={1920}
          currentTime={currentTime}
          style={style as SubtitleTemplateStyle}
          className="h-full w-full"
          readyTimeoutMs={source.timeout}
          onReadyChange={(ready) => {
            if (ready) setReplacementError('')
            emit(kind, 'ready', ready)
          }}
          onStyleApplied={() => emit(kind, 'style')}
          onBoundsChange={onBoundsChange}
          onError={onError}
        />
      ) : (
        <HyperframesCoverPreview
          html={source.html}
          width={1080}
          height={1920}
          style={style as CoverStyleDraft}
          className="h-full w-full"
          readyTimeoutMs={source.timeout}
          onReadyChange={(ready) => {
            if (ready) setReplacementError('')
            emit(kind, 'ready', ready)
          }}
          onStyleApplied={() => emit(kind, 'style')}
          onBoundsChange={onBoundsChange}
          onError={onError}
        />
      )}
      {replacementError ? (
        <div data-hf-preview-error="true" className="preview-error">{replacementError}</div>
      ) : null}
      <output data-p3-source-index={kind}>{source.index}</output>
    </section>
  )
}

function visibleInk(kind: Kind, player: HTMLElement | undefined) {
  const frame = (player as HTMLElement & { iframeElement?: HTMLIFrameElement } | undefined)?.iframeElement
  const document = frame?.contentDocument
  if (!document) return false
  const selector = kind === 'caption' ? '.caption-fill-plane' : '#title-fill'
  return Array.from(document.querySelectorAll<HTMLElement>(selector)).some((element) => {
    const rect = element.getBoundingClientRect()
    const computed = getComputedStyle(element)
    return rect.width > 1 && rect.height > 1 && computed.visibility !== 'hidden' && Number(computed.opacity) > 0
  })
}

let rafFrame = 0
function sampleEveryFrame() {
  rafFrame += 1
  for (const kind of ['caption', 'cover'] as const) {
    const root = document.querySelector<HTMLElement>(`[data-p3-preview="${kind}"]`)
    if (!root) continue
    const players = Array.from(root.querySelectorAll<HTMLElement>('hyperframes-player'))
    const activePlayers = players.filter((player) => player.dataset.hfBufferRole === 'active'
      && getComputedStyle(player).visibility !== 'hidden'
      && Number(getComputedStyle(player).opacity) > 0)
    const active = activePlayers[0]
    const frame = (active as HTMLElement & { iframeElement?: HTMLIFrameElement } | undefined)?.iframeElement
    const marker = frame?.contentDocument?.documentElement.dataset.p3Marker || ''
    const hasInk = visibleInk(kind, active)
    window.__p3DoubleBuffer.rafSamples.push({
      frame: rafFrame,
      kind,
      activeCount: activePlayers.length,
      candidateCount: players.filter((player) => player.dataset.hfBufferRole === 'candidate').length,
      playerCount: players.length,
      iframeCount: players.filter((player) => Boolean((player as HTMLElement & { iframeElement?: HTMLIFrameElement }).iframeElement)).length,
      marker,
      visibleInk: hasInk,
      blank: activePlayers.length !== 1 || !hasInk,
    })
    if (window.__p3DoubleBuffer.rafSamples.length > 40000) {
      window.__p3DoubleBuffer.rafSamples.splice(0, 10000)
    }
  }
  requestAnimationFrame(sampleEveryFrame)
}

function App() {
  return (
    <main>
      <PreviewCase kind="caption" />
      <PreviewCase kind="cover" />
    </main>
  )
}

const style = document.createElement('style')
style.textContent = `
  html, body, #root { margin: 0; min-height: 100%; background: #15151b; }
  main { display: flex; gap: 28px; padding: 24px; }
  .preview-shell { position: relative; width: 270px; height: 480px; overflow: hidden; background: #000; }
  .preview-error { pointer-events: none; position: absolute; z-index: 30; top: 8px; left: 8px; max-width: 230px; padding: 4px 7px; border-radius: 6px; background: rgba(245, 158, 11, .92); color: white; font: 700 9px/1.3 Arial, sans-serif; }
  output { display: none; }
`
document.head.appendChild(style)

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <App />
  </StrictMode>,
)
requestAnimationFrame(sampleEveryFrame)
