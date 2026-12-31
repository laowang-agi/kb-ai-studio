const RELEASES_PER_MAJOR = 10
const FIRST_MAJOR_VERSION = 1

export function formatChangelogTimelineVersion(ordinal: number) {
  const normalizedOrdinal = Number.isFinite(ordinal)
    ? Math.max(0, Math.floor(ordinal))
    : 0
  const major = FIRST_MAJOR_VERSION + Math.floor(normalizedOrdinal / RELEASES_PER_MAJOR)
  const minor = normalizedOrdinal % RELEASES_PER_MAJOR
  return `kb-口播-${major}.${minor}`
}

export function changelogTimelineVersionForIndex(index: number, releaseCount: number) {
  const normalizedCount = Number.isFinite(releaseCount)
    ? Math.max(0, Math.floor(releaseCount))
    : 0
  const normalizedIndex = Number.isFinite(index)
    ? Math.max(0, Math.floor(index))
    : 0
  return formatChangelogTimelineVersion(
    Math.max(normalizedCount - normalizedIndex - 1, 0),
  )
}
