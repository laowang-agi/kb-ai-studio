import { describe, expect, it } from 'vitest'

import type { BgmLibraryItem } from '../api/bgmLibrary'
import type { ProjectState } from '../api/project'
import { MOBILE_RECOVERY_CONTEXT_VERSION } from '../features/tasks/mobileRecoveryContext'
import {
  buildMobileBgmTaskRequest,
  buildMobileBgmUpdates,
  readMobileBgmState,
  reconcileMobileBgmSource,
  resolveMobileBgmRecoveryTaskId,
  resolveMobileBgmSource,
  updateMobileBgmDraft,
} from './mobileCreationBgmModel'

function project(
  step3: Record<string, unknown>,
  step4: Record<string, unknown> = {},
  step5: Record<string, unknown> = {},
  step6: Record<string, unknown> = {},
): ProjectState {
  return {
    project_name: '移动 BGM 项目',
    user_id: 'user-1',
    created_at: '2026-07-24 10:00:00',
    last_updated: '2026-07-24 10:00:00',
    steps: {
      step3_metahuman: { completed: true, ...step3 },
      step4_smart_edit: { completed: false, ...step4 },
      step5_subtitle: { completed: false, ...step5 },
      step6_bgm: { completed: false, ...step6 },
    },
  }
}

const music = {
  id: 'bgm-1',
  name: '轻快日光',
  description: '清爽节奏',
  audioUrl: '/api/bgm-library/audio/bgm-1',
  sourceAudioFilename: 'sunlight.mp3',
  createdAt: '2026-07-24 10:00:00',
  updatedAt: '2026-07-24 10:00:00',
} satisfies BgmLibraryItem

describe('mobile creation BGM model', () => {
  it('uses a valid subtitle result ahead of smart edit and metahuman video', () => {
    const source = resolveMobileBgmSource(project(
      {
        project_video_path: '03_metahuman/base.mp4',
        generated_at: 100,
      },
      {
        project_video_path: '04_smart/edit.mp4',
        source_video_path: '03_metahuman/base.mp4',
        source_generated_at: 100,
        generated_at: 200,
      },
      {
        project_video_path: '05_subtitle/subtitle.mp4',
        generated_video_url: '/subtitle/project-video/p/subtitle.mp4',
        source_video_path: '04_smart/edit.mp4',
        source_generated_at: 200,
        generated_at: 300,
      },
    ))

    expect(source).toMatchObject({
      path: '05_subtitle/subtitle.mp4',
      previewPath: '/subtitle/project-video/p/subtitle.mp4',
      label: '字幕成片',
      generatedAt: 300,
      hasVideo: true,
    })
  })

  it('falls back when the stored subtitle source no longer matches upstream', () => {
    const source = resolveMobileBgmSource(project(
      {
        project_video_path: '03_metahuman/base.mp4',
        generated_at: 100,
      },
      {
        project_video_path: '04_smart/new-edit.mp4',
        source_video_path: '03_metahuman/base.mp4',
        source_generated_at: 100,
        generated_at: 250,
      },
      {
        project_video_path: '05_subtitle/old-subtitle.mp4',
        source_video_path: '04_smart/old-edit.mp4',
        source_generated_at: 200,
        generated_at: 220,
      },
    ))

    expect(source).toMatchObject({
      path: '04_smart/new-edit.mp4',
      label: '智能剪辑',
      generatedAt: 250,
    })
  })

  it('does not expose downstream video after the TTS source becomes stale', () => {
    const staleProject = project({
      completed: true,
      status: 'completed',
      project_video_path: '03_metahuman/old.mp4',
      generated_video_url: '/api/video/old.mp4',
      source_audio_path: '02_tts/audio.wav',
      source_generated_at: 100,
      generated_at: 150,
    })
    staleProject.steps.step2_tts = {
      completed: false,
      status: 'stale',
      generated_stale: true,
      project_audio_path: '02_tts/audio.wav',
      generated_at: 200,
    }

    expect(resolveMobileBgmSource(staleProject)).toMatchObject({
      path: '',
      previewPath: '',
      hasVideo: false,
    })
  })

  it('reconciles an upstream video that appears without a generated timestamp', () => {
    const state = readMobileBgmState(project({}))
    const reconciled = reconcileMobileBgmSource(state, {
      path: '03/base.mp4',
      previewPath: '/api/video/base.mp4',
      label: '生成口播',
      generatedAt: null,
      duration: null,
      hasVideo: true,
    })

    expect(reconciled.source.path).toBe('03/base.mp4')
    expect(reconciled.needsNormalization).toBe(true)
  })

  it('restores manual music, fade parameters, and a server processing task', () => {
    const state = readMobileBgmState(project(
      { project_video_path: '03/base.mp4', generated_at: 100 },
      {},
      {},
      {
        status: 'processing',
        task_id: 'task-bgm',
        source_video_path: '03/base.mp4',
        source_generated_at: 100,
        use_random_bgm: false,
        bgm_library_entry_id: music.id,
        bgm_name: music.name,
        bgm_audio_path: music.audioUrl,
        bgm_volume: 0.8,
        fade_in: 1.5,
        fade_out: 2,
      },
    ))

    expect(state).toMatchObject({
      taskId: 'task-bgm',
      status: 'processing',
      draft: {
        useRandom: false,
        selectedId: 'bgm-1',
        selectedName: '轻快日光',
        volume: 0.8,
        fadeIn: 1.5,
        fadeOut: 2,
      },
    })
  })

  it('invalidates an old mix after the source version changes', () => {
    const state = readMobileBgmState(project(
      { project_video_path: '03/base.mp4', generated_at: 300 },
      {},
      {},
      {
        completed: true,
        status: 'completed',
        source_video_path: '03/base.mp4',
        source_generated_at: 100,
        generated_video_url: '/api/bgm/project-video/p/bgm.mp4',
        project_video_path: '06/bgm.mp4',
        generated_at: 200,
      },
    ))

    expect(state.result.videoUrl).toBe('')
    expect(state.resultStale).toBe(true)
    expect(state.needsNormalization).toBe(true)
  })

  it('builds a completed skip payload using the current upstream source', () => {
    const state = readMobileBgmState(project({
      generated_video_url: '/api/video-generation/project-video/p/base.mp4',
      project_video_path: '03/base.mp4',
      generated_at: 100,
    }))
    const updates = buildMobileBgmUpdates(updateMobileBgmDraft(state, { skip: true }))

    expect(updates).toMatchObject({
      completed: true,
      status: 'completed',
      skip_bgm: true,
      source_video_path: '03/base.mp4',
      source_generated_at: 100,
      generated_video_url: '',
    })
  })

  it('submits real volume and fade values for a manual selection', () => {
    let state = readMobileBgmState(project({
      project_video_path: '03/base.mp4',
      generated_at: 100,
    }))
    state = updateMobileBgmDraft(state, {
      useRandom: false,
      selectedId: music.id,
      selectedName: music.name,
      selectedAudioPath: music.audioUrl,
      volume: 0.7,
      fadeIn: 2.5,
      fadeOut: 4,
    })

    expect(buildMobileBgmTaskRequest('移动 BGM 项目', state, music, 1)).toEqual({
      project_name: '移动 BGM 项目',
      video_path: '03/base.mp4',
      random_bgm: false,
      bgm_library_entry_id: 'bgm-1',
      bgm_volume: 0.7,
      original_volume: 1,
      fade_in: 2.5,
      fade_out: 4,
    })
  })

  it('does not create a random task when the real library is empty', () => {
    const state = readMobileBgmState(project({
      project_video_path: '03/base.mp4',
    }))
    expect(buildMobileBgmTaskRequest('移动 BGM 项目', state, null, 0)).toBeNull()
  })

  it('clears a generated result when a mix setting changes', () => {
    const state = readMobileBgmState(project(
      { project_video_path: '03/base.mp4', generated_at: 100 },
      {},
      {},
      {
        completed: true,
        status: 'completed',
        source_video_path: '03/base.mp4',
        source_generated_at: 100,
        generated_video_url: '/api/bgm/project-video/p/bgm.mp4',
        generated_at: 200,
      },
    ))
    const changed = updateMobileBgmDraft(state, { volume: 0.9 })

    expect(changed.result.videoUrl).toBe('')
    expect(changed.resultStale).toBe(true)
    expect(buildMobileBgmUpdates(changed).status).toBe('stale')
  })

  it('restores only the matching creation recovery pointer', () => {
    const currentProject = project({ project_video_path: '03/base.mp4' })
    const state = readMobileBgmState(currentProject)
    const context = {
      version: MOBILE_RECOVERY_CONTEXT_VERSION,
      user_id: 'user-1',
      feature: 'creation' as const,
      phase: 'processing' as const,
      task_id: 'task-recovery',
      project_name: '移动 BGM 项目',
      step_key: 'step6_bgm',
      updated_at: new Date().toISOString(),
    }

    expect(resolveMobileBgmRecoveryTaskId(currentProject, state, context)).toBe('task-recovery')
    expect(resolveMobileBgmRecoveryTaskId(
      currentProject,
      state,
      { ...context, step_key: 'step5_subtitle' },
    )).toBe('')
  })
})
