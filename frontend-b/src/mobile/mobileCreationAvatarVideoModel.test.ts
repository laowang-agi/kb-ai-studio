import { describe, expect, it } from 'vitest'

import type { DigitalHumanItem } from '../api/digitalHuman'
import type { ProjectState } from '../api/project'
import type { VideoGroupItem } from '../api/videoGroup'
import { MOBILE_RECOVERY_CONTEXT_VERSION } from '../features/tasks/mobileRecoveryContext'
import {
  applyMobileAvatarDraftPatch,
  buildMobileAvatarOnboardingHref,
  buildMobileAvatarGenerateRequest,
  buildMobileAvatarVideoStepPayload,
  getMobileAvatarAudioSource,
  getMobileAvatarAssetAvailabilityLabel,
  isActiveMobileStep3Task,
  reconcileMobileAvatarVideoSource,
  resolveMobileAvatarRecoveryTaskId,
  restoreMobileAvatarVideoState,
} from './mobileCreationAvatarVideoModel'

function project(step2: Record<string, unknown>, step3: Record<string, unknown>): ProjectState {
  return {
    project_name: '移动口播项目',
    user_id: 'user-1',
    created_at: '2026-07-24 10:00:00',
    last_updated: '2026-07-24 10:00:00',
    steps: {
      step1_copywriting: { completed: true },
      step2_tts: { completed: true, ...step2 },
      step3_metahuman: { completed: false, ...step3 },
    },
  }
}

const single = {
  id: 'avatar-1',
  name: '数字人小林',
} as DigitalHumanItem

const group = {
  id: 'group-1',
  name: '三机位演播室',
} as VideoGroupItem

describe('mobile creation avatar video model', () => {
  it('recovers only an active Step3 generation after a missing task id', () => {
    const baseTask = {
      task_id: 'task-new',
      task_type: 'metahuman_generate',
      status: 'running',
      created_at: '2026-08-12T00:00:00Z',
    }
    expect(isActiveMobileStep3Task(baseTask)).toBe(true)
    expect(isActiveMobileStep3Task({ ...baseTask, status: 'failed' })).toBe(false)
    expect(isActiveMobileStep3Task({
      ...baseTask,
      task_type: 'subtitle_render',
      step_key: 'step5_subtitle',
    })).toBe(false)
  })

  it('does not claim a restored avatar is unavailable while its library is loading', () => {
    expect(getMobileAvatarAssetAvailabilityLabel({
      loading: true,
      hasError: false,
    })).toBe('正在同步素材信息')
    expect(getMobileAvatarAssetAvailabilityLabel({
      loading: false,
      hasError: true,
    })).toBe('素材信息加载失败')
    expect(getMobileAvatarAssetAvailabilityLabel({
      loading: false,
      hasError: false,
    })).toBe('素材当前不可用')
  })

  it('preserves the creation editor as the return target when adding an avatar', () => {
    const returnTo = '/creation?project=移动口播项目&step=3&edit=3'
    const href = buildMobileAvatarOnboardingHref('single', returnTo)
    const url = new URL(href, 'https://kb-mobile.invalid')

    expect(url.pathname).toBe('/avatars/new')
    expect(url.searchParams.get('mode')).toBe('single')
    expect(url.searchParams.get('returnTo')).toBe(returnTo)
  })

  it('uses the project audio path for generation and the generated URL for preview', () => {
    const source = getMobileAvatarAudioSource(project({
      project_audio_path: 'media/project/audio.wav',
      generated_audio_url: '/api/tts/audio.wav',
      generated_at: 100,
      generated_duration: 12.5,
      voice_name: '真实音色',
    }, {}))

    expect(source).toEqual({
      available: true,
      backendPath: 'media/project/audio.wav',
      previewPath: '/api/tts/audio.wav',
      generatedAt: 100,
      duration: 12.5,
      voiceName: '真实音色',
    })
  })

  it('does not expose an explicitly stale Step 2 audio result', () => {
    const source = getMobileAvatarAudioSource(project({
      completed: false,
      status: 'stale',
      generated_stale: true,
      project_audio_path: 'media/project/old.wav',
      generated_audio_url: '/api/tts/old.wav',
      generated_at: 100,
    }, {}))

    expect(source).toMatchObject({
      available: false,
      backendPath: '',
      previewPath: '',
    })
  })

  it('restores persisted parameters and a server processing task', () => {
    const restored = restoreMobileAvatarVideoState(project({
      project_audio_path: 'media/audio.wav',
      generated_at: 200,
    }, {
      status: 'processing',
      task_id: 'task-3',
      mode: 'multi',
      video_group_name: '三机位演播室',
      cut_tempo: 'story',
      batch_size: 24,
      paste_method: 'mask',
      source_audio_path: 'media/audio.wav',
      source_generated_at: 200,
    }))

    expect(restored).toMatchObject({
      mode: 'multi',
      selectedGroupName: '三机位演播室',
      cutTempo: 'story',
      batchSize: 24,
      pasteMethod: 'mask',
      taskId: 'task-3',
    })
  })

  it('keeps super-resolution off by default while preserving an explicit saved opt-in', () => {
    expect(restoreMobileAvatarVideoState(project({
      project_audio_path: 'media/audio.wav',
    }, {})).enableGfpgan).toBe(false)

    expect(restoreMobileAvatarVideoState(project({
      project_audio_path: 'media/audio.wav',
    }, {
      enable_gfpgan: true,
    })).enableGfpgan).toBe(true)
  })

  it('drops a processing task when the Step 2 audio version has changed', () => {
    const restored = restoreMobileAvatarVideoState(project({
      project_audio_path: 'media/audio.wav',
      generated_at: 300,
    }, {
      status: 'processing',
      task_id: 'task-old-audio',
      source_audio_path: 'media/audio.wav',
      source_generated_at: 200,
    }))

    expect(restored.taskId).toBe('')
    expect(restored.generatedStale).toBe(true)
    expect(restored.needsNormalization).toBe(true)
  })

  it('invalidates a saved result when Step 2 no longer has usable audio', () => {
    const restored = restoreMobileAvatarVideoState(project({
      completed: false,
      status: 'stale',
      generated_stale: true,
      project_audio_path: 'media/audio.wav',
      generated_at: 300,
    }, {
      completed: true,
      status: 'completed',
      generated_video_url: '/api/video/old.mp4',
      source_audio_path: 'media/audio.wav',
      source_generated_at: 200,
      generated_at: 250,
    }))

    expect(restored.generatedVideoUrl).toBe('')
    expect(restored.generatedStale).toBe(true)
    expect(restored.needsNormalization).toBe(true)
  })

  it('marks an old generated result stale when Step 2 audio changes', () => {
    const restored = restoreMobileAvatarVideoState(project({
      project_audio_path: 'media/new-audio.wav',
      generated_at: 300,
    }, {
      completed: true,
      status: 'completed',
      generated_video_url: '/api/video/old.mp4',
      source_audio_path: 'media/old-audio.wav',
      source_generated_at: 200,
      generated_at: 250,
    }))

    expect(restored.generatedVideoUrl).toBe('')
    expect(restored.generatedStale).toBe(true)
    expect(restored.needsNormalization).toBe(true)
  })

  it('reconciles a new audio version without retaining an outdated result', () => {
    const restored = restoreMobileAvatarVideoState(project({
      project_audio_path: 'media/audio.wav',
      generated_at: 100,
    }, {
      completed: true,
      status: 'completed',
      generated_video_url: '/api/video/result.mp4',
      source_audio_path: 'media/audio.wav',
      source_generated_at: 100,
      generated_at: 150,
    }))
    const reconciled = reconcileMobileAvatarVideoSource(restored, {
      available: true,
      backendPath: 'media/audio.wav',
      previewPath: '/api/audio/new.wav',
      generatedAt: 200,
      duration: 10,
      voiceName: '',
    })

    expect(reconciled.generatedVideoUrl).toBe('')
    expect(reconciled.generatedStale).toBe(true)
  })

  it('builds mode-specific real generation requests', () => {
    const singleState = restoreMobileAvatarVideoState(project({ project_audio_path: 'audio.wav' }, {
      mode: 'single',
      digital_human_id: single.id,
    }))
    expect(buildMobileAvatarGenerateRequest('移动口播项目', singleState, single, null)).toMatchObject({
      mode: 'single',
      digital_human_id: 'avatar-1',
      video_group_name: undefined,
    })

    const multiState = {
      ...singleState,
      mode: 'multi' as const,
      selectedGroupName: group.name,
    }
    expect(buildMobileAvatarGenerateRequest('移动口播项目', multiState, null, group)).toMatchObject({
      mode: 'multi',
      digital_human_id: undefined,
      video_group_name: '三机位演播室',
    })
  })

  it('persists only a valid non-stale generated result', () => {
    const restored = restoreMobileAvatarVideoState(project({ project_audio_path: 'audio.wav' }, {
      mode: 'single',
      digital_human_id: single.id,
      digital_human_name: single.name,
    }))
    const processing = buildMobileAvatarVideoStepPayload({
      ...restored,
      taskId: 'task-3',
      generatedVideoUrl: '/api/video/old.mp4',
      generatedStale: true,
    })

    expect(processing).toMatchObject({
      completed: false,
      status: 'processing',
      task_id: 'task-3',
      generated_video_url: '',
    })
  })

  it('marks an existing result stale when a visible generation control changes', () => {
    const restored = restoreMobileAvatarVideoState(project({ project_audio_path: 'audio.wav' }, {
      completed: true,
      status: 'completed',
      digital_human_id: single.id,
      digital_human_name: single.name,
      generated_video_url: '/api/video/result.mp4',
    }))

    expect(applyMobileAvatarDraftPatch(restored, { enableGfpgan: !restored.enableGfpgan })).toMatchObject({
      generatedVideoUrl: '/api/video/result.mp4',
      generatedStale: true,
    })
    expect(applyMobileAvatarDraftPatch(restored, { enableGfpgan: restored.enableGfpgan }).generatedStale).toBe(false)
  })

  it('restores only the matching creation recovery pointer', () => {
    const state = restoreMobileAvatarVideoState(project({ project_audio_path: 'audio.wav' }, {}))
    const context = {
      version: MOBILE_RECOVERY_CONTEXT_VERSION,
      user_id: 'user-1',
      feature: 'creation' as const,
      phase: 'processing' as const,
      task_id: 'task-recovery',
      project_name: '移动口播项目',
      step_key: 'step3_metahuman',
      updated_at: new Date().toISOString(),
    }

    expect(resolveMobileAvatarRecoveryTaskId(project({ project_audio_path: 'audio.wav' }, {}), state, context)).toBe('task-recovery')
    expect(resolveMobileAvatarRecoveryTaskId(
      project({ project_audio_path: 'audio.wav' }, {}),
      state,
      { ...context, project_name: '另一个项目' },
    )).toBe('')
    expect(resolveMobileAvatarRecoveryTaskId(
      project({ project_audio_path: 'audio.wav' }, {}),
      { ...state, generatedStale: true, needsNormalization: true },
      context,
    )).toBe('')
    expect(resolveMobileAvatarRecoveryTaskId(
      project({}, {}),
      restoreMobileAvatarVideoState(project({}, {})),
      context,
    )).toBe('')
  })
})
