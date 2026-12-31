export type SmartEditRecoveryRecord = {
  phase?: string
  task_id?: string
  project_name?: string
  step_key?: string
} | null

type ResolveSmartEditRecoveryInput = {
  recovery: SmartEditRecoveryRecord
  projectName: string
  stepKey: string
  sourceReady: boolean
  sourceChanged: boolean
  smartEditTaskId: string
  manualTimelineTaskId: string
  manualTimelineSource: string
}

export function resolveSmartEditRecovery({
  recovery,
  projectName,
  stepKey,
  sourceReady,
  sourceChanged,
  smartEditTaskId,
  manualTimelineTaskId,
  manualTimelineSource,
}: ResolveSmartEditRecoveryInput) {
  const scoped = Boolean(
    recovery?.phase === 'processing'
    && recovery.project_name === projectName
    && recovery.step_key === stepKey
    && recovery.task_id,
  )
  if (!scoped) return { taskId: '', stale: false }

  const serverTaskId = String(
    smartEditTaskId
    || (manualTimelineSource === 'processing' ? manualTimelineTaskId : ''),
  ).trim()
  const recoveryTaskId = String(recovery?.task_id || '').trim()
  const usable = sourceReady && !sourceChanged
  const matchesServer = usable && Boolean(serverTaskId) && recoveryTaskId === serverTaskId

  return {
    taskId: matchesServer ? serverTaskId : '',
    stale: !matchesServer,
  }
}
