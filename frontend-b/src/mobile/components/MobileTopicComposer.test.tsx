import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it, vi } from 'vitest'

import type { StyleTemplate } from '../../api/styleTemplate'
import type { MobileTopicDraft } from '../pages/mobileCreationTopicModel'
import MobileTopicComposer from './MobileTopicComposer'

function topic(patch: Partial<MobileTopicDraft> = {}): MobileTopicDraft {
  return {
    method: 'input',
    inputTheme: '',
    benchmarkLibraryId: '',
    styleTemplateId: '',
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

function render(
  topicState: MobileTopicDraft,
  options: {
    loading?: boolean
    error?: string
    styles?: StyleTemplate[]
  } = {},
) {
  return renderToStaticMarkup(
    <MobileTopicComposer
      topic={topicState}
      libraries={[]}
      styleTemplates={options.styles ?? []}
      catalogsLoading={options.loading ?? false}
      catalogError={options.error ?? ''}
      busy={false}
      onChange={vi.fn()}
      onGenerateIdeas={vi.fn()}
      onGenerateCopy={vi.fn()}
      onRetryCatalogs={vi.fn()}
      onManageBenchmark={vi.fn()}
      onManageStyle={vi.fn()}
    />,
  )
}

describe('MobileTopicComposer', () => {
  it('presents the real first stage instead of promising immediate copy generation', () => {
    const html = render(topic())
    expect(html).toContain('data-topic-stage="source"')
    expect(html).toContain('直接输入主题')
    expect(html).toContain('对标选题库')
    expect(html).toContain('生成 5 条选题')
    expect(html).toContain('生成选题')
    expect(html).not.toContain('maxlength="200"')
    expect(html).not.toContain('输入内容主题，AI 会生成一份可继续编辑的口播文案')
  })

  it('shows at most five candidates and the real style-template second stage', () => {
    const html = render(topic({
      ideas: ['一', '二', '三', '四', '五', '六'],
      selectedIdea: '三',
      ideasStatus: 'success',
      styleTemplateId: 'style-1',
    }), {
      styles: [{
        id: 'style-1',
        name: '专业知识分享',
        sourceLink: '',
        prompt: '专业、克制',
        notes: '',
        sourceText: '',
        platform: '',
        updatedAt: '',
      }],
    })

    expect(html).toContain('data-topic-stage="ideas"')
    expect(html).toContain('选择文案风格模板')
    expect(html).toContain('专业知识分享')
    expect(html).toContain('生成口播文案')
    expect(html).not.toContain('>六<')
  })

  it('blocks final generation and shows a truthful empty state when no style exists', () => {
    const html = render(topic({
      ideas: ['选题 A'],
      selectedIdea: '选题 A',
      ideasStatus: 'success',
    }))
    expect(html).toContain('还没有文案风格模板')
    expect(html).toContain('去创建风格模板')
    expect(html).toMatch(/<button[^>]*disabled=""[^>]*>[^<]*(?:<[^>]+>)*生成口播文案/)
  })

  it('blocks an incomplete style template until its prompt has been parsed or entered', () => {
    const html = render(topic({
      ideas: ['选题 A'],
      selectedIdea: '选题 A',
      ideasStatus: 'success',
      styleTemplateId: 'style-empty',
    }), {
      styles: [{
        id: 'style-empty',
        name: '待解析模板',
        sourceLink: 'https://example.com/video',
        prompt: '',
        notes: '',
        sourceText: '',
        platform: '',
        updatedAt: '',
      }],
    })

    expect(html).toContain('缺少风格提示词')
    expect(html).toContain('请先进入模板管理智能解析或手动补充')
    expect(html).toMatch(/<button[^>]*disabled=""[^>]*>[^<]*(?:<[^>]+>)*生成口播文案/)
  })

  it('matches the PC result stage by hiding selectors until the user chooses to change topic', () => {
    const html = render(topic({
      ideas: ['选题 A', '选题 B'],
      selectedIdea: '选题 B',
      styleTemplateId: 'style-1',
      generatedCopy: '已经生成的口播文案',
      ideasStatus: 'success',
      copyStatus: 'success',
    }), {
      styles: [{
        id: 'style-1',
        name: '专业知识分享',
        sourceLink: '',
        prompt: '专业、克制',
        notes: '',
        sourceText: '',
        platform: '',
        updatedAt: '',
      }],
    })

    expect(html).toContain('data-topic-stage="result"')
    expect(html).toContain('口播文案已生成')
    expect(html).toContain('已经生成的口播文案')
    expect(html).toContain('换选题')
    expect(html).toContain('重新生成')
    expect(html).not.toContain('选择文案风格模板')
  })

  it('labels missing historical provenance without assigning a different candidate or style', () => {
    const html = render(topic({
      ideas: ['当前候选'],
      selectedIdea: '',
      styleTemplateId: '',
      generatedCopy: '历史生成文案',
      copyStatus: 'success',
    }))

    expect(html).toContain('原选题信息缺失')
    expect(html).toContain('原模板已删除')
    expect(html).toContain('历史生成文案')
  })

  it('keeps loading and catalog-error feedback distinct and retryable', () => {
    const loading = render(topic({
      ideas: ['选题 A'],
      selectedIdea: '选题 A',
    }), { loading: true })
    expect(loading).toContain('正在读取文案风格')
    expect(loading).not.toContain('还没有文案风格模板')

    const failed = render(topic(), { error: '文案风格模板读取失败' })
    expect(failed).toContain('文案风格模板读取失败')
    expect(failed).toContain('重试')
    expect(failed).not.toContain('还没有对标选题库')
  })

  it('restores persisted stage errors and exposes selected controls to assistive tech', () => {
    const sourceError = render(topic({
      inputTheme: '护肤',
      ideasStatus: 'error',
      ideasError: '候选选题生成失败',
    }))
    expect(sourceError).toContain('role="alert"')
    expect(sourceError).toContain('候选选题生成失败')
    expect(sourceError).toContain('aria-pressed="true"')

    const copyError = render(topic({
      ideas: ['选题 A'],
      selectedIdea: '选题 A',
      ideasStatus: 'success',
      copyStatus: 'error',
      copyError: '口播文案生成失败',
    }))
    expect(copyError).toContain('口播文案生成失败')
    expect(copyError).toContain('aria-pressed="true"')
  })
})
