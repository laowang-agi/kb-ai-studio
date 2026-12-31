import { useEffect, useMemo, useRef, useState, type CSSProperties, type ReactNode, type RefObject } from 'react'
import {
  buildSubtitleTemplatePreviewComposition,
  resolveSubtitleTemplatePreviewCoverUrl,
  STANDARD_SUBTITLE_TEMPLATE_PREVIEW_SRT_PATH,
  type FontInfo,
  type SubtitleTemplate,
  type SubtitleTemplatePreviewCompositionResponse,
  type SubtitleTemplateStyle,
} from '../../api/subtitleTemplate'
import { getSubtitleSegments, type SubtitleSegment } from '../../api/subtitle'
import { TEMPLATE_PREVIEW_TITLE_TEXT } from './subtitleTemplatePreviewScene'
import { mergeSubtitleStyle } from './subtitleShared'
import { resolveSubtitlePausedPreviewTime } from './subtitlePreviewAnimations'
import { resolveSubtitleFontDisplayName } from './fontLoader'
import { HyperframesSubtitlePreview } from './HyperframesSubtitlePreview'
import LazyThumb from '../../components/common/LazyThumb'
import {
  TEMPLATE_CARD_FOOTER_CLASS,
  TEMPLATE_CARD_PREVIEW_ASPECT_RATIO,
} from '../templatePreviewLayout'

const SUBTITLE_REFERENCE_WIDTH = 1080
const SUBTITLE_REFERENCE_HEIGHT = 1920
const SUBTITLE_LANDSCAPE_REFERENCE_HEIGHT = 1080

function parseSubtitlePreviewAspectRatio(value: string): number {
  const parts = String(value || '').split('/').map((item) => Number.parseFloat(item.trim()))
  if (parts.length === 2 && parts[0] > 0 && parts[1] > 0) return parts[0] / parts[1]
  return SUBTITLE_REFERENCE_WIDTH / SUBTITLE_REFERENCE_HEIGHT
}

function resolveSubtitlePreviewRenderSize(aspectRatio: string): { width: number; height: number } {
  const aspect = parseSubtitlePreviewAspectRatio(aspectRatio)
  if (aspect >= 1) {
    const height = SUBTITLE_LANDSCAPE_REFERENCE_HEIGHT
    return { width: Math.max(1, Math.round(height * aspect)), height }
  }
  const width = SUBTITLE_REFERENCE_WIDTH
  return { width, height: Math.max(1, Math.round(width / aspect)) }
}

type SubtitleTemplatePreviewCanvasProps = {
  videoRef?: RefObject<HTMLVideoElement | null>
  videoSrc?: string
  coverSrc?: string
  coverImageStyle?: CSSProperties
  videoVisible?: boolean
  className?: string
  canvasBackground?: CSSProperties['background']
  showSafeZone?: boolean
  safeZoneMode?: 'full' | 'border-only'
  overlaySlot?: ReactNode
  captionOverlaySlot?: ReactNode
  aspectRatio?: string
  onVideoLoad?: (width: number, height: number) => void
  onCoverImageLoad?: (width: number, height: number) => void
  onVideoPlayStateChange?: (playing: boolean) => void
  onVideoCurrentTimeChange?: (currentTime: number) => void
  onVideoEnded?: () => void
  onCanvasElement?: (element: HTMLDivElement | null) => void
  muted?: boolean
  mediaFit?: 'cover' | 'contain'
  renderWidth?: number
  renderHeight?: number
}

export function SubtitleTemplatePreviewCanvas({
  videoRef,
  videoSrc,
  coverSrc,
  coverImageStyle,
  videoVisible = false,
  className,
  canvasBackground,
  showSafeZone = true,
  safeZoneMode = 'full',
  overlaySlot,
  captionOverlaySlot,
  aspectRatio,
  onVideoLoad,
  onCoverImageLoad,
  onVideoPlayStateChange,
  onVideoCurrentTimeChange,
  onVideoEnded,
  onCanvasElement,
  muted = true,
  mediaFit = 'cover',
  renderWidth = 1080,
  renderHeight = 1920,
}: SubtitleTemplatePreviewCanvasProps) {
  const coverImageRef = useRef<HTMLImageElement | null>(null)
  const hasVisualMedia = Boolean(coverSrc || videoSrc)
  const mediaObjectClass = mediaFit === 'contain' ? 'object-contain' : 'object-cover'

  useEffect(() => {
    const image = coverImageRef.current
    if (!image || !coverSrc || !onCoverImageLoad) return
    if (image.complete && image.naturalWidth && image.naturalHeight) {
      onCoverImageLoad(image.naturalWidth, image.naturalHeight)
    }
  }, [coverSrc, onCoverImageLoad])

  return (
    <div
      ref={onCanvasElement}
      className={className || 'relative w-full shrink-0 overflow-hidden'}
      style={{
        aspectRatio: aspectRatio || `${renderWidth} / ${renderHeight}`,
        background: canvasBackground ?? (hasVisualMedia ? '#000000' : '#18181b'),
      }}
    >
      {coverSrc ? (
        <LazyThumb
          ref={coverImageRef}
          src={coverSrc}
          alt="模板预览封面"
          className={`absolute inset-0 z-0 h-full w-full ${mediaObjectClass} transition-opacity duration-300`}
          style={{ opacity: videoVisible && videoSrc ? 0 : 1, ...(coverImageStyle || {}) }}
          onLoad={(event) => {
            const image = event.currentTarget
            if (image.naturalWidth && image.naturalHeight) onCoverImageLoad?.(image.naturalWidth, image.naturalHeight)
          }}
        />
      ) : null}
      {videoSrc ? (
        <video
          ref={videoRef}
          src={videoSrc}
          poster={coverSrc}
          muted={muted}
          playsInline
          preload="metadata"
          className={`absolute inset-0 z-0 h-full w-full ${mediaObjectClass} transition-opacity duration-300`}
          style={{ opacity: videoVisible ? 1 : 0 }}
          onLoadedMetadata={(event) => {
            const video = event.currentTarget
            if (video.videoWidth && video.videoHeight) onVideoLoad?.(video.videoWidth, video.videoHeight)
          }}
          onTimeUpdate={(event) => onVideoCurrentTimeChange?.(event.currentTarget.currentTime)}
          onSeeked={(event) => onVideoCurrentTimeChange?.(event.currentTarget.currentTime)}
          onPlay={() => onVideoPlayStateChange?.(true)}
          onPause={() => onVideoPlayStateChange?.(false)}
          onEnded={(event) => {
            onVideoPlayStateChange?.(false)
            onVideoCurrentTimeChange?.(event.currentTarget.currentTime)
            onVideoEnded?.()
          }}
        />
      ) : null}

      {showSafeZone ? (
        <div className="pointer-events-none absolute inset-[5%] z-20 flex items-center justify-center rounded border border-dashed border-cyan-400/70">
          {safeZoneMode === 'full' ? (
            <>
              <span className="absolute left-2 top-2 font-mono text-[10px] font-bold tracking-widest text-cyan-400/90 drop-shadow-[0_1px_2px_rgba(0,0,0,0.8)]">SAFE ZONE</span>
              <div className="absolute h-px w-full bg-cyan-400/20" />
              <div className="absolute h-full w-px bg-cyan-400/20" />
            </>
          ) : null}
        </div>
      ) : null}

      {captionOverlaySlot ? <div className="pointer-events-none absolute inset-0 z-10">{captionOverlaySlot}</div> : null}
      {overlaySlot ? <div className="pointer-events-none absolute inset-0 z-30">{overlaySlot}</div> : null}
    </div>
  )
}

type SubtitleTemplatePreviewCardProps = {
  template: SubtitleTemplate
  selected?: boolean
  onClick?: () => void
  onEdit?: () => void
  onDelete?: () => void
  onSetDefault?: () => void
  fontList?: FontInfo[]
}

export default function SubtitleTemplatePreviewCard({
  template,
  selected = false,
  onClick,
  onEdit,
  onDelete,
  onSetDefault,
  fontList = [],
}: SubtitleTemplatePreviewCardProps) {
  const style = mergeSubtitleStyle(template.style)
  const previewRootRef = useRef<HTMLDivElement | null>(null)
  const [previewSegment, setPreviewSegment] = useState<SubtitleSegment | null>(null)
  const [previewAspect, setPreviewAspect] = useState('9 / 16')
  const [previewAspectReady, setPreviewAspectReady] = useState(template.previewMode !== 'project_snapshot' || !template.previewCoverPath)
  const [previewVisible, setPreviewVisible] = useState(false)
  const [previewComposition, setPreviewComposition] = useState<SubtitleTemplatePreviewCompositionResponse | null>(null)
  const [previewPlayerReady, setPreviewPlayerReady] = useState(false)
  const [previewCompositionFailed, setPreviewCompositionFailed] = useState(false)
  const previewRenderSize = useMemo(() => resolveSubtitlePreviewRenderSize(previewAspect), [previewAspect])
  const previewFitsByWidth = previewRenderSize.width / previewRenderSize.height >= SUBTITLE_REFERENCE_WIDTH / SUBTITLE_REFERENCE_HEIGHT
  const cardPreviewTitleText = template.previewMode === 'project_snapshot' && template.previewTitleText
    ? template.previewTitleText
    : TEMPLATE_PREVIEW_TITLE_TEXT
  const previewCompositionKey = useMemo(() => JSON.stringify({
    id: template.id,
    updatedAt: template.updatedAt,
    previewMode: template.previewMode || 'standard',
    previewTitleText: cardPreviewTitleText,
    style,
  }), [cardPreviewTitleText, style, template.id, template.previewMode, template.updatedAt])

  useEffect(() => {
    const element = previewRootRef.current
    if (!element || typeof IntersectionObserver === 'undefined') {
      setPreviewVisible(true)
      return undefined
    }
    const observer = new IntersectionObserver((entries) => {
      if (entries.some((entry) => entry.isIntersecting)) {
        setPreviewVisible(true)
        observer.disconnect()
      }
    }, { rootMargin: '160px' })
    observer.observe(element)
    return () => observer.disconnect()
  }, [template.id])

  useEffect(() => {
    const needsMediaAspect = template.previewMode === 'project_snapshot' && Boolean(template.previewCoverPath)
    setPreviewAspect('9 / 16')
    setPreviewAspectReady(!needsMediaAspect)
    if (!needsMediaAspect) return undefined
    const fallbackTimer = window.setTimeout(() => setPreviewAspectReady(true), 1500)
    return () => window.clearTimeout(fallbackTimer)
  }, [template.id, template.previewMode, template.previewCoverPath])

  useEffect(() => {
    const previewSrtPath = template.previewMode === 'project_snapshot'
      ? template.previewSrtPath
      : STANDARD_SUBTITLE_TEMPLATE_PREVIEW_SRT_PATH
    if (!previewSrtPath) {
      setPreviewSegment(null)
      return undefined
    }
    let cancelled = false
    void getSubtitleSegments({ srt_path: previewSrtPath })
      .then((result) => {
        if (!cancelled) setPreviewSegment(Array.isArray(result.segments) && result.segments.length ? result.segments[0] : null)
      })
      .catch(() => {
        if (!cancelled) setPreviewSegment(null)
      })
    return () => { cancelled = true }
  }, [template.id, template.previewMode, template.previewSrtPath])

  useEffect(() => {
    if (!previewVisible) return undefined
    let cancelled = false
    setPreviewCompositionFailed(false)
    void buildSubtitleTemplatePreviewComposition({
      template_id: template.previewMode === 'project_snapshot' ? template.id : undefined,
      preview_mode: template.previewMode === 'project_snapshot' ? 'project_snapshot' : 'standard',
      style,
      title_text: cardPreviewTitleText,
    })
      .then((result) => {
        if (!cancelled) setPreviewComposition(result)
      })
      .catch(() => {
        if (!cancelled) {
          setPreviewCompositionFailed(true)
        }
      })
    return () => { cancelled = true }
  }, [previewCompositionKey, previewVisible])

  const mainAnimation = String(style.animation || 'none')
  const titleAnimation = String(style.title_animation || 'none')
  const pausedAnimation = mainAnimation === 'none' && titleAnimation !== 'none' ? titleAnimation : mainAnimation
  const cardPreviewTime = resolveSubtitlePausedPreviewTime(0, previewSegment, pausedAnimation)

  return (
    <div
      className={`group flex min-w-0 flex-col overflow-hidden rounded-xl border bg-white transition-all duration-200 ${onClick ? 'cursor-pointer' : ''} ${
        selected
          ? 'border-violet-300 shadow-[0_10px_28px_rgba(124,58,237,0.14)] ring-2 ring-violet-100'
          : 'border-slate-200 shadow-[0_1px_2px_rgba(15,23,42,0.04)] hover:-translate-y-0.5 hover:border-violet-200 hover:shadow-[0_14px_32px_rgba(15,23,42,0.10)]'
      }`}
      onClick={onClick}
      role={onClick ? 'button' : undefined}
      tabIndex={onClick ? 0 : undefined}
      aria-label={onClick ? `编辑字幕模板：${template.name}` : undefined}
      onKeyDown={onClick ? (event) => {
        if (event.target !== event.currentTarget) return
        if (event.key !== 'Enter' && event.key !== ' ') return
        event.preventDefault()
        onClick()
      } : undefined}
    >
      <div
        ref={previewRootRef}
        className={`relative shrink-0 overflow-hidden bg-black ${onClick ? 'cursor-pointer' : ''}`}
        style={{ aspectRatio: TEMPLATE_CARD_PREVIEW_ASPECT_RATIO }}
      >
        <SubtitleTemplatePreviewCanvas
          className={`absolute flex items-center justify-center overflow-hidden transition-opacity duration-150 ${
            previewFitsByWidth
              ? 'left-0 right-0 top-1/2 w-full -translate-y-1/2'
              : 'bottom-0 left-1/2 top-0 h-full -translate-x-1/2'
          } ${previewAspectReady ? 'opacity-100' : 'opacity-0'}`}
          showSafeZone={false}
          coverSrc={resolveSubtitleTemplatePreviewCoverUrl(template)}
          aspectRatio={`${previewRenderSize.width} / ${previewRenderSize.height}`}
          renderWidth={previewRenderSize.width}
          renderHeight={previewRenderSize.height}
          mediaFit="contain"
          onCoverImageLoad={(width, height) => {
            setPreviewAspect(`${width} / ${height}`)
            setPreviewAspectReady(true)
          }}
          captionOverlaySlot={previewComposition?.html ? (
            <HyperframesSubtitlePreview
              html={previewComposition.html}
              width={previewComposition.width}
              height={previewComposition.height}
              currentTime={cardPreviewTime}
              style={style}
              className="h-full w-full"
              readyTimeoutMs={8000}
              onReadyChange={setPreviewPlayerReady}
              onError={(_message, context) => {
                if (!context?.hasActive) {
                  setPreviewPlayerReady(false)
                  setPreviewComposition(null)
                }
                setPreviewCompositionFailed(true)
              }}
            />
          ) : undefined}
        />
        {previewVisible && !previewPlayerReady ? (
          <div className="pointer-events-none absolute inset-0 z-20 flex items-center justify-center bg-black/20">
            <i className={`fa-solid ${previewCompositionFailed ? 'fa-triangle-exclamation text-amber-300' : 'fa-spinner animate-spin text-white/80'} text-sm`} />
          </div>
        ) : null}
        <div className="absolute left-3 top-3 z-20 flex items-center gap-1.5">
          {template.isDefault ? (
            <span className="inline-flex items-center rounded-full border border-white/35 bg-violet-600/90 px-2 py-1 text-[10px] font-bold text-white shadow-sm backdrop-blur-md">
              <i className="fa-solid fa-star mr-1 text-[9px]" />默认
            </span>
          ) : null}
          {template.isSystem ? (
            <span className="inline-flex items-center rounded-full border border-white/35 bg-slate-900/75 px-2 py-1 text-[10px] font-bold text-white shadow-sm backdrop-blur-md">
              系统模板
            </span>
          ) : null}
        </div>
        {onClick || selected ? (
          <div className="absolute inset-0 z-10 flex items-center justify-center bg-black/0 transition-colors group-hover:bg-black/15 group-focus-within:bg-black/15">
            <div className={`flex h-10 w-10 items-center justify-center rounded-full border border-white/25 bg-white/20 text-white shadow-lg backdrop-blur-md transition-all ${
              selected ? 'scale-100 opacity-100' : 'scale-90 opacity-0 group-hover:scale-100 group-hover:opacity-100 group-focus-within:scale-100 group-focus-within:opacity-100'
            }`}>
              <i className={`fa-solid ${selected ? 'fa-check' : 'fa-pen'} text-sm`} />
            </div>
          </div>
        ) : null}
      </div>

      {onEdit || onDelete || onSetDefault ? (
        <div className={TEMPLATE_CARD_FOOTER_CLASS}>
          <div className="min-w-0 flex-1 pr-2">
            <h4 className="truncate text-sm font-extrabold leading-5 text-slate-900">{template.name}</h4>
            <p className="mt-0.5 truncate text-[11px] font-medium text-slate-400">{template.description || '暂无描述'}</p>
          </div>
          <div className="flex shrink-0 items-center gap-1 opacity-0 transition-opacity group-hover:opacity-100 group-focus-within:opacity-100">
            {onSetDefault ? (
              <button
                type="button"
                onClick={(event) => { event.stopPropagation(); onSetDefault() }}
                className="flex h-8 items-center justify-center rounded-lg px-2 text-[10px] font-bold text-violet-600 transition hover:bg-violet-50"
                title="设为默认"
              >
                <i className="fa-solid fa-star mr-1 text-[9px]" />设为默认
              </button>
            ) : null}
            {onEdit ? (
              <button
                type="button"
                onClick={(event) => { event.stopPropagation(); onEdit() }}
                className="flex h-8 w-8 items-center justify-center rounded-lg text-slate-400 transition hover:bg-violet-50 hover:text-violet-600"
                title="编辑"
              >
                <i className="fa-solid fa-pen text-xs" />
              </button>
            ) : null}
            {onDelete ? (
              <button
                type="button"
                onClick={(event) => { event.stopPropagation(); onDelete() }}
                className="flex h-8 w-8 items-center justify-center rounded-lg text-slate-400 transition hover:bg-rose-50 hover:text-rose-500"
                title="删除"
              >
                <i className="fa-solid fa-trash-can text-xs" />
              </button>
            ) : null}
          </div>
        </div>
      ) : (
        <div className="shrink-0 border-t border-slate-100 bg-white px-2.5 py-2">
          <h4 className="truncate text-[12px] font-black text-slate-700" title={template.name}>{template.name}</h4>
          {template.description ? (
            <p className="mt-0.5 truncate text-[10px] font-medium text-slate-400" title={template.description}>{template.description}</p>
          ) : null}
          <div className="mt-0.5 truncate text-[10px] font-bold text-violet-500">
            {resolveSubtitleFontDisplayName(fontList, style.font_name, Boolean(style.bold))} · {style.font_size}px
          </div>
        </div>
      )}
    </div>
  )
}
