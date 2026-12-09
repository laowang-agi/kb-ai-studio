import api, { API_BASE_URL, getAuthHeaders, type RequestOptions } from './client'

export interface ProjectStepState {
  completed: boolean
  [key: string]: unknown
}

export interface ProjectState {
  project_name: string
  user_id?: string
  created_at: string
  last_updated: string
  project_status?: string
  status?: string
  batch_running?: boolean
  batch_context?: {
    run: {
      run_id: string
      name?: string | null
      source_project_name?: string | null
      status?: string
    }
    item: {
      item_id: string
      status: string
      current_step: number
      current_phase?: string | null
      current_task_id?: string | null
      error_summary?: string | null
      takeover_requested?: boolean
      version: number
    }
    run_id?: string
    item_id?: string
    status?: string
    current_step?: number
    current_phase?: string | null
    current_task_id?: string | null
    takeover_requested?: boolean
    version?: number
  } | null
  steps: Record<string, ProjectStepState>
}

type ProjectListResponse = {
  projects: ProjectState[]
}

export interface CreateProjectRequest {
  name: string
}

export interface UpdateProjectStepRequest {
  step_key: string
  updates: Record<string, unknown>
}

type UploadProgressOptions = Pick<RequestOptions, 'onUploadProgress'>

export const PROJECT_STEP_UPDATED_EVENT = 'project-step-updated'

// Autosave and explicit flushes can target the same project step at nearly the
// same time. Keep those writes in invocation order so a slow, older autosave
// can never land after the flush that snapshots the value currently on screen.
// Each tail is made non-rejecting so one failed save does not block later work.
const projectStepWriteTails = new Map<string, Promise<void>>()

function projectStepWriteKey(projectName: string, stepKey: string) {
  return JSON.stringify([projectName, stepKey])
}

export const getProjects = async (): Promise<ProjectState[]> => {
  const response = await api.get<ProjectListResponse>('/project')
  return response.projects ?? []
}

export function validateProjectName(name: string): string | null {
  const normalized = String(name ?? '').trim()
  if (!normalized) {
    return '项目名称不能为空'
  }
  if (
    normalized === '.'
    || normalized === '..'
    || /[\\/]/.test(normalized)
    || Array.from(normalized).some(ch => ch.charCodeAt(0) < 32)
  ) {
    return '项目名称不能包含斜杠（/ 或 \\）或控制字符，建议使用短横线（如 1207-新品种草）'
  }
  if (normalized.length > 120) {
    return '项目名称长度不能超过 120 个字符'
  }
  return null
}

export const createProject = (data: CreateProjectRequest) => {
  const validationError = validateProjectName(data.name)
  if (validationError) {
    return Promise.reject(new Error(validationError))
  }
  return api.post<ProjectState>('/project', { ...data, name: data.name.trim() })
}

export const getProject = (projectName: string, options?: RequestOptions) => {
  return api.get<ProjectState>(`/project/${encodeURIComponent(projectName)}`, options)
}

export const deleteProject = (projectName: string) => {
  return api.delete<{ message: string }>(`/project/${encodeURIComponent(projectName)}`)
}

export const updateProjectStep = (
  projectName: string,
  data: UpdateProjectStepRequest,
  options?: RequestOptions,
): Promise<ProjectState> => {
  const key = projectStepWriteKey(projectName, data.step_key)
  const previousTail = projectStepWriteTails.get(key) ?? Promise.resolve()
  const operation = previousTail.then(async () => {
    const project = await api.put<ProjectState>(`/project/${encodeURIComponent(projectName)}/step`, data, options)
    if (typeof window !== 'undefined') {
      window.dispatchEvent(new CustomEvent<ProjectState>(PROJECT_STEP_UPDATED_EVENT, { detail: project }))
    }
    return project
  })
  const tail = operation.then(
    () => undefined,
    () => undefined,
  )

  projectStepWriteTails.set(key, tail)
  void tail.then(() => {
    if (projectStepWriteTails.get(key) === tail) projectStepWriteTails.delete(key)
  })
  return operation
}

export const getProjectPackageExportHeaders = () => getAuthHeaders()

export const exportProjectPackage = async (projectName: string): Promise<Blob> => {
  const controller = new AbortController()
  const timeout = window.setTimeout(() => controller.abort(), 1800000)
  const headers = getProjectPackageExportHeaders()

  try {
    const response = await fetch(`${API_BASE_URL}/project/${encodeURIComponent(projectName)}/package/export`, {
      headers,
      signal: controller.signal,
      credentials: 'include',
    })
    if (!response.ok) {
      const data = await response.json().catch(() => null)
      throw new Error(data?.detail || data?.message || '项目包导出失败')
    }
    return response.blob()
  } catch (error: unknown) {
    if (error instanceof DOMException && error.name === 'AbortError') {
      throw new Error('项目包导出超时，请稍后重试')
    }
    if (error instanceof TypeError && error.message === 'Failed to fetch') {
      throw new Error('项目包导出失败：无法连接后端服务，或导出过程中连接被中断。请确认后端正在运行后重试。')
    }
    throw error
  } finally {
    window.clearTimeout(timeout)
  }
}

export type PreparedProjectPackageExport = {
  filename: string
  size_bytes: number
  download_url: string
}

export const prepareProjectPackageExport = (projectName: string) => {
  return api.post<PreparedProjectPackageExport>(
    `/project/${encodeURIComponent(projectName)}/package/export/prepare`,
    undefined,
    { timeoutMs: 1800000 },
  )
}

export const resolveProjectPackageExportUrl = (projectName: string) => {
  return `${API_BASE_URL}/project/${encodeURIComponent(projectName)}/package/export`
}

export const resolveProjectPackageDownloadUrl = (downloadUrl: string) => {
  if (/^https?:\/\//i.test(downloadUrl)) {
    return downloadUrl
  }
  return `${API_BASE_URL}${downloadUrl.startsWith('/') ? downloadUrl : `/${downloadUrl}`}`
}

export const importProjectPackage = (file: File, options?: UploadProgressOptions) => {
  const formData = new FormData()
  formData.append('file', file)
  return api.postForm<{ success: boolean; message: string; project_name: string; source_project_name: string; project: ProjectState }>(
    '/project/package/import',
    formData,
    { timeoutMs: 300000, onUploadProgress: options?.onUploadProgress },
  )
}
