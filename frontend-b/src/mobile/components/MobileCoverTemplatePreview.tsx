import { useEffect, useMemo, useRef, useState } from 'react'
import { ImageOff, Loader2, RefreshCw } from 'lucide-react'

import type { CoverTemplate } from '../../api/coverTemplate'
import { HyperframesCoverTemplatePreview } from '../../features/cover/HyperframesCoverTemplatePreview'
import {
  resolveMobileCoverPreviewState,
  shouldRenderMobileCoverComposition,
  type MobileCoverImageState,
  type MobileCoverPreviewState,
} from '../mobileTemplatePresentation'

type MobileCoverTemplatePreviewProps = {
  template: CoverTemplate
  baseImageUrl: string
  titleText?: string
  className?: string
  compositionClassName?: string
}

type MobileHyperframesCoverLayerProps = Pick<
  MobileCoverTemplatePreviewProps,
  'template' | 'baseImageUrl' | 'titleText'
> & {
  previewKey: string
}

export const MOBILE_COVER_HYPERFRAMES_CLASS_NAME = [
  'absolute inset-0 h-full w-full !bg-transparent',
  '[&>.absolute]:hidden',
  '[&_[data-hf-double-buffer]]:!bg-transparent',
  '[&_hyperframes-player]:!bg-transparent',
].join(' ')

export function MobileHyperframesCoverLayer({
  template,
  baseImageUrl,
  titleText,
  previewKey,
}: MobileHyperframesCoverLayerProps) {
  return (
    <HyperframesCoverTemplatePreview
      key={previewKey}
      template={template}
      baseImageUrl={baseImageUrl}
      titleText={titleText}
      className={MOBILE_COVER_HYPERFRAMES_CLASS_NAME}
    />
  )
}

export default function MobileCoverTemplatePreview({
  template,
  baseImageUrl,
  titleText = '',
  className = '',
  compositionClassName = 'absolute inset-0 h-full w-full',
}: MobileCoverTemplatePreviewProps) {
  const rootRef = useRef<HTMLDivElement | null>(null)
  const imageRef = useRef<HTMLImageElement | null>(null)
  const [attempt, setAttempt] = useState(0)
  const [previewState, setPreviewState] = useState<MobileCoverPreviewState>('loading')
  const [imageState, setImageState] = useState<MobileCoverImageState>(
    baseImageUrl ? 'loading' : 'failed',
  )
  const previewKey = useMemo(
    () => [
      template.id,
      template.updatedAt || '',
      template.customCoverMode,
      template.compositionTemplate,
      baseImageUrl,
      attempt,
    ].join(':'),
    [
      attempt,
      baseImageUrl,
      template.compositionTemplate,
      template.customCoverMode,
      template.id,
      template.updatedAt,
    ],
  )

  useEffect(() => {
    setAttempt(0)
    setImageState(baseImageUrl ? 'loading' : 'failed')
  }, [baseImageUrl])

  useEffect(() => {
    const image = imageRef.current
    if (!baseImageUrl) {
      setImageState('failed')
    } else if (image?.complete) {
      setImageState(image.naturalWidth > 0 ? 'ready' : 'failed')
    }
  }, [attempt, baseImageUrl])

  useEffect(() => {
    const root = rootRef.current
    setPreviewState('loading')
    if (
      imageState !== 'ready'
      || !root
      || typeof MutationObserver === 'undefined'
    ) return

    const updateState = () => {
      setPreviewState(resolveMobileCoverPreviewState(root))
    }
    const observer = new MutationObserver(updateState)
    observer.observe(root, {
      attributes: true,
      attributeFilter: ['class', 'data-hf-buffer-role'],
      childList: true,
      subtree: true,
    })
    const initialFrame = window.requestAnimationFrame(updateState)
    return () => {
      window.cancelAnimationFrame(initialFrame)
      observer.disconnect()
    }
  }, [imageState, previewKey])

  const retry = () => {
    setPreviewState('loading')
    if (imageState === 'failed') setImageState(baseImageUrl ? 'loading' : 'failed')
    setAttempt((current) => current + 1)
  }

  return (
    <div
      ref={rootRef}
      className={`relative isolate overflow-hidden bg-slate-100 ${className}`}
      role="group"
      aria-label={`${template.name || '封面模板'}真实效果预览`}
      aria-busy={imageState === 'loading' || (imageState === 'ready' && previewState === 'loading')}
    >
      <div className={compositionClassName}>
        {imageState !== 'failed' && baseImageUrl ? (
          <img
            key={`${baseImageUrl}:${attempt}`}
            ref={imageRef}
            src={baseImageUrl}
            alt=""
            className="absolute inset-0 h-full w-full scale-[1.01] object-cover"
            onLoad={() => setImageState('ready')}
            onError={() => setImageState('failed')}
          />
        ) : (
          <div className="absolute inset-0 flex flex-col items-center justify-center gap-1.5 bg-slate-100 text-center text-slate-400">
            <ImageOff size={22} aria-hidden="true" />
            <span className="px-3 text-[10px] font-medium">封面图暂不可用</span>
          </div>
        )}

        {shouldRenderMobileCoverComposition(baseImageUrl, imageState) ? (
          <MobileHyperframesCoverLayer
            previewKey={previewKey}
            template={template}
            baseImageUrl={baseImageUrl}
            titleText={titleText}
          />
        ) : null}
      </div>

      {imageState === 'loading' || (imageState === 'ready' && previewState === 'loading') ? (
        <div
          className="pointer-events-none absolute inset-x-0 bottom-0 z-20 flex h-7 items-center justify-center gap-1.5 bg-gradient-to-t from-slate-950/55 to-transparent px-2 pt-1 text-[9px] font-medium text-white"
          role="status"
        >
          <Loader2 size={11} className="animate-spin" aria-hidden="true" />
          {imageState === 'loading' ? '正在加载封面图' : '正在加载真实模板效果'}
        </div>
      ) : null}

      {imageState === 'failed' || previewState === 'failed' ? (
        <div
          className="absolute inset-x-2 bottom-2 z-30 flex min-h-9 items-center gap-2 rounded-lg bg-slate-950/80 px-2.5 py-1.5 text-white shadow-sm backdrop-blur-sm"
          role="status"
        >
          <span className="min-w-0 flex-1 text-[9px] font-medium leading-4">
            {imageState === 'failed'
              ? '封面图暂不可用'
              : '动态效果暂不可用，当前显示封面图'}
          </span>
          {baseImageUrl ? (
            <button
              type="button"
              onClick={retry}
              className="inline-flex min-h-7 shrink-0 items-center gap-1 rounded-md bg-white/15 px-2 text-[10px] font-semibold transition active:bg-white/25 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-white"
              aria-label={`重新加载${template.name || '封面模板'}预览`}
            >
              <RefreshCw size={11} aria-hidden="true" />
              重试
            </button>
          ) : null}
        </div>
      ) : null}
    </div>
  )
}
