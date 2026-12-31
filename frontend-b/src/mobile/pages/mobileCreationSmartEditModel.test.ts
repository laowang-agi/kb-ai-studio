import { describe, expect, it } from 'vitest'

import type { ProjectState } from '../../api/project'
import {
  buildMobileManualTimelineSignature,
  buildMobileSmartEditTaskRequest,
  buildMobileSmartEditUpdates,
  changeMobileSmartEditLibrary,
  classifySmartEditTaskStatus,
  configuredManualSegmentCount,
  invalidateMobileSmartEditResult,
  mergeMobileManualSegments,
  parseMobileManualSegments,
  readMobileSmartEditState,
  referencesMatch,
  serializeMobileManualSegments,
  updateMobileManualSegment,
  validateMobileSmartEditGeneration,
} from './mobileCreationSmartEditModel'

function project(
  steps: ProjectState['steps'],
): ProjectState {
  return {
    project_name: '口播项目',
    created_at: '2026-07-24T00:00:00Z',
    last_updated: '2026-07-24T01:00:00Z',
    steps,
  }
}

function readyProject(step4: Record<string, unknown> = {}): ProjectState {
  return project({
    step1_copywriting: {
      completed: true,
      final_copy_text: '大家好，今天聊夏季护肤。',
    },
    step2_tts: {
      completed: true,
      source_text: '大家好今天聊夏季护肤',
    },
    step3_metahuman: {
      completed: true,
      generated_video_url: '/api/video-generation/project-video/demo/source.mp4',
      project_video_path: 'D:/projects/demo/03_metahuman/source.mp4',
      generated_duration: 18.6,
      generated_at: 1000,
    },
    step4_smart_edit: {
      completed: false,
      source_video_path: 'D:/projects/demo/03_metahuman/source.mp4',
      source_generated_at: 1000,
      ...step4,
    },
  })
}

describe('mobile creation smart edit model', () => {
  it('reads the real Step 3 source and canonical Step 4 defaults', () => {
    const state = readMobileSmartEditState(readyProject())

    expect(state.source).toMatchObject({
      hasVideo: true,
      copyMatches: true,
      sourcePath: 'D:/projects/demo/03_metahuman/source.mp4',
      duration: 18.6,
      generatedAt: 1000,
    })
    expect(state.draft).toMatchObject({
      skip: false,
      enableSilenceTrim: true,
      silenceThreshold: -40,
      minSilenceDuration: 0.5,
      keepSilence: 0.3,
      enablePip: true,
      pipMode: 'auto',
      deepMatch: false,
    })
  })

  it('restores a processing task and a valid persisted manual timeline', () => {
    const signature = buildMobileManualTimelineSignature({
      projectName: '口播项目',
      referenceText: '大家好，今天聊夏季护肤。',
      sourceVideoRaw: '/api/video-generation/project-video/demo/source.mp4',
      sourceProjectVideoPath: 'D:/projects/demo/03_metahuman/source.mp4',
      enableSilenceTrim: true,
      silenceThreshold: -40,
      minSilenceDuration: 0.5,
      keepSilence: 0.3,
    })
    const state = readMobileSmartEditState(readyProject({
      status: 'processing',
      task_id: 'task-smart-edit',
      enable_pip: true,
      pip_mode: 'manual',
      manual_timeline_signature: signature,
      manual_timeline_source: 'asr',
      manual_timeline_segments: [{
        segment_id: 'seg_1',
        text: '第一句',
        start: 0,
        end: 2.2,
        material_id: 'material-1',
        material_source: 'library',
        pip_position: 'center',
      }],
    }))

    expect(state.taskId).toBe('task-smart-edit')
    expect(state.status).toBe('processing')
    expect(state.draft.manualSegments).toHaveLength(1)
    expect(state.draft.manualSegments[0]).toMatchObject({
      id: 'seg_1',
      materialId: 'material-1',
      position: 'center',
    })
  })

  it('restores only an actively processing manual-timeline task', () => {
    const signature = buildMobileManualTimelineSignature({
      projectName: '口播项目',
      referenceText: '大家好，今天聊夏季护肤。',
      sourceVideoRaw: '/api/video-generation/project-video/demo/source.mp4',
      sourceProjectVideoPath: 'D:/projects/demo/03_metahuman/source.mp4',
      enableSilenceTrim: true,
      silenceThreshold: -40,
      minSilenceDuration: 0.5,
      keepSilence: 0.3,
    })
    const processing = readMobileSmartEditState(readyProject({
      manual_timeline_task_id: 'timeline-task-1',
      manual_timeline_source: 'processing',
      manual_timeline_signature: signature,
    }))

    expect(processing.draft.manualTimelineTaskId).toBe('timeline-task-1')
    expect(processing.draft.manualTimelineSource).toBe('processing')

    const completed = readMobileSmartEditState(readyProject({
      manual_timeline_task_id: 'stale-completed-task',
      manual_timeline_source: 'asr',
      manual_timeline_signature: signature,
    }))
    expect(completed.draft.manualTimelineTaskId).toBe('')
    expect(completed.draft.manualTimelineSource).toBe('asr')
  })

  it('does not resume a failed manual-timeline task and preserves its error', () => {
    const signature = buildMobileManualTimelineSignature({
      projectName: '口播项目',
      referenceText: '大家好，今天聊夏季护肤。',
      sourceVideoRaw: '/api/video-generation/project-video/demo/source.mp4',
      sourceProjectVideoPath: 'D:/projects/demo/03_metahuman/source.mp4',
      enableSilenceTrim: true,
      silenceThreshold: -40,
      minSilenceDuration: 0.5,
      keepSilence: 0.3,
    })
    const failed = readMobileSmartEditState(readyProject({
      manual_timeline_task_id: 'failed-timeline-task',
      manual_timeline_source: 'error',
      manual_timeline_error: '语音识别失败，请重试',
      manual_timeline_signature: signature,
      error_message: '上一次智能剪辑失败',
    }))

    expect(failed.draft.manualTimelineTaskId).toBe('')
    expect(failed.draft.manualTimelineSource).toBe('error')
    expect(failed.errorMessage).toBe('语音识别失败，请重试')
  })

  it('invalidates an old result when Step 3 source changes', () => {
    const state = readMobileSmartEditState(readyProject({
      completed: true,
      status: 'completed',
      skip_smart_edit: true,
      source_video_path: 'D:/projects/demo/03_metahuman/old.mp4',
      source_generated_at: 500,
      generated_video_url: '/api/video-editing/project-video/demo/old.mp4',
      project_video_path: 'D:/projects/demo/04_smart_edit/old.mp4',
      generated_at: 700,
      task_id: 'old-task',
    }))

    expect(state.source.changedSinceResult).toBe(true)
    expect(state.draft.skip).toBe(false)
    expect(state.taskId).toBe('')
    expect(state.result.videoRaw).toBe('')
    expect(state.status).toBe('idle')
  })

  it('drops a processing task when its Step 3 source is removed', () => {
    const state = readMobileSmartEditState(project({
      step1_copywriting: {
        completed: true,
        final_copy_text: '大家好，今天聊夏季护肤。',
      },
      step2_tts: {
        completed: true,
        source_text: '大家好今天聊夏季护肤',
      },
      step3_metahuman: {
        completed: false,
        status: 'stale',
      },
      step4_smart_edit: {
        completed: false,
        status: 'processing',
        task_id: 'task-old-source',
        source_video_path: 'D:/projects/demo/03_metahuman/old.mp4',
        source_generated_at: 1000,
      },
    }))

    expect(state.source.hasVideo).toBe(false)
    expect(state.source.changedSinceResult).toBe(true)
    expect(state.taskId).toBe('')
    expect(state.status).toBe('idle')
  })

  it('does not expose Step 3 output driven by stale or regenerated TTS audio', () => {
    const staleTtsProject = readyProject()
    staleTtsProject.steps.step2_tts = {
      completed: false,
      status: 'stale',
      generated_stale: true,
      source_text: '大家好今天聊夏季护肤',
      project_audio_path: 'D:/projects/demo/02_tts/audio.wav',
      generated_at: 2000,
    }
    staleTtsProject.steps.step3_metahuman = {
      ...staleTtsProject.steps.step3_metahuman,
      source_audio_path: 'D:/projects/demo/02_tts/audio.wav',
      source_generated_at: 1000,
      generated_at: 1500,
    }

    const staleState = readMobileSmartEditState(staleTtsProject)
    expect(staleState.source.hasVideo).toBe(false)

    staleTtsProject.steps.step2_tts = {
      ...staleTtsProject.steps.step2_tts,
      completed: true,
      status: 'completed',
      generated_stale: false,
    }
    const regeneratedState = readMobileSmartEditState(staleTtsProject)
    expect(regeneratedState.source.hasVideo).toBe(false)
  })

  it('normalizes punctuation when checking final-copy and TTS source consistency', () => {
    expect(referencesMatch('大家好，今天聊护肤！', '大家好 今天聊护肤')).toBe(true)
    expect(referencesMatch('第一版文案', '第二版文案')).toBe(false)
    expect(referencesMatch('', '第二版文案')).toBe(true)
  })

  it('builds a completed skip payload using the Step 3 source', () => {
    const state = readMobileSmartEditState(readyProject())
    state.draft.skip = true
    const updates = buildMobileSmartEditUpdates(state)

    expect(updates).toMatchObject({
      completed: true,
      status: 'completed',
      skip_smart_edit: true,
      enable_silence_trim: false,
      enable_pip: false,
      generated_video_url: '/api/video-generation/project-video/demo/source.mp4',
      project_video_path: 'D:/projects/demo/03_metahuman/source.mp4',
      generated_duration: 18.6,
      generated_at: 1000,
    })
  })

  it('does not expose the Step 3 passthrough as a generated result after restoring skip', () => {
    const state = readMobileSmartEditState(readyProject({
      completed: true,
      status: 'completed',
      skip_smart_edit: true,
      generated_video_url: '/api/video-generation/project-video/demo/source.mp4',
      project_video_path: 'D:/projects/demo/03_metahuman/source.mp4',
      generated_duration: 18.6,
      generated_at: 1000,
    }))

    expect(state.draft.skip).toBe(true)
    expect(state.status).toBe('success')
    expect(state.result.videoRaw).toBe('')
    expect(state.result.projectVideoPath).toBe('')

    state.draft.skip = false
    expect(buildMobileSmartEditUpdates(state)).toMatchObject({
      completed: false,
      generated_video_url: '',
      project_video_path: '',
    })
  })

  it('clears an old generated result before saving changed edit settings', () => {
    const state = readMobileSmartEditState(readyProject({
      completed: true,
      status: 'completed',
      generated_video_url: '/api/video-editing/project-video/demo/result.mp4',
      project_video_path: 'D:/projects/demo/04_smart_edit/result.mp4',
      generated_duration: 16.5,
      generated_at: 1200,
      enable_pip: true,
      library_name: '旧素材库',
    }))
    state.draft.libraryName = '新素材库'

    const updates = buildMobileSmartEditUpdates(invalidateMobileSmartEditResult(state))

    expect(updates).toMatchObject({
      completed: false,
      status: 'draft',
      library_name: '新素材库',
      generated_video_url: '',
      project_video_path: '',
      generated_at: null,
    })
  })

  it('builds an automatic smart-edit request with its material library', () => {
    const automatic = readMobileSmartEditState(readyProject({
      enable_pip: true,
      library_name: '护肤素材',
      pip_mode: 'auto',
      deep_match: true,
    }))
    expect(buildMobileSmartEditTaskRequest('口播项目', automatic)).toMatchObject({
      project_name: '口播项目',
      source_video_path: 'D:/projects/demo/03_metahuman/source.mp4',
      enable_pip: true,
      library_name: '护肤素材',
      platform: 'deepseek',
      pip_mode: 'auto',
      deep_match: true,
    })
    expect(buildMobileSmartEditTaskRequest('口播项目', automatic).manual_matches)
      .toBeUndefined()
  })

  it('keeps the material library in a manual smart-edit request', () => {
    const manualState = readMobileSmartEditState(readyProject({
      enable_pip: true,
      library_name: '护肤素材',
      pip_mode: 'manual',
    }))
    manualState.draft.manualSegments = parseMobileManualSegments([{
      segment_id: 'seg_1',
      text: '第一句',
      start: 0,
      end: 2,
      material_id: 'material-1',
      material_source: 'library',
      pip_position: 'bottom',
    }])
    const manual = buildMobileSmartEditTaskRequest('口播项目', manualState)
    expect(manual.library_name).toBe('护肤素材')
    expect(manual.deep_match).toBe(false)
    expect(manual.manual_matches).toEqual([
      expect.objectContaining({
        segment_id: 'seg_1',
        material_id: 'material-1',
        material_source: 'library',
        pip_position: 'bottom',
      }),
    ])
  })

  it('builds a manual request for a project material using its explicit path', () => {
    const manualState = readMobileSmartEditState(readyProject({
      enable_pip: true,
      pip_mode: 'manual',
    }))
    manualState.draft.manualSegments = parseMobileManualSegments([{
      segment_id: 'seg_1',
      text: '第一句',
      start: 0,
      end: 2,
      material_id: 'project-material-1',
      material_source: 'project',
      material_path: 'manual/material.mp4',
      pip_position: 'center',
    }])

    expect(buildMobileSmartEditTaskRequest('口播项目', manualState))
      .toMatchObject({
        enable_pip: true,
        library_name: undefined,
        pip_mode: 'manual',
        manual_matches: [
          expect.objectContaining({
            material_id: 'project-material-1',
            material_path: 'manual/material.mp4',
            material_source: 'project',
          }),
        ],
      })
  })

  it('omits all picture-in-picture inputs when picture-in-picture is disabled', () => {
    const state = readMobileSmartEditState(readyProject({
      enable_pip: true,
      library_name: '护肤素材',
      pip_mode: 'manual',
      deep_match: true,
    }))
    state.draft.enablePip = false
    state.draft.manualSegments = parseMobileManualSegments([{
      segment_id: 'seg_1',
      text: '第一句',
      start: 0,
      end: 2,
      material_id: 'material-1',
      material_source: 'library',
    }])

    expect(buildMobileSmartEditTaskRequest('口播项目', state))
      .toMatchObject({
        enable_pip: false,
        library_name: undefined,
        deep_match: false,
        manual_matches: undefined,
      })
  })

  it('returns actionable generation blockers without inventing backend capability', () => {
    const state = readMobileSmartEditState(readyProject())
    expect(validateMobileSmartEditGeneration(state))
      .toBe('开启自动画中画时，请先选择素材库')
    state.draft.enablePip = false
    expect(validateMobileSmartEditGeneration(state)).toBeNull()
    state.draft.skip = true
    expect(validateMobileSmartEditGeneration(state))
      .toBe('当前已开启跳过智能剪辑')
  })

  it('blocks manual materials that the backend cannot resolve', () => {
    const state = readMobileSmartEditState(readyProject({
      enable_pip: true,
      pip_mode: 'manual',
    }))
    state.draft.manualSegments = parseMobileManualSegments([{
      segment_id: 'seg_1',
      text: '第一句',
      start: 0,
      end: 2,
      material_id: 'library-material-1',
      material_source: 'library',
    }])

    expect(validateMobileSmartEditGeneration(state))
      .toBe('所选素材库不可用，请重新选择画中画素材')

    state.draft.libraryName = '护肤素材'
    expect(validateMobileSmartEditGeneration(state)).toBeNull()

    state.draft.manualSegments = parseMobileManualSegments([{
      segment_id: 'seg_1',
      text: '第一句',
      start: 0,
      end: 2,
      material_id: 'project-material-1',
      material_source: 'project',
    }])
    expect(validateMobileSmartEditGeneration(state))
      .toBe('所选项目素材不可用，请重新上传画中画素材')

    state.draft.manualSegments[0].materialPath = 'manual/material.mp4'
    expect(validateMobileSmartEditGeneration(state)).toBeNull()
  })

  it('round-trips manual segments and preserves the backend center position', () => {
    const segments = parseMobileManualSegments([{
      segment_id: 'seg_1',
      legacy_segment_id: 'legacy-1',
      segment_hash: 'hash-1',
      text: '第一句',
      start: 0,
      end: 2.5,
      gap_after: 0.3,
      material_id: '',
      pip_position: 'center',
    }])
    const updated = updateMobileManualSegment(segments, 'seg_1', {
      materialId: 'material-1',
      materialSource: 'library',
    })

    expect(configuredManualSegmentCount(updated)).toBe(1)
    expect(serializeMobileManualSegments(updated)).toEqual([{
      segment_id: 'seg_1',
      legacy_segment_id: 'legacy-1',
      segment_hash: 'hash-1',
      text: '第一句',
      start: 0,
      end: 2.5,
      gap_after: 0.3,
      material_id: 'material-1',
      material_path: '',
      material_source: 'library',
      pip_position: 'center',
    }])
  })

  it('clears only library-backed matches when the material library changes', () => {
    const state = readMobileSmartEditState(readyProject())
    state.draft.libraryName = '旧素材库'
    state.draft.manualSegments = parseMobileManualSegments([
      {
        segment_id: 'library-segment',
        text: '素材库片段',
        start: 0,
        end: 2,
        material_id: 'library-material',
        material_source: 'library',
      },
      {
        segment_id: 'project-segment',
        text: '项目上传片段',
        start: 2,
        end: 4,
        material_id: 'project-material',
        material_path: 'manual/project-material.mp4',
        material_source: 'project',
      },
    ])

    const selection = changeMobileSmartEditLibrary(state.draft, '新素材库')

    expect(selection.clearedLibraryMatches).toBe(1)
    expect(selection.draft.libraryName).toBe('新素材库')
    expect(selection.draft.manualSegments[0]).toMatchObject({
      materialId: '',
      materialPath: '',
      materialSource: '',
    })
    expect(selection.draft.manualSegments[1]).toMatchObject({
      materialId: 'project-material',
      materialPath: 'manual/project-material.mp4',
      materialSource: 'project',
    })
  })

  it('retains mobile material choices when a refreshed timeline keeps the same sentence', () => {
    const existing = parseMobileManualSegments([{
      segment_id: 'old-segment-id',
      text: 'same sentence',
      start: 1,
      end: 3,
      material_id: 'project-material-1',
      material_path: 'manual/project-material.mp4',
      material_source: 'project',
      pip_position: 'bottom',
    }])
    const incoming = parseMobileManualSegments([{
      segment_id: 'new-segment-id',
      text: 'same sentence',
      start: 1.05,
      end: 3.04,
      pip_position: 'center',
    }])

    expect(mergeMobileManualSegments(incoming, existing)).toEqual([
      expect.objectContaining({
        id: 'new-segment-id',
        materialId: 'project-material-1',
        materialPath: 'manual/project-material.mp4',
        materialSource: 'project',
        position: 'bottom',
      }),
    ])
  })

  it('classifies shared task states for polling recovery', () => {
    expect(classifySmartEditTaskStatus('pending')).toBe('processing')
    expect(classifySmartEditTaskStatus('running')).toBe('processing')
    expect(classifySmartEditTaskStatus('completed')).toBe('completed')
    expect(classifySmartEditTaskStatus('failed')).toBe('failed')
    expect(classifySmartEditTaskStatus('mystery')).toBe('unknown')
  })
})
