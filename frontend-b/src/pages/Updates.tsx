import { useEffect, useState } from 'react'
import { AlertCircle, ChevronDown, RefreshCw } from 'lucide-react'
import { getChangelog, type ChangelogEntry, type ChangelogRelease, type ChangelogSectionType } from '../api/changelog'
import { changelogTimelineVersionForIndex } from '../features/changelog/timelineVersion'

const tagMeta: Record<ChangelogSectionType, { label: string; className: string }> = {
  feature: {
    label: '新增',
    className: 'bg-violet-50 text-violet-600',
  },
  improvement: {
    label: '优化',
    className: 'bg-[#edfff3] text-[#19be6b]',
  },
  performance: {
    label: '优化',
    className: 'bg-[#edfff3] text-[#19be6b]',
  },
  bugfix: {
    label: '修复',
    className: 'bg-[#fff9e6] text-[#ff9900]',
  },
  security: {
    label: '安全',
    className: 'bg-rose-50 text-rose-600',
  },
  maintenance: {
    label: '说明',
    className: 'bg-[#eaf1fe] text-[#1472ff]',
  },
  other: {
    label: '更新',
    className: 'bg-[#eaf1fe] text-[#1472ff]',
  },
}

function countReleaseEntries(release: ChangelogRelease) {
  return release.sections.reduce((sum, section) => sum + section.entries.length, 0)
}

function formatDateParts(date: string) {
  const match = date.match(/^(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})/)
  if (!match) return { day: date || '-', year: '' }
  const [, year, month, day] = match
  return {
    day: `${month.padStart(2, '0')}-${day.padStart(2, '0')}`,
    year,
  }
}

type FlatEntry = ChangelogEntry & {
  type: ChangelogSectionType
}

function flattenEntries(release: ChangelogRelease): FlatEntry[] {
  return release.sections.flatMap((section) =>
    section.entries.map((entry) => ({
      ...entry,
      type: section.type,
    })),
  )
}

export default function Updates({ embedded = false }: { embedded?: boolean }) {
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [latestDate, setLatestDate] = useState('')
  const [totalEntries, setTotalEntries] = useState(0)
  const [releases, setReleases] = useState<ChangelogRelease[]>([])
  const [expandedEntries, setExpandedEntries] = useState<Set<string>>(new Set())

  useEffect(() => {
    let cancelled = false
    setLoading(true)
    setError('')
    getChangelog()
      .then((data) => {
        if (cancelled) return
        setLatestDate(data.latest_date || '')
        setTotalEntries(Number(data.total_entries || 0))
        setReleases(Array.isArray(data.releases) ? data.releases : [])
      })
      .catch((err) => {
        if (cancelled) return
        setError(err instanceof Error ? err.message : '更新动态加载失败')
      })
      .finally(() => {
        if (!cancelled) setLoading(false)
      })

    return () => {
      cancelled = true
    }
  }, [])

  function toggleEntry(key: string) {
    setExpandedEntries((current) => {
      const next = new Set(current)
      if (next.has(key)) next.delete(key)
      else next.add(key)
      return next
    })
  }

  return (
    <div className={`${embedded ? 'h-full min-h-0 overflow-y-auto pr-2' : 'w-full overflow-x-auto pb-16'}`}>
      {!embedded ? (
        <section className="flex min-h-[260px] w-full min-w-[760px] items-center justify-center border-b border-[#e6eaf2] px-5 text-center md:min-h-[340px]">
          <div>
            <div className="text-[14px] font-medium text-slate-500">首页 / 更新动态</div>
            <h1 className="mt-7 text-[40px] font-semibold leading-none text-slate-900 md:text-[54px]">更新动态</h1>
            <p className="mt-6 text-[15px] font-medium text-slate-500">最近更新：{latestDate || '-'}　累计记录：{totalEntries} 项</p>
          </div>
        </section>
      ) : (
        <section className="mb-5 border-b border-slate-200 pb-4">
          <div className="flex flex-wrap items-end justify-between gap-3">
            <div>
              <h2 className="text-xl font-black text-slate-900">更新动态</h2>
              <p className="mt-1 text-sm font-medium text-slate-500">查看版本变化、问题修复与体验优化</p>
            </div>
            <p className="text-xs font-bold text-slate-400">最近更新：{latestDate || '-'}　累计记录：{totalEntries} 项</p>
          </div>
        </section>
      )}

      <main className={`${embedded ? 'w-full pb-8' : 'mx-auto w-full max-w-[1200px] py-[30px]'}`}>
        {loading ? (
          <StateBlock icon="loading" title="正在读取更新动态" description="正在为你整理最近的功能变化。" />
        ) : error ? (
          <StateBlock icon="error" title="更新动态暂时无法读取" description={error} />
        ) : releases.length === 0 ? (
          <StateBlock icon="error" title="暂无更新记录" description="当前还没有可展示的更新动态。" />
        ) : (
          releases.map((release, releaseIndex) => {
            const date = formatDateParts(release.date)
            const entries = flattenEntries(release)

            return (
              <article key={`${release.date}-${releaseIndex}`} className={`flex ${embedded ? 'min-w-0' : 'min-w-[760px]'}`}>
                <div className="w-[100px] shrink-0 py-[30px] text-center">
                  <div className="text-[18px] font-semibold text-violet-600">{date.day}</div>
                  <div className="mt-1 text-[14px] font-medium text-slate-500">{date.year}</div>
                </div>

                <section className="relative w-full border-b border-l border-[#c9cfdd] px-[30px] py-[30px]">
                  <div className="absolute left-[-8px] top-[35px] h-[15px] w-[15px] rounded-full bg-violet-600" />
                  <div className="text-[18px] font-semibold leading-none text-slate-900">
                    {changelogTimelineVersionForIndex(releaseIndex, releases.length)}
                  </div>
                  <div className="mt-4 text-[14px] font-medium leading-7 text-slate-500">
                    本次更新共 {countReleaseEntries(release)} 项
                  </div>

                  <div className="mt-4 divide-y divide-dashed divide-[#d8deea] text-[14px] font-medium text-slate-700">
                    {entries.map((entry, index) => {
                      const entryKey = `${release.date}-${entry.title}-${index}`
                      const expanded = expandedEntries.has(entryKey)
                      const meta = tagMeta[entry.type] || tagMeta.other
                      return (
                        <div key={entryKey} className="py-2 first:pt-0 last:pb-0">
                          <button
                            type="button"
                            onClick={() => toggleEntry(entryKey)}
                            className="group flex w-full items-center justify-between gap-5 py-1 text-left"
                          >
                            <span className="min-w-0">
                              <span className={`mr-[5px] rounded-md px-2 py-[2px] text-[13px] font-semibold ${meta.className}`}>
                                {meta.label}
                              </span>
                              <span className="leading-8 text-slate-800">{entry.title}</span>
                            </span>
                            <span className="inline-flex shrink-0 items-center gap-1 text-[13px] font-semibold text-slate-500 transition group-hover:text-violet-600">
                              {expanded ? '收起详情' : '查看详情'}
                              <ChevronDown size={14} className={`transition ${expanded ? 'rotate-180' : ''}`} />
                            </span>
                          </button>
                          {expanded ? (
                            <div className="pb-2 pl-[51px] pr-24 text-[13px] font-medium leading-7 text-slate-500">
                              {entry.detail || '暂无详细说明。'}
                            </div>
                          ) : null}
                        </div>
                      )
                    })}
                  </div>
                </section>
              </article>
            )
          })
        )}
      </main>
    </div>
  )
}

function StateBlock({ icon, title, description }: { icon: 'loading' | 'error'; title: string; description: string }) {
  return (
    <div className="flex min-h-[360px] flex-col items-center justify-center text-center">
      <div className={`mb-5 rounded-2xl p-4 ${icon === 'loading' ? 'bg-violet-50 text-violet-600' : 'bg-rose-50 text-rose-600'}`}>
        {icon === 'loading' ? <RefreshCw className="animate-spin" size={26} /> : <AlertCircle size={26} />}
      </div>
      <div className="text-lg font-semibold text-slate-950">{title}</div>
      <p className="mt-3 max-w-md text-sm font-medium leading-6 text-slate-500">{description}</p>
    </div>
  )
}
