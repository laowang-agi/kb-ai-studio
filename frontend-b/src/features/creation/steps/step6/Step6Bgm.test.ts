import { describe, expect, it } from 'vitest';
import { resolveBgmDraftSelection } from './step6BgmDraft';

describe('Step6 BGM draft restoration', () => {
  it('keeps a manually selected BGM before any video has been generated', () => {
    expect(resolveBgmDraftSelection({
      use_random_bgm: false,
      bgm_library_entry_id: 'bgm-001',
      bgm_name: '轻快节奏',
      bgm_audio_path: '/users/u1/bgm/001.mp3',
      generated_video_url: '',
    })).toEqual({
      useRandom: false,
      entryId: 'bgm-001',
      name: '轻快节奏',
      audioPath: '/users/u1/bgm/001.mp3',
    });
  });
});
