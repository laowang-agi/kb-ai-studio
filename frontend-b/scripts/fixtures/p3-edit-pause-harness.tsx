import { useRef, useState } from 'react'
import { createRoot } from 'react-dom/client'

import '../../src/index.css'

import type { SubtitleTemplateStyle } from '../../src/api/subtitleTemplate'
import { HyperframesSubtitleEditorLayer } from '../../src/features/subtitle/HyperframesSubtitleEditorLayer'

declare const __P3_CAPTION_HTML__: string
declare const __P3_VIDEO_SRC__: string

type Entry = 'workflow-subtitle' | 'template-subtitle'
type HarnessEvent = {
  entry: Entry
  type: 'pointerdown' | 'play' | 'pause' | 'commit'
  videoTime: number
  playerTime: number | null
  timelineTime: number | null
  patch?: Partial<SubtitleTemplateStyle>
  at: number
}

type PlayerElement = HTMLElement & {
  currentTime?: number
  iframeElement?: HTMLIFrameElement
}

type CaptionFrameWindow = Window & {
  __timelines?: {
    captions?: { time?: () => number }
  }
}

declare global {
  interface Window {
    __p3EditPauseHarness: {
      events: HarnessEvent[]
      play: (entry: Entry) => Promise<void>
      reset: (entry: Entry) => void
    }
  }
}

const WIDTH = 1080
const HEIGHT = 1920
const INITIAL_TIME = 0.55

const INITIAL_STYLE: SubtitleTemplateStyle = {
  font_name: 'Arial',
  font_size: 88,
  margin_bottom: 0,
  margin_lr: 160,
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
  title_font_size: 72,
  title_font_color: '#facc15',
  title_stroke_color: '#111111',
  title_stroke_width: 4,
  title_bold: true,
  title_align: 'middle-center',
  title_position_x: 0,
  title_position_y: -300,
  title_angle: 0,
  title_start_time: 0,
  title_duration: 4,
  title_animation: 'none',
}

const ownerRefs: Partial<Record<Entry, HTMLVideoElement>> = {}

function readPlayerTimes(root: HTMLElement | null) {
  const player = root?.querySelector('hyperframes-player') as PlayerElement | null
  const frameWindow = player?.iframeElement?.contentWindow as CaptionFrameWindow | null | undefined
  const timeline = frameWindow?.__timelines?.captions
  const timelineTime = typeof timeline?.time === 'function' ? Number(timeline.time()) : null
  return {
    playerTime: Number.isFinite(player?.currentTime) ? Number(player?.currentTime) : null,
    timelineTime: Number.isFinite(timelineTime) ? timelineTime : null,
  }
}

function emit(entry: Entry, type: HarnessEvent['type'], video: HTMLVideoElement, root: HTMLElement | null, patch?: Partial<SubtitleTemplateStyle>) {
  window.__p3EditPauseHarness.events.push({
    entry,
    type,
    videoTime: video.currentTime,
    ...readPlayerTimes(root),
    patch,
    at: performance.now(),
  })
}

function Owner({ entry }: { entry: Entry }) {
  const rootRef = useRef<HTMLElement | null>(null)
  const videoRef = useRef<HTMLVideoElement | null>(null)
  const [style, setStyle] = useState<SubtitleTemplateStyle>({ ...INITIAL_STYLE })
  const [currentTime, setCurrentTime] = useState(INITIAL_TIME)
  const [isPlaying, setIsPlaying] = useState(false)
  const [ready, setReady] = useState(false)

  const video = videoRef.current
  if (video) ownerRefs[entry] = video

  return (
    <section
      ref={rootRef}
      data-p3-edit-pause-owner={entry}
      onPointerDownCapture={() => {
        if (videoRef.current) emit(entry, 'pointerdown', videoRef.current, rootRef.current)
      }}
    >
      <h2>{entry}</h2>
      <div
        style={{
          position: 'relative',
          width: 270,
          height: 480,
          overflow: 'hidden',
          background: '#020617',
        }}
      >
        <video
          ref={(node) => {
            videoRef.current = node
            if (node) ownerRefs[entry] = node
          }}
          data-p3-video={entry}
          src={__P3_VIDEO_SRC__}
          muted
          playsInline
          preload="auto"
          style={{ position: 'absolute', inset: 0, width: '100%', height: '100%', objectFit: 'cover' }}
          onLoadedMetadata={(event) => {
            event.currentTarget.currentTime = INITIAL_TIME
            setCurrentTime(INITIAL_TIME)
          }}
          onTimeUpdate={(event) => setCurrentTime(event.currentTarget.currentTime)}
          onPlay={(event) => {
            setIsPlaying(true)
            emit(entry, 'play', event.currentTarget, rootRef.current)
          }}
          onPause={(event) => {
            setIsPlaying(false)
            setCurrentTime(event.currentTarget.currentTime)
            emit(entry, 'pause', event.currentTarget, rootRef.current)
          }}
        />
        <div style={{ position: 'absolute', inset: 0, pointerEvents: 'none' }}>
          <HyperframesSubtitleEditorLayer
            html={__P3_CAPTION_HTML__}
            width={WIDTH}
            height={HEIGHT}
            currentTime={currentTime}
            style={style}
            playbackVideoRef={videoRef}
            interactive
            activeLayer="main"
            selectedLayer="main"
            entry={entry}
            renderWidth={WIDTH}
            renderHeight={HEIGHT}
            className="h-full w-full"
            onStyleCommit={(patch) => {
              if (videoRef.current) emit(entry, 'commit', videoRef.current, rootRef.current, patch)
              setStyle((current) => ({ ...current, ...patch }))
            }}
            onReadyChange={setReady}
          />
        </div>
      </div>
      <output
        data-p3-state={entry}
        data-ready={ready ? 'true' : 'false'}
        data-playing={isPlaying ? 'true' : 'false'}
        data-position-x={style.position_x ?? 0}
        data-video-time={videoRef.current?.currentTime ?? currentTime}
      />
    </section>
  )
}

window.__p3EditPauseHarness = {
  events: [],
  async play(entry) {
    const video = ownerRefs[entry]
    if (!video) throw new Error(`video missing for ${entry}`)
    await video.play()
  },
  reset(entry) {
    const video = ownerRefs[entry]
    if (!video) throw new Error(`video missing for ${entry}`)
    video.pause()
    video.currentTime = INITIAL_TIME
    window.__p3EditPauseHarness.events = window.__p3EditPauseHarness.events.filter((event) => event.entry !== entry)
  },
}

function App() {
  return (
    <main>
      <Owner entry="workflow-subtitle" />
      <Owner entry="template-subtitle" />
    </main>
  )
}

const fixtureStyle = document.createElement('style')
fixtureStyle.textContent = `
  html, body { margin: 0; min-width: 900px; min-height: 680px; background: #0f172a; color: white; font: 13px/1.4 system-ui, sans-serif; }
  main { display: flex; align-items: flex-start; gap: 40px; padding: 32px; }
  [data-p3-edit-pause-owner] { width: 270px; }
  [data-p3-edit-pause-owner] h2 { height: 24px; margin: 0 0 8px; font-size: 13px; }
  [data-p3-edit-pause-owner] [data-hf-caption-editor-layer] { width: 100%; height: 100%; }
`
document.head.append(fixtureStyle)

createRoot(document.getElementById('root')!).render(<App />)
