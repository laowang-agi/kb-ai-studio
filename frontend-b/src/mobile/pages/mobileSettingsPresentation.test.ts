import { describe, expect, it } from 'vitest'

import {
  buildMobileMaterialDetailPath,
  buildMobileTemplateEditorPath,
  findMaterialById,
  formatMaterialDuration,
  formatMaterialDisplayName,
  getMobileTemplateCategory,
  normalizeBenchmarkTitle,
  parseDictionaryWords,
  parseMaterialKeywords,
  presentMobileMaterial,
} from './mobileSettingsPresentation'

describe('mobileSettingsPresentation', () => {
  it('only resolves the six supported AI template categories', () => {
    expect(getMobileTemplateCategory('rewrite')?.label).toBe('仿写模板')
    expect(getMobileTemplateCategory('benchmark')).toMatchObject({
      countUnit: '个',
      mobileScope: '支持主页或作品分享智能解析',
    })
    expect(getMobileTemplateCategory('style')?.mobileScope).toBe(
      '手机支持单条视频智能解析',
    )
    expect(getMobileTemplateCategory('topic-copy')).toBeNull()
    expect(getMobileTemplateCategory(undefined)).toBeNull()
  })

  it('builds encoded template and material routes', () => {
    expect(buildMobileTemplateEditorPath('style', '镜头 风格')).toBe(
      '/settings/templates/style/%E9%95%9C%E5%A4%B4%20%E9%A3%8E%E6%A0%BC',
    )
    expect(buildMobileTemplateEditorPath(
      'style',
      '镜头 风格',
      '/creation?project=口播 & 计划&step=1&edit=1&source=topic',
    )).toBe(
      '/settings/templates/style/%E9%95%9C%E5%A4%B4%20%E9%A3%8E%E6%A0%BC?returnTo=%2Fcreation%3Fproject%3D%E5%8F%A3%E6%92%AD+%26+%E8%AE%A1%E5%88%92%26step%3D1%26edit%3D1%26source%3Dtopic',
    )
    expect(buildMobileTemplateEditorPath('style', undefined, '/creation?step=1')).toBe(
      '/settings/templates/style?returnTo=%2Fcreation%3Fstep%3D1',
    )
    expect(buildMobileMaterialDetailPath('产品 展示', 'asset/1')).toBe(
      '/settings/materials/asset%2F1?library=%E4%BA%A7%E5%93%81+%E5%B1%95%E7%A4%BA',
    )
  })

  it('normalizes benchmark titles and removes trailing topics', () => {
    expect(normalizeBenchmarkTitle('  三个技巧   #口播 #知识 ')).toBe('三个技巧')
  })

  it('parses and de-duplicates dictionary lines', () => {
    expect(parseDictionaryWords(' - 绝对\n•稳赚不赔\n绝对\n\n')).toEqual([
      '绝对',
      '稳赚不赔',
    ])
  })

  it('parses both JSON and legacy keyword strings', () => {
    expect(parseMaterialKeywords('["产品","室内"]')).toEqual(['产品', '室内'])
    expect(parseMaterialKeywords('产品、 室内,人物')).toEqual(['产品', '室内', '人物'])
  })

  it('normalizes a material into a mobile view without inventing progress', () => {
    const view = presentMobileMaterial({
      material_id: 'asset-1',
      filename: '防晒霜特写.mp4',
      analysis_status: 'analyzing',
      duration: '28',
      keywords: '["产品"]',
      text_ocr: 'null',
      analysis_last_error: '上次请求超时',
    })

    expect(view).toMatchObject({
      id: 'asset-1',
      name: '防晒霜特写.mp4',
      status: 'analyzing',
      statusLabel: '识别中',
      duration: '28s',
      keywords: ['产品'],
      textOcr: '',
      error: '上次请求超时',
    })
    expect(formatMaterialDuration('0s')).toBe('')
  })

  it('hides only the known storage prefix from material filenames', () => {
    expect(formatMaterialDisplayName(
      'ac1fcf5ab35c4f87ab2e8d6460623b6f_sample-avatar-portrait.mp4',
    )).toBe('sample-avatar-portrait.mp4')
    expect(formatMaterialDisplayName('2026_campaign_video.mp4')).toBe(
      '2026_campaign_video.mp4',
    )
  })

  it('finds material IDs from both legacy fields', () => {
    const materials = [{ id: 'legacy' }, { material_id: 'current' }]
    expect(findMaterialById(materials, 'current')).toEqual({ material_id: 'current' })
    expect(findMaterialById(materials, 'missing')).toBeNull()
  })
})
