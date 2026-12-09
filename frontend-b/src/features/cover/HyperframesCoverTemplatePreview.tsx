import { useEffect, useMemo, useRef, useState } from 'react'

import { buildCoverTemplatePreviewComposition, type CoverTemplate } from '../../api/coverTemplate'
import { HyperframesCoverPreview } from './HyperframesCoverPreview'
import { composeCoverLayerStyle, normalizeCoverTextLayout, resolvePrimaryCoverLayer } from './coverTextLayout'

type Props = {
  template: CoverTemplate
  baseImageUrl: string
  titleText?: string
  className?: string
}

export function HyperframesCoverTemplatePreview({ template, baseImageUrl, titleText, className = '' }: Props) {
  const rootRef = useRef<HTMLDivElement | null>(null)
  const [visible, setVisible] = useState(false)
  const [ready, setReady] = useState(false)
  const [failed, setFailed] = useState(false)
  const [composition, setComposition] = useState<{ html: string; width: number; height: number } | null>(null)
  const textLayout = useMemo(
    () => normalizeCoverTextLayout(template.textLayout, template.style, template.previewTitleText),
    [template.previewTitleText, template.style, template.textLayout],
  )
  const primaryStyle = composeCoverLayerStyle(resolvePrimaryCoverLayer(textLayout)?.style, textLayout.canvas.image_blur_strength)
  const requestKey = useMemo(() => JSON.stringify({
    id: template.id,
    updatedAt: template.updatedAt,
    style: template.style,
    textLayout,
    baseImageUrl,
    titleText: titleText || template.previewTitleText || '封面标题',
    compositionTemplate: template.compositionTemplate,
    overlay: template.customCoverMode !== 'image_only',
  }), [baseImageUrl, template, textLayout, titleText])

  useEffect(() => {
    const element = rootRef.current
    if (!element || typeof IntersectionObserver === 'undefined') { setVisible(true); return }
    const observer = new IntersectionObserver((entries) => {
      if (entries.some((entry) => entry.isIntersecting)) { setVisible(true); observer.disconnect() }
    }, { rootMargin: '160px' })
    observer.observe(element)
    return () => observer.disconnect()
  }, [template.id])

  useEffect(() => {
    if (!visible) return
    let cancelled = false
    setFailed(false)
    void buildCoverTemplatePreviewComposition({
      style: template.style,
      text_layout: textLayout,
      title_text: titleText || template.previewTitleText || '封面标题',
      base_image_url: baseImageUrl,
      composition_template: template.compositionTemplate || 'classic-title',
      overlay_text: template.customCoverMode !== 'image_only',
    }).then((result) => {
      if (!cancelled) setComposition(result)
    }).catch(() => {
      if (!cancelled) setFailed(true)
    })
    return () => { cancelled = true }
  }, [requestKey, visible])

  return (
    <div ref={rootRef} className={`relative overflow-hidden bg-black ${className}`}>
      {composition?.html ? (
        <HyperframesCoverPreview
          html={composition.html}
          width={composition.width}
          height={composition.height}
          style={primaryStyle}
          textLayers={textLayout.layers}
          imageBlurStrength={textLayout.canvas.image_blur_strength}
          selectedLayerId={resolvePrimaryCoverLayer(textLayout)?.id}
          className="h-full w-full"
          onReadyChange={setReady}
          onError={(_message, context) => {
            if (!context?.hasActive) setReady(false)
            setFailed(true)
          }}
        />
      ) : null}
      {!ready ? (
        <div className="pointer-events-none absolute inset-0 flex items-center justify-center bg-black/20">
          <i className={`fa-solid ${failed ? 'fa-triangle-exclamation text-amber-300' : 'fa-spinner animate-spin text-white/80'} text-sm`} />
        </div>
      ) : null}
      {ready && failed ? (
        <div data-hf-preview-error="true" className="pointer-events-none absolute left-2 top-2 rounded bg-amber-500/90 px-2 py-1 text-[9px] font-bold text-white shadow-sm">
          封面预览更新失败，已保留上一帧
        </div>
      ) : null}
    </div>
  )
}
