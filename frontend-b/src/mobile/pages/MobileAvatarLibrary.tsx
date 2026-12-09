import { useCallback, useEffect, useMemo, useState } from 'react'
import {
  AlertCircle,
  Ellipsis,
  Images,
  Loader2,
  Pencil,
  Play,
  Plus,
  RefreshCw,
  Search,
  Trash2,
  Video,
  VideoIcon,
  X,
} from 'lucide-react'
import { Link } from 'react-router-dom'

import {
  deleteDigitalHuman,
  listDigitalHumans,
  resolveDigitalHumanThumbnailUrl,
  resolveDigitalHumanVideoUrl,
  updateDigitalHuman,
  type DigitalHumanItem,
} from '../../api/digitalHuman'
import {
  deleteVideoGroup,
  listVideoGroups,
  resolveVideoGroupThumbnailUrl,
  updateVideoGroup,
  type VideoGroupItem,
} from '../../api/videoGroup'
import ConfirmDialogB from '../../features/feedback/ConfirmDialogB'
import ModalPortal from '../../features/feedback/ModalPortal'
import { useToast } from '../../features/feedback/ToastContext'
import MobileVideoPreview from '../components/MobileVideoPreview'

type AvatarMode = 'single' | 'multi'
type AvatarAction =
  | { kind: 'single'; item: DigitalHumanItem }
  | { kind: 'multi'; item: VideoGroupItem }

const avatarModes: Array<{
  value: AvatarMode
  label: string
  description: string
  addLabel: string
}> = [
  {
    value: 'single',
    label: '单镜头分身',
    description: '管理单一镜头数字人素材，适合稳定口播与常规出镜内容',
    addLabel: '添加单镜头',
  },
  {
    value: 'multi',
    label: '多镜头分身',
    description: '管理同一人物的多机位素材组，首个视频为主机位',
    addLabel: '添加多镜头',
  },
]

function formatDuration(seconds: number | null | undefined) {
  if (!Number.isFinite(seconds) || Number(seconds) < 0) return '--:--'
  const rounded = Math.floor(Number(seconds))
  const minutes = Math.floor(rounded / 60)
  const remaining = rounded % 60
  return `${String(minutes).padStart(2, '0')}:${String(remaining).padStart(2, '0')}`
}

function formatFileSize(bytes: number | null | undefined) {
  if (!Number.isFinite(bytes) || Number(bytes) < 0) return ''
  const value = Number(bytes)
  if (value >= 1024 * 1024 * 1024) return `${(value / 1024 / 1024 / 1024).toFixed(2)} GB`
  if (value >= 1024 * 1024) return `${(value / 1024 / 1024).toFixed(1)} MB`
  if (value >= 1024) return `${(value / 1024).toFixed(1)} KB`
  return `${value.toFixed(0)} B`
}

function cameraLabel(position: number) {
  if (position === 0) return '主机位'
  const code = 64 + position
  return code <= 90 ? `机位 ${String.fromCharCode(code)}` : `机位 ${position}`
}

function groupVideoMetadata(video: VideoGroupItem['videos'][number]) {
  return [
    formatDuration(video.duration),
    video.resolution || '',
    video.orientation || '',
    Number.isFinite(video.fps) ? `${Number(video.fps).toFixed(0)} fps` : '',
    formatFileSize(video.file_size),
  ].filter(Boolean).join(' · ')
}

function errorMessage(error: unknown, fallback = '数字分身加载失败，请稍后重试。') {
  return error instanceof Error && error.message.trim() ? error.message : fallback
}

function AssetThumbnail({
  src,
  alt,
  fallback = 'video',
}: {
  src: string
  alt: string
  fallback?: 'video' | 'group'
}) {
  const [failed, setFailed] = useState(false)

  useEffect(() => {
    setFailed(false)
  }, [src])

  if (!src || failed) {
    const Icon = fallback === 'group' ? Images : Video
    return (
      <div className="flex h-full w-full items-center justify-center bg-slate-100 text-slate-300">
        <Icon size={34} strokeWidth={1.6} aria-hidden="true" />
      </div>
    )
  }

  return (
    <img
      src={src}
      alt={alt}
      loading="lazy"
      onError={() => setFailed(true)}
      className="h-full w-full object-cover object-top"
    />
  )
}

function AvatarGridSkeleton() {
  return (
    <>
      {Array.from({ length: 3 }, (_, index) => (
        <div key={index} className="overflow-hidden rounded-[10px] border border-slate-200 bg-white">
          <div className="aspect-square animate-pulse bg-slate-200" />
          <div className="space-y-2 p-2.5">
            <div className="h-4 w-2/3 animate-pulse rounded bg-slate-200" />
            <div className="h-3 w-4/5 animate-pulse rounded bg-slate-100" />
          </div>
        </div>
      ))}
    </>
  )
}

export default function MobileAvatarLibrary() {
  const { showError, showSuccess } = useToast()
  const [mode, setMode] = useState<AvatarMode>('single')
  const [query, setQuery] = useState('')
  const [singleItems, setSingleItems] = useState<DigitalHumanItem[]>([])
  const [multiItems, setMultiItems] = useState<VideoGroupItem[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [previewItem, setPreviewItem] = useState<DigitalHumanItem | null>(null)
  const [actionItem, setActionItem] = useState<AvatarAction | null>(null)
  const [editItem, setEditItem] = useState<AvatarAction | null>(null)
  const [deleteItem, setDeleteItem] = useState<AvatarAction | null>(null)

  const load = useCallback(async () => {
    setLoading(true)
    setError('')
    try {
      const [digitalHumans, videoGroups] = await Promise.all([
        listDigitalHumans(),
        listVideoGroups(),
      ])
      setSingleItems(digitalHumans)
      setMultiItems(videoGroups)
    } catch (loadError) {
      setError(errorMessage(loadError))
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    void load()
  }, [load])

  const normalizedQuery = query.trim().toLocaleLowerCase()
  const visibleSingleItems = useMemo(() => {
    if (!normalizedQuery) return singleItems
    return singleItems.filter((item) =>
      [item.name, item.original_filename, item.description]
        .filter((value): value is string => typeof value === 'string')
        .some((value) => value.toLocaleLowerCase().includes(normalizedQuery)),
    )
  }, [normalizedQuery, singleItems])

  const visibleMultiItems = useMemo(() => {
    if (!normalizedQuery) return multiItems
    return multiItems.filter((group) =>
      [group.name, ...group.videos.map((video) => video.filename)]
        .some((value) => value.toLocaleLowerCase().includes(normalizedQuery)),
    )
  }, [multiItems, normalizedQuery])

  const activeMode = avatarModes.find((item) => item.value === mode) ?? avatarModes[0]
  const visibleTotal = mode === 'single' ? visibleSingleItems.length : visibleMultiItems.length
  const addUrl = `/avatars/new?mode=${mode}`

  return (
    <>
      <ModalPortal>
        <Link
          to={addUrl}
          aria-label={activeMode.addLabel}
          className="fixed right-10 top-[calc(env(safe-area-inset-top)+11px)] z-20 flex h-11 items-center gap-1 rounded-full px-1.5 text-[11px] font-medium leading-[16px] text-slate-500 transition active:bg-slate-100 min-[640px]:right-6"
        >
          <span className="flex h-[18px] w-[18px] items-center justify-center rounded-full bg-violet-600 text-white">
            <Plus size={12} strokeWidth={2.5} aria-hidden="true" />
          </span>
          <span className="hidden min-[360px]:inline">添加</span>
        </Link>
      </ModalPortal>

      <div className="min-h-[calc(100dvh-56px)] bg-white px-[18px] pb-8 pt-1 min-[640px]:px-6">
        <div role="tablist" aria-label="数字分身类型" className="flex h-7 gap-1.5">
          {avatarModes.map((item) => {
            const active = item.value === mode
            return (
              <span key={item.value} className="relative h-7 w-[86px]">
                <button
                  type="button"
                  role="tab"
                  aria-selected={active}
                  onClick={() => setMode(item.value)}
                  className="absolute -top-2 left-0 flex h-11 w-full items-center rounded-lg text-[13px] font-bold transition focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-violet-500"
                >
                  <span className={`flex h-7 w-full items-center justify-center rounded-lg border px-2 ${
                    active
                      ? 'border-violet-200 bg-violet-50 text-violet-600 shadow-[inset_0_0_0_2px_rgba(139,92,246,0.08)]'
                      : 'border-slate-200 bg-white text-slate-500 active:bg-slate-50'
                  }`}>
                    {item.label}
                  </span>
                </button>
              </span>
            )
          })}
        </div>

        <label className="relative mt-3 block h-11">
          <span className="sr-only">搜索数字分身</span>
          <Search
            size={18}
            className="pointer-events-none absolute left-2.5 top-[calc(50%-1px)] z-10 -translate-y-1/2 text-slate-400"
            aria-hidden="true"
          />
          <input
            type="search"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder={mode === 'single' ? '搜索数字分身' : '搜索多镜头分组'}
            className="absolute -top-0.5 inset-x-0 h-9 w-full rounded-lg border border-slate-200 bg-white pb-1 pl-8 pr-4 text-[12.5px] text-slate-900 outline-none transition placeholder:text-[12.5px] placeholder:text-slate-400 focus:border-violet-400 focus:ring-4 focus:ring-violet-500/10"
            style={{ fontSize: '12.5px' }}
          />
        </label>

        <p className="-mt-1 mb-3 text-[11px] font-normal leading-[18px] text-slate-500">{activeMode.description}</p>

        {error ? (
          <section aria-live="polite" className="flex min-h-64 flex-col items-center justify-center px-6 text-center">
            <span className="flex h-12 w-12 items-center justify-center rounded-full bg-rose-50 text-rose-600">
              <AlertCircle size={23} aria-hidden="true" />
            </span>
            <h3 className="mt-4 text-base font-semibold text-slate-900">暂时无法加载数字分身</h3>
            <p className="mt-2 max-w-sm text-sm leading-6 text-slate-500">{error}</p>
            <button
              type="button"
              onClick={() => void load()}
              className="mt-5 inline-flex min-h-11 items-center gap-2 rounded-xl border border-slate-200 bg-white px-4 text-sm font-bold text-slate-700 active:bg-slate-50"
            >
              <RefreshCw size={17} aria-hidden="true" />
              重新加载
            </button>
          </section>
        ) : (
          <>
            <div className="grid grid-cols-2 items-start gap-x-3 gap-y-3 min-[640px]:grid-cols-3 min-[640px]:gap-x-4">
              <Link
                to={addUrl}
                className="flex aspect-[4/4.9] flex-col items-center justify-center rounded-[10px] border border-dashed border-violet-300 bg-white text-center text-violet-600 transition active:bg-violet-50"
              >
                <span className="flex h-8 w-12 translate-y-0.5 items-center justify-center rounded-lg bg-gradient-to-br from-violet-600 to-indigo-600 text-white">
                  <VideoIcon size={23} fill="currentColor" aria-hidden="true" />
                  <Plus size={14} strokeWidth={3} className="-ml-1" aria-hidden="true" />
                </span>
                <span className="mt-2 translate-y-0.5 text-[13px] font-semibold leading-5">{activeMode.addLabel}</span>
              </Link>

              {loading ? <AvatarGridSkeleton /> : null}

              {!loading && mode === 'single'
                ? visibleSingleItems.map((item, index) => (
                    <article key={item.id} className="overflow-hidden rounded-[10px] border border-slate-200 bg-white">
                      <div className={`relative overflow-hidden bg-slate-100 ${
                        index === 0 ? 'aspect-square' : index === 3 ? 'aspect-[1.25]' : 'aspect-[1.1]'
                      }`}>
                        <AssetThumbnail
                          src={resolveDigitalHumanThumbnailUrl(item.id)}
                          alt={`${item.name}缩略图`}
                        />
                        <button
                          type="button"
                          aria-label={`播放${item.name}`}
                          onClick={() => setPreviewItem(item)}
                          className="absolute bottom-0 left-0 flex h-11 w-11 items-center justify-center rounded-full text-white active:scale-95"
                        >
                          <span className="flex h-6 w-6 items-center justify-center rounded-full bg-black/65 backdrop-blur-sm">
                            <Play size={12} className="ml-0.5" fill="currentColor" aria-hidden="true" />
                          </span>
                        </button>
                        <button
                          type="button"
                          aria-label={`更多${item.name}操作`}
                          onClick={() => setActionItem({ kind: 'single', item })}
                          className="absolute bottom-0 right-0 flex h-11 w-11 items-center justify-center rounded-full text-slate-900 active:bg-white/20"
                        >
                          <span className="flex h-7 w-7 items-center justify-center rounded-full bg-white/95 shadow-sm">
                            <Ellipsis size={18} aria-hidden="true" />
                          </span>
                        </button>
                      </div>
                      <div className="px-2 py-1.5">
                        <h3 className="truncate text-[13px] font-semibold leading-[18px] text-slate-950">{item.name}</h3>
                        <p className="truncate text-[10px] font-normal leading-[14px] text-slate-500">
                          {formatDuration(item.duration)} · {item.resolution || '分辨率未知'}
                        </p>
                      </div>
                    </article>
                  ))
                : null}

              {!loading && mode === 'multi'
                ? visibleMultiItems.map((group) => {
                    const primaryVideo = group.videos[0]
                    return (
                      <article key={group.id || group.name} className="overflow-hidden rounded-[10px] border border-slate-200 bg-white">
                        <div className="relative aspect-square overflow-hidden bg-slate-100">
                          <AssetThumbnail
                            src={resolveVideoGroupThumbnailUrl(primaryVideo?.thumbnail_url ?? null)}
                            alt={`${group.name}缩略图`}
                            fallback="group"
                          />
                          <span className="absolute bottom-2 left-2 rounded-lg bg-black/65 px-2 py-1 text-[10px] font-semibold leading-[15px] text-white">
                            {group.video_count} 个机位
                          </span>
                          <button
                            type="button"
                            aria-label={`更多${group.name}操作`}
                            onClick={() => setActionItem({ kind: 'multi', item: group })}
                            className="absolute bottom-2 right-2 flex h-11 w-11 items-center justify-center rounded-full bg-white/95 text-slate-900 shadow-sm active:bg-white"
                          >
                            <Ellipsis size={22} aria-hidden="true" />
                          </button>
                        </div>
                        <div className="px-2 py-1.5">
                          <h3 className="truncate text-[13px] font-semibold leading-[18px] text-slate-950">{group.name}</h3>
                          <p className="truncate text-[10px] font-normal leading-[14px] text-slate-500">
                            {formatDuration(group.total_duration)} · {primaryVideo?.resolution || '分辨率未知'}
                          </p>
                        </div>
                      </article>
                    )
                  })
                : null}
            </div>

            {!loading && normalizedQuery && visibleTotal === 0 ? (
              <p className="py-8 text-center text-sm font-medium text-slate-400">没有匹配的数字分身</p>
            ) : null}

            {!loading ? (
              <ModalPortal>
                <p className="pointer-events-none fixed inset-x-0 bottom-[calc(75px+env(safe-area-inset-bottom))] z-10 text-center text-[11px] font-normal leading-[18px] text-slate-400">
                  大文件或多机位素材建议使用桌面版
                </p>
              </ModalPortal>
            ) : null}
          </>
        )}
      </div>

      {previewItem ? (
        <ModalPortal>
          <div
            className="fixed inset-0 z-[110] flex items-center justify-center bg-slate-950/75 px-4"
            onClick={() => setPreviewItem(null)}
          >
            <section
              role="dialog"
              aria-modal="true"
              aria-label={`预览${previewItem.name}`}
              className="w-full max-w-sm overflow-hidden rounded-2xl bg-black shadow-2xl"
              onClick={(event) => event.stopPropagation()}
            >
              <div className="flex min-h-12 items-center justify-between bg-slate-950 px-4 text-white">
                <h3 className="truncate text-sm font-bold">{previewItem.name}</h3>
                <button
                  type="button"
                  aria-label="关闭预览"
                  onClick={() => setPreviewItem(null)}
                  className="flex h-11 w-11 items-center justify-center rounded-full text-slate-300 active:bg-white/10"
                >
                  <X size={21} aria-hidden="true" />
                </button>
              </div>
              <div className="bg-slate-50 px-3 pb-3">
                <MobileVideoPreview
                  videoUrl={resolveDigitalHumanVideoUrl(previewItem.id)}
                  mediaKey={`avatar:${previewItem.id}`}
                  posterUrl={resolveDigitalHumanThumbnailUrl(previewItem.id)}
                  fallbackLabel="数字分身视频暂时无法预览"
                  statusLabel="数字分身"
                  statusClassName="bg-violet-600 text-white"
                  assetName={previewItem.name}
                  mediaLabel="数字分身视频"
                  fullscreenTitle="数字分身视频预览"
                  durationHint={previewItem.duration || undefined}
                  autoPlay
                  onFailed={() => showError('数字分身视频暂时无法预览')}
                />
              </div>
            </section>
          </div>
        </ModalPortal>
      ) : null}

      <AvatarActionSheet
        action={actionItem}
        onClose={() => setActionItem(null)}
        onPreview={(item) => {
          setActionItem(null)
          setPreviewItem(item)
        }}
        onRename={(item) => {
          setActionItem(null)
          setEditItem(item)
        }}
        onDelete={(item) => {
          setActionItem(null)
          setDeleteItem(item)
        }}
      />

      <AvatarEditDialog
        action={editItem}
        onClose={() => setEditItem(null)}
        onSave={async (action, name, description) => {
          try {
            if (action.kind === 'single') {
              const response = await updateDigitalHuman(action.item.id, { name, description })
              const updated = response.data ?? { ...action.item, name, description }
              setSingleItems((current) => current.map((item) => item.id === action.item.id ? updated : item))
            } else {
              const response = await updateVideoGroup(action.item.name, { name })
              const updated = response.data ?? { ...action.item, name }
              setMultiItems((current) => current.map((item) => item.name === action.item.name ? updated : item))
            }
            setEditItem(null)
            showSuccess('名称已保存')
          } catch (saveError) {
            showError(errorMessage(saveError, '保存失败，请稍后重试。'))
          }
        }}
      />

      <ConfirmDialogB
        open={!!deleteItem}
        title={deleteItem?.kind === 'multi' ? '删除这个多镜头分组？' : '删除这个数字分身？'}
        description={deleteItem ? `“${deleteItem.item.name}”删除后无法恢复。` : undefined}
        confirmLabel="确认删除"
        busyLabel="正在删除..."
        cancelLabel="取消"
        tone="danger"
        onCancel={() => setDeleteItem(null)}
        onConfirm={async () => {
          if (!deleteItem) return
          try {
            if (deleteItem.kind === 'single') {
              await deleteDigitalHuman(deleteItem.item.id)
              setSingleItems((current) => current.filter((item) => item.id !== deleteItem.item.id))
            } else {
              await deleteVideoGroup(deleteItem.item.name)
              setMultiItems((current) => current.filter((item) => item.name !== deleteItem.item.name))
            }
            setDeleteItem(null)
            showSuccess('数字分身已删除')
          } catch (deleteError) {
            showError(errorMessage(deleteError, '删除失败，请稍后重试。'))
          }
        }}
      />
    </>
  )
}

function AvatarActionSheet({
  action,
  onClose,
  onPreview,
  onRename,
  onDelete,
}: {
  action: AvatarAction | null
  onClose: () => void
  onPreview: (item: DigitalHumanItem) => void
  onRename: (item: AvatarAction) => void
  onDelete: (item: AvatarAction) => void
}) {
  if (!action) return null
  return (
    <ModalPortal>
      <div className="fixed inset-0 z-[105] flex items-end bg-slate-950/45 px-3 pb-[max(12px,env(safe-area-inset-bottom))]" onClick={onClose}>
        <section
          role="dialog"
          aria-modal="true"
          aria-label={`${action.item.name}操作`}
          className="w-full overflow-hidden rounded-2xl bg-white p-2 shadow-2xl"
          onClick={(event) => event.stopPropagation()}
        >
          <p className="truncate px-3 pb-2 pt-1 text-center text-xs font-semibold text-slate-400">{action.item.name}</p>
          {action.kind === 'single' ? (
            <button
              type="button"
              onClick={() => onPreview(action.item)}
              className="flex min-h-12 w-full items-center gap-3 rounded-xl px-3 text-sm font-bold text-slate-800 active:bg-slate-50"
            >
              <Play size={18} aria-hidden="true" />
              播放预览
            </button>
          ) : (
            <div className="mb-1 rounded-xl bg-slate-50 px-3 py-2.5">
              <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-[11px] font-semibold text-slate-500">
                <span>{action.item.video_count} 个机位</span>
                <span aria-hidden="true">·</span>
                <span>总时长 {formatDuration(action.item.total_duration)}</span>
                {formatFileSize(action.item.total_file_size) ? (
                  <>
                    <span aria-hidden="true">·</span>
                    <span>{formatFileSize(action.item.total_file_size)}</span>
                  </>
                ) : null}
              </div>
              <div className="mt-2 max-h-[34dvh] overflow-y-auto overscroll-contain border-t border-slate-200">
                {action.item.videos.map((video, position) => (
                  <div
                    key={`${video.index}-${video.path || video.filename}`}
                    className="border-b border-slate-200 py-2 last:border-b-0"
                  >
                    <div className="flex items-center gap-2">
                      <span className={`shrink-0 rounded-md px-1.5 py-0.5 text-[10px] font-bold ${
                        position === 0
                          ? 'bg-violet-100 text-violet-700'
                          : 'bg-white text-slate-600 ring-1 ring-slate-200'
                      }`}>
                        {cameraLabel(position)}
                      </span>
                      <span className="min-w-0 flex-1 truncate text-xs font-bold text-slate-800">
                        {video.filename || `视频 ${position + 1}`}
                      </span>
                    </div>
                    <p className="mt-1 truncate text-[10px] font-medium text-slate-500">
                      {groupVideoMetadata(video) || '服务器暂未返回视频元数据'}
                    </p>
                  </div>
                ))}
              </div>
            </div>
          )}
          <button
            type="button"
            onClick={() => onRename(action)}
            className="flex min-h-12 w-full items-center gap-3 rounded-xl px-3 text-sm font-bold text-slate-800 active:bg-slate-50"
          >
            <Pencil size={18} aria-hidden="true" />
            重命名
          </button>
          <button
            type="button"
            onClick={() => onDelete(action)}
            className="flex min-h-12 w-full items-center gap-3 rounded-xl px-3 text-sm font-bold text-red-600 active:bg-red-50"
          >
            <Trash2 size={18} aria-hidden="true" />
            删除
          </button>
          <button
            type="button"
            onClick={onClose}
            className="mt-1 flex min-h-12 w-full items-center justify-center rounded-xl bg-slate-100 text-sm font-bold text-slate-700 active:bg-slate-200"
          >
            取消
          </button>
        </section>
      </div>
    </ModalPortal>
  )
}

function AvatarEditDialog({
  action,
  onClose,
  onSave,
}: {
  action: AvatarAction | null
  onClose: () => void
  onSave: (action: AvatarAction, name: string, description: string) => Promise<void>
}) {
  const [name, setName] = useState('')
  const [description, setDescription] = useState('')
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    setName(action?.item.name ?? '')
    setDescription(action?.kind === 'single' ? action.item.description ?? '' : '')
    setBusy(false)
  }, [action])

  if (!action) return null
  return (
    <ModalPortal>
      <div className="fixed inset-0 z-[108] flex items-center justify-center bg-slate-950/55 px-4" onClick={() => !busy && onClose()}>
        <section
          role="dialog"
          aria-modal="true"
          aria-label="编辑数字分身"
          className="w-full max-w-sm rounded-2xl bg-white p-5 shadow-2xl"
          onClick={(event) => event.stopPropagation()}
        >
          <h3 className="text-lg font-semibold text-slate-950">
            {action.kind === 'single' ? '编辑数字分身' : '重命名多镜头分组'}
          </h3>
          <label className="mt-4 block text-sm font-semibold text-slate-700">
            名称
            <input
              value={name}
              onChange={(event) => setName(event.target.value)}
              maxLength={80}
              autoFocus
              className="mt-2 h-11 w-full rounded-xl border border-slate-200 px-3 text-base font-medium outline-none focus:border-violet-500 focus:ring-4 focus:ring-violet-500/10"
            />
          </label>
          {action.kind === 'single' ? (
            <label className="mt-4 block text-sm font-semibold text-slate-700">
              说明
              <textarea
                value={description}
                onChange={(event) => setDescription(event.target.value)}
                rows={3}
                className="mt-2 w-full resize-none rounded-xl border border-slate-200 px-3 py-2.5 text-sm outline-none focus:border-violet-500 focus:ring-4 focus:ring-violet-500/10"
              />
            </label>
          ) : null}
          <div className="mt-5 grid grid-cols-2 gap-3">
            <button
              type="button"
              disabled={busy}
              onClick={onClose}
              className="min-h-11 rounded-xl border border-slate-200 text-sm font-semibold text-slate-600 disabled:opacity-50"
            >
              取消
            </button>
            <button
              type="button"
              disabled={busy || !name.trim()}
              onClick={async () => {
                setBusy(true)
                try {
                  await onSave(action, name.trim(), description.trim())
                } finally {
                  setBusy(false)
                }
              }}
              className="flex min-h-11 items-center justify-center rounded-xl bg-violet-600 text-sm font-semibold text-white disabled:opacity-50"
            >
              {busy ? <Loader2 size={17} className="mr-2 animate-spin" aria-hidden="true" /> : null}
              保存
            </button>
          </div>
        </section>
      </div>
    </ModalPortal>
  )
}
