import { describe, expect, it } from 'vitest'

import {
  applyMobileTopicCatalogDefaults,
  buildMobileTopicTemplateReturnTo,
  consumeMobileTopicReturnSource,
  buildTopicDraftSnapshotUpdates,
  buildTopicCopySubmittedUpdates,
  buildTopicCopySuccessUpdates,
  buildTopicIdeasSubmittedUpdates,
  buildTopicIdeasSuccessUpdates,
  buildTopicTaskFailureUpdates,
  isPersistedMobileTopicTaskUnresolved,
  readMobileTopicDraft,
  readMobileTopicReturnSource,
  readPersistedMobileTopicTask,
  switchMobileTopicMethod,
  type MobileTopicDraft,
} from './mobileCreationTopicModel'

function topic(patch: Partial<MobileTopicDraft> = {}): MobileTopicDraft {
  return {
    method: 'input',
    inputTheme: '护肤',
    benchmarkLibraryId: '',
    styleTemplateId: 'style-1',
    ideas: [],
    selectedIdea: '',
    generatedCopy: '',
    ideasStatus: 'idle',
    copyStatus: 'idle',
    ideasError: '',
    copyError: '',
    ideasTaskId: null,
    copyTaskId: null,
    ideasGenerationToken: '',
    copyGenerationToken: '',
    ...patch,
  }
}

describe('mobile creation topic model', () => {
  it('builds an encoded return address for the mobile AI-topic editor', () => {
    expect(buildMobileTopicTemplateReturnTo('口播 & 计划/第一期')).toBe(
      '/creation?project=%E5%8F%A3%E6%92%AD+%26+%E8%AE%A1%E5%88%92%2F%E7%AC%AC%E4%B8%80%E6%9C%9F&step=1&edit=1&source=topic',
    )
  })

  it('restores only the supported AI-topic source from location.search', () => {
    expect(readMobileTopicReturnSource('?project=demo&source=topic')).toBe('topic')
    expect(readMobileTopicReturnSource('?source=custom')).toBeNull()
    expect(readMobileTopicReturnSource('?source=Topic')).toBeNull()
    expect(readMobileTopicReturnSource('?project=demo')).toBeNull()
    expect(readMobileTopicReturnSource('')).toBeNull()
  })

  it('consumes the one-shot topic source without losing editor context', () => {
    expect(consumeMobileTopicReturnSource(
      '?project=%E5%8F%A3%E6%92%AD+%26+%E8%AE%A1%E5%88%92&step=1&edit=1&source=topic',
    )).toBe(
      '?project=%E5%8F%A3%E6%92%AD+%26+%E8%AE%A1%E5%88%92&step=1&edit=1',
    )
    expect(consumeMobileTopicReturnSource('?source=topic')).toBe('')
  })

  it('restores the complete PC nested topic state with nested fields taking priority', () => {
    expect(readMobileTopicDraft({
      topic_style_template_id: 'flat-style',
      selected_topic_idea: 'flat idea',
      topic: {
        method: 'library',
        inputTheme: 'nested theme',
        benchmarkLibraryId: 'library-1',
        styleTemplateId: 'nested-style',
        ideas: ['nested idea'],
        selectedIdea: 'nested idea',
        generatedCopy: 'nested copy',
        ideasStatus: 'success',
        copyStatus: 'success',
        ideasTaskId: null,
        copyTaskId: null,
      },
    })).toMatchObject({
      method: 'library',
      inputTheme: 'nested theme',
      benchmarkLibraryId: 'library-1',
      styleTemplateId: 'nested-style',
      ideas: ['nested idea'],
      selectedIdea: 'nested idea',
      generatedCopy: 'nested copy',
    })
  })

  it('supports flat PC fallback and old one-stage mobile projects without inventing ideas or style', () => {
    expect(readMobileTopicDraft({
      selected_rewrite_template_name: '系统默认模板',
      topic_generated_copy: '旧手机版直接生成的文案',
      topic_copy_task_id: null,
    })).toMatchObject({
      styleTemplateId: '',
      ideas: [],
      selectedIdea: '',
      generatedCopy: '旧手机版直接生成的文案',
      copyStatus: 'success',
    })

    expect(readMobileTopicDraft({
      topic_benchmark_library_id: 'flat-library',
      topic_style_template_id: 'flat-style',
      topic_ideas: ['选题 A', '选题 B'],
      selected_topic_idea: '选题 B',
    })).toMatchObject({
      benchmarkLibraryId: 'flat-library',
      styleTemplateId: 'flat-style',
      ideas: ['选题 A', '选题 B'],
      selectedIdea: '选题 B',
    })
  })

  it('normalizes restored candidates and rejects a selected idea outside the visible list', () => {
    expect(readMobileTopicDraft({
      topic: {
        ideas: [' 选题 A ', '', '选题 A', '选题 B', '选题 C', '选题 D', '选题 E', '选题 F'],
        selectedIdea: '已删除的旧选题',
      },
    })).toMatchObject({
      ideas: ['选题 A', '选题 B', '选题 C', '选题 D', '选题 E'],
      selectedIdea: '选题 A',
    })
  })

  it('keeps completed-copy provenance instead of relabelling it as another candidate', () => {
    expect(readMobileTopicDraft({
      topic: {
        ideas: ['当前候选 A', '当前候选 B'],
        selectedIdea: '生成文案时的旧候选',
        generatedCopy: '属于旧候选的口播文案',
        copyStatus: 'success',
      },
    })).toMatchObject({
      ideas: ['当前候选 A', '当前候选 B'],
      selectedIdea: '生成文案时的旧候选',
      generatedCopy: '属于旧候选的口播文案',
      copyStatus: 'success',
    })
  })

  it('does not attach an existing copy to a newly defaulted style template', () => {
    expect(applyMobileTopicCatalogDefaults(topic({
      benchmarkLibraryId: '',
      styleTemplateId: '',
      generatedCopy: '已生成文案',
      copyStatus: 'success',
    }), {
      benchmarkLibraryId: 'library-default',
      styleTemplateId: 'style-default',
    })).toMatchObject({
      benchmarkLibraryId: 'library-default',
      styleTemplateId: '',
      generatedCopy: '已生成文案',
    })

    expect(applyMobileTopicCatalogDefaults(topic({
      styleTemplateId: '',
    }), {
      benchmarkLibraryId: 'library-default',
      styleTemplateId: 'style-default',
    })).toMatchObject({
      benchmarkLibraryId: 'library-default',
      styleTemplateId: 'style-default',
    })
  })

  it('resets both stages when switching the topic source while preserving selectors', () => {
    expect(switchMobileTopicMethod(topic({
      ideas: ['旧选题'],
      selectedIdea: '旧选题',
      generatedCopy: '旧文案',
      ideasStatus: 'success',
      copyStatus: 'success',
    }), 'library')).toEqual(topic({
      method: 'library',
      ideas: [],
      selectedIdea: '',
      generatedCopy: '',
    }))
  })

  it('serializes editable topic state in nested and flat fields without changing the active final source', () => {
    expect(buildTopicDraftSnapshotUpdates({
      method: 'custom',
      final_copy_text: '保留的现有文案',
      topic: { legacyField: 'keep-me' },
    }, topic({
      ideas: ['选题 A', '选题 B'],
      selectedIdea: '选题 B',
      ideasStatus: 'success',
    }))).toMatchObject({
      topic_style_template_id: 'style-1',
      topic_ideas: ['选题 A', '选题 B'],
      selected_topic_idea: '选题 B',
      topic: {
        legacyField: 'keep-me',
        selectedIdea: '选题 B',
      },
    })
  })

  it('keeps the selected topic final copy synchronized when the result is edited or cleared', () => {
    const updates = buildTopicDraftSnapshotUpdates({
      final_copy_source: 'topic',
      final_copy_text: '旧文案',
      topic: {
        generatedCopy: '旧文案',
      },
    }, topic({
      ideas: ['选题 A'],
      selectedIdea: '选题 A',
      generatedCopy: '',
      ideasStatus: 'success',
      copyStatus: 'idle',
    }))

    expect(updates).toMatchObject({
      method: 'topic',
      final_copy_source: 'topic',
      final_copy_text: '',
      original_text: '',
      status: 'pending',
      completed: false,
    })
  })

  it('persists the ideas-processing transition in nested and flat fields without losing PC data', () => {
    const updates = buildTopicIdeasSubmittedUpdates({
      final_copy_source: 'topic',
      final_copy_text: '旧文案',
      topic: {
        legacyField: 'keep-me',
        generatedCopy: '旧文案',
      },
    }, topic({
      method: 'library',
      benchmarkLibraryId: 'library-1',
    }), 'ideas-task', 'ideas-token')

    expect(updates).toMatchObject({
      method: 'topic',
      topic_benchmark_library_id: 'library-1',
      topic_style_template_id: 'style-1',
      topic_ideas: [],
      selected_topic_idea: '',
      topic_ideas_task_id: 'ideas-task',
      topic_copy_task_id: null,
      topic_ideas_generation_token: 'ideas-token',
      final_copy_text: '',
      status: 'pending',
      completed: false,
      topic: {
        legacyField: 'keep-me',
        method: 'library',
        benchmarkLibraryId: 'library-1',
        styleTemplateId: 'style-1',
        ideasStatus: 'processing',
        copyStatus: 'idle',
        ideasTaskId: 'ideas-task',
        copyTaskId: null,
        ideasGenerationToken: 'ideas-token',
      },
    })
  })

  it('keeps a non-topic final copy while starting either topic stage', () => {
    const previous = {
      final_copy_source: 'custom',
      final_copy_text: '当前自定义文案',
      topic: {},
    }
    const ideasUpdates = buildTopicIdeasSubmittedUpdates(
      previous,
      topic(),
      'ideas-task',
      'ideas-token',
    )
    expect(ideasUpdates).not.toHaveProperty('final_copy_source')
    expect(ideasUpdates).not.toHaveProperty('final_copy_text')

    const copyUpdates = buildTopicCopySubmittedUpdates(
      previous,
      topic({
        ideas: ['选题 A'],
        selectedIdea: '选题 A',
        ideasStatus: 'success',
      }),
      'copy-task',
      'copy-token',
    )
    expect(copyUpdates).not.toHaveProperty('final_copy_source')
    expect(copyUpdates).not.toHaveProperty('final_copy_text')
  })

  it('moves an ideas task to ready with at most five candidates and selects the first', () => {
    const updates = buildTopicIdeasSuccessUpdates({
      topic: {
        method: 'input',
        inputTheme: '护肤',
        styleTemplateId: 'style-1',
        legacyField: 'keep-me',
      },
    }, [' A ', 'B', 'C', 'D', 'E', 'F'])

    expect(updates).toMatchObject({
      topic_ideas: ['A', 'B', 'C', 'D', 'E'],
      selected_topic_idea: 'A',
      topic_ideas_task_id: null,
      topic_copy_task_id: null,
      topic_ideas_generation_token: '',
      mobile_active_task: null,
      topic: {
        legacyField: 'keep-me',
        inputTheme: '护肤',
        styleTemplateId: 'style-1',
        ideas: ['A', 'B', 'C', 'D', 'E'],
        selectedIdea: 'A',
        ideasStatus: 'success',
        ideasTaskId: null,
      },
    })
  })

  it('keeps candidates and the real style id while starting final-copy generation', () => {
    const updates = buildTopicCopySubmittedUpdates({
      final_copy_source: 'topic',
      final_copy_text: '旧文案',
      topic: { legacyField: 'keep-me' },
    }, topic({
      ideas: ['选题 A', '选题 B'],
      selectedIdea: '选题 B',
      ideasStatus: 'success',
    }), 'copy-task', 'copy-token')

    expect(updates).toMatchObject({
      topic_style_template_id: 'style-1',
      topic_ideas: ['选题 A', '选题 B'],
      selected_topic_idea: '选题 B',
      topic_ideas_task_id: null,
      topic_copy_task_id: 'copy-task',
      topic_copy_generation_token: 'copy-token',
      final_copy_text: '',
      status: 'pending',
      completed: false,
      topic: {
        legacyField: 'keep-me',
        styleTemplateId: 'style-1',
        ideas: ['选题 A', '选题 B'],
        selectedIdea: '选题 B',
        copyStatus: 'processing',
        copyTaskId: 'copy-task',
        copyGenerationToken: 'copy-token',
      },
    })
  })

  it('completes the final-copy transition without deleting the selected topic snapshot', () => {
    const updates = buildTopicCopySuccessUpdates({
      topic: {
        selectedIdea: '选题 B',
        styleTemplateId: 'style-1',
      },
    }, ' 最终口播文案 ')

    expect(updates).toMatchObject({
      method: 'topic',
      topic_generated_copy: '最终口播文案',
      topic_copy_task_id: null,
      topic_copy_generation_token: '',
      final_copy_source: 'topic',
      final_copy_text: '最终口播文案',
      status: 'completed',
      completed: true,
      mobile_active_task: null,
      topic: {
        selectedIdea: '选题 B',
        styleTemplateId: 'style-1',
        generatedCopy: '最终口播文案',
        copyStatus: 'success',
        copyTaskId: null,
      },
    })
  })

  it('clears only the failed stage task id while retaining topic configuration', () => {
    const ideasFailure = buildTopicTaskFailureUpdates({
      topic: {
        inputTheme: '护肤',
        styleTemplateId: 'style-1',
        ideasTaskId: 'ideas-task',
      },
    }, 'topic_ideas', '生成失败')
    expect(ideasFailure).toMatchObject({
      topic_ideas_task_id: null,
      topic: {
        inputTheme: '护肤',
        styleTemplateId: 'style-1',
        ideasStatus: 'error',
        ideasError: '生成失败',
        ideasTaskId: null,
      },
    })

    const copyFailure = buildTopicTaskFailureUpdates({
      topic: {
        ideas: ['选题 A'],
        selectedIdea: '选题 A',
        styleTemplateId: 'style-1',
        copyTaskId: 'copy-task',
      },
    }, 'topic_copy', '文案失败')
    expect(copyFailure).toMatchObject({
      topic_copy_task_id: null,
      topic: {
        ideas: ['选题 A'],
        selectedIdea: '选题 A',
        styleTemplateId: 'style-1',
        copyStatus: 'error',
        copyTaskId: null,
      },
    })
  })

  it('ignores a stale mobile recovery hint and gives the authoritative copy task precedence', () => {
    expect(readPersistedMobileTopicTask({
      mobile_active_task: {
        task_id: 'explicit-ideas',
        task_type: 'topic_ideas',
      },
    })).toBeNull()

    expect(readPersistedMobileTopicTask({
      mobile_active_task: {
        task_id: 'stale-ideas',
        task_type: 'topic_ideas',
      },
      topic: {
        ideasStatus: 'processing',
        ideasTaskId: 'ideas-task',
        copyStatus: 'processing',
        copyTaskId: 'copy-task',
      },
    })).toEqual({ id: 'copy-task', kind: 'topic_copy' })
  })

  it('falls back to flat ownership when a PC snapshot contains empty nested task fields', () => {
    const step = {
      topic_ideas_task_id: 'flat-ideas-task',
      topic_ideas_generation_token: 'flat-ideas-token',
      topic: {
        ideasStatus: 'processing',
        ideasTaskId: '',
        ideasGenerationToken: '',
      },
    }

    expect(readMobileTopicDraft(step)).toMatchObject({
      ideasTaskId: 'flat-ideas-task',
      ideasGenerationToken: 'flat-ideas-token',
      ideasStatus: 'processing',
    })
    expect(readPersistedMobileTopicTask(step)).toEqual({
      id: 'flat-ideas-task',
      kind: 'topic_ideas',
    })
    expect(isPersistedMobileTopicTaskUnresolved(
      step,
      'topic_ideas',
      'flat-ideas-task',
    )).toBe(true)
  })
})
