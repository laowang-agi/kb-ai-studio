import { describe, expect, it } from 'vitest'

import {
  TOPIC_COPY_PROMPT,
  TOPIC_IDEAS_PROMPT_INPUT,
  TOPIC_IDEAS_PROMPT_LIBRARY,
  buildTopicCopyRequest,
  buildTopicIdeasRequest,
  parseTopicIdeas,
} from './topicGeneration'

describe('shared topic generation domain', () => {
  it('builds the same direct-input request for PC and mobile', () => {
    expect(buildTopicIdeasRequest({
      method: 'input',
      inputTheme: ' 夏季敏感肌防晒 ',
    })).toEqual({
      text: '主题方向：夏季敏感肌防晒',
      template: TOPIC_IDEAS_PROMPT_INPUT,
    })
  })

  it('builds the benchmark-library request with numbered source titles', () => {
    expect(buildTopicIdeasRequest({
      method: 'library',
      inputTheme: '',
      library: {
        name: '护肤爆款库',
        titles: ['为什么越补水越干', '敏感肌最容易踩的坑'],
      },
    })).toEqual({
      text: [
        '对标库名称：护肤爆款库',
        '对标标题：',
        '1. 为什么越补水越干',
        '2. 敏感肌最容易踩的坑',
      ].join('\n'),
      template: TOPIC_IDEAS_PROMPT_LIBRARY,
    })
  })

  it('rejects incomplete topic sources before creating a task', () => {
    expect(() => buildTopicIdeasRequest({
      method: 'input',
      inputTheme: ' ',
    })).toThrow('请先输入主题 / 方向')
    expect(() => buildTopicIdeasRequest({
      method: 'library',
      inputTheme: '',
      library: null,
    })).toThrow('请先选择对标选题库')
    expect(() => buildTopicIdeasRequest({
      method: 'library',
      inputTheme: '',
      library: { name: '空库', titles: [] },
    })).toThrow('当前对标库没有可用标题')
  })

  it('parses numbered and bulleted output and keeps at most five ideas', () => {
    expect(parseTopicIdeas([
      '1. 第一条',
      '2、第二条',
      '3） 第三条',
      '- 第四条',
      '* 第五条',
      '6. 第六条',
    ].join('\n'))).toEqual([
      '第一条',
      '第二条',
      '第三条',
      '第四条',
      '第五条',
    ])
  })

  it('combines the selected idea with the real style prompt', () => {
    expect(buildTopicCopyRequest({
      selectedIdea: '敏感肌防晒最容易犯的三个错误',
      stylePrompt: '专业、克制，先给结论再解释原因。',
    })).toEqual({
      text: [
        '选题：敏感肌防晒最容易犯的三个错误',
        '',
        '参考风格：',
        '专业、克制，先给结论再解释原因。',
      ].join('\n'),
      template: TOPIC_COPY_PROMPT,
    })
  })
})
