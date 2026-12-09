import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it, vi } from 'vitest'

import type { CoverTemplate } from '../../api/coverTemplate'

const sharedPreviewProbe = vi.hoisted(() => ({ className: '' }))

vi.mock('../../features/cover/HyperframesCoverTemplatePreview', () => ({
  HyperframesCoverTemplatePreview: ({
    template,
    baseImageUrl,
    titleText,
    className,
  }: {
    template: CoverTemplate
    baseImageUrl: string
    titleText: string
    className: string
  }) => {
    sharedPreviewProbe.className = className
    const primaryStyle = template.textLayout?.layers[0]?.style
    return (
      <div
        data-shared-hyperframes-preview="true"
        className={className}
        data-base-image={baseImageUrl}
        data-title={titleText}
        data-mode={template.customCoverMode}
        data-composition={template.compositionTemplate}
        data-align={primaryStyle?.align}
        data-is-vertical={primaryStyle?.is_vertical}
      >
        <div
          data-hf-double-buffer=""
          className="pointer-events-none relative overflow-hidden"
        >
          <div data-hf-buffer-role="active">真实组合内容</div>
        </div>
        <div
          data-hf-preview-status="loading"
          className="pointer-events-none absolute inset-0"
        >
          加载状态层
        </div>
      </div>
    )
  },
}))

import MobileCoverTemplatePreview, {
  MobileHyperframesCoverLayer,
} from './MobileCoverTemplatePreview'

function fixture(): CoverTemplate {
  return {
    id: 'cover-vertical-image-only',
    name: '竖排右对齐模板',
    updatedAt: '2026-07-28 12:00:00',
    customCoverMode: 'image_only',
    compositionTemplate: 'launch-lockup',
    textLayout: {
      schema_version: 2,
      canvas: { image_blur_strength: 0 },
      layers: [{
        id: 'primary',
        name: '主标题',
        role: 'primary',
        visible: true,
        locked: false,
        content: { type: 'binding', key: 'generated_title' },
        style: {
          align: 'right',
          is_vertical: true,
        },
      }],
    },
  } as unknown as CoverTemplate
}

describe('MobileCoverTemplatePreview', () => {
  it('keeps the real template inputs intact while waiting for the fallback image to load', () => {
    const html = renderToStaticMarkup(
      <MobileCoverTemplatePreview
        template={fixture()}
        baseImageUrl="/api/cover-templates/cover-vertical-image-only/cover-image"
        titleText="真实封面标题"
        className="h-full w-full"
        compositionClassName="absolute aspect-[9/16]"
      />,
    )

    expect(html).toContain('/api/cover-templates/cover-vertical-image-only/cover-image')
    expect(html).toContain('正在加载封面图')
    expect(html).not.toContain('data-shared-hyperframes-preview="true"')
    expect(html).not.toContain('bg-slate-900')
  })

  it('shows a clear placeholder and skips Hyperframes when the image URL is empty', () => {
    const html = renderToStaticMarkup(
      <MobileCoverTemplatePreview
        template={fixture()}
        baseImageUrl=""
        titleText="真实封面标题"
      />,
    )

    expect(html).toContain('封面图暂不可用')
    expect(html).not.toContain('data-shared-hyperframes-preview="true"')
    expect(html).not.toContain('重新加载竖排右对齐模板预览')
  })

  it('hides only the absolute status overlay and keeps the real double-buffered composition visible', () => {
    const html = renderToStaticMarkup(
      <MobileHyperframesCoverLayer
        previewKey="cover-ready"
        template={fixture()}
        baseImageUrl="/api/cover-templates/cover-vertical-image-only/cover-image"
        titleText="真实封面标题"
      />,
    )

    expect(html).toContain('data-hf-double-buffer=""')
    expect(html).toContain('data-hf-buffer-role="active"')
    expect(html).toContain('真实组合内容')
    expect(html).toContain('data-hf-preview-status="loading"')
    expect(sharedPreviewProbe.className).toContain('[&>.absolute]:hidden')
    expect(sharedPreviewProbe.className).not.toContain('[&>.pointer-events-none]:hidden')
    expect(sharedPreviewProbe.className).not.toContain('[&_div]:hidden')
  })
})
