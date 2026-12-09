export type TopicGenerationMethod = 'input' | 'library'

export type TopicBenchmarkSource = {
  name: string
  titles: string[]
}

export const TOPIC_IDEAS_PROMPT_LIBRARY = [
  '你是一名资深短视频选题策划师。分析用户提供的对标标题库，提炼选题规律，然后生成全新的口播选题。',
  '生成要求：',
  '1. 生成 5 个全新选题，每个都是一句可直接用作视频标题的完整句子。',
  '2. 必须与对标库同领域、同风格，但内容不能重复或过于相似。',
  '3. 每个选题包含明确的情绪钩子或信息增量。',
  '4. 选题之间要有差异化，覆盖不同角度。',
  '5. 不要使用"震惊""竟然"等低质标题党词汇。',
  '输出格式：只输出 5 行，每行 1 个选题，不要加编号、解释或额外文字。',
].join('\n')

export const TOPIC_IDEAS_PROMPT_INPUT = [
  '你是一名资深短视频选题策划师。根据用户给出的主题 / 方向，生成可直接用作视频标题的口播选题。',
  '生成要求：',
  '1. 生成 5 个全新选题，每个都是一句完整、可直接用作标题的句子。',
  '2. 紧扣用户主题，覆盖不同角度（痛点、干货清单、反常识、经验分享等）。',
  '3. 每个选题包含明确的情绪钩子或信息增量。',
  '4. 不要使用"震惊""竟然"等低质标题党词汇。',
  '输出格式：只输出 5 行，每行 1 个选题，不要加编号、解释或额外文字。',
].join('\n')

export const TOPIC_COPY_PROMPT = [
  '你是一名短视频口播文案助手。请根据用户给出的选题，直接生成一篇可直接用于口播的视频文案。',
  '要求：1. 直接输出文案正文；2. 不要加标题说明、结构说明、备注；3. 语言风格尽量贴合所给参考风格。',
].join('\n')

export function parseTopicIdeas(raw: string): string[] {
  return raw
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter(Boolean)
    .map((line) => line
      .replace(/^\s*[0-9]+[.、)：:）]\s*/, '')
      .replace(/^[-*]\s*/, '')
      .trim())
    .filter(Boolean)
    .slice(0, 5)
}

export function buildTopicIdeasRequest({
  method,
  inputTheme,
  library,
}: {
  method: TopicGenerationMethod
  inputTheme: string
  library?: TopicBenchmarkSource | null
}): { text: string; template: string } {
  if (method === 'library') {
    if (!library) throw new Error('请先选择对标选题库')
    if (!library.titles.length) throw new Error('当前对标库没有可用标题')
    return {
      text: `对标库名称：${library.name}\n对标标题：\n${library.titles.map((title, index) => `${index + 1}. ${title}`).join('\n')}`,
      template: TOPIC_IDEAS_PROMPT_LIBRARY,
    }
  }

  const theme = inputTheme.trim()
  if (!theme) throw new Error('请先输入主题 / 方向')
  return {
    text: `主题方向：${theme}`,
    template: TOPIC_IDEAS_PROMPT_INPUT,
  }
}

export function buildTopicCopyRequest({
  selectedIdea,
  stylePrompt,
}: {
  selectedIdea: string
  stylePrompt: string
}): { text: string; template: string } {
  const idea = selectedIdea.trim()
  if (!idea) throw new Error('请先选择一个选题')
  const prompt = stylePrompt.trim()
  return {
    text: prompt
      ? `选题：${idea}\n\n参考风格：\n${prompt}`
      : `选题：${idea}`,
    template: TOPIC_COPY_PROMPT,
  }
}
