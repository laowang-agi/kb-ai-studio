import api from './client'

export type HealthResponse = {
  status: string
}

export async function getBackendHealth(): Promise<boolean> {
  const data = await api.get<HealthResponse>('/health', { timeoutMs: 10000, silentError: true })
  return data.status === 'ok'
}
