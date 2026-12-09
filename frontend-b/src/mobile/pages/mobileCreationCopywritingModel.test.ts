import { describe, expect, it } from 'vitest'

import {
  appendMobileTopic,
  buildMobileCopywritingUpdates,
  classifyMobileCopywritingUpload,
  isMobileCopywritingDirty,
  normalizeMobileTopics,
  readMobileCopywritingDraft,
  readPersistedMobileCopyTask,
  useCustomCopyAsFinal,
  type MobileCopywritingDraft,
} from './mobileCreationCopywritingModel'

function draft(
  patch: Partial<MobileCopywritingDraft> = {},
): MobileCopywritingDraft {
  return {
    method: 'custom',
    customText: '原稿',
    finalText: '最终稿',
    finalSource: 'custom_rewrite',
    title: '标题',
    topics: ['知识'],
    titleSourceText: '最终稿',
    ...patch,
  }
}

describe('mobile creation copywriting model', () => {
  it('routes phone recordings through audio extraction and keeps videos as video', () => {
    expect(classifyMobileCopywritingUpload({ name: 'phone.amr', type: 'audio/amr', size: 1024 })).toBe('audio')
    expect(classifyMobileCopywritingUpload({ name: 'phone.3gp', type: 'video/3gpp', size: 1024 })).toBe('audio')
    expect(classifyMobileCopywritingUpload({ name: 'clip.mp4', type: 'video/mp4', size: 1024 })).toBe('video')
    expect(classifyMobileCopywritingUpload({ name: 'notes.txt', type: 'text/plain', size: 1024 })).toBeNull()
  })

  it('reads the persisted custom copy, final copy, title and topics', () => {
    expect(readMobileCopywritingDraft({
      completed: true,
      method: 'custom',
      custom_text: '我的原稿',
      custom_rewrite_text: '我的最终稿',
      final_copy_source: 'custom_rewrite',
      final_copy_text: '我的最终稿',
      generated_title: '夏季护肤',
      generated_topics: ['#护肤', ' 护肤 ', '', '#夏季'],
      title_source_text: '我的最终稿',
    })).toEqual({
      method: 'custom',
      customText: '我的原稿',
      finalText: '我的最终稿',
      finalSource: 'custom_rewrite',
      title: '夏季护肤',
      topics: ['护肤', '夏季'],
      titleSourceText: '我的最终稿',
    })
  })

  it('falls back to the selected source inside real mode_drafts data', () => {
    const result = readMobileCopywritingDraft({
      completed: true,
      method: 'video',
      final_copy_source: 'video_rewrite',
      mode_drafts: {
        video: {
          originalText: '视频转写原文',
          rewriteText: '视频仿写稿',
        },
      },
    })

    expect(result.finalText).toBe('视频仿写稿')
    expect(result.finalSource).toBe('video_rewrite')
    expect(result.method).toBe('video')
  })

  it('treats persisted final_copy_text as the downstream authoritative copy', () => {
    const result = readMobileCopywritingDraft({
      completed: true,
      method: 'link',
      final_copy_source: 'link_original',
      final_copy_text: '后端持久化最终稿',
      mode_drafts: {
        link: { originalText: '旧链接原文' },
      },
    })

    expect(result.finalText).toBe('后端持久化最终稿')
  })

  it('normalizes and de-duplicates topics without inventing a count limit', () => {
    expect(normalizeMobileTopics(['#口播', ' 口播 ', '#知识', 3, '']))
      .toEqual(['口播', '知识'])
    expect(appendMobileTopic(['口播'], ' #知识 ')).toEqual(['口播', '知识'])
    expect(appendMobileTopic(['口播'], '#口播')).toEqual(['口播'])
  })

  it('detects local changes and selects the custom draft as final explicitly', () => {
    const baseline = draft()
    expect(isMobileCopywritingDirty(baseline, baseline)).toBe(false)
    expect(isMobileCopywritingDirty({ ...baseline, title: '新标题' }, baseline)).toBe(true)

    expect(useCustomCopyAsFinal(draft({ customText: '采用这份原稿' }))).toMatchObject({
      method: 'custom',
      finalSource: 'custom',
      finalText: '采用这份原稿',
    })
  })

  it('preserves an untouched extracted source while saving manual title changes', () => {
    const baseline = draft({
      method: 'link',
      customText: '',
      finalText: '链接最终稿',
      finalSource: 'link_rewrite',
      title: '旧标题',
      topics: [],
      titleSourceText: '链接最终稿',
    })
    const updates = buildMobileCopywritingUpdates(
      { ...baseline, title: '新标题' },
      baseline,
    )

    expect(updates).toMatchObject({
      method: 'link',
      final_copy_source: 'link_rewrite',
      final_copy_text: '链接最终稿',
      generated_title: '新标题',
      title_source_text: '链接最终稿',
      completed: true,
      status: 'completed',
    })
    expect(updates).not.toHaveProperty('mode_drafts')
  })

  it('stores a mobile edit of extracted copy in the existing custom rewrite slot', () => {
    const baseline = draft({
      method: 'audio',
      customText: '',
      finalText: '音频转写稿',
      finalSource: 'audio_original',
      title: '原标题',
      topics: ['原话题'],
      titleSourceText: '音频转写稿',
    })
    const updates = buildMobileCopywritingUpdates(
      { ...baseline, finalText: '手机修改后的最终稿' },
      baseline,
    )

    expect(updates).toMatchObject({
      method: 'custom',
      custom_text: '',
      custom_rewrite_text: '手机修改后的最终稿',
      custom_rewrite_status: 'success',
      custom_rewrite_task_id: null,
      final_copy_source: 'custom_rewrite',
      final_copy_text: '手机修改后的最终稿',
      original_text: '',
      extract_status: 'skipped',
      rewrite_status: 'skipped',
    })
    expect(updates).not.toHaveProperty('title_source_text')
    expect(updates).not.toHaveProperty('mode_drafts')
  })

  it('keeps custom original and final fields consistent', () => {
    const baseline = draft({
      customText: '同一份文案',
      finalText: '同一份文案',
      finalSource: 'custom',
    })
    const direct = buildMobileCopywritingUpdates(baseline, baseline)
    expect(direct).toMatchObject({
      method: 'custom',
      custom_text: '同一份文案',
      final_copy_source: 'custom',
      final_copy_text: '同一份文案',
      original_text: '同一份文案',
    })

    const diverged = buildMobileCopywritingUpdates(
      { ...baseline, customText: '修改后的原稿' },
      baseline,
    )
    expect(diverged).toMatchObject({
      custom_text: '修改后的原稿',
      custom_rewrite_text: '同一份文案',
      final_copy_source: 'custom_rewrite',
    })
  })

  it('uses draft and pending statuses when no final copy exists', () => {
    const blank = draft({
      customText: '',
      finalText: '',
      finalSource: 'custom',
      title: '',
      topics: [],
      titleSourceText: '',
    })
    expect(buildMobileCopywritingUpdates(blank, blank)).toMatchObject({
      completed: false,
      status: 'pending',
    })
    expect(buildMobileCopywritingUpdates(
      { ...blank, customText: '未完成原稿' },
      blank,
    )).toMatchObject({
      completed: false,
      status: 'draft',
    })
  })

  it('ignores a stale mobile_active_task when a newer topic task is authoritative', () => {
    expect(readPersistedMobileCopyTask({
      mobile_active_task: {
        task_id: 'old-ideas-task',
        task_type: 'topic_ideas',
      },
      topic: {
        ideasTaskId: 'old-ideas-task',
        ideasStatus: 'success',
        copyTaskId: 'new-copy-task',
        copyStatus: 'processing',
      },
    })).toEqual({
      id: 'new-copy-task',
      kind: 'topic_copy',
    })
  })

  it('does not let an unmatched polish marker hide the current topic task', () => {
    expect(readPersistedMobileCopyTask({
      mobile_active_task: {
        task_id: 'stale-polish-task',
        task_type: 'polish',
      },
      custom_rewrite_task_id: 'stale-polish-task',
      custom_rewrite_status: 'success',
      topic: {
        ideasTaskId: 'current-ideas-task',
        ideasStatus: 'processing',
      },
    })).toEqual({
      id: 'current-ideas-task',
      kind: 'topic_ideas',
    })
  })

  it('restores extraction only while its authoritative status is processing', () => {
    expect(readPersistedMobileCopyTask({
      mobile_active_task: {
        task_id: 'video-task',
        task_type: 'video_extract',
      },
      method: 'video',
      extract_task_id: 'video-task',
      extract_status: 'processing',
    })).toEqual({
      id: 'video-task',
      kind: 'video_extract',
    })

    expect(readPersistedMobileCopyTask({
      mobile_active_task: {
        task_id: 'video-task',
        task_type: 'video_extract',
      },
      method: 'video',
      extract_task_id: 'video-task',
      extract_status: 'success',
    })).toBeNull()
  })
})
