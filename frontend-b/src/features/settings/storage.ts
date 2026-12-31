import { useEffect, useState } from 'react'

export type BenchmarkLibrary = {
  id: string
  name: string
  platform: '抖音' | '小红书' | '快手'
  sourceCreatorUrl: string
  titles: string[]
  updatedAt: string
}

export type StyleTemplate = {
  id: string
  name: string
  sourceLink: string
  prompt: string
  notes: string
  updatedAt: string
}

export type GeneralSettings = {
  llmModel: string
  materialPlatform: string
  materialVisionModel: string
  pipMatchModel: string
  keys: Array<{
    id: string
    label: string
    value: string
    placeholder: string
  }>
}

const benchmarkSeed: BenchmarkLibrary[] = [
  {
    id: 'bench-1',
    name: '商业认知博主库',
    platform: '抖音',
    sourceCreatorUrl: '',
    titles: [],
    updatedAt: '2026-03-18 10:30',
  },
]

const styleSeed: StyleTemplate[] = [
  {
    id: 'style-1',
    name: '强观点拆解风',
    sourceLink: 'https://v.douyin.com/example',
    prompt: '提炼原视频的核心观点，用强结论开场，保持短句节奏和强对比表达。',
    notes: '适合商业认知、个人成长、反常识类内容。',
    updatedAt: '2026-03-18 10:30',
  },
]

const generalSeed: GeneralSettings = {
  llmModel: 'deepseek-v4-pro',
  materialPlatform: 'youyun',
  materialVisionModel: 'glm-5.3-flash',
  pipMatchModel: 'deepseek-v4-flash',
  keys: [
    { id: 'llm-api', label: 'LLM API Key', value: '', placeholder: '填写文案生成 / 仿写使用的 Key' },
    { id: 'material-api', label: '素材识别 Key', value: '', placeholder: '填写画中画素材识别 Key' },
    { id: 'youyun-api', label: '优云智算 Key', value: '', placeholder: '填写优云智算平台 Key' },
  ],
}

function readStorage<T>(key: string, fallback: T) {
  try {
    const raw = localStorage.getItem(key)
    return raw ? (JSON.parse(raw) as T) : fallback
  } catch {
    return fallback
  }
}

export function useLocalStorageState<T>(key: string, fallback: T) {
  const [value, setValue] = useState<T>(() => readStorage(key, fallback))

  useEffect(() => {
    localStorage.setItem(key, JSON.stringify(value))
  }, [key, value])

  return [value, setValue] as const
}

export function createId(prefix: string) {
  return `${prefix}-${Math.random().toString(36).slice(2, 10)}`
}

export const settingsStorageKeys = {
  benchmarkLibraries: 'david-ai-settings-benchmark-libraries',
  styleTemplates: 'david-ai-settings-style-templates',
  generalSettings: 'david-ai-settings-general',
}

export const settingsStorageSeeds = {
  benchmarkLibraries: benchmarkSeed,
  styleTemplates: styleSeed,
  generalSettings: generalSeed,
}
