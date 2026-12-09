import api from './client'
import type { TaskCreated } from './title'

export type ForbiddenWordReplacement = {
  index: string
  original: string
  replacement: string
  category: string
  risk_level: string
}

export type ForbiddenWordCheckResult = {
  revised_text: string
  replacements: ForbiddenWordReplacement[]
  is_clean: boolean
  raw: string
}

export const checkForbiddenWords = async (payload: {
  text: string
  project_name?: string
  step_key?: string
  model?: string
}) => {
  return api.post<TaskCreated>('/forbidden-word/check', payload, { timeoutMs: 180000 })
}
