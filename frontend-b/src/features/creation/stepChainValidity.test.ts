import { describe, expect, it } from 'vitest';
import type { ProjectState } from '../../api/project';
import {
  computeEffectiveCompletedSteps,
  isStep2TtsUsable,
  isStep3MetahumanUsable,
} from './stepChainValidity';

function buildCompletedProject(): ProjectState {
  return {
    project_name: '测试项目',
    created_at: '2026-12-06T00:00:00Z',
    last_updated: '2026-12-06T00:00:00Z',
    steps: {
      step1_copywriting: {
        completed: true,
        final_copy_text: '第一版口播文案。',
      },
      step2_tts: {
        completed: true,
        status: 'completed',
        source_text: '第一版口播文案。',
        project_audio_path: '02_tts_audio/tts_audio.wav',
        generated_audio_url: '/api/tts/audio/1.wav',
        generated_at: 1000,
      },
      step3_metahuman: {
        completed: true,
        status: 'completed',
        source_audio_path: '02_tts_audio/tts_audio.wav',
        source_generated_at: 1000,
        project_video_path: '03_metahuman_video/metahuman_video.mp4',
        generated_video_url: '/api/video/3.mp4',
        generated_at: 2000,
      },
      step4_smart_edit: {
        completed: true,
        skip_smart_edit: true,
      },
      step5_subtitle: {
        completed: true,
        status: 'completed',
        source_video_path: '03_metahuman_video/metahuman_video.mp4',
        source_generated_at: 2000,
        project_video_path: '05_subtitled_video/subtitled_video.mp4',
        generated_video_url: '/api/subtitle/5.mp4',
        generated_at: 3000,
      },
      step6_bgm: {
        completed: true,
        status: 'completed',
        source_video_path: '05_subtitled_video/subtitled_video.mp4',
        source_generated_at: 3000,
        project_video_path: '06_bgm_video/bgm_video.mp4',
        generated_video_url: '/api/bgm/6.mp4',
        generated_at: 4000,
      },
      step7_cover: {
        completed: true,
        status: 'completed',
        cover_enabled: true,
        source_video_path: '06_bgm_video/bgm_video.mp4',
        source_generated_at: 4000,
        project_video_path: '07_cover/cover_video.mp4',
        generated_video_url: '/api/cover/7.mp4',
        generated_at: 5000,
      },
      step8_publish: {
        completed: true,
        skip_publish: true,
      },
    },
  };
}

describe('stepChainValidity', () => {
  it('keeps all 8 steps green when upstream versions match end-to-end', () => {
    const project = buildCompletedProject();
    expect(computeEffectiveCompletedSteps(project)).toEqual([
      true, true, true, true, true, true, true, true,
    ]);
    expect(isStep2TtsUsable(project.steps)).toBe(true);
    expect(isStep3MetahumanUsable(project.steps)).toBe(true);
  });

  it('clears downstream green checks when Step 1 copy is rewritten', () => {
    const project = buildCompletedProject();
    expect(computeEffectiveCompletedSteps(project, '推翻重写的第二版文案！')).toEqual([
      true, false, false, false, false, false, false, true,
    ]);

    project.steps.step1_copywriting.final_copy_text = '推翻重写的第二版文案！';
    expect(isStep2TtsUsable(project.steps)).toBe(false);
    expect(isStep3MetahumanUsable(project.steps)).toBe(false);
  });

  it('invalidates Step 3..7 when Step 2 TTS is re-synthesized without re-running Step 3', () => {
    const project = buildCompletedProject();
    project.steps.step1_copywriting.final_copy_text = '第二版文案';
    project.steps.step2_tts.source_text = '第二版文案';
    project.steps.step2_tts.generated_at = 9000;

    expect(isStep2TtsUsable(project.steps)).toBe(true);
    expect(isStep3MetahumanUsable(project.steps)).toBe(false);
    expect(computeEffectiveCompletedSteps(project)).toEqual([
      true, true, false, false, false, false, false, true,
    ]);
  });

  it('invalidates Step 6 and Step 7 when Step 5 subtitle video is re-rendered', () => {
    const project = buildCompletedProject();
    project.steps.step5_subtitle.generated_at = 6500;

    expect(computeEffectiveCompletedSteps(project)).toEqual([
      true, true, true, true, true, false, false, true,
    ]);
  });
});
