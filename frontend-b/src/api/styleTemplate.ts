import api from './client'
import type { TaskCreated } from './extract'

export type StyleTemplate = {
  id: string
  name: string
  sourceLink: string
  prompt: string
  notes: string
  sourceText: string
  platform: string
  updatedAt: string
}

export const listStyleTemplates = async (): Promise<StyleTemplate[]> => {
  const data = await api.get<{ templates: StyleTemplate[] }>('/api/style-templates')
  return Array.isArray(data.templates) ? data.templates : []
}

export const saveStyleTemplate = async (template: StyleTemplate) => {
  return api.post<{ success: boolean; message: string; template: StyleTemplate }>(
    '/api/style-templates',
    { template },
  )
}

export const deleteStyleTemplate = async (templateId: string) => {
  return api.delete<{ success: boolean; message: string }>(`/api/style-templates/${encodeURIComponent(templateId)}`)
}

export const analyzeStyleTemplate = async (sourceLink: string) => {
  return api.post<TaskCreated>(
    '/api/style-templates/analyze-task',
    { sourceLink },
    { timeoutMs: 120000 },
  )
}
