import {
  BookText,
  ChevronRight,
  Copy,
  Crosshair,
  Plus,
  RefreshCw,
  ShieldAlert,
  SquarePen,
  type LucideProps,
} from 'lucide-react'
import type { ComponentType } from 'react'
import { useCallback, useEffect, useState } from 'react'
import { Link, useLocation } from 'react-router-dom'

import { listBenchmarkLibraries } from '../../api/benchmark'
import {
  listForbiddenWordDictionary,
  listForbiddenWordTemplateNames,
  listRewriteTemplateNames,
  listTitleTemplateNames,
} from '../../api/settings'
import { listStyleTemplates } from '../../api/styleTemplate'
import ModalPortal from '../../features/feedback/ModalPortal'
import { getWorkflowReturnTo } from '../../features/navigation/workflowReturn'
import {
  buildMobileTemplateEditorPath,
  MOBILE_TEMPLATE_CATEGORIES,
  type MobileTemplateCategoryKey,
} from './mobileSettingsPresentation'

const categoryIcons = {
  benchmark: Crosshair,
  style: SquarePen,
  rewrite: Copy,
  title: HashtagCircle,
  forbidden: ShieldAlert,
  dictionary: BookText,
} satisfies Record<MobileTemplateCategoryKey, ComponentType<LucideProps>>

const categoryLoaders = {
  benchmark: async () => (await listBenchmarkLibraries()).length,
  style: async () => (await listStyleTemplates()).length,
  rewrite: async () => (await listRewriteTemplateNames()).length,
  title: async () => (await listTitleTemplateNames()).length,
  forbidden: async () => (await listForbiddenWordTemplateNames()).length,
  dictionary: async () => (await listForbiddenWordDictionary()).length,
} satisfies Record<MobileTemplateCategoryKey, () => Promise<number>>

type CategoryCountState = Partial<Record<MobileTemplateCategoryKey, number>>

function HashtagCircle({
  size = 24,
  strokeWidth = 2,
  ...props
}: LucideProps) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={strokeWidth}
      strokeLinecap="round"
      strokeLinejoin="round"
      {...props}
    >
      <circle cx="12" cy="12" r="9.5" />
      <path d="M9.25 7.75 8.5 16.25M15.5 7.75l-.75 8.5M7.5 10.25h9M7 13.75h9" />
    </svg>
  )
}

export default function MobileAiTemplateCategories() {
  const { search } = useLocation()
  const returnTo = getWorkflowReturnTo(new URLSearchParams(search))
  const [counts, setCounts] = useState<CategoryCountState>({})
  const [failedKeys, setFailedKeys] = useState<MobileTemplateCategoryKey[]>([])
  const [loading, setLoading] = useState(true)

  const loadCounts = useCallback(async () => {
    setLoading(true)
    setFailedKeys([])

    const entries = await Promise.all(
      MOBILE_TEMPLATE_CATEGORIES.map(async (category) => {
        try {
          return {
            key: category.key,
            count: await categoryLoaders[category.key](),
            failed: false,
          }
        } catch {
          return {
            key: category.key,
            count: 0,
            failed: true,
          }
        }
      }),
    )

    setCounts(Object.fromEntries(
      entries
        .filter((entry) => !entry.failed)
        .map((entry) => [entry.key, entry.count]),
    ))
    setFailedKeys(entries.filter((entry) => entry.failed).map((entry) => entry.key))
    setLoading(false)
  }, [])

  useEffect(() => {
    void loadCounts()
  }, [loadCounts])

  return (
    <div className="flex min-h-[calc(100dvh-max(20px,env(safe-area-inset-top))-122px-env(safe-area-inset-bottom))] flex-col pb-0">
      <ModalPortal>
        <div className="pointer-events-none fixed inset-x-0 top-[max(28px,calc(env(safe-area-inset-top)+8px))] z-20 mx-auto h-14 w-full max-w-[1023px]">
          <Link
            to={buildMobileTemplateEditorPath('rewrite', 'new', returnTo)}
            replace={Boolean(returnTo)}
            aria-label="新建仿写模板"
            className="pointer-events-auto absolute right-3 top-0 flex h-14 w-12 items-center justify-center text-violet-600 transition active:scale-95 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-violet-200"
          >
            <Plus size={25} strokeWidth={2} aria-hidden="true" />
          </Link>
        </div>
      </ModalPortal>

      <p className="flex h-[57px] shrink-0 items-center border-b border-slate-200 px-5 text-[13px] font-normal text-slate-500">
        选择一类模板进行查看、新建和编辑
      </p>

      {failedKeys.length > 0 && (
        <section
          role="status"
          className="mx-5 mt-3 flex items-center gap-3 rounded-lg border border-amber-200 bg-amber-50 px-3 py-2.5"
        >
          <div className="min-w-0 flex-1">
            <p className="text-[13px] font-semibold text-amber-900">部分数量暂未加载</p>
            <p className="mt-0.5 text-xs leading-5 text-amber-700">
              分类仍可进入，打开后会重新请求真实数据。
            </p>
          </div>
          <button
            type="button"
            onClick={() => void loadCounts()}
            className="flex min-h-11 shrink-0 items-center gap-1.5 rounded-xl px-3 text-xs font-semibold text-amber-800 transition active:bg-amber-100 focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-amber-200"
          >
            <RefreshCw size={15} aria-hidden="true" />
            重试
          </button>
        </section>
      )}

      <section
        aria-busy={loading}
        className="px-5"
      >
        {MOBILE_TEMPLATE_CATEGORIES.map((category) => {
          const Icon = categoryIcons[category.key]
          const count = counts[category.key]
          const failed = failedKeys.includes(category.key)

          return (
            <Link
              key={category.key}
              to={buildMobileTemplateEditorPath(category.key, undefined, returnTo)}
              replace={Boolean(returnTo)}
              className="flex h-[75px] items-center gap-4 border-b border-slate-200 transition active:bg-white focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-violet-100"
            >
              <span className="flex h-10 w-10 shrink-0 items-center justify-center text-violet-600">
                <Icon size={29} strokeWidth={1.85} aria-hidden="true" />
              </span>
              <span className="min-w-0 flex-1 truncate text-[16px] font-semibold text-slate-950">
                {category.label}
              </span>
              <span className="flex shrink-0 items-center gap-3">
                {loading ? (
                  <span
                    className="h-4 w-9 animate-pulse rounded bg-slate-200"
                    aria-label={`正在加载${category.label}数量`}
                  />
                ) : (
                  <span className={`text-[12px] font-normal tabular-nums ${
                    failed ? 'text-slate-300' : 'text-slate-500'
                  }`}>
                    {failed ? '—' : `${count ?? 0} ${category.countUnit}`}
                  </span>
                )}
                <ChevronRight size={20} strokeWidth={1.7} className="text-slate-400" aria-hidden="true" />
              </span>
            </Link>
          )
        })}
      </section>

      <Link
        to="/download"
        className="mt-auto flex min-h-12 items-center justify-center border-t border-slate-100 px-4 text-[11px] font-medium text-slate-400 transition active:bg-slate-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-slate-200"
      >
        复杂批量导入请使用电脑端
      </Link>
    </div>
  )
}
