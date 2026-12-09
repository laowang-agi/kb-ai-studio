export const WORKFLOW_RETURN_TO_PARAM = 'returnTo'

export function buildWorkflowReturnTo(projectName: string | null | undefined, step: number) {
  const params = new URLSearchParams()
  const trimmedProjectName = (projectName ?? '').trim()

  if (trimmedProjectName) {
    params.set('project', trimmedProjectName)
  }

  if (Number.isFinite(step) && step > 0) {
    params.set('step', String(step))
  }

  const query = params.toString()
  return query ? `/creation?${query}` : '/creation'
}

export function addWorkflowReturnTo(targetPath: string, returnTo: string) {
  const [pathAndSearch, hash = ''] = targetPath.split('#')
  const [pathname, search = ''] = pathAndSearch.split('?')
  const params = new URLSearchParams(search)
  params.set(WORKFLOW_RETURN_TO_PARAM, returnTo)

  const query = params.toString()
  return `${pathname}${query ? `?${query}` : ''}${hash ? `#${hash}` : ''}`
}

export function getWorkflowReturnTo(searchParams: URLSearchParams) {
  const returnTo = searchParams.get(WORKFLOW_RETURN_TO_PARAM)?.trim() ?? ''

  if (!returnTo || returnTo.startsWith('//')) {
    return ''
  }

  return returnTo.startsWith('/creation') || returnTo.startsWith('/create') ? returnTo : ''
}
