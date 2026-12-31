import type { ProjectState } from '../../api/project'

function isNotFoundError(error: unknown) {
  return Boolean(
    error
    && typeof error === 'object'
    && 'status' in error
    && error.status === 404,
  )
}

export async function ensureRequestedMobileCreationProject(
  projects: ProjectState[],
  requestedProjectName: string | null,
  loadProject: (projectName: string) => Promise<ProjectState>,
) {
  const projectName = String(requestedProjectName || '').trim()
  if (!projectName || projects.some((project) => project.project_name === projectName)) {
    return projects
  }

  try {
    const requestedProject = await loadProject(projectName)
    if (requestedProject?.project_name !== projectName) {
      throw new Error(`项目“${projectName}”返回了无效数据`)
    }
    return [requestedProject, ...projects]
  } catch (error) {
    if (isNotFoundError(error)) return projects
    throw error
  }
}

export function normalizeMobileCreationSearchParams(
  currentSearch: string,
  projectName: string | null,
  step: number,
) {
  const nextParams = new URLSearchParams(currentSearch)
  if (projectName) nextParams.set('project', projectName)
  else nextParams.delete('project')
  nextParams.set('step', String(step))
  return nextParams
}
