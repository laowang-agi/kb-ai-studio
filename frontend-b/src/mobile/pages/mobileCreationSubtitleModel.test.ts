import { describe, expect, it } from 'vitest'

import type { ProjectState } from '../../api/project'
import type { FontInfo, SubtitleTemplate } from '../../api/subtitleTemplate'
import { mergeSubtitleStyle } from '../../features/subtitle/subtitleShared'
import {
  applyMobileSubtitleTemplate,
  buildMobileSubtitleRenderSignature,
  buildMobileSubtitleStepUpdates,
  getMobileSubtitleSource,
  isMobileSubtitleResultStale,
  mobileSubtitleFontSizeControlMax,
  normalizeMobileSubtitleKeywords,
  restoreMobileSubtitleDraft,
  shouldExtractMobileSubtitleKeywords,
  validateMobileSubtitleRender,
} from './mobileCreationSubtitleModel'

function project(steps: ProjectState['steps']): ProjectState {
  return {
    project_name: '字幕项目',
    user_id: 'user-1',
    created_at: '2026-07-24T00:00:00Z',
    last_updated: '2026-07-24T00:00:00Z',
    steps,
  }
}

function template(overrides: Partial<SubtitleTemplate> = {}): SubtitleTemplate {
  return {
    id: 'template-1',
    name: '重点高亮',
    description: '紫色关键词',
    style: mergeSubtitleStyle({
      font_size: 68,
      keyword_enable: true,
      keywords: [],
    }),
    isDefault: false,
    updatedAt: '2026-07-24T00:00:00Z',
    ...overrides,
  }
}

const subtitleFonts: FontInfo[] = [
  {
    display_name: 'Alibaba PuHuiTi 3.0',
    file_name: 'Alibaba PuHuiTi 3.0',
    family: 'Alibaba PuHuiTi 3.0',
    files: [
      {
        id: 'AlibabaPuHuiTi-3-55-Regular',
        display_name: 'Alibaba PuHuiTi 3.0 Regular',
        weight: 400,
      },
      {
        id: 'AlibabaPuHuiTi-3-85-Bold',
        display_name: 'Alibaba PuHuiTi 3.0 Bold',
        weight: 700,
      },
    ],
  },
  {
    display_name: 'Microsoft YaHei',
    file_name: 'Microsoft YaHei',
    family: 'Microsoft YaHei',
    files: [
      {
        id: 'MicrosoftYaHei-Regular',
        display_name: 'Microsoft YaHei Regular',
        weight: 400,
      },
      {
        id: 'MicrosoftYaHei-Bold',
        display_name: 'Microsoft YaHei Bold',
        weight: 700,
      },
    ],
  },
]

function legacySignature(
  draft: ReturnType<typeof restoreMobileSubtitleDraft>,
  style = draft.style,
  templateId = draft.templateId,
) {
  return JSON.stringify({
    templateId,
    titleText: draft.titleText.trim().replace(/\s+/g, ' '),
    sourceVideoPath: draft.sourceVideoPath.toLowerCase(),
    sourceGeneratedAt: draft.sourceGeneratedAt,
    sourceSrtPath: draft.sourceSrtPath.toLowerCase(),
    style,
    captionOverrides: draft.captionOverrides,
  })
}

describe('mobileCreationSubtitleModel', () => {
  it('uses a valid smart-edit result and reuses its SRT', () => {
    const source = getMobileSubtitleSource(project({
      step3_metahuman: {
        completed: true,
        generated_video_url: '/step3.mp4',
        generated_at: 100,
      },
      step4_smart_edit: {
        completed: true,
        skip_smart_edit: false,
        generated_video_url: '/step4.mp4',
        generated_at: 200,
        source_video_path: '/step3.mp4',
        source_generated_at: 100,
        srt_path: '/step4.srt',
      },
    }))

    expect(source.videoPath).toBe('/step4.mp4')
    expect(source.label).toBe('智能剪辑成片')
    expect(source.inheritedSrtPath).toBe('/step4.srt')
  })

  it('falls back to the avatar video when smart edit is skipped or stale', () => {
    const source = getMobileSubtitleSource(project({
      step3_metahuman: {
        completed: true,
        generated_video_url: '/step3-new.mp4',
        generated_at: 300,
      },
      step4_smart_edit: {
        completed: true,
        skip_smart_edit: false,
        generated_video_url: '/step4-old.mp4',
        source_video_path: '/step3-old.mp4',
        source_generated_at: 100,
      },
    }))

    expect(source.videoPath).toBe('/step3-new.mp4')
    expect(source.label).toBe('口播视频')
    expect(source.inheritedSrtPath).toBe('')
  })

  it('does not reuse an avatar video after its TTS source becomes stale', () => {
    const source = getMobileSubtitleSource(project({
      step2_tts: {
        completed: false,
        status: 'stale',
        generated_stale: true,
        project_audio_path: '/audio.wav',
        generated_at: 200,
      },
      step3_metahuman: {
        completed: true,
        status: 'completed',
        generated_video_url: '/step3-old.mp4',
        source_audio_path: '/audio.wav',
        source_generated_at: 100,
        generated_at: 150,
      },
    }))

    expect(source.available).toBe(false)
    expect(source.videoPath).toBe('')
  })

  it('restores each real processing stage from persisted task fields', () => {
    const sourceTask = restoreMobileSubtitleDraft(project({
      step3_metahuman: {
        completed: true,
        generated_video_url: '/step3.mp4',
      },
      step5_subtitle: {
        completed: false,
        status: 'draft',
        source_video_path: '/step3.mp4',
        source_srt_status: 'processing',
        source_srt_task_id: 'srt-task',
      },
    }))
    expect(sourceTask.sourceSrtTaskId).toBe('srt-task')
    expect(sourceTask.renderTaskId).toBe('')

    const renderTask = restoreMobileSubtitleDraft(project({
      step3_metahuman: {
        completed: true,
        generated_video_url: '/step3.mp4',
      },
      step5_subtitle: {
        completed: false,
        status: 'processing',
        source_video_path: '/step3.mp4',
        source_srt_path: '/source.srt',
        source_srt_status: 'success',
        task_id: 'render-task',
      },
    }))
    expect(renderTask.sourceSrtTaskId).toBe('')
    expect(renderTask.renderTaskId).toBe('render-task')
  })

  it('recovers a locally persisted task when the project write did not land', () => {
    const draft = restoreMobileSubtitleDraft(project({
      step3_metahuman: {
        completed: true,
        generated_video_url: '/step3.mp4',
      },
      step5_subtitle: {
        completed: false,
        source_video_path: '/step3.mp4',
      },
    }), {
      version: 1,
      user_id: 'user-1',
      feature: 'creation',
      phase: 'processing',
      task_id: 'local-srt-task',
      draft_id: '字幕项目',
      project_name: '字幕项目',
      step_key: 'step5_subtitle',
      updated_at: '2026-07-24T00:00:00Z',
    })

    expect(draft.sourceSrtTaskId).toBe('local-srt-task')
    expect(draft.sourceSrtStatus).toBe('processing')
  })

  it('invalidates an old result when its source or title changed', () => {
    const draft = restoreMobileSubtitleDraft(project({
      step1_copywriting: {
        completed: true,
        generated_title: '新标题',
      },
      step3_metahuman: {
        completed: true,
        generated_video_url: '/new-source.mp4',
        generated_at: 500,
      },
      step5_subtitle: {
        completed: true,
        status: 'completed',
        source_video_path: '/old-source.mp4',
        source_generated_at: 100,
        title_text: '旧标题',
        generated_video_url: '/subtitle.mp4',
        render_engine: 'hyperframes',
        generated_at: 200,
      },
    }))

    expect(draft.generatedVideoUrl).toBe('')
    expect(draft.needsNormalization).toBe(true)
  })

  it('clears content-specific keywords when the upstream source changes', () => {
    const draft = restoreMobileSubtitleDraft(project({
      step3_metahuman: {
        completed: true,
        generated_video_url: '/new-source.mp4',
        generated_at: 500,
      },
      step5_subtitle: {
        completed: false,
        source_video_path: '/old-source.mp4',
        source_generated_at: 100,
        source_srt_path: '/old-source.srt',
        source_srt_status: 'success',
        style: mergeSubtitleStyle({
          keyword_enable: true,
          keywords: ['旧关键词'],
        }),
      },
    }))

    expect(draft.style.keyword_enable).toBe(true)
    expect(draft.style.keywords).toEqual([])
  })

  it('applies a real template while preserving content-specific keywords', () => {
    const draft = restoreMobileSubtitleDraft(project({
      step3_metahuman: {
        completed: true,
        generated_video_url: '/step3.mp4',
      },
      step5_subtitle: {
        completed: false,
        style: mergeSubtitleStyle({ keywords: ['知识库'] }),
      },
    }))
    const updated = applyMobileSubtitleTemplate(draft, template())

    expect(updated.templateId).toBe('template-1')
    expect(updated.style.font_size).toBe(68)
    expect(updated.style.keywords).toEqual(['知识库'])
  })

  it('preserves imported template font sizes above the old mobile limit', () => {
    const draft = restoreMobileSubtitleDraft(project({
      step3_metahuman: {
        completed: true,
        generated_video_url: '/step3.mp4',
      },
    }))
    const updated = applyMobileSubtitleTemplate(draft, template({
      style: mergeSubtitleStyle({ font_size: 138 }),
    }))

    expect(updated.style.font_size).toBe(138)
    expect(buildMobileSubtitleStepUpdates(updated).style.font_size).toBe(138)
    expect(mobileSubtitleFontSizeControlMax(updated.style.font_size)).toBe(200)
    expect(mobileSubtitleFontSizeControlMax(238)).toBe(240)
  })

  it('accepts a legacy family-name signature after desktop normalizes exact font files', () => {
    const draft = restoreMobileSubtitleDraft(project({
      step3_metahuman: {
        completed: true,
        generated_video_url: '/step3.mp4',
      },
      step5_subtitle: {
        completed: true,
        source_video_path: '/step3.mp4',
        source_srt_path: '/source.srt',
        source_srt_status: 'success',
        generated_video_url: '/subtitle.mp4',
        project_video_path: 'subtitle.mp4',
        render_engine: 'hyperframes',
      },
    }))
    const familyStyle = mergeSubtitleStyle({
      ...draft.style,
      font_name: 'Alibaba PuHuiTi 3.0',
      title_font_name: 'Alibaba PuHuiTi 3.0',
      keyword_font_name: 'Alibaba PuHuiTi 3.0',
      bold: true,
      title_bold: true,
      keyword_bold: true,
    })
    draft.generatedSignature = legacySignature(draft, familyStyle)
    draft.style = mergeSubtitleStyle({
      ...familyStyle,
      font_name: 'AlibabaPuHuiTi-3-85-Bold',
      title_font_name: 'AlibabaPuHuiTi-3-85-Bold',
      keyword_font_name: 'AlibabaPuHuiTi-3-85-Bold',
    })

    expect(isMobileSubtitleResultStale(draft, subtitleFonts)).toBe(false)
    expect(buildMobileSubtitleRenderSignature(draft, subtitleFonts)).toMatch(/^v2:/)
  })

  it('defers font-only invalidation until font metadata loads, then detects a real font change', () => {
    const draft = restoreMobileSubtitleDraft(project({
      step3_metahuman: {
        completed: true,
        generated_video_url: '/step3.mp4',
      },
      step5_subtitle: {
        completed: true,
        source_video_path: '/step3.mp4',
        source_srt_path: '/source.srt',
        source_srt_status: 'success',
        generated_video_url: '/subtitle.mp4',
        render_engine: 'hyperframes',
      },
    }))
    const oldStyle = mergeSubtitleStyle({
      ...draft.style,
      font_name: 'Alibaba PuHuiTi 3.0',
    })
    draft.generatedSignature = legacySignature(draft, oldStyle)
    draft.style = mergeSubtitleStyle({
      ...oldStyle,
      font_name: 'MicrosoftYaHei-Regular',
    })

    expect(isMobileSubtitleResultStale(draft)).toBe(false)
    expect(isMobileSubtitleResultStale(draft, subtitleFonts)).toBe(true)
  })

  it('distinguishes known regular and bold font files even when legacy flags match', () => {
    const draft = restoreMobileSubtitleDraft(project({
      step3_metahuman: {
        completed: true,
        generated_video_url: '/step3.mp4',
      },
      step5_subtitle: {
        completed: true,
        source_video_path: '/step3.mp4',
        source_srt_path: '/source.srt',
        source_srt_status: 'success',
        generated_video_url: '/subtitle.mp4',
        render_engine: 'hyperframes',
      },
    }))
    const regularStyle = mergeSubtitleStyle({
      ...draft.style,
      font_name: 'AlibabaPuHuiTi-3-55-Regular',
      bold: false,
    })
    draft.generatedSignature = legacySignature(draft, regularStyle)
    draft.style = mergeSubtitleStyle({
      ...regularStyle,
      font_name: 'AlibabaPuHuiTi-3-85-Bold',
      bold: false,
    })

    expect(isMobileSubtitleResultStale(draft, subtitleFonts)).toBe(true)
  })

  it('compares effective render style and ignores template metadata', () => {
    const draft = restoreMobileSubtitleDraft(project({
      step3_metahuman: {
        completed: true,
        generated_video_url: '/step3.mp4',
      },
      step5_subtitle: {
        completed: true,
        source_video_path: '/step3.mp4',
        source_srt_path: '/source.srt',
        source_srt_status: 'success',
        generated_video_url: '/subtitle.mp4',
        render_engine: 'hyperframes',
      },
    }))
    const renderedStyle = mergeSubtitleStyle({
      ...draft.style,
      keyword_enable: true,
      keywords: ['知识库'],
      shadow_depth: 0,
      bg_opacity: 0,
    })
    draft.generatedSignature = legacySignature(draft, {
      ...renderedStyle,
      shadow_depth: 12,
      bg_opacity: 80,
    }, 'old-template-id')
    draft.templateId = 'renamed-template-id'
    draft.style = renderedStyle

    expect(isMobileSubtitleResultStale(draft)).toBe(false)
  })

  it('marks changed render settings stale while preserving the old result for preview', () => {
    const draft = restoreMobileSubtitleDraft(project({
      step3_metahuman: {
        completed: true,
        generated_video_url: '/step3.mp4',
      },
      step5_subtitle: {
        completed: true,
        status: 'completed',
        source_video_path: '/step3.mp4',
        source_srt_path: '/source.srt',
        source_srt_status: 'success',
        generated_video_url: '/subtitle.mp4',
        project_video_path: 'subtitle.mp4',
        render_engine: 'hyperframes',
      },
    }))
    draft.generatedSignature = buildMobileSubtitleRenderSignature(draft)
    draft.style = mergeSubtitleStyle({ ...draft.style, font_size: 72 })

    expect(isMobileSubtitleResultStale(draft)).toBe(true)
    expect(buildMobileSubtitleStepUpdates(draft)).toMatchObject({
      completed: false,
      status: 'stale',
      generated_video_url: '/subtitle.mp4',
      project_video_path: 'subtitle.mp4',
      generated_stale: true,
    })
  })

  it('backfills a missing signature instead of invalidating a completed backend result', () => {
    const draft = restoreMobileSubtitleDraft(project({
      step3_metahuman: {
        completed: true,
        generated_video_url: '/step3.mp4',
      },
      step5_subtitle: {
        completed: true,
        source_video_path: '/step3.mp4',
        source_srt_path: '/source.srt',
        source_srt_status: 'success',
        generated_video_url: '/subtitle.mp4',
        render_engine: 'hyperframes',
      },
    }))
    draft.generatedSignature = ''

    expect(isMobileSubtitleResultStale(draft, subtitleFonts)).toBe(false)
    expect(buildMobileSubtitleStepUpdates(draft, {}, subtitleFonts)).toMatchObject({
      completed: true,
      generated_stale: false,
    })
    expect(
      String(buildMobileSubtitleStepUpdates(draft, {}, subtitleFonts).generated_signature),
    ).toMatch(/^v2:/)
  })

  it('only extracts keywords for a ready SRT and normalizes the response', () => {
    expect(shouldExtractMobileSubtitleKeywords({
      enabled: true,
      keywords: [],
      sourceSrtPath: '/source.srt',
      sourceSrtStatus: 'success',
      segmentCount: 12,
      segmentsLoading: false,
      extracting: false,
    })).toBe(true)
    expect(shouldExtractMobileSubtitleKeywords({
      enabled: true,
      keywords: ['已提取'],
      sourceSrtPath: '/source.srt',
      sourceSrtStatus: 'success',
      segmentCount: 12,
      segmentsLoading: false,
      extracting: false,
    })).toBe(false)
    expect(normalizeMobileSubtitleKeywords([
      ' 产品 ',
      '',
      '产品',
      42,
      '知识库',
    ])).toEqual(['产品', '知识库'])
  })

  it('persists skip as a completed step and validates render prerequisites', () => {
    const draft = restoreMobileSubtitleDraft(project({
      step3_metahuman: {
        completed: true,
        generated_video_url: '/step3.mp4',
      },
    }))
    expect(validateMobileSubtitleRender(draft)?.code).toBe('srt_required')

    draft.skip = true
    expect(buildMobileSubtitleStepUpdates(draft)).toMatchObject({
      completed: true,
      status: 'completed',
      skip_subtitle: true,
    })
  })
})
