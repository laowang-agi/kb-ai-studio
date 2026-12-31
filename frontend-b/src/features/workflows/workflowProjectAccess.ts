import type { ProjectState } from '../../api/project'
import type { WorkflowItem, WorkflowRun } from '../../api/workflows'

type WorkflowManagedProject = Pick<ProjectState, 'batch_running' | 'project_status' | 'status'>

const RESULT_PROJECT_STATUSES = new Set(['completed', 'cancelled'])

export function isWorkflowManagedProject(project?: WorkflowManagedProject | null): boolean {
  return Boolean(
    project?.batch_running
      || project?.project_status === 'batch_running'
      || project?.status === 'batch_running',
  )
}

export function getEditableWorkflowProjects<T extends WorkflowManagedProject>(projects: T[]): T[] {
  return projects.filter((project) => !isWorkflowManagedProject(project))
}

export function resolveEditableProjectName(
  projects: ProjectState[],
  requestedProjectName?: string | null,
): string | null {
  const editableProjects = getEditableWorkflowProjects(projects)
  const requestedName = requestedProjectName?.trim() || ''
  if (requestedName && editableProjects.some((project) => project.project_name === requestedName)) {
    return requestedName
  }

  const requestedProject = projects.find((project) => project.project_name === requestedName)
  const sourceProjectName = requestedProject?.batch_context?.run?.source_project_name?.trim() || ''
  if (sourceProjectName && editableProjects.some((project) => project.project_name === sourceProjectName)) {
    return sourceProjectName
  }

  return editableProjects[0]?.project_name ?? null
}

export function workflowQueueProjectTarget(run: WorkflowRun, item: WorkflowItem): string | null {
  if (RESULT_PROJECT_STATUSES.has(String(item.status || '').toLowerCase())) {
    return item.project_name?.trim() || null
  }
  return run.source_project_name?.trim() || null
}

export function workflowQueueProjectActionLabel(item: WorkflowItem): string {
  const status = String(item.status || '').toLowerCase()
  if (status === 'completed') return '查看成果'
  if (status === 'cancelled') return '查看项目'
  return '继续添加'
}

export function workflowQueueOpensResultProject(item: WorkflowItem): boolean {
  return RESULT_PROJECT_STATUSES.has(String(item.status || '').toLowerCase())
}
