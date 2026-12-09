import api from './client'

export type ChangelogEntry = {
  title: string
  detail: string
}

export type ChangelogSectionType =
  | 'feature'
  | 'bugfix'
  | 'performance'
  | 'improvement'
  | 'security'
  | 'maintenance'
  | 'other'

export type ChangelogSection = {
  title: string
  type: ChangelogSectionType
  entries: ChangelogEntry[]
}

export type ChangelogRelease = {
  date: string
  version?: string
  sections: ChangelogSection[]
}

export type ChangelogResponse = {
  version: string
  latest_date: string
  total_entries: number
  section_counts: Record<string, number>
  releases: ChangelogRelease[]
}

export async function getChangelog() {
  return api.get<ChangelogResponse>('/api/changelog', { timeoutMs: 10000 })
}
