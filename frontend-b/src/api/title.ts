import api from './client'

export type TaskCreated = {
  task_id: string
  status: string
  task_type?: string
  project_name?: string
  step_key?: string
}

export type TitleResult = {
  title: string
  topics: string[]
  raw: string
}

export const generateTitle = async (payload: {
  text: string
  template?: string
  model?: string
  project_name?: string
  step_key?: string
}) => {
  return api.post<TaskCreated>('/title', payload, { timeoutMs: 180000 })
}
