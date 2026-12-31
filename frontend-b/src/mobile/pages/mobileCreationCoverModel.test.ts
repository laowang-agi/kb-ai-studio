import { beforeAll, describe, expect, it } from 'vitest'

import type { CoverTemplate } from '../../api/coverTemplate'
import type { ProjectState } from '../../api/project'

let model: typeof import('./mobileCreationCoverModel')
let DEFAULT_COVER_STYLE: typeof import('../../api/cover')['DEFAULT_COVER_STYLE']
let createPrimaryCoverTextLayout:
  typeof import('../../features/cover/coverTextLayout')['createPrimaryCoverTextLayout']

beforeAll(async () => {
  Object.defineProperty(globalThis, 'window', {
    configurable: true,
    value: {
      location: {
        port: '5173',
        origin: 'http://localhost:5173',
        protocol: 'http:',
        hostname: 'localhost',
      },
    },
  })
  Object.defineProperty(globalThis, 'localStorage', {
    configurable: true,
    value: { removeItem: () => undefined },
  })
  const [cover, layout, mobileModel] = await Promise.all([
    import('../../api/cover'),
    import('../../features/cover/coverTextLayout'),
    import('./mobileCreationCoverModel'),
  ])
  DEFAULT_COVER_STYLE = cover.DEFAULT_COVER_STYLE
  createPrimaryCoverTextLayout = layout.createPrimaryCoverTextLayout
  model = mobileModel
})

function project(
  steps: ProjectState['steps'],
): ProjectState {
  return {
    project_name: 'demo-project',
    user_id: 'user-1',
    created_at: '2026-07-24T00:00:00Z',
    last_updated: '2026-07-24T01:00:00Z',
    steps,
  }
}

function readyProject(step7: Record<string, unknown> = {}): ProjectState {
  return project({
    step1_copywriting: {
      completed: true,
      generated_title: 'Summer skincare guide',
    },
    step3_metahuman: {
      completed: true,
      generated_video_url: '/api/video-generation/project-video/demo/avatar.mp4',
      project_video_path: 'D:/projects/demo/03_metahuman/avatar.mp4',
      generated_duration: 18.5,
      generated_at: 1000,
    },
    step4_smart_edit: {
      completed: true,
      skip_smart_edit: false,
      source_video_path: 'D:/projects/demo/03_metahuman/avatar.mp4',
      source_generated_at: 1000,
      generated_video_url: '/api/video-editing/project-video/demo/edit.mp4',
      project_video_path: 'D:/projects/demo/04_smart_edit/edit.mp4',
      generated_duration: 17,
      generated_at: 2000,
    },
    step5_subtitle: {
      completed: true,
      skip_subtitle: false,
      source_video_path: 'D:/projects/demo/04_smart_edit/edit.mp4',
      source_generated_at: 2000,
      generated_video_url: '/api/subtitle/project-video/demo/subtitle.mp4',
      project_video_path: 'D:/projects/demo/05_subtitle/subtitle.mp4',
      generated_duration: 17,
      generated_at: 3000,
    },
    step6_bgm: {
      completed: true,
      skip_bgm: false,
      source_video_path: 'D:/projects/demo/05_subtitle/subtitle.mp4',
      source_generated_at: 3000,
      generated_video_url: '/api/bgm/project-video/demo/bgm.mp4',
      project_video_path: 'D:/projects/demo/06_bgm/bgm.mp4',
      generated_duration: 17,
      generated_at: 4000,
    },
    step7_cover: {
      completed: false,
      ...step7,
    },
  })
}

function template(
  id: string,
  patch: Partial<CoverTemplate> = {},
): CoverTemplate {
  return {
    id,
    name: `Template ${id}`,
    description: '',
    style: { ...DEFAULT_COVER_STYLE },
    layoutVersion: 2,
    textLayout: createPrimaryCoverTextLayout(DEFAULT_COVER_STYLE),
    sourceMode: 'clean_first_frame',
    customCoverMode: 'overlay_text',
    coverImagePath: '',
    previewTitleText: 'Preview title',
    previewClassName: 'from-zinc-950 via-zinc-900 to-neutral-800',
    compositionTemplate: 'classic-title',
    isDefault: false,
    updatedAt: '2026-07-24T00:00:00Z',
    ...patch,
  }
}

describe('mobile creation cover model', () => {
  it('does not stream the previous output while a replacement task is writing it', () => {
    expect(model.resolveMobileCoverPreviewMode({
      generatedVideoUrl: 'cover_video.mp4',
      taskId: 'cover-task-active',
    })).toBe('preview')
    expect(model.resolveMobileCoverPreviewMode({
      generatedVideoUrl: 'cover_video.mp4',
      taskId: '',
    })).toBe('result')
    expect(model.resolveMobileCoverPreviewMode({
      generatedVideoUrl: '',
      taskId: '',
    })).toBe('preview')
  })

  it('chooses the latest valid Step 6 result as the cover source', () => {
    expect(model.resolveMobileCoverSource(readyProject())).toEqual({
      available: true,
      videoPath: 'D:/projects/demo/06_bgm/bgm.mp4',
      generatedAt: 4000,
      duration: 17,
      label: '背景音乐成片',
    })
  })

  it('falls back to subtitles when the BGM result no longer matches its source', () => {
    const value = readyProject()
    value.steps.step6_bgm.source_generated_at = 1000

    expect(model.resolveMobileCoverSource(value)).toMatchObject({
      videoPath: 'D:/projects/demo/05_subtitle/subtitle.mp4',
      generatedAt: 3000,
      label: '字幕成片',
    })
  })

  it('restores a valid Hyperframes result and the persisted manual title', () => {
    const layout = createPrimaryCoverTextLayout(DEFAULT_COVER_STYLE)
    const draft = model.restoreMobileCoverDraft(readyProject({
      completed: true,
      status: 'completed',
      cover_enabled: true,
      source_video_path: 'D:/projects/demo/06_bgm/bgm.mp4',
      source_video_label: '背景音乐成片',
      source_generated_at: 4000,
      generated_video_url: '/api/cover/project-video/demo/cover.mp4',
      project_video_path: 'D:/projects/demo/07_cover/cover.mp4',
      cover_image_path: 'D:/projects/demo/07_cover/cover.png',
      generated_at: 5000,
      render_engine: 'hyperframes',
      manual_title_text: 'Manual title',
      title_text: 'Manual title',
      binding_overrides: { generated_title: 'Manual title' },
      render_title_text: 'Manual title',
      text_layout: layout,
      render_text_layout: layout,
      style: DEFAULT_COVER_STYLE,
    }))

    expect(draft.titleText).toBe('Manual title')
    expect(draft.generatedVideoUrl).toBe('/api/cover/project-video/demo/cover.mp4')
    expect(draft.renderEngine).toBe('hyperframes')
    expect(draft.resultStale).toBe(false)
  })

  it('does not invalidate a generated cover when only the source display label changes', () => {
    const layout = createPrimaryCoverTextLayout(DEFAULT_COVER_STYLE)
    const draft = model.restoreMobileCoverDraft(readyProject({
      completed: true,
      status: 'completed',
      cover_enabled: true,
      source_video_path: 'D:/projects/demo/06_bgm/bgm.mp4',
      source_video_label: '指定视频',
      source_generated_at: 4000,
      generated_video_url: '/api/cover/project-video/demo/cover.mp4',
      project_video_path: 'D:/projects/demo/07_cover/cover.mp4',
      cover_image_path: 'D:/projects/demo/07_cover/cover.png',
      generated_at: 5000,
      render_engine: 'hyperframes',
      render_title_text: 'Summer skincare guide',
      text_layout: layout,
      render_text_layout: layout,
      style: DEFAULT_COVER_STYLE,
    }))

    expect(draft.sourceVideoLabel).toBe('背景音乐成片')
    expect(draft.generatedVideoUrl).toBe('/api/cover/project-video/demo/cover.mp4')
    expect(draft.resultStale).toBe(false)
  })

  it('invalidates the old result when the upstream video changes', () => {
    const draft = model.restoreMobileCoverDraft(readyProject({
      completed: true,
      status: 'completed',
      cover_enabled: true,
      source_video_path: 'D:/projects/demo/06_bgm/old.mp4',
      source_generated_at: 3500,
      generated_video_url: '/api/cover/project-video/demo/old-cover.mp4',
      project_video_path: 'D:/projects/demo/07_cover/old-cover.mp4',
      generated_at: 3600,
      render_engine: 'hyperframes',
    }))

    expect(draft.generatedVideoUrl).toBe('/api/cover/project-video/demo/old-cover.mp4')
    expect(draft.resultStale).toBe(true)
    expect(draft.taskId).toBe('')
    expect(draft.needsNormalization).toBe(true)
  })

  it('invalidates a result when a newly uploaded cover differs from render settings', () => {
    const draft = model.restoreMobileCoverDraft(readyProject({
      completed: true,
      status: 'completed',
      cover_enabled: true,
      source_video_path: 'D:/projects/demo/06_bgm/bgm.mp4',
      source_video_label: '背景音乐成片',
      source_generated_at: 4000,
      generated_video_url: '/api/cover/project-video/demo/cover.mp4',
      project_video_path: 'D:/projects/demo/07_cover/cover.mp4',
      generated_at: 5000,
      render_engine: 'hyperframes',
      custom_cover_path: 'D:/projects/demo/07_cover/new-custom.png',
      custom_cover_asset_version: 'new-asset',
      render_settings: {
        custom_cover_path: '',
        custom_cover_asset_version: '',
        custom_cover_mode: 'image_only',
        template_id: '',
        composition_template: 'classic-title',
      },
    }))

    expect(draft.generatedVideoUrl).toBe('/api/cover/project-video/demo/cover.mp4')
    expect(draft.resultStale).toBe(true)
  })

  it('recovers a cover task from mobile recovery when the step write was missed', () => {
    const draft = model.restoreMobileCoverDraft(readyProject({
      status: 'draft',
      cover_enabled: true,
    }), {
      version: 1,
      user_id: 'user-1',
      feature: 'creation',
      phase: 'processing',
      task_id: 'cover-task-1',
      project_name: 'demo-project',
      step_key: model.MOBILE_COVER_STEP_KEY,
      updated_at: '2026-07-24T02:00:00Z',
    })

    expect(draft.taskId).toBe('cover-task-1')
  })

  it('keeps the previous generated result for comparison when the title changes', () => {
    const draft = model.restoreMobileCoverDraft(readyProject({
      completed: true,
      status: 'completed',
      cover_enabled: true,
      source_video_path: 'D:/projects/demo/06_bgm/bgm.mp4',
      source_video_label: '背景音乐成片',
      source_generated_at: 4000,
      generated_video_url: '/api/cover/project-video/demo/cover.mp4',
      project_video_path: 'D:/projects/demo/07_cover/cover.mp4',
      generated_at: 5000,
      render_engine: 'hyperframes',
      render_title_text: 'Summer skincare guide',
      text_layout: createPrimaryCoverTextLayout(DEFAULT_COVER_STYLE),
      render_text_layout: createPrimaryCoverTextLayout(DEFAULT_COVER_STYLE),
      style: DEFAULT_COVER_STYLE,
    }))
    const changed = model.updateMobileCoverDraft(draft, {
      titleText: 'A new mobile title',
    })

    expect(changed.generatedVideoUrl).toBe('/api/cover/project-video/demo/cover.mp4')
    expect(changed.projectVideoPath).toBe('D:/projects/demo/07_cover/cover.mp4')
    expect(changed.resultStale).toBe(true)
    expect(model.buildMobileCoverStepUpdates(changed)).toMatchObject({
      completed: false,
      status: 'stale',
      generated_video_url: '/api/cover/project-video/demo/cover.mp4',
      project_video_path: 'D:/projects/demo/07_cover/cover.mp4',
      generated_stale: true,
    })
  })

  it('applies a real template and copied project cover asset without editing layers', () => {
    const draft = model.restoreMobileCoverDraft(readyProject())
    const next = model.applyMobileCoverTemplate(
      { ...draft, titleText: 'Keep this title' },
      template('knowledge', {
        coverImagePath: 'template-cover.png',
        customCoverMode: 'image_only',
        compositionTemplate: 'launch-lockup',
      }),
      {
        path: 'D:/projects/demo/07_cover/custom.png',
        asset_version: 'sha256-value',
      },
    )

    expect(next).toMatchObject({
      templateId: 'knowledge',
      compositionTemplate: 'launch-lockup',
      customCoverPath: 'D:/projects/demo/07_cover/custom.png',
      customCoverAssetVersion: 'sha256-value',
      customCoverMode: 'image_only',
      titleText: 'Keep this title',
    })
  })

  it('builds preview, apply and persisted payloads from the same safe fields', () => {
    const draft = model.updateMobileCoverDraft(model.restoreMobileCoverDraft(readyProject()), {
      titleText: 'Phone title',
      customCoverPath: 'D:/projects/demo/07_cover/custom.png',
      customCoverAssetVersion: 'asset-v1',
      customCoverMode: 'overlay_text',
      templateId: 'knowledge',
    })
    const preview = model.buildMobileCoverPreviewRequest(draft)
    const apply = model.buildMobileCoverApplyRequest(draft)
    const updates = model.buildMobileCoverStepUpdates(draft)

    expect(preview).toMatchObject({
      title_text: 'Phone title',
      cover_enabled: true,
      custom_cover_path: 'D:/projects/demo/07_cover/custom.png',
      custom_cover_asset_version: 'asset-v1',
      custom_cover_mode: 'overlay_text',
      template_id: 'knowledge',
    })
    expect(apply).toMatchObject({
      source_video_path: 'D:/projects/demo/06_bgm/bgm.mp4',
      manual_title_text: 'Phone title',
      binding_overrides: { generated_title: 'Phone title' },
      render_title_text: 'Phone title',
    })
    expect(updates).toMatchObject({
      completed: false,
      status: 'draft',
      task_type: 'cover_apply',
      source_video_label: '背景音乐成片',
      title_text: 'Phone title',
    })
  })

  it('persists skip as completed without pretending the source is a cover result', () => {
    const skipped = model.updateMobileCoverDraft(model.restoreMobileCoverDraft(readyProject()), {
      coverEnabled: false,
    })
    expect(model.validateMobileCoverApply(skipped)?.code).toBe('skip_enabled')
    expect(model.buildMobileCoverStepUpdates(skipped)).toMatchObject({
      completed: true,
      status: 'completed',
      cover_enabled: false,
      generated_video_url: '',
      project_video_path: '',
      render_engine: '',
    })
  })

  it('sorts the default template first and then uses the latest update time', () => {
    const templates = model.sortMobileCoverTemplates([
      template('older', { updatedAt: '2026-07-20T00:00:00Z' }),
      template('default', {
        isDefault: true,
        updatedAt: '2026-07-01T00:00:00Z',
      }),
      template('newer', { updatedAt: '2026-07-23T00:00:00Z' }),
    ])

    expect(templates.map((item) => item.id)).toEqual([
      'default',
      'newer',
      'older',
    ])
  })

  it('materializes a default template only while the project has no template id', () => {
    const draft = model.restoreMobileCoverDraft(readyProject())
    const defaultTemplate = template('default', { isDefault: true })
    const regularTemplate = template('regular')

    expect(model.resolveMobileCoverDefaultTemplate(
      draft,
      [regularTemplate, defaultTemplate],
    )?.id).toBe('default')
    expect(model.resolveMobileCoverDefaultTemplate(
      { ...draft, templateId: 'saved-template' },
      [regularTemplate, defaultTemplate],
    )).toBeNull()
    expect(model.resolveMobileCoverDefaultTemplate(
      { ...draft, titleText: 'Existing manual title' },
      [regularTemplate, defaultTemplate],
    )).toBeNull()
    expect(model.resolveMobileCoverDefaultTemplate(
      draft,
      [regularTemplate, defaultTemplate],
      true,
    )).toBeNull()
    expect(model.hasMobileCoverPersistedConfiguration({
      completed: false,
      status: 'draft',
    })).toBe(false)
    expect(model.hasMobileCoverPersistedConfiguration({
      completed: false,
      status: 'draft',
      template_id: '',
    })).toBe(true)
  })

  it('keeps an untouched empty draft eligible while default templates are resolving', () => {
    const draft = model.restoreMobileCoverDraft(readyProject())

    expect(model.isMobileCoverDraftEligibleForDefaultTemplate(
      draft,
      false,
    )).toBe(true)
    expect(model.isMobileCoverDraftEligibleForDefaultTemplate(
      { ...draft, titleText: 'User title' },
      false,
    )).toBe(false)
    expect(model.isMobileCoverDraftEligibleForDefaultTemplate(
      { ...draft, coverEnabled: false },
      false,
    )).toBe(false)
    expect(model.isMobileCoverDraftEligibleForDefaultTemplate(
      draft,
      true,
    )).toBe(false)
  })

  it('reports a deleted template instead of treating it as a project default', () => {
    const draft = {
      ...model.restoreMobileCoverDraft(readyProject()),
      templateId: 'deleted-template',
    }
    const templates = [template('available')]

    expect(model.isMobileCoverTemplateSelectionInvalid(draft, templates)).toBe(true)
    expect(model.validateMobileCoverApply(draft, templates)).toMatchObject({
      code: 'template_missing',
    })
  })

  it('blocks a template-only legacy project when the template catalog cannot be verified', () => {
    const draft = {
      ...model.restoreMobileCoverDraft(readyProject()),
      templateId: 'legacy-template',
      customCoverPath: '',
      hasProjectTextLayoutSnapshot: false,
    }

    expect(model.requiresMobileCoverTemplateCatalog(draft)).toBe(true)
    expect(model.validateMobileCoverApply(
      draft,
      undefined,
      { templateCatalogUnavailable: true },
    )).toMatchObject({
      code: 'template_catalog_unavailable',
    })
  })

  it('blocks a template-only legacy project while the template catalog is unresolved', () => {
    const draft = {
      ...model.restoreMobileCoverDraft(readyProject()),
      templateId: 'legacy-template',
      customCoverPath: '',
      hasProjectTextLayoutSnapshot: false,
    }

    expect(model.validateMobileCoverApply(
      draft,
      undefined,
      { templateCatalogPending: true },
    )).toMatchObject({
      code: 'template_catalog_loading',
      message: expect.stringContaining('仍在加载'),
    })
  })

  it('does not block snapshot fallback while the template catalog is unresolved', () => {
    const draft = {
      ...model.restoreMobileCoverDraft(readyProject()),
      templateId: 'legacy-template',
      customCoverPath: '',
      hasProjectTextLayoutSnapshot: true,
    }

    expect(model.validateMobileCoverApply(
      draft,
      undefined,
      { templateCatalogPending: true },
    )).toBeNull()
  })

  it('keeps project-owned cover fallbacks usable when the template catalog is unavailable', () => {
    const draft = {
      ...model.restoreMobileCoverDraft(readyProject()),
      templateId: 'legacy-template',
      customCoverPath: 'D:/projects/demo/07_cover/project-cover.png',
      hasProjectTextLayoutSnapshot: false,
    }

    expect(model.requiresMobileCoverTemplateCatalog(draft)).toBe(false)
    expect(model.validateMobileCoverApply(
      draft,
      undefined,
      { templateCatalogUnavailable: true },
    )).toBeNull()
  })

  it('allows a deleted global template when the project has a complete v2 snapshot', () => {
    const layout = createPrimaryCoverTextLayout(DEFAULT_COVER_STYLE)
    const draft = model.restoreMobileCoverDraft(readyProject({
      cover_enabled: true,
      template_id: 'deleted-template',
      text_layout: layout,
      style: DEFAULT_COVER_STYLE,
    }))
    const templates = [template('available')]

    expect(draft.hasProjectTextLayoutSnapshot).toBe(true)
    expect(model.resolveMobileCoverMissingTemplateFallback(
      draft,
      templates,
    )).toBe('project_snapshot')
    expect(model.validateMobileCoverApply(draft, templates)).toBeNull()
  })

  it('allows a deleted global template when the project owns a cover image', () => {
    const draft = model.restoreMobileCoverDraft(readyProject({
      cover_enabled: true,
      template_id: 'deleted-template',
      custom_cover_path: 'D:/projects/demo/07_cover/project-cover.png',
      custom_cover_asset_version: 'asset-v2',
      custom_cover_mode: 'image_only',
    }))
    const templates = [template('available')]

    expect(draft.hasProjectTextLayoutSnapshot).toBe(false)
    expect(model.resolveMobileCoverMissingTemplateFallback(
      draft,
      templates,
    )).toBe('project_cover')
    expect(model.validateMobileCoverApply(draft, templates)).toBeNull()
  })

  it('does not treat a malformed text layout as a usable project snapshot', () => {
    const draft = model.restoreMobileCoverDraft(readyProject({
      cover_enabled: true,
      template_id: 'deleted-template',
      text_layout: {
        schema_version: 1,
        canvas: {},
        layers: [],
      },
    }))
    const templates = [template('available')]

    expect(draft.hasProjectTextLayoutSnapshot).toBe(false)
    expect(model.resolveMobileCoverMissingTemplateFallback(
      draft,
      templates,
    )).toBeNull()
    expect(model.validateMobileCoverApply(draft, templates)).toMatchObject({
      code: 'template_missing',
    })
  })

  it('keeps a processing task when a previous cover result is retained', () => {
    const draft = model.restoreMobileCoverDraft(readyProject({
      completed: false,
      status: 'processing',
      task_id: 'cover-task-new',
      cover_enabled: true,
      source_video_path: 'D:/projects/demo/06_bgm/bgm.mp4',
      source_generated_at: 4000,
      generated_video_url: '/api/cover/project-video/demo/old-cover.mp4',
      project_video_path: 'D:/projects/demo/07_cover/old-cover.mp4',
      generated_at: 5000,
      render_engine: 'hyperframes',
      generated_stale: true,
    }))

    expect(draft.taskId).toBe('cover-task-new')
    expect(draft.generatedVideoUrl).toBe('/api/cover/project-video/demo/old-cover.mp4')
    expect(model.buildMobileCoverStepUpdates(draft)).toMatchObject({
      completed: false,
      status: 'processing',
      task_id: 'cover-task-new',
      generated_video_url: '/api/cover/project-video/demo/old-cover.mp4',
    })
  })

  it('keeps the failure message and previous result after a failed rerender', () => {
    const draft = model.restoreMobileCoverDraft(readyProject({
      completed: false,
      status: 'error',
      task_id: 'cover-task-failed',
      cover_enabled: true,
      source_video_path: 'D:/projects/demo/06_bgm/bgm.mp4',
      source_generated_at: 4000,
      generated_video_url: '/api/cover/project-video/demo/old-cover.mp4',
      project_video_path: 'D:/projects/demo/07_cover/old-cover.mp4',
      generated_at: 5000,
      render_engine: 'hyperframes',
      render_title_text: '上一版标题',
      generated_signature: 'previous-signature',
      generated_stale: true,
      error_message: '本次重新生成失败',
    }))

    expect(draft.taskId).toBe('')
    expect(draft.generatedVideoUrl).toBe('/api/cover/project-video/demo/old-cover.mp4')
    expect(draft.resultStale).toBe(true)
    expect(draft.errorMessage).toBe('本次重新生成失败')
    expect(model.buildMobileCoverStepUpdates(draft)).toMatchObject({
      completed: false,
      status: 'error',
      generated_video_url: '/api/cover/project-video/demo/old-cover.mp4',
      generated_signature: 'previous-signature',
      generated_stale: true,
      error_message: '本次重新生成失败',
    })
  })

  it('detects that a terminal callback belongs to an older task', () => {
    expect(model.isMobileCoverTerminalTaskSuperseded(
      'cover-task-old',
      'cover-task-new',
    )).toBe(true)
    expect(model.isMobileCoverTerminalTaskSuperseded(
      'cover-task-current',
      'cover-task-current',
    )).toBe(false)
    expect(model.isMobileCoverTerminalTaskSuperseded(
      'cover-task-current',
      '',
    )).toBe(false)
  })

  it('removes a recovery-injected old task after the server confirms settled state', () => {
    const recovered = model.restoreMobileCoverDraft(readyProject({
      completed: true,
      status: 'completed',
      task_id: '',
      cover_enabled: true,
    }), {
      version: 1,
      user_id: 'user-1',
      feature: 'creation',
      phase: 'processing',
      task_id: 'cover-task-old',
      project_name: 'demo-project',
      step_key: model.MOBILE_COVER_STEP_KEY,
      updated_at: '2026-07-24T02:00:00Z',
    })
    expect(recovered.taskId).toBe('cover-task-old')

    const settled = model.reconcileMobileCoverTerminalRefresh(
      recovered,
      'cover-task-old',
      '',
      'completed',
    )
    expect(settled.taskId).toBe('')
    expect(settled.persistedStatus).toBe('completed')
  })

  it('preserves a newer server task while settling an older terminal callback', () => {
    const recovered = model.restoreMobileCoverDraft(readyProject())
    const next = model.reconcileMobileCoverTerminalRefresh(
      recovered,
      'cover-task-old',
      'cover-task-new',
      'processing',
    )

    expect(next.taskId).toBe('cover-task-new')
    expect(next.persistedStatus).toBe('processing')
  })
})
