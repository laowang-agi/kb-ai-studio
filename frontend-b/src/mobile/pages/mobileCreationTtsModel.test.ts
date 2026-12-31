import { describe, expect, it } from 'vitest'

import type { ProjectState } from '../../api/project'
import type { VoiceLibraryItem } from '../../api/voiceLibrary'
import {
  buildMobileTtsSignature,
  buildMobileTtsStepUpdates,
  createMobileTtsDraft,
  formatMobileTtsDuration,
  isLikelyNonChineseText,
  normalizeMobileTtsVolume,
  parseTtsDurationSeconds,
  readMobileTtsSourceText,
  resolveMobileTtsGenerationDraft,
  validateMobileTtsDraft,
} from './mobileCreationTtsModel'

function project(steps: ProjectState['steps']): ProjectState {
  return {
    project_name: '口播项目',
    user_id: 'user-1',
    created_at: '2026-07-24T00:00:00Z',
    last_updated: '2026-07-24T00:00:00Z',
    steps,
  }
}

function voice(overrides: Partial<VoiceLibraryItem> = {}): VoiceLibraryItem {
  return {
    id: 'voice-1',
    name: '清晰女声',
    referenceText: '这是一段参考文案',
    audioUrl: '/voice.wav',
    sourceAudioFilename: 'voice.wav',
    supportedEngines: ['indextts2', 'cosyvoice3'],
    purificationEnabled: true,
    recognitionEnabled: true,
    createdAt: '',
    updatedAt: '',
    ...overrides,
  }
}

describe('mobileCreationTtsModel', () => {
  it('reads the final step-one copy before fallback fields', () => {
    const value = readMobileTtsSourceText(project({
      step1_copywriting: {
        completed: true,
        final_copy_text: '最终文案',
        rewrite_text: '改写文案',
        original_text: '原文',
      },
    }))
    expect(value).toBe('最终文案')
  })

  it('clears stale audio and task recovery when the final copy changed', () => {
    const draft = createMobileTtsDraft(project({
      step1_copywriting: { completed: true, final_copy_text: '新的最终文案' },
      step2_tts: {
        completed: false,
        status: 'processing',
        source_text: '旧的文案',
        task_id: 'task-old',
        generated_audio_url: '/old.wav',
      },
    }))
    expect(draft.sourceText).toBe('新的最终文案')
    expect(draft.taskId).toBe('')
    expect(draft.generatedAudioUrl).toBe('')
  })

  it('recovers a persisted processing task and auto-selects multilingual TTS for new English copy', () => {
    const recovered = createMobileTtsDraft(project({
      step1_copywriting: { completed: true, final_copy_text: '中文口播文案' },
      step2_tts: {
        completed: false,
        status: 'running',
        source_text: '中文口播文案',
        task_id: 'task-2',
      },
    }))
    expect(recovered.taskId).toBe('task-2')

    const multilingual = createMobileTtsDraft(project({
      step1_copywriting: {
        completed: true,
        final_copy_text: 'This is a complete English narration script.',
      },
    }))
    expect(multilingual.engine).toBe('cosyvoice3')
    expect(isLikelyNonChineseText(multilingual.sourceText)).toBe(true)
  })

  it('sanitizes a persisted worker error before restoring the TTS editor', () => {
    const draft = createMobileTtsDraft(project({
      step1_copywriting: { completed: true, final_copy_text: '中文口播文案' },
      step2_tts: {
        completed: false,
        status: 'error',
        source_text: '中文口播文案',
        error_message: 'CUDA out of memory at /app/models/private-checkpoint.bin',
      },
    }))

    expect(draft.errorMessage).toContain('系统已自动回收资源')
    expect(draft.errorMessage).not.toContain('CUDA')
    expect(draft.errorMessage).not.toContain('/app/models')
  })

  it('defaults new projects to plan two and preserves an explicit saved plan one choice', () => {
    const fresh = createMobileTtsDraft(project({
      step1_copywriting: { completed: true, final_copy_text: '新的中文口播文案' },
    }))
    expect(fresh.engine).toBe('cosyvoice3')

    const persistedPlanOne = createMobileTtsDraft(project({
      step1_copywriting: { completed: true, final_copy_text: '已有中文口播文案' },
      step2_tts: {
        completed: false,
        engine: 'indextts2',
        source_text: '已有中文口播文案',
      },
    }))
    expect(persistedPlanOne.engine).toBe('indextts2')
  })

  it('normalizes legacy percentage volume and formats durations', () => {
    expect(normalizeMobileTtsVolume(100)).toBe(1)
    expect(normalizeMobileTtsVolume(0)).toBe(0)
    expect(parseTtsDurationSeconds('01:02')).toBe(62)
    expect(formatMobileTtsDuration(62)).toBe('1:02')
  })

  it('marks an existing result stale after a generation-affecting change', () => {
    const draft = createMobileTtsDraft(project({
      step1_copywriting: { completed: true, final_copy_text: '口播文案' },
      step2_tts: {
        completed: true,
        status: 'completed',
        source_text: '口播文案',
        engine: 'indextts2',
        voice_id: 'voice-1',
        generated_audio_url: '/result.wav',
      },
    }))
    draft.generatedSignature = buildMobileTtsSignature(draft)
    draft.speakingSpeed = 1.2
    const updates = buildMobileTtsStepUpdates(draft)
    expect(updates.completed).toBe(false)
    expect(updates.status).toBe('stale')
    expect(updates.generated_stale).toBe(true)
  })

  it('uses the selected voice reference text in the plan-two generation signature', () => {
    const draft = createMobileTtsDraft(project({
      step1_copywriting: { completed: true, final_copy_text: '口播文案' },
      step2_tts: {
        completed: false,
        engine: 'cosyvoice3',
        voice_id: 'voice-1',
        prompt_text: '',
      },
    }))
    const resolved = resolveMobileTtsGenerationDraft(draft, [voice()])
    expect(resolved.promptText).toBe('这是一段参考文案')
    expect(buildMobileTtsSignature(resolved)).toContain('这是一段参考文案')
  })

  it('trusts a completed server result when an older client stored an incomplete signature', () => {
    const draft = createMobileTtsDraft(project({
      step1_copywriting: { completed: true, final_copy_text: '口播文案' },
      step2_tts: {
        completed: true,
        status: 'completed',
        generated_stale: false,
        source_text: '口播文案',
        engine: 'cosyvoice3',
        voice_id: 'voice-1',
        prompt_text: '服务端实际采用的参考文案',
        generated_audio_url: '/result.wav',
        generated_signature: '{"promptText":""}',
      },
    }))
    expect(buildMobileTtsStepUpdates(draft)).toMatchObject({
      completed: true,
      status: 'completed',
      generated_stale: false,
    })
  })

  it('validates the selected voice and emotion reference against real libraries', () => {
    const draft = createMobileTtsDraft(project({
      step1_copywriting: { completed: true, final_copy_text: '口播文案' },
      step2_tts: {
        completed: false,
        engine: 'indextts2',
        voice_id: 'voice-1',
        emotion_control_mode: 'emotion_audio',
      },
    }))
    expect(validateMobileTtsDraft(draft, [voice()], [])?.code).toBe(
      'emotion_reference_required',
    )

    draft.emotionReferenceId = 'emotion-1'
    expect(validateMobileTtsDraft(draft, [voice()], [])?.code).toBe(
      'emotion_reference_unavailable',
    )
    expect(validateMobileTtsDraft(draft, [voice()], [{
      id: 'emotion-1',
      name: '温柔',
      description: '',
      audioUrl: '/emotion.wav',
      sourceAudioFilename: 'emotion.wav',
      purificationEnabled: true,
      createdAt: '',
      updatedAt: '',
    }])).toBeNull()
  })
})
