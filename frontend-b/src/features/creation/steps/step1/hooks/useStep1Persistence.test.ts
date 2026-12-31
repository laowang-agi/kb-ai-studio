import {
  afterAll,
  beforeAll,
  describe,
  expect,
  it,
  vi,
} from 'vitest'

import type {
  ExtractModeDraft,
  Step1State,
} from '../../../CreationContext'
let persistence: typeof import('./useStep1Persistence')

beforeAll(async () => {
  vi.stubGlobal('window', {
    location: {
      port: '8666',
      origin: 'http://127.0.0.1:8666',
      protocol: 'http:',
      hostname: '127.0.0.1',
    },
    setTimeout,
    clearTimeout,
  })
  vi.stubGlobal('localStorage', {
    getItem: () => null,
    setItem: () => undefined,
    removeItem: () => undefined,
  })
  persistence = await import('./useStep1Persistence')
})

afterAll(() => {
  vi.unstubAllGlobals()
})

function emptyDraft(): ExtractModeDraft {
  return {
    originalText: '',
    rewriteText: '',
    platform: '',
    extractStatus: 'idle',
    rewriteStatus: 'idle',
    extractError: '',
    rewriteError: '',
    extractTaskId: null,
    rewriteTaskId: null,
  }
}

function step1(): Step1State {
  return {
    extractMode: 'topic',
    drafts: {
      link: emptyDraft(),
      video: emptyDraft(),
      audio: emptyDraft(),
    },
    linkUrl: '',
    videoFileName: '',
    audioFileName: '',
    customText: '',
    customRewriteText: '',
    customRewriteStatus: 'idle',
    customRewriteError: '',
    customRewriteTaskId: null,
    selectedRewriteTemplateName: '',
    finalCopySource: 'topic',
    generatedTitle: '',
    generatedTopics: [],
    titleSourceText: '',
    titleTaskId: null,
    lastCheckedFinalCopyText: '',
    lastTranslatedFinalCopyText: '',
    topic: {
      method: 'input',
      inputTheme: '团队协作',
      benchmarkLibraryId: '',
      styleTemplateId: 'style-1',
      ideas: [],
      selectedIdea: '',
      generatedCopy: '',
      ideasStatus: 'processing',
      copyStatus: 'idle',
      ideasError: '',
      copyError: '',
      ideasTaskId: 'mobile-task',
      copyTaskId: null,
      ideasGenerationToken: 'mobile-token',
      copyGenerationToken: '',
    },
  }
}

describe('step 1 topic task persistence', () => {
  it('preserves mobile generation tokens in both PC persistence shapes', () => {
    const serialized = persistence.serializeStep1(step1())

    expect(serialized).toMatchObject({
      topic_ideas_task_id: 'mobile-task',
      topic_ideas_generation_token: 'mobile-token',
      topic_copy_generation_token: '',
      topic: {
        ideasTaskId: 'mobile-task',
        ideasGenerationToken: 'mobile-token',
        copyGenerationToken: '',
      },
    })
  })

  it('restores nested tokens and supports the flat fallback', () => {
    expect(persistence.deserializeStep1({
      topic_ideas_generation_token: 'flat-token',
      topic: {
        ideasTaskId: 'mobile-task',
        ideasGenerationToken: '',
      },
    }).topic).toMatchObject({
      ideasTaskId: 'mobile-task',
      ideasGenerationToken: 'flat-token',
    })

    expect(persistence.deserializeStep1({
      topic_ideas_generation_token: 'flat-token',
      topic: {
        ideasTaskId: 'mobile-task',
        ideasGenerationToken: 'nested-token',
      },
    }).topic).toMatchObject({
      ideasGenerationToken: 'nested-token',
    })
  })
})
