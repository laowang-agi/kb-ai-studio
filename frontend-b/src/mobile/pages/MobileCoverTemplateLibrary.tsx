import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  AlertCircle,
  Image as ImageIcon,
  Loader2,
  MonitorUp,
  MoreHorizontal,
  RefreshCw,
  Trash2,
} from 'lucide-react'
import { Link } from 'react-router-dom'

import {
  deleteCoverTemplate,
  listCoverTemplates,
  resolveCoverTemplateImageUrl,
  setDefaultCoverTemplate,
  type CoverTemplate,
} from '../../api/coverTemplate'
import {
  mergeCoverStyle,
  resolveTemplatePreviewCoverUrl,
} from '../../features/cover/coverShared'
import ConfirmDialogB from '../../features/feedback/ConfirmDialogB'
import { useToast } from '../../features/feedback/ToastContext'
import MobileCoverTemplatePreview from '../components/MobileCoverTemplatePreview'
import {
  reconcileMobileTemplatesAfterDelete,
  setMobileDefaultTemplate,
  sortMobileTemplates,
} from '../mobileTemplatePresentation'

function errorMessage(error: unknown, fallback: string) {
  return error instanceof Error && error.message.trim() ? error.message : fallback
}

function resolvePreviewSource(template: CoverTemplate) {
  return template.coverImagePath
    ? resolveCoverTemplateImageUrl(
      template.id,
      `${template.coverImagePath}:${template.updatedAt || ''}`,
    )
    : resolveTemplatePreviewCoverUrl(template.previewClassName)
}

export default function MobileCoverTemplateLibrary() {
  const { showError, showSuccess } = useToast()
  const requestVersion = useRef(0)
  const [templates, setTemplates] = useState<CoverTemplate[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [mutationId, setMutationId] = useState<string | null>(null)
  const [deleteTarget, setDeleteTarget] = useState<CoverTemplate | null>(null)
  const [menuTemplateId, setMenuTemplateId] = useState<string | null>(null)
  const menuContainerRef = useRef<HTMLDivElement | null>(null)
  const menuActionRef = useRef<HTMLButtonElement | null>(null)
  const menuTriggerRefs = useRef(new Map<string, HTMLButtonElement>())

  const load = useCallback(async () => {
    const version = ++requestVersion.current
    setLoading(true)
    setError('')
    try {
      const result = await listCoverTemplates()
      if (version === requestVersion.current) setTemplates(result)
    } catch (loadError) {
      if (version === requestVersion.current) {
        setError(errorMessage(loadError, '封面模板加载失败，请稍后重试。'))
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

  useEffect(() => {
    if (!menuTemplateId) return
    const openTemplateId = menuTemplateId
    const focusFrame = window.requestAnimationFrame(() => menuActionRef.current?.focus())
    const handlePointerDown = (event: PointerEvent) => {
      if (
        event.target instanceof Node
        && !menuContainerRef.current?.contains(event.target)
      ) {
        setMenuTemplateId(null)
      }
    }
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key !== 'Escape') return
      event.preventDefault()
      setMenuTemplateId(null)
      window.requestAnimationFrame(() => menuTriggerRefs.current.get(openTemplateId)?.focus())
    }

    document.addEventListener('pointerdown', handlePointerDown, true)
    document.addEventListener('keydown', handleKeyDown)
    return () => {
      window.cancelAnimationFrame(focusFrame)
      document.removeEventListener('pointerdown', handlePointerDown, true)
      document.removeEventListener('keydown', handleKeyDown)
    }
  }, [menuTemplateId])

  const sortedTemplates = useMemo(() => sortMobileTemplates(templates), [templates])

  const handleSetDefault = async (template: CoverTemplate) => {
    if (template.isDefault || mutationId) return
    setMutationId(template.id)
    try {
      await setDefaultCoverTemplate(template.id)
      setTemplates((current) => setMobileDefaultTemplate(current, template.id))
      showSuccess(`“${template.name}”已设为默认封面模板`)
    } catch (mutationError) {
      showError(errorMessage(mutationError, '设置默认封面模板失败'))
    } finally {
      setMutationId(null)
    }
  }

  const handleDelete = async () => {
    if (!deleteTarget || mutationId) return
    const target = deleteTarget
    setMutationId(target.id)
    try {
      await deleteCoverTemplate(target.id)
      setDeleteTarget(null)
      setMenuTemplateId(null)
      try {
        const version = ++requestVersion.current
        const refreshedTemplates = await listCoverTemplates()
        if (version === requestVersion.current) {
          setTemplates((current) => reconcileMobileTemplatesAfterDelete(
            current,
            target.id,
            refreshedTemplates,
          ))
          setError('')
        }
        showSuccess(`“${target.name}”已删除，默认模板已同步`)
      } catch (refreshError) {
        setTemplates((current) => reconcileMobileTemplatesAfterDelete(current, target.id))
        const message = errorMessage(
          refreshError,
          '模板已删除，但默认状态同步失败，请重新加载。',
        )
        setError(message)
        showError(message)
      }
    } catch (mutationError) {
      showError(errorMessage(mutationError, '删除封面模板失败'))
    } finally {
      setMutationId(null)
    }
  }

  return (
    <>
      <div className="mx-auto flex min-h-full w-full max-w-3xl flex-col pb-0">
        <p className="flex h-[30px] shrink-0 items-center justify-center border-b border-slate-200 px-4 text-[12px] font-medium text-slate-500">
          在手机上预览并选择默认封面样式
        </p>

        <section
          className="px-[22px] pt-5 min-[640px]:px-6"
          aria-labelledby="mobile-cover-template-list"
        >
          <h2 id="mobile-cover-template-list" className="sr-only">已保存封面模板</h2>
          {loading ? (
            <TemplateSkeleton label="正在加载封面模板" />
          ) : error ? (
            <LoadError message={error} onRetry={() => void load()} />
          ) : sortedTemplates.length ? (
            <div aria-busy={Boolean(mutationId)}>
              {sortedTemplates.map((template) => {
                const busy = mutationId === template.id
                const menuOpen = menuTemplateId === template.id
                const previewTemplate = {
                  ...template,
                  style: mergeCoverStyle(template.style),
                }
                const previewSource = resolvePreviewSource(template)
                const menuId = `mobile-cover-template-menu-${encodeURIComponent(template.id)}`

                return (
                  <article key={template.id} className="relative mb-3 border-b border-slate-200 pb-3 last:mb-0 last:pb-0">
                    <div className="relative aspect-[344/140] overflow-hidden rounded-[5px] bg-slate-100">
                      <MobileCoverTemplatePreview
                        template={previewTemplate}
                        baseImageUrl={previewSource}
                        titleText={template.previewTitleText || '封面标题'}
                        className="h-full w-full"
                        compositionClassName="absolute left-0 top-1/2 aspect-[9/16] w-full -translate-y-1/2"
                      />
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
                      <div
                        ref={menuOpen ? menuContainerRef : undefined}
                        className="relative flex shrink-0 items-center"
                      >
                        <button
                          type="button"
                          ref={(element) => {
                            if (element) menuTriggerRefs.current.set(template.id, element)
                            else menuTriggerRefs.current.delete(template.id)
                          }}
                          aria-label={`管理封面模板：${template.name}`}
                          aria-haspopup="menu"
                          aria-expanded={menuOpen}
                          aria-controls={menuOpen ? menuId : undefined}
                          onClick={() => setMenuTemplateId(menuOpen ? null : template.id)}
                          onKeyDown={(event) => {
                            if (event.key !== 'ArrowDown') return
                            event.preventDefault()
                            setMenuTemplateId(template.id)
                          }}
                          disabled={Boolean(mutationId)}
                          className="flex h-11 w-11 shrink-0 items-center justify-center rounded-lg text-slate-500 transition active:bg-slate-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-violet-400 disabled:opacity-45"
                        >
                          <MoreHorizontal size={20} aria-hidden="true" />
                        </button>
                        {menuOpen && (
                          <div
                            id={menuId}
                            role="menu"
                            aria-label={`${template.name}模板操作`}
                            className="absolute bottom-10 right-0 z-20 w-32 overflow-hidden rounded-lg border border-slate-200 bg-white py-1 shadow-xl"
                          >
                            <button
                              ref={menuActionRef}
                              type="button"
                              role="menuitem"
                              onClick={() => {
                                setMenuTemplateId(null)
                                setDeleteTarget(template)
                              }}
                              className="flex h-11 w-full items-center gap-2 px-3 text-left text-[13px] font-medium text-rose-600 transition active:bg-rose-50 focus-visible:bg-rose-50 focus-visible:outline-none"
                            >
                              <Trash2 size={15} aria-hidden="true" />
                              删除模板
                            </button>
                          </div>
                        )}
                      </div>
                      ) : null}
                    </div>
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
          <span className="min-w-0 flex-1 truncate">文字图层、拖拽与完整样式编辑请使用电脑端</span>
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
        title="删除封面模板"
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
          <div className="aspect-[344/140] animate-pulse rounded-[5px] bg-slate-200" />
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
        <ImageIcon size={24} aria-hidden="true" />
      </span>
      <p className="mt-4 text-sm font-semibold text-slate-800">还没有封面模板</p>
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
