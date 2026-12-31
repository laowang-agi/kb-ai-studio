import { useEffect, useMemo, useRef, useState, type ChangeEvent } from 'react'
import { useNavigate, useParams } from 'react-router-dom'
import {
  deleteProject,
  getProjectPackageExportHeaders,
  importProjectPackage,
  prepareProjectPackageExport,
  resolveProjectPackageDownloadUrl,
} from '../api/project'
import {
  getProjectsSummary,
  hasPlayableProjectVideo,
  resolveProjectCoverUrl,
  resolveProjectFinalVideoUrl,
  type ProjectSummary,
} from '../api/works'
import { useToast } from '../features/feedback/ToastContext'
import ControlCenterLayout, {
  type ControlCenterNavItem,
} from '../features/layout/ControlCenterLayout'
import ModalPortal from '../features/feedback/ModalPortal'
import {
  UploadProgressModal,
  createInitialUploadProgressFromSize,
  toUploadProgressView,
  type UploadProgressView,
} from '../features/feedback/UploadProgress'
import { saveUrlToFile } from '../features/settings/templatePackageDownload'
import { workflowSteps } from '../features/workflow/data'
import LazyThumb from '../components/common/LazyThumb'
import { isWorkflowManagedProject } from '../features/workflows/workflowProjectAccess'

type SectionKey = 'all' | 'draft' | 'published'

const WORKFLOW_STEP_KEYS = [
  'step1_copywriting',
  'step2_tts',
  'step3_metahuman',
  'step4_smart_edit',
  'step5_subtitle',
  'step6_bgm',
  'step7_cover',
  'step8_publish',
] as const

const navItems: ControlCenterNavItem[] = [
  { key: 'all', label: '全部作品', icon: 'fa-layer-group' },
  { key: 'draft', label: '草稿箱', icon: 'fa-box-archive' },
  { key: 'published', label: '已发布', icon: 'fa-share-from-square' },
]

function statusLabelStyle(label: string) {
  switch (label) {
    case '已发布':
      return 'bg-gradient-to-r from-purple-500 to-pink-500 text-white border-transparent'
    case '待发布':
      return 'bg-emerald-100 text-emerald-700 border-emerald-200'
    case '发布失败':
      return 'bg-red-100 text-red-600 border-red-200'
    default:
      return 'bg-blue-100 text-blue-700 border-blue-200'
  }
}

function isPublishResultSuccess(status: string) {
  return ['success', 'succeeded', 'completed', '成功', '已发布'].includes(String(status || '').trim().toLowerCase())
}

export default function WorksManagement() {
  const navigate = useNavigate()
  const { projectName: routeProjectNameParam } = useParams<{ projectName?: string }>()
  const routeProjectName = routeProjectNameParam?.trim() || ''
  const { showError, showSuccess } = useToast()
  const [section, setSection] = useState<SectionKey>('all')
  const [searchQuery, setSearchQuery] = useState('')
  const [items, setItems] = useState<ProjectSummary[]>([])
  const [loading, setLoading] = useState(false)
  const [detailItem, setDetailItem] = useState<ProjectSummary | null>(null)
  const [deleteTarget, setDeleteTarget] = useState<ProjectSummary | null>(null)
  const [deleteBusy, setDeleteBusy] = useState(false)
  const [clearOpen, setClearOpen] = useState(false)
  const [clearBusy, setClearBusy] = useState(false)
  const [importing, setImporting] = useState(false)
  const [importUploadProgress, setImportUploadProgress] = useState<UploadProgressView | null>(null)
  const [exportingProjectName, setExportingProjectName] = useState('')
  const [downloadingVideoProjectName, setDownloadingVideoProjectName] = useState('')
  const importFileRef = useRef<HTMLInputElement | null>(null)

  useEffect(() => {
    void loadItems()
  }, [])

  useEffect(() => {
    if (!routeProjectName || !items.length) return
    const matched = items.find(
      (item) => !isWorkflowManagedProject(item) && item.project_name === routeProjectName,
    )
    if (matched) {
      setDetailItem(matched)
    }
  }, [items, routeProjectName])

  function closeDetailModal() {
    setDetailItem(null)
    if (routeProjectName) {
      navigate('/works', { replace: true })
    }
  }

  async function loadItems() {
    setLoading(true)
    try {
      setItems(await getProjectsSummary())
    } catch (error) {
      showError(error instanceof Error ? error.message : '加载作品列表失败')
    } finally {
      setLoading(false)
    }
  }

  const sectionItems = useMemo(() => {
    const visibleItems = items.filter((item) => !isWorkflowManagedProject(item))
    if (section === 'draft')
      return visibleItems.filter((item) => item.status_label !== '已发布')
    if (section === 'published')
      return visibleItems.filter((item) => item.status_label === '已发布')
    return visibleItems
  }, [items, section])

  const filteredItems = useMemo(() => {
    const keyword = searchQuery.trim().toLowerCase()
    if (!keyword) return sectionItems
    return sectionItems.filter((item) => {
      const title = (item.publish_title || '').toLowerCase()
      const project = item.project_name.toLowerCase()
      return title.includes(keyword) || project.includes(keyword)
    })
  }, [searchQuery, sectionItems])

  const sectionTitle = useMemo(() => {
    switch (section) {
      case 'draft':
        return '草稿箱'
      case 'published':
        return '已发布的作品'
      default:
        return '全部作品'
    }
  }, [section])

  const emptyTitle = useMemo(() => {
    switch (section) {
      case 'draft':
        return '草稿箱还是空的'
      case 'published':
        return '还没有已发布的作品'
      default:
        return '还没有作品'
    }
  }, [section])

  const emptyDescription = useMemo(() => {
    switch (section) {
      case 'draft':
        return '未成功发布的作品都会保存在这里，可以继续编辑或重新发布。'
      case 'published':
        return '发布成功的作品会集中显示在这里，方便复盘和管理。'
      default:
        return '新建或继续口播项目后，作品记录会显示在这里。'
    }
  }, [section])

  const hasActiveSearch = Boolean(searchQuery.trim())
  const canClearSection = section !== 'all' && !hasActiveSearch

  async function confirmDelete() {
    if (!deleteTarget) return
    setDeleteBusy(true)
    try {
      await deleteProject(deleteTarget.project_name)
      setItems((current) =>
        current.filter((item) => item.project_name !== deleteTarget.project_name),
      )
      showSuccess(`作品「${deleteTarget.project_name}」已删除`)
      setDeleteTarget(null)
      if (detailItem?.project_name === deleteTarget.project_name) {
        setDetailItem(null)
      }
      if (routeProjectName === deleteTarget.project_name) {
        navigate('/works', { replace: true })
      }
    } catch (error) {
      showError(error instanceof Error ? error.message : '删除失败')
    } finally {
      setDeleteBusy(false)
    }
  }

  async function confirmClearAll() {
    setClearBusy(true)
    try {
      const targets = [...filteredItems]
      for (const item of targets) {
        await deleteProject(item.project_name)
      }
      setItems((current) =>
        current.filter((item) => !targets.some((t) => t.project_name === item.project_name)),
      )
      setClearOpen(false)
      setDetailItem(null)
      setDeleteTarget(null)
      showSuccess(`已清空 ${targets.length} 个作品`)
    } catch (error) {
      showError(error instanceof Error ? error.message : '清空失败')
    } finally {
      setClearBusy(false)
    }
  }

  async function handleImportProjectPackage(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0]
    event.target.value = ''
    if (!file) return
    setImporting(true)
    setImportUploadProgress(createInitialUploadProgressFromSize(file.size))
    try {
      const result = await importProjectPackage(file, {
        onUploadProgress: (progress) => setImportUploadProgress(toUploadProgressView(progress)),
      })
      await loadItems()
      showSuccess(result.message || `已导入项目「${result.project_name}」`)
    } catch (error) {
      showError(getProjectPackageErrorMessage(error, '项目包导入失败'))
    } finally {
      setImporting(false)
      setImportUploadProgress(null)
    }
  }

  async function handleExportProjectPackage(projectName: string) {
    setExportingProjectName(projectName)
    try {
      const prepared = await prepareProjectPackageExport(projectName)
      const stamp = new Date().toISOString().slice(0, 19).replace(/[:T]/g, '-')
      const result = await saveUrlToFile(
        resolveProjectPackageDownloadUrl(prepared.download_url),
        prepared.filename || `${projectName}-${stamp}.kbproj`,
        'Project Package',
        ['.kbproj'],
        { headers: getProjectPackageExportHeaders() },
      )
      if (result !== 'cancelled') {
        showSuccess('项目包导出已开始，浏览器会自动下载')
      }
    } catch (error) {
      showError(getProjectPackageErrorMessage(error, '项目包导出失败'))
    } finally {
      setExportingProjectName('')
    }
  }

  async function handleDownloadFinalVideo(item: ProjectSummary) {
    if (!hasPlayableProjectVideo(item)) return
    setDownloadingVideoProjectName(item.project_name)
    try {
      const safeTitle = (item.publish_title || item.project_name)
        .trim()
        .replace(/[\\/:*?"<>|]+/g, '_') || item.project_name
      const filename = safeTitle.toLowerCase().endsWith('.mp4') ? safeTitle : `${safeTitle}.mp4`
      const result = await saveUrlToFile(
        resolveProjectFinalVideoUrl(item.project_name),
        filename,
        'MP4 Video',
        ['.mp4'],
        { headers: getProjectPackageExportHeaders() },
      )
      if (result !== 'cancelled') {
        showSuccess('成片下载已开始')
      }
    } catch (error) {
      showError(getProjectPackageErrorMessage(error, '成片下载失败'))
    } finally {
      setDownloadingVideoProjectName('')
    }
  }

  const layoutBusy = deleteBusy || clearBusy || importing || Boolean(exportingProjectName)

  return (
    <ControlCenterLayout
      title="作品管理"
      subtitle="口播创作作品库"
      menuTitle="作品分类"
      navItems={navItems}
      activeKey={section}
      onBack={() => navigate('/')}
      onSelect={(key) => setSection(key as SectionKey)}
      busy={layoutBusy}
      busyTitle="处理中"
      busyDetail="正在执行操作，请稍候..."
      showHeader={false}
    >
      <div className="animate-fade-in flex flex-col h-full">
        <div className="flex flex-wrap items-center justify-between gap-3 mb-5 border-b border-slate-200 pb-4">
          <div>
            <h3 className="text-lg font-black text-slate-900 flex items-center gap-2">
              <i className="fa-solid fa-clapperboard text-purple-500"></i> {sectionTitle}
            </h3>
            <p className="text-xs font-medium text-slate-500 mt-1">
              共 {filteredItems.length} 个作品
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <div className="relative">
              <i className="fa-solid fa-magnifying-glass pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-xs text-slate-400"></i>
              <input
                type="text"
                value={searchQuery}
                onChange={(event) => setSearchQuery(event.target.value)}
                placeholder="搜索作品标题或项目名..."
                aria-label="搜索作品标题或项目名"
                className="h-9 w-52 rounded-lg border border-slate-200 bg-white pl-8 pr-7 text-xs font-bold text-slate-700 outline-none transition placeholder:font-medium placeholder:text-slate-400 focus:border-violet-400 focus:ring-2 focus:ring-violet-500/15"
              />
              {searchQuery ? (
                <button
                  type="button"
                  onClick={() => setSearchQuery('')}
                  aria-label="清空搜索"
                  className="absolute right-2 top-1/2 flex h-5 w-5 -translate-y-1/2 items-center justify-center rounded text-slate-400 transition hover:bg-slate-100 hover:text-slate-600"
                >
                  <i className="fa-solid fa-xmark text-[11px]"></i>
                </button>
              ) : null}
            </div>
            <input
              ref={importFileRef}
              type="file"
              accept=".kbproj,.zip,application/zip"
              className="hidden"
              onChange={handleImportProjectPackage}
            />
            <button
              type="button"
              onClick={() => importFileRef.current?.click()}
              disabled={importing}
              className="flex h-9 items-center gap-2 rounded-lg border border-slate-200 bg-white px-4 text-sm font-bold text-slate-700 transition hover:border-violet-200 hover:bg-violet-50 hover:text-violet-700 disabled:cursor-not-allowed disabled:opacity-60"
            >
              <i className={`fa-solid ${importing ? 'fa-spinner fa-spin' : 'fa-file-import'}`}></i>
              {importing ? '导入中...' : '导入项目包'}
            </button>
            <button
              type="button"
              onClick={() => navigate('/creation?queue=open')}
              className="flex h-9 items-center gap-2 rounded-lg border border-violet-200 bg-violet-50 px-4 text-sm font-bold text-violet-700 transition hover:border-violet-300 hover:bg-violet-100"
            >
              <i className="fa-solid fa-list-check"></i>
              批量制作队列
            </button>
            <button
            type="button"
            onClick={() => navigate('/creation?step=1&new=1')}
            className="flex h-9 items-center gap-2 rounded-lg bg-violet-600 px-4 text-sm font-bold text-white shadow-sm transition hover:bg-violet-700"
          >
            <i className="fa-solid fa-plus"></i> 新建口播项目
            </button>
          </div>
        </div>

        {loading ? (
          <LoadingSection text="正在加载作品列表..." />
        ) : filteredItems.length ? (
          <div className="min-h-0 flex-1 space-y-5 pb-2">
            <div className="grid grid-cols-2 gap-6 pr-1 md:grid-cols-3 lg:grid-cols-4 xl:grid-cols-5">
              {filteredItems.map((item) => (
                <WorkCard
                  key={item.project_name}
                  item={item}
                  onOpen={() => setDetailItem(item)}
                  onDelete={() => setDeleteTarget(item)}
                />
              ))}
            </div>
            {canClearSection ? (
              <div className="mt-4 flex justify-end">
                <button
                  type="button"
                  onClick={() => setClearOpen(true)}
                  disabled={loading || clearBusy || !filteredItems.length}
                  className="rounded border border-transparent px-4 py-2 text-xs font-bold text-red-500 transition hover:border-red-200 hover:bg-red-50 disabled:cursor-not-allowed disabled:opacity-50"
                >
                  清空当前分类
                </button>
              </div>
            ) : null}
          </div>
        ) : hasActiveSearch && sectionItems.length > 0 ? (
          <EmptyBlock
            title="没有找到匹配的作品"
            description={`当前分类中没有包含「${searchQuery.trim()}」的作品标题或项目名。`}
            actionLabel="清空搜索条件"
            onAction={() => setSearchQuery('')}
          />
        ) : (
          <EmptyBlock
            title={emptyTitle}
            description={emptyDescription}
            actionLabel="去创建口播"
            onAction={() => navigate('/creation?step=1&new=1')}
          />
        )}
      </div>

      {/* 详情弹窗 */}
      {detailItem ? (
        <WorkDetailModal
          item={detailItem}
          onClose={closeDetailModal}
          hasOverlayModal={Boolean(deleteTarget)}
          onEdit={() => {
            const targetStep = Math.min(8, Math.max(1, detailItem.current_step || 1))
            navigate(`/creation?project=${encodeURIComponent(detailItem.project_name)}&step=${targetStep}`)
          }}
          onDownloadVideo={() => void handleDownloadFinalVideo(detailItem)}
          downloadingVideo={downloadingVideoProjectName === detailItem.project_name}
          onExport={() => void handleExportProjectPackage(detailItem.project_name)}
          exporting={exportingProjectName === detailItem.project_name}
          onDelete={() => setDeleteTarget(detailItem)}
        />
      ) : null}

      {/* 删除确认弹窗 */}
      {deleteTarget ? (
        <DeleteModal
          title="删除作品"
          description={`确定删除作品「${deleteTarget.project_name}」吗？删除后将无法恢复。`}
          busy={deleteBusy}
          onCancel={() => setDeleteTarget(null)}
          onConfirm={() => void confirmDelete()}
        />
      ) : null}

      {/* 全部清空确认弹窗 */}
      {clearOpen ? (
        <DeleteModal
          title="清空当前分类"
          description={`确定清空「${sectionTitle}」中的 ${filteredItems.length} 个作品吗？所有相关文件也会一并删除，且无法恢复。`}
          busy={clearBusy}
          confirmLabel="确认清空当前分类"
          busyLabel="清空中..."
          onCancel={() => setClearOpen(false)}
          onConfirm={() => void confirmClearAll()}
        />
      ) : null}
      <UploadProgressModal
        open={Boolean(importUploadProgress)}
        progress={importUploadProgress}
        title="正在上传项目包"
        description="项目包正在传输到服务器，请保持页面打开。"
        processingTitle="正在导入项目包"
        processingDescription="上传完成，后端正在解析项目数据。"
      />
    </ControlCenterLayout>
  )
}

/* ---------- 作品卡片 ---------- */
function WorkCard({
  item,
  onOpen,
  onDelete,
}: {
  item: ProjectSummary
  onOpen: () => void
  onDelete: () => void
}) {
  const [coverError, setCoverError] = useState(false)
  const coverCacheKey = item.updated_at || item.created_at || `${item.completed_steps}-${item.total_steps}`
  const hasCoverImage = item.has_cover && !coverError

  useEffect(() => {
    setCoverError(false)
  }, [item.project_name, item.has_cover, coverCacheKey])

  return (
    <div
      className="group relative isolate aspect-[3/4] cursor-pointer overflow-hidden rounded-[18px] border border-purple-200/70 bg-white shadow-[0_10px_24px_rgba(124,58,237,0.08)] transition-all duration-200 hover:border-purple-300 hover:ring-4 hover:ring-purple-500/10"
      style={{ clipPath: 'inset(0 round 18px)' }}
      onClick={onOpen}
      role="button"
      tabIndex={0}
      onKeyDown={(event) => {
        if (event.key === 'Enter' || event.key === ' ') {
          event.preventDefault()
          onOpen()
        }
      }}
    >
      {/* 封面 */}
      {hasCoverImage ? (
        <LazyThumb
          src={resolveProjectCoverUrl(item.project_name, coverCacheKey)}
          className="absolute inset-0 h-full w-full rounded-[inherit] object-cover transition-transform duration-500 group-hover:scale-[1.025]"
          alt={item.project_name}
          onError={() => setCoverError(true)}
        />
      ) : (
        <div className="absolute inset-0 flex items-center justify-center rounded-[inherit] bg-gradient-to-br from-slate-100 via-violet-100 to-fuchsia-100">
          <i className="fa-solid fa-video text-violet-300/70 text-6xl"></i>
        </div>
      )}

      {/* 暗渐变遮罩：仅真实封面需要压住底部文字，无封面占位不再做阴暗效果 */}
      {hasCoverImage ? (
        <div className="absolute inset-0 rounded-[inherit] bg-gradient-to-t from-black/55 via-black/12 to-transparent transition-colors duration-200 group-hover:from-black/48"></div>
      ) : null}

      {/* 状态标签 */}
      <div className="absolute left-2.5 top-2.5">
        <span className={`rounded-md px-2 py-0.5 text-[10px] font-black border ${statusLabelStyle(item.status_label)}`}>
          {item.status_label}
        </span>
      </div>

      {/* 进度 badge */}
      <div className="absolute right-2 top-2">
        <span className={`rounded-md px-1.5 py-0.5 text-[9px] font-mono shadow-md ${hasCoverImage ? 'border border-white/10 bg-black/55 text-white backdrop-blur-md' : 'border border-slate-200 bg-white/80 text-slate-600'}`}>
          {item.completed_steps}/{item.total_steps}
        </span>
      </div>

      {/* 中央播放按钮 */}
      {hasPlayableProjectVideo(item) && (
        <div className="absolute inset-0 flex items-center justify-center opacity-0 transition-opacity duration-200 group-hover:opacity-100 group-focus-visible:opacity-100">
          <div className="flex h-11 w-11 items-center justify-center rounded-full border border-white/20 bg-black/35 text-white shadow-xl backdrop-blur-md transition-all duration-200 group-hover:scale-[1.06] group-hover:border-purple-300 group-hover:bg-purple-500/85">
            <i className="fa-solid fa-play ml-0.5 text-sm"></i>
          </div>
        </div>
      )}

      {/* 底部信息 */}
      <div className="absolute inset-x-0 bottom-0 p-3.5">
        <div className="min-w-0 pr-9">
          {item.publish_title ? (
            <p className={`mb-1 truncate text-[10px] font-bold ${hasCoverImage ? 'text-white/65 drop-shadow' : 'text-slate-500'}`}>
              {item.project_name}
            </p>
          ) : null}
          <h4 className={`line-clamp-2 text-base font-black leading-snug ${hasCoverImage ? 'text-white drop-shadow-lg' : 'text-slate-900'}`}>
            {item.publish_title || item.project_name}
          </h4>
          <p className={`mt-1 text-[10px] font-medium ${hasCoverImage ? 'text-white/60' : 'text-slate-500'}`}>{formatRecentTime(item.updated_at || item.created_at)}</p>
        </div>
        <button
          type="button"
          onClick={(event) => {
            event.stopPropagation()
            onDelete()
          }}
          className="absolute bottom-3.5 right-3.5 flex h-7 w-7 items-center justify-center rounded-full border border-white/10 bg-black/45 text-white/85 opacity-0 transition hover:bg-red-500/85 hover:text-white group-hover:opacity-100 disabled:cursor-not-allowed disabled:hover:bg-black/45 disabled:opacity-40"
          aria-label={`Delete ${item.project_name}`}
          title="删除项目"
        >
          <i className="fa-regular fa-trash-can text-[10px]"></i>
        </button>
      </div>
    </div>
  )
}

/* ---------- 详情弹窗 ---------- */
function WorkDetailModal({
  item,
  onClose,
  hasOverlayModal = false,
  onEdit,
  onDownloadVideo,
  downloadingVideo,
  onExport,
  exporting,
  onDelete,
}: {
  item: ProjectSummary
  onClose: () => void
  hasOverlayModal?: boolean
  onEdit: () => void
  onDownloadVideo: () => void
  downloadingVideo: boolean
  onExport: () => void
  exporting: boolean
  onDelete: () => void
}) {
  const [mediaFailed, setMediaFailed] = useState(false)
  const progressPercent = item.total_steps > 0
    ? Math.round((item.completed_steps / item.total_steps) * 100)
    : 0

  const canPreviewVideo = hasPlayableProjectVideo(item) && !mediaFailed
  const modalBusy = exporting || downloadingVideo

  useEffect(() => {
    setMediaFailed(false)
  }, [item.project_name, item.updated_at, item.final_video_duration_seconds])

  useEffect(() => {
    if (hasOverlayModal) return undefined
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape' && !modalBusy) {
        onClose()
      }
    }
    window.addEventListener('keydown', handleKeyDown)
    return () => window.removeEventListener('keydown', handleKeyDown)
  }, [hasOverlayModal, modalBusy, onClose])

  return (
    <ModalPortal>
      <div
        className="fixed inset-0 z-[120] flex items-center justify-center bg-black/40 p-4 backdrop-blur-sm animate-fade-in"
        onClick={() => {
          if (!exporting) onClose()
        }}
      >
        <div
          className="relative flex h-[min(760px,90vh)] w-full max-w-6xl overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-[0_24px_80px_rgba(15,23,42,0.28)]"
          onClick={(event) => event.stopPropagation()}
        >
          {exporting ? (
            <div className="absolute inset-0 z-30 flex items-center justify-center bg-slate-950/45 backdrop-blur-[3px]">
              <div className="flex w-full max-w-sm items-center gap-4 rounded-2xl border border-white/20 bg-white px-6 py-5 text-slate-900 shadow-[0_24px_80px_rgba(15,23,42,0.30)]">
                <div className="flex h-12 w-12 shrink-0 items-center justify-center rounded-full bg-violet-50 text-violet-600">
                  <i className="fa-solid fa-spinner fa-spin text-base"></i>
                </div>
                <div className="min-w-0">
                  <div className="text-lg font-black leading-snug">项目包导出中</div>
                  <p className="mt-1 text-xs font-medium leading-5 text-slate-500">
                    正在打包并准备下载，请不要关闭窗口。
                  </p>
                </div>
              </div>
            </div>
          ) : null}
          <section className="flex min-w-0 flex-1 flex-col bg-slate-950 text-white">
            <div className="flex shrink-0 items-center justify-between border-b border-white/10 px-5 py-4">
              <div className="min-w-0">
                <div className="flex items-center gap-2 text-sm font-black">
                  <i className="fa-solid fa-clapperboard text-violet-300"></i>
                  作品预览
                </div>
                <p className="mt-1 truncate text-xs font-medium text-white/45">{item.project_name}</p>
              </div>
              <span className="rounded-lg border border-white/10 bg-white/10 px-2.5 py-1 text-xs font-bold text-white/80">
                {item.completed_steps}/{item.total_steps}
              </span>
            </div>

            <div className="flex min-h-0 flex-1 items-center justify-center px-6 py-5">
              {canPreviewVideo ? (
                <video
                  src={resolveProjectFinalVideoUrl(item.project_name)}
                  className="max-h-full w-full rounded-xl object-contain shadow-[0_20px_60px_rgba(0,0,0,0.35)]"
                  controls
                  preload="metadata"
                  onError={() => setMediaFailed(true)}
                  onLoadedMetadata={(event) => {
                    const duration = event.currentTarget.duration
                    if (!Number.isFinite(duration) || duration <= 0) setMediaFailed(true)
                  }}
                />
              ) : (
                <div className="flex h-full w-full items-center justify-center rounded-xl border border-white/10 bg-white/[0.03]">
                  <div className="text-center text-white/35">
                    <i className="fa-solid fa-video-slash mb-3 text-4xl"></i>
                    <p className="text-sm font-bold">
                      {item.has_final_video ? '成片文件未生成完整' : '暂无最终视频'}
                    </p>
                    {item.has_final_video ? (
                      <p className="mt-2 text-xs text-white/30">请返回编辑页重新生成当前步骤</p>
                    ) : null}
                  </div>
                </div>
              )}
            </div>

            <div className="shrink-0 border-t border-white/10 px-5 py-4">
              <div className="mb-2 flex items-center justify-between text-xs">
                <span className="font-bold text-white/60">制作进度</span>
                <span className="font-black text-violet-200">{progressPercent}%</span>
              </div>
              <div className="h-1.5 overflow-hidden rounded-full bg-white/10">
                <div
                  className="h-full rounded-full bg-violet-400 transition-all duration-500"
                  style={{ width: `${progressPercent}%` }}
                />
              </div>
            </div>
          </section>

          <aside className="flex w-[400px] shrink-0 flex-col bg-white">
            <div className="flex shrink-0 items-center justify-between border-b border-slate-200 px-6 py-4">
              <span className={`rounded-lg px-3 py-1 text-xs font-black border ${statusLabelStyle(item.status_label)}`}>
                {item.status_label}
              </span>
              <button
                type="button"
                onClick={onClose}
                disabled={exporting}
                className="flex h-8 w-8 items-center justify-center rounded-lg text-slate-400 transition hover:bg-slate-100 hover:text-slate-700 disabled:cursor-not-allowed disabled:opacity-40"
              >
                <i className="fa-solid fa-xmark"></i>
              </button>
            </div>

            <div className="min-h-0 flex-1 overflow-y-auto custom-scrollbar">
              <div className="space-y-6 px-6 py-5">
                <section>
                  <h4 className="text-xl font-black leading-snug text-slate-950">
                    {item.publish_title || item.project_name}
                  </h4>
                  <p className="mt-2 truncate text-xs font-medium text-slate-500">项目：{item.project_name}</p>
                </section>

                <section className="grid grid-cols-2 gap-x-5 gap-y-4 border-y border-slate-200 py-4">
                  <InfoLine label="创建时间" value={formatDate(item.created_at)} />
                  <InfoLine label="最后更新" value={formatDate(item.updated_at || item.created_at)} />
                </section>

                <section>
                  <div className="mb-3 flex items-center justify-between">
                    <h5 className="text-sm font-black text-slate-900">制作流程</h5>
                    <span className="text-xs font-bold text-slate-400">{item.completed_steps}/{item.total_steps}</span>
                  </div>
                  <div className="space-y-2">
                    {workflowSteps.map((step, index) => {
                      const stepKey = WORKFLOW_STEP_KEYS[index]
                      const done = stepKey ? item.step_statuses?.[stepKey] ?? false : false
                      return (
                        <div key={step.id} className="flex items-center gap-3">
                          <span className={`flex h-5 w-5 shrink-0 items-center justify-center rounded-full ${done ? 'bg-violet-600 text-white' : 'bg-slate-100 text-slate-300'}`}>
                            <i className={`fa-solid ${done ? 'fa-check' : 'fa-circle'} text-[8px]`}></i>
                          </span>
                          <span className={`min-w-0 flex-1 truncate text-sm font-bold ${done ? 'text-slate-800' : 'text-slate-400'}`}>
                            {step.name}
                          </span>
                        </div>
                      )
                    })}
                  </div>
                </section>

                {item.publish_tags.length > 0 && (
                  <section>
                    <h5 className="mb-3 text-sm font-black text-slate-900">话题标签</h5>
                    <div className="flex flex-wrap gap-1.5">
                      {item.publish_tags.map((tag) => (
                        <span key={tag} className="rounded-lg bg-violet-50 px-2.5 py-1 text-[11px] font-bold text-violet-600">{tag}</span>
                      ))}
                    </div>
                  </section>
                )}

                {Object.keys(item.publish_results).length > 0 && (
                  <section>
                    <h5 className="mb-3 text-sm font-black text-slate-900">发布结果</h5>
                    <div className="space-y-2">
                      {Object.entries(item.publish_results).map(([accountName, result]) => {
                        const isSuccess = isPublishResultSuccess(result.status)
                        return (
                          <div key={accountName} className="flex items-center justify-between gap-3 border-t border-slate-100 pt-2">
                            <div className="min-w-0">
                              <div className="truncate text-sm font-bold text-slate-800">{accountName}</div>
                              <div className="text-[10px] font-medium text-slate-400">{result.platform}</div>
                            </div>
                            <span className={`shrink-0 rounded-md px-2 py-0.5 text-xs font-black ${isSuccess ? 'bg-emerald-50 text-emerald-700' : 'bg-red-50 text-red-600'}`}>
                              {isSuccess ? '成功' : '失败'}
                            </span>
                          </div>
                        )
                      })}
                    </div>
                  </section>
                )}
              </div>
            </div>

            <div className="shrink-0 border-t border-slate-200 bg-slate-50/80 px-6 py-4">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <button
                  type="button"
                  onClick={(event) => {
                    event.stopPropagation()
                    onDelete()
                  }}
                  disabled={modalBusy}
                  className="flex h-9 items-center gap-1.5 rounded-lg border border-red-200 bg-white px-2.5 text-xs font-bold text-red-500 transition hover:bg-red-50 disabled:cursor-not-allowed disabled:opacity-60"
                >
                  <i className="fa-regular fa-trash-can text-xs"></i> 删除
                </button>
                <div className="flex flex-wrap items-center gap-2">
                  {hasPlayableProjectVideo(item) ? (
                    <button
                      type="button"
                      onClick={onDownloadVideo}
                      disabled={modalBusy}
                      className="flex h-9 items-center gap-1.5 rounded-lg border border-emerald-200 bg-emerald-50 px-3 text-xs font-bold text-emerald-700 transition hover:border-emerald-300 hover:bg-emerald-100 disabled:cursor-not-allowed disabled:opacity-60"
                    >
                      <i className={`fa-solid ${downloadingVideo ? 'fa-spinner fa-spin' : 'fa-download'} text-xs`}></i>
                      {downloadingVideo ? '下载中' : '下载成片'}
                    </button>
                  ) : null}
                  <button
                    type="button"
                    onClick={onExport}
                    disabled={modalBusy}
                    className="flex h-9 items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 text-xs font-bold text-slate-700 transition hover:border-violet-200 hover:bg-violet-50 hover:text-violet-700 disabled:cursor-not-allowed disabled:opacity-60"
                  >
                    <i className={`fa-solid ${exporting ? 'fa-spinner fa-spin' : 'fa-file-export'} text-xs`}></i>
                    {exporting ? '导出中' : '导出'}
                  </button>
                  <button
                    type="button"
                    onClick={onEdit}
                    disabled={modalBusy}
                    className="flex h-9 items-center gap-1.5 rounded-lg bg-violet-600 px-3.5 text-xs font-bold text-white shadow-sm transition hover:bg-violet-700 disabled:cursor-not-allowed disabled:opacity-60"
                  >
                    <i className="fa-solid fa-pen-to-square text-xs"></i> 编辑
                  </button>
                </div>
              </div>
            </div>
          </aside>
        </div>
      </div>
    </ModalPortal>
  )
}

/* ---------- 通用组件 ---------- */
function DeleteModal({
  title,
  description,
  busy,
  confirmLabel = '确认删除',
  busyLabel = '删除中...',
  onCancel,
  onConfirm,
}: {
  title: string
  description: string
  busy: boolean
  confirmLabel?: string
  busyLabel?: string
  onCancel: () => void
  onConfirm: () => void
}) {
  useEffect(() => {
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape' && !busy) {
        onCancel()
      }
    }
    window.addEventListener('keydown', handleKeyDown)
    return () => window.removeEventListener('keydown', handleKeyDown)
  }, [busy, onCancel])

  return (
    <ModalPortal>
      <div
        className="fixed inset-0 z-[130] flex items-center justify-center bg-black/40 px-4 backdrop-blur-sm"
        onClick={() => {
          if (!busy) onCancel()
        }}
      >
        <div
          className="w-full max-w-md rounded-2xl border border-slate-200 bg-white text-slate-900 shadow-[0_24px_80px_rgba(15,23,42,0.28)]"
          onClick={(event) => event.stopPropagation()}
        >
        <div className="flex items-center justify-between border-b border-slate-200 px-6 py-5">
          <div>
            <h3 className="text-lg font-black">{title}</h3>
            <p className="mt-1 text-xs text-gray-500">{description}</p>
          </div>
          <button
            type="button"
            onClick={onCancel}
            disabled={busy}
            className="h-9 w-9 rounded-lg border border-slate-200 text-slate-400 transition hover:bg-slate-50 hover:text-slate-700 disabled:opacity-50"
          >
            <i className="fa-solid fa-xmark"></i>
          </button>
        </div>
        <div className="flex items-center justify-end gap-2 px-6 py-5">
          <button
            type="button"
            onClick={onCancel}
            disabled={busy}
            className="rounded-lg border border-slate-200 px-4 py-2 text-sm font-bold text-slate-600 transition hover:bg-slate-50 disabled:opacity-50"
          >
            取消
          </button>
          <button
            type="button"
            onClick={onConfirm}
            disabled={busy}
            className="rounded-lg bg-red-500 px-4 py-2 text-sm font-bold text-white transition hover:bg-red-600 disabled:opacity-50"
          >
            {busy ? <><i className="fa-solid fa-spinner fa-spin mr-1"></i>{busyLabel}</> : confirmLabel}
          </button>
        </div>
      </div>
    </div>
    </ModalPortal>
  )
}

function LoadingSection({ text }: { text: string }) {
  return (
    <div className="flex min-h-[320px] items-center justify-center rounded-2xl border border-slate-200 bg-slate-50">
      <div className="text-center">
        <div className="w-10 h-10 border-4 border-purple-100 border-t-purple-600 rounded-full animate-spin mx-auto mb-4"></div>
        <div className="text-sm font-bold text-gray-600">{text}</div>
      </div>
    </div>
  )
}

function EmptyBlock({
  title,
  description,
  actionLabel,
  onAction,
}: {
  title: string
  description: string
  actionLabel: string
  onAction: () => void
}) {
  return (
    <div className="flex min-h-[320px] flex-col items-center justify-center rounded-2xl border border-dashed border-slate-300 bg-slate-50/80 px-6 text-center">
      <i className="fa-solid fa-film text-5xl text-slate-200 mb-4"></i>
      <div className="text-xl font-black text-gray-900">{title}</div>
      <p className="text-sm text-gray-500 mt-2 mb-6">{description}</p>
      <button type="button" onClick={onAction} className="rounded-lg bg-violet-600 px-5 py-2.5 text-sm font-bold text-white shadow-sm transition hover:bg-violet-700">
        {actionLabel}
      </button>
    </div>
  )
}

function InfoLine({ label, value }: { label: string; value: string }) {
  return (
    <div className="min-w-0">
      <div className="text-[11px] font-black text-slate-400">{label}</div>
      <div className="mt-1 break-words text-sm font-bold text-slate-900">{value}</div>
    </div>
  )
}

function MetaBox({ label, value }: { label: string; value: string }) {
  return (
    <div className="rounded-xl border border-slate-200 bg-slate-50 p-3">
      <div className="text-[11px] font-black uppercase tracking-widest text-gray-400">{label}</div>
      <div className="mt-2 text-sm font-bold text-gray-800 break-all">{value}</div>
    </div>
  )
}

function formatDate(value: string) {
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return value || '--'
  return new Intl.DateTimeFormat('zh-CN', { year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' }).format(date)
}

function formatRecentTime(value: string) {
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return value || '--'

  const now = new Date()
  const startOfToday = new Date(now.getFullYear(), now.getMonth(), now.getDate())
  const startOfTarget = new Date(date.getFullYear(), date.getMonth(), date.getDate())
  const diffDays = Math.round((startOfToday.getTime() - startOfTarget.getTime()) / 86400000)
  const timeText = new Intl.DateTimeFormat('zh-CN', { hour: '2-digit', minute: '2-digit', hour12: false }).format(date)

  if (diffDays === 0) return `今天 ${timeText}`
  if (diffDays === 1) return `昨天 ${timeText}`
  if (diffDays > 1 && diffDays < 7) return `${diffDays} 天前`

  return new Intl.DateTimeFormat('zh-CN', { year: 'numeric', month: '2-digit', day: '2-digit' }).format(date)
}

function getProjectPackageErrorMessage(error: unknown, fallback: string) {
  if (!(error instanceof Error)) return fallback
  if (error.message === 'Failed to fetch') {
    return `${fallback}：无法连接后端服务，或操作过程中连接被中断。请确认后端正在运行后重试。`
  }
  return error.message || fallback
}
