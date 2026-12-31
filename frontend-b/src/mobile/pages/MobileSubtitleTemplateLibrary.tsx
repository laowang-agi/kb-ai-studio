import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  AlertCircle,
  Captions,
  Loader2,
  MonitorUp,
  MoreHorizontal,
  RefreshCw,
  Trash2,
} from 'lucide-react'
import { Link } from 'react-router-dom'

import {
  deleteSubtitleTemplate,
  listSubtitleTemplates,
  setDefaultSubtitleTemplate,
  type SubtitleTemplate,
} from '../../api/subtitleTemplate'
import ConfirmDialogB from '../../features/feedback/ConfirmDialogB'
import { useToast } from '../../features/feedback/ToastContext'
import SubtitleTemplatePreviewCard from '../../features/subtitle/SubtitleTemplatePreviewCard'
import {
  removeMobileTemplate,
  setMobileDefaultTemplate,
  sortMobileTemplates,
} from '../mobileTemplatePresentation'

function errorMessage(error: unknown, fallback: string) {
  return error instanceof Error && error.message.trim() ? error.message : fallback
}

export default function MobileSubtitleTemplateLibrary() {
  const { showError, showSuccess } = useToast()
  const requestVersion = useRef(0)
  const [templates, setTemplates] = useState<SubtitleTemplate[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [mutationId, setMutationId] = useState<string | null>(null)
  const [deleteTarget, setDeleteTarget] = useState<SubtitleTemplate | null>(null)
  const [menuTemplateId, setMenuTemplateId] = useState<string | null>(null)

  const load = useCallback(async () => {
    const version = ++requestVersion.current
    setLoading(true)
    setError('')
    try {
      const result = await listSubtitleTemplates()
      if (version === requestVersion.current) setTemplates(result)
    } catch (loadError) {
      if (version === requestVersion.current) {
        setError(errorMessage(loadError, '字幕模板加载失败，请稍后重试。'))
      }
    } finally {
      if (version === requestVersion.current) setLoading(false)
    }
  }, [])

  useEffect(() => {
    void load()
    return () => {
      requestVersion.current += 1
    }
  }, [load])

  const sortedTemplates = useMemo(() => sortMobileTemplates(templates), [templates])

  const handleSetDefault = async (template: SubtitleTemplate) => {
    if (template.isDefault || mutationId) return
    setMutationId(template.id)
    try {
      await setDefaultSubtitleTemplate(template.id)
      setTemplates((current) => setMobileDefaultTemplate(current, template.id))
      showSuccess(`“${template.name}”已设为默认字幕模板`)
    } catch (mutationError) {
      showError(errorMessage(mutationError, '设置默认字幕模板失败'))
    } finally {
      setMutationId(null)
    }
  }

  const handleDelete = async () => {
    if (!deleteTarget || mutationId) return
    const target = deleteTarget
    setMutationId(target.id)
    try {
      await deleteSubtitleTemplate(target.id)
      setTemplates((current) => removeMobileTemplate(current, target.id))
      setDeleteTarget(null)
      showSuccess(`“${target.name}”已删除`)
    } catch (mutationError) {
      showError(errorMessage(mutationError, '删除字幕模板失败'))
    } finally {
      setMutationId(null)
    }
  }

  return (
    <>
      <div className="mx-auto flex min-h-[calc(100dvh-max(20px,env(safe-area-inset-top))-122px-env(safe-area-inset-bottom))] w-full max-w-3xl flex-col pb-0">
        <p className="flex h-[30px] shrink-0 items-center justify-center border-b border-slate-200 px-4 text-[12px] font-medium text-slate-500">
          在手机上预览并选择默认字幕样式
        </p>

        <section
          className="px-[21px] pt-6 min-[640px]:px-6"
          aria-labelledby="mobile-subtitle-template-list"
        >
          <h2 id="mobile-subtitle-template-list" className="sr-only">已保存字幕模板</h2>
          {loading ? (
            <TemplateSkeleton label="正在加载字幕模板" />
          ) : error ? (
            <LoadError message={error} onRetry={() => void load()} />
          ) : sortedTemplates.length ? (
            <div aria-busy={Boolean(mutationId)}>
              {sortedTemplates.map((template) => {
                const busy = mutationId === template.id
                const menuOpen = menuTemplateId === template.id
                return (
                  <article key={template.id} className="relative mb-4 border-b border-slate-200 pb-3 last:mb-0 last:pb-0">
                    <div className="pointer-events-none h-[135px] select-none overflow-hidden rounded-[5px] bg-black [&>div]:h-full [&>div]:rounded-none [&>div]:border-0 [&>div]:shadow-none [&>div]:hover:translate-y-0 [&>div]:hover:shadow-none [&>div>div:first-child]:!aspect-[347/135] [&>div>div:last-child]:hidden">
                      <SubtitleTemplatePreviewCard template={{ ...template, isDefault: false }} />
                    </div>
                    <div className="flex h-[45px] items-center gap-2">
                      <h3 className="min-w-0 flex-1 truncate text-[16px] font-semibold text-slate-950">
                        {template.name}
                      </h3>
                      {template.isDefault ? (
                        <span className="inline-flex h-6 shrink-0 items-center rounded bg-violet-50 px-2 text-[11px] font-medium text-violet-600">
                          当前默认
                        </span>
                      ) : (
                        <button
                          type="button"
                          onClick={() => void handleSetDefault(template)}
                          disabled={Boolean(mutationId)}
                          className="inline-flex h-11 shrink-0 items-center justify-center text-[12px] font-medium text-violet-600 disabled:opacity-45"
                        >
                          <span className="inline-flex h-8 items-center justify-center rounded border border-violet-400 bg-white px-2.5 transition active:bg-violet-50">
                            {busy ? (
                              <Loader2 size={14} className="mr-1 animate-spin" aria-hidden="true" />
                            ) : null}
                            {busy ? '设置中' : '设为默认'}
                          </span>
                        </button>
                      )}
                      {!template.isSystem ? (
                        <button
                          type="button"
                          aria-label={`管理字幕模板：${template.name}`}
                          onClick={() => setMenuTemplateId(menuOpen ? null : template.id)}
                          disabled={Boolean(mutationId)}
                          className="flex h-11 w-11 shrink-0 items-center justify-center text-slate-500 disabled:opacity-45"
                        >
                          <MoreHorizontal size={20} aria-hidden="true" />
                        </button>
                      ) : null}
                    </div>
                    {menuOpen && !template.isSystem && (
                      <div className="absolute bottom-12 right-0 z-20 w-28 overflow-hidden rounded-lg border border-slate-200 bg-white py-1 shadow-xl">
                        <button
                          type="button"
                          onClick={() => {
                            setMenuTemplateId(null)
                            setDeleteTarget(template)
                          }}
                          className="flex h-11 w-full items-center gap-2 px-3 text-left text-[13px] font-medium text-rose-600 active:bg-rose-50"
                        >
                          <Trash2 size={15} aria-hidden="true" />
                          删除模板
                        </button>
                      </div>
                    )}
                  </article>
                )
              })}
            </div>
          ) : (
            <EmptyState />
          )}
        </section>

        <div className="mt-auto flex min-h-[47px] items-center gap-2 border-y border-violet-100 bg-violet-50/70 px-5 text-[11px] font-medium text-slate-500">
          <MonitorUp size={19} className="shrink-0 text-violet-600" aria-hidden="true" />
          <span className="min-w-0 flex-1 truncate">字体、描边与位置等完整编辑请使用电脑端</span>
          <Link
            to="/download"
            className="flex h-11 shrink-0 items-center px-0.5 text-[11px] font-medium text-violet-600"
          >
            <span className="flex h-8 items-center rounded border border-violet-400 bg-white px-2.5">
              打开桌面版下载
            </span>
          </Link>
        </div>
      </div>

      <ConfirmDialogB
        open={Boolean(deleteTarget)}
        title="删除字幕模板"
        description={deleteTarget
          ? `确定删除“${deleteTarget.name}”吗？删除后，创作流程中将不再显示这个模板。`
          : undefined}
        confirmLabel="确认删除"
        busyLabel="删除中..."
        busy={Boolean(deleteTarget && mutationId === deleteTarget.id)}
        tone="danger"
        onCancel={() => {
          if (!mutationId) setDeleteTarget(null)
        }}
        onConfirm={handleDelete}
      />
    </>
  )
}

function TemplateSkeleton({ label }: { label: string }) {
  return (
    <div
      className="space-y-4"
      role="status"
      aria-label={label}
    >
      {[0, 1, 2].map((item) => (
        <div key={item} className="border-b border-slate-200 pb-3">
          <div className="aspect-[347/135] animate-pulse rounded-[5px] bg-slate-200" />
          <div className="flex h-[45px] items-center justify-between">
            <div className="h-4 w-28 animate-pulse rounded bg-slate-200" />
            <div className="h-7 w-20 animate-pulse rounded bg-slate-100" />
          </div>
        </div>
      ))}
    </div>
  )
}

function LoadError({ message, onRetry }: { message: string; onRetry: () => void }) {
  return (
    <div className="border-y border-rose-100 bg-rose-50/60 px-1 py-7 text-center" role="alert">
      <AlertCircle size={26} className="mx-auto text-rose-500" aria-hidden="true" />
      <p className="mx-auto mt-3 max-w-md text-sm font-normal leading-6 text-rose-700">{message}</p>
      <button
        type="button"
        onClick={onRetry}
        className="mt-4 inline-flex min-h-11 items-center justify-center gap-2 rounded-xl border border-rose-200 bg-white px-5 text-sm font-semibold text-rose-700 transition active:scale-[0.98] active:bg-rose-50 focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-rose-100"
      >
        <RefreshCw size={17} aria-hidden="true" />
        重新加载
      </button>
    </div>
  )
}

function EmptyState() {
  return (
    <div className="border-y border-dashed border-slate-300 py-10 text-center">
      <span className="mx-auto flex h-12 w-12 items-center justify-center rounded-2xl bg-slate-100 text-slate-400">
        <Captions size={24} aria-hidden="true" />
      </span>
      <p className="mt-4 text-sm font-semibold text-slate-800">还没有字幕模板</p>
      <p className="mx-auto mt-1 max-w-sm text-xs font-medium leading-5 text-slate-500">
        请先在电脑端创作流程中保存模板，保存后即可在手机上预览和管理。
      </p>
      <Link
        to="/download"
        className="mt-4 inline-flex min-h-11 items-center justify-center rounded-xl px-4 text-sm font-semibold text-violet-700 transition active:bg-violet-50 focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-violet-100"
      >
        获取电脑客户端
      </Link>
    </div>
  )
}
