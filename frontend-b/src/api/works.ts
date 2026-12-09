import api, { API_BASE_URL } from './client'

export type ProjectSummary = {
  project_name: string
  created_at: string
  updated_at: string
  completed_steps: number
  total_steps: number
  status_label: string
  current_step: number
  project_status?: string
  batch_running?: boolean
  batch_run_id?: string | null
  batch_item_id?: string | null
  batch_item_status?: string | null
  batch_context?: {
    run?: { run_id: string; name?: string; source_project_name?: string | null; status?: string }
    item?: { item_id: string; status: string; current_step?: number; current_phase?: string }
  } | null
  has_cover: boolean
  has_final_video: boolean
  final_video_duration_seconds: number | null
  publish_title: string
  publish_tags: string[]
  publish_results: Record<string, { platform: string; status: string; message: string }>
  step_statuses: Record<string, boolean>
}

export function formatVideoDuration(seconds: number | null | undefined): string {
  if (seconds == null || !Number.isFinite(seconds) || seconds <= 0) return ''
  const total = Math.round(seconds)
  const h = Math.floor(total / 3600)
  const m = Math.floor((total % 3600) / 60)
  const s = total % 60
  const pad = (n: number) => n.toString().padStart(2, '0')
  return h > 0 ? `${h}:${pad(m)}:${pad(s)}` : `${pad(m)}:${pad(s)}`
}

export async function getProjectsSummary(): Promise<ProjectSummary[]> {
  const response = await api.get<{ projects: ProjectSummary[] }>('/project/summary')
  return response.projects ?? []
}

export { hasPlayableProjectVideo } from './projectVideoValidation'

export function resolveProjectCoverUrl(projectName: string, cacheKey?: string | number | null): string {
  const base = `${API_BASE_URL}/project/${encodeURIComponent(projectName)}/cover-thumbnail`
  return cacheKey == null ? base : `${base}?t=${encodeURIComponent(String(cacheKey))}`
}

export function resolveProjectFinalVideoUrl(projectName: string): string {
  return `${API_BASE_URL}/project/${encodeURIComponent(projectName)}/final-video`
}
