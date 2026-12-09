import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'

import MobileVideoPreview, {
  getMobileVideoPlaybackPresentation,
  MobileVideoFullscreenDialogSurface,
} from './MobileVideoPreview'

const noop = () => undefined

describe('MobileVideoPreview', () => {
  it('hides the center glyph while playback is active without removing the tap target', () => {
    expect(getMobileVideoPlaybackPresentation(true, false, false, '剪辑结果')).toMatchObject({
      enabled: true,
      action: 'play',
      label: '播放剪辑结果',
      showCenterGlyph: true,
    })
    expect(getMobileVideoPlaybackPresentation(true, false, true, '剪辑结果')).toMatchObject({
      enabled: true,
      action: 'pause',
      label: '暂停剪辑结果',
      showCenterGlyph: false,
    })
  })

  it('keeps the complete portrait frame and moves metadata below the stage', () => {
    const markup = renderToStaticMarkup(
      <MobileVideoPreview
        videoUrl="/generated.mp4"
        posterUrl="/poster.jpg"
        fallbackLabel="fallback"
        statusLabel="ready"
        statusClassName="ready-tone"
        canPlay
        failed={false}
        assetName="portrait-result.mp4"
        mediaLabel="作品成片"
        durationHint={61}
        stageOverlay={<span data-test-decoration="true">字幕装饰</span>}
        onFailed={noop}
        onRetry={noop}
      />,
    )

    const stageStart = markup.indexOf('data-mobile-media-stage="true"')
    const controlsStart = markup.indexOf('data-mobile-media-controls="true"')
    const stageMarkup = markup.slice(stageStart, controlsStart)
    const controlsMarkup = markup.slice(controlsStart)
    const foregroundTag = stageMarkup.match(
      /<video[^>]*data-mobile-media-foreground="true"[^>]*>/,
    )?.[0]

    expect(stageMarkup).toContain('h-[clamp(340px,48dvh,420px)]')
    expect(markup).toContain('data-mobile-video-preview="true"')
    expect(foregroundTag).toContain('object-contain')
    expect(foregroundTag).not.toContain('object-cover')
    expect(foregroundTag).not.toContain('muted=""')
    expect(stageMarkup).toContain('pointer-events-none')
    expect(stageMarkup).toContain('data-test-decoration="true"')
    expect(stageMarkup).not.toContain('portrait-result.mp4')
    expect(stageMarkup).not.toContain('role="slider"')
    expect(controlsMarkup).toContain('portrait-result.mp4')
    expect(controlsMarkup).toContain('01:01')
    expect(controlsMarkup).toContain('role="slider"')
    expect(controlsMarkup).toContain('data-mobile-media-action="fullscreen"')
    expect(controlsMarkup).toContain('h-11')
  })

  it('shows a local retry state without exposing unusable playback actions', () => {
    const markup = renderToStaticMarkup(
      <MobileVideoPreview
        videoUrl="/broken.mp4"
        fallbackLabel="fallback"
        statusLabel="failed"
        statusClassName="failed-tone"
        canPlay={false}
        failed
        onFailed={noop}
        onRetry={noop}
      />,
    )

    expect(markup).toContain('data-mobile-media-action="retry"')
    expect(markup).not.toContain('data-mobile-media-action="play"')
    expect(markup).not.toContain('data-mobile-media-action="fullscreen"')
  })

  it('renders a viewport-filling, closable, uncropped fullscreen surface', () => {
    const markup = renderToStaticMarkup(
      <MobileVideoFullscreenDialogSurface
        videoUrl="/generated.mp4"
        posterUrl="/poster.jpg"
        assetName="portrait-result.mp4"
        mediaLabel="作品成片"
        title="作品成片预览"
        initialTime={12}
        shouldAutoPlay={false}
        onClose={noop}
        onTimeUpdate={noop}
        onFailed={noop}
      />,
    )

    expect(markup).toContain('role="dialog"')
    expect(markup).toContain('aria-modal="true"')
    expect(markup).toContain('fixed inset-0')
    expect(markup).toContain('data-mobile-media-action="close-fullscreen"')
    expect(markup).toContain('h-11 w-11')
    expect(markup).not.toContain('autoplay=""')
    expect(markup).toMatch(/<video[^>]*controls=""[^>]*playsInline=""[^>]*object-contain/)
  })
})
