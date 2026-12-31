import { describe, expect, it } from 'vitest'

import type { CoverTemplate } from '../../api/coverTemplate'
import {
  createCoverTemplateDraftSignature,
  shouldShowCoverTemplateInitialLoadError,
  syncCoverTemplateDraftDefault,
} from './coverTemplateEditorState'

function fixture(): CoverTemplate {
  return {
    id: 'cover-template-a',
    name: '中央锁屏',
    description: '重点标题',
    style: {
      font_size: 50,
      position_x: 0,
      position_y: 0,
      image_blur_strength: 0,
    },
    layoutVersion: 2,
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
        style: { position_x: 0, position_y: 0 },
      }],
    },
    sourceMode: 'clean_first_frame',
    customCoverMode: 'overlay_text',
    coverImagePath: '',
    previewTitleText: '封面标题',
    previewClassName: 'from-slate-950 to-slate-800',
    compositionTemplate: 'classic-title',
    isDefault: false,
    updatedAt: '2026-07-28 12:00',
  } as unknown as CoverTemplate
}

describe('cover template editor dirty state', () => {
  it('ignores server-managed default and timestamp changes', () => {
    const original = fixture()
    const refreshed = {
      ...original,
      isDefault: true,
      updatedAt: '2026-07-28 12:30',
    }

    expect(
      createCoverTemplateDraftSignature(refreshed, refreshed.previewTitleText),
    ).toBe(
      createCoverTemplateDraftSignature(original, original.previewTitleText),
    )
  })

  it('detects visible metadata, preview text, image, and nested layout edits', () => {
    const original = fixture()
    const baseline = createCoverTemplateDraftSignature(
      original,
      original.previewTitleText,
    )
    const changedTemplates: Array<[CoverTemplate, string]> = [
      [{ ...original, name: '新模板名称' }, original.previewTitleText],
      [original, '新的预览标题'],
      [{
        ...original,
        sourceMode: 'custom_image',
        coverImagePath: 'cover-templates/cover-template-a/cover.png',
      }, original.previewTitleText],
      [{
        ...original,
        textLayout: {
          ...original.textLayout!,
          layers: original.textLayout!.layers.map((layer) => ({
            ...layer,
            style: { ...layer.style, position_x: 18 },
          })),
        },
      }, original.previewTitleText],
    ]

    changedTemplates.forEach(([template, previewText]) => {
      expect(createCoverTemplateDraftSignature(template, previewText)).not.toBe(
        baseline,
      )
    })
  })

  it('synchronizes the open editor default flag from the authoritative list', () => {
    const draft = fixture()
    const authoritative = [
      { ...fixture(), isDefault: true },
      { ...fixture(), id: 'cover-template-b', isDefault: false },
    ]

    expect(syncCoverTemplateDraftDefault(draft, authoritative)?.isDefault).toBe(true)
    expect(syncCoverTemplateDraftDefault(
      { ...draft, isDefault: true },
      authoritative.map((item) => ({ ...item, isDefault: false })),
    )?.isDefault).toBe(false)
  })

  it('shows a full load error only when no previous template list can be retained', () => {
    expect(shouldShowCoverTemplateInitialLoadError(
      '加载封面模板失败',
      [],
    )).toBe(true)
    expect(shouldShowCoverTemplateInitialLoadError(
      '刷新封面模板失败',
      [fixture()],
    )).toBe(false)
    expect(shouldShowCoverTemplateInitialLoadError('', [])).toBe(false)
  })
})
