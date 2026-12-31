import api from './client'
import type { TaskCreated } from './title'

export type TargetLanguage = {
  code: string
  id?: string
  name: string
  english_name?: string
  common?: boolean
  type?: 'language' | 'dialect' | string
  dialect?: string
}

export type TranslationResult = {
  translated_text: string
  target_code: string
  target_name: string
  target_type?: 'language' | 'dialect' | string
  dialect?: string
}

export const listTargetLanguages = async (): Promise<TargetLanguage[]> => {
  const data = await api.get<{ languages: TargetLanguage[] }>('/translate/target-languages')
  return Array.isArray(data.languages) ? data.languages : []
}

export const translateText = async (payload: {
  text: string
  target_language_code: string
  project_name?: string
  step_key?: string
  model?: string
}) => {
  return api.post<TaskCreated>('/translate', payload, { timeoutMs: 180000 })
}
