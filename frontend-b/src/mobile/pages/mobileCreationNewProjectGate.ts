export function shouldOpenNewProjectDialog({
  loading,
  requested,
  noticeAcknowledged,
  noticeAcceptedThisSession,
}: {
  loading: boolean
  requested: boolean
  noticeAcknowledged: boolean
  noticeAcceptedThisSession: boolean
}) {
  return (
    !loading
    && requested
    && (noticeAcknowledged || noticeAcceptedThisSession)
  )
}
