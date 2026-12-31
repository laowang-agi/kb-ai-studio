import { useCallback, useEffect, useMemo, useRef, useState, type SyntheticEvent } from 'react'
import {
  AlertCircle,
  AudioLines,
  Ellipsis,
  Heart,
  Loader2,
  Mic2,
  Music2,
  Pencil,
  Play,
  Plus,
  RefreshCw,
  Square,
  Trash2,
} from 'lucide-react'
import { Link, useSearchParams } from 'react-router-dom'

import {
  clearBgmLibraryItems,
  deleteBgmLibraryItem,
  listBgmLibraryItems,
  resolveBgmLibraryAudioUrl,
  updateBgmLibraryItem,
  type BgmLibraryItem,
} from '../../api/bgmLibrary'
import {
  clearEmotionReferenceItems,
  deleteEmotionReferenceItem,
  listEmotionReferenceItems,
  resolveEmotionReferenceAudioUrl,
  updateEmotionReferenceItem,
  type EmotionReferenceItem,
} from '../../api/emotionReference'
import {
  clearVoiceLibraryItems,
  deleteVoiceLibraryItem,
  listVoiceLibraryItems,
  resolveVoiceLibraryAudioUrl,
  updateVoiceLibraryItem,
  type VoiceLibraryItem,
} from '../../api/voiceLibrary'
import ConfirmDialogB from '../../features/feedback/ConfirmDialogB'
import ModalPortal from '../../features/feedback/ModalPortal'
import { useToast } from '../../features/feedback/ToastContext'

type VoiceTab = 'voice' | 'emotion' | 'bgm'
type VoiceLibraryData = {
  voice: VoiceLibraryItem[]
  emotion: EmotionReferenceItem[]
  bgm: BgmLibraryItem[]
}
type LibraryAction =
  | { kind: 'voice'; item: VoiceLibraryItem }
  | { kind: 'emotion'; item: EmotionReferenceItem }
  | { kind: 'bgm'; item: BgmLibraryItem }

type AudioPresentationItem = {
  key: string
  name: string
  secondary: string
  audioUrl: string
  action: LibraryAction
}

const emptyData: VoiceLibraryData = { voice: [], emotion: [], bgm: [] }
const tabs: Array<{
  value: VoiceTab
  label: string
  title: string
  description: string
  emptyTitle: string
  emptyDescription: string
  footer: string
}> = [
  {
    value: 'voice',
    label: '音色库',
    title: '我的全局音色库',
    description: '管理已保存的参考音色，可试听、重命名和编辑参考文本。',
    emptyTitle: '还没有保存音色',
    emptyDescription: '添加一段参考音频，完成试听、命名与确认后会显示在这里。',
    footer: '正式配音请在创作流程中选择音色',
  },
  {
    value: 'emotion',
    label: '情感参考',
    title: '我的情感参考',
    description: '管理创作时用于控制表达情绪的参考音频。',
    emptyTitle: '还没有情感参考',
    emptyDescription: '添加情感参考音频，完成标签与说明后会显示在这里。',
    footer: '情感参考可在创作流程的配音环节中选择',
  },
  {
    value: 'bgm',
    label: '背景音乐',
    title: '我的背景音乐',
    description: '管理创作时可选用的背景音乐，可试听、重命名和编辑说明。',
    emptyTitle: '还没有背景音乐',
    emptyDescription: '添加本地音乐，完成处理和命名后会显示在这里。',
    footer: '背景音乐可在创作流程的背景音乐步骤中选择',
  },
]

function isVoiceTab(value: string | null): value is VoiceTab {
  return value === 'voice' || value === 'emotion' || value === 'bgm'
}

function errorMessage(error: unknown, fallback = '声音素材加载失败，请稍后重试。') {
  return error instanceof Error && error.message.trim() ? error.message : fallback
}

function formatDuration(seconds: number | undefined) {
  if (!Number.isFinite(seconds) || Number(seconds) <= 0) return '--:--'
  const rounded = Math.floor(Number(seconds))
  const minutes = Math.floor(rounded / 60)
  const remaining = rounded % 60
  return `${String(minutes).padStart(2, '0')}:${String(remaining).padStart(2, '0')}`
}

function VoiceListSkeleton() {
  return (
    <div aria-label="正在加载声音素材" className="divide-y divide-slate-100">
      {Array.from({ length: 5 }, (_, index) => (
        <div key={index} className="flex min-h-[76px] items-center gap-3 py-3">
          <div className="h-11 w-11 shrink-0 animate-pulse rounded-full bg-slate-200" />
          <div className="min-w-0 flex-1 space-y-2">
            <div className="h-4 w-1/3 animate-pulse rounded bg-slate-200" />
            <div className="h-3 w-4/5 animate-pulse rounded bg-slate-100" />
          </div>
          <div className="h-3 w-10 animate-pulse rounded bg-slate-100" />
        </div>
      ))}
    </div>
  )
}

export default function MobileVoiceLibrary() {
  const { showError, showSuccess } = useToast()
  const [searchParams, setSearchParams] = useSearchParams()
  const activeTab: VoiceTab = isVoiceTab(searchParams.get('tab'))
    ? searchParams.get('tab') as VoiceTab
    : 'voice'
  const [data, setData] = useState<VoiceLibraryData>(emptyData)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [durations, setDurations] = useState<Record<string, number>>({})
  const [playingKey, setPlayingKey] = useState<string | null>(null)
  const [playbackErrorKey, setPlaybackErrorKey] = useState<string | null>(null)
  const [headerMenuOpen, setHeaderMenuOpen] = useState(false)
  const [actionItem, setActionItem] = useState<LibraryAction | null>(null)
  const [editItem, setEditItem] = useState<LibraryAction | null>(null)
  const [deleteItem, setDeleteItem] = useState<LibraryAction | null>(null)
  const [clearOpen, setClearOpen] = useState(false)
  const audioRefs = useRef(new Map<string, HTMLAudioElement>())

  const load = useCallback(async () => {
    setLoading(true)
    setError('')
    try {
      const [voice, emotion, bgm] = await Promise.all([
        listVoiceLibraryItems(),
        listEmotionReferenceItems(),
        listBgmLibraryItems(),
      ])
      setData({ voice, emotion, bgm })
    } catch (loadError) {
      setError(errorMessage(loadError))
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    void load()
  }, [load])

  const stopAllAudio = useCallback(() => {
    audioRefs.current.forEach((audio) => {
      audio.pause()
      audio.currentTime = 0
    })
    setPlayingKey(null)
  }, [])

  useEffect(() => () => {
    audioRefs.current.forEach((audio) => {
      audio.pause()
      audio.currentTime = 0
    })
  }, [])

  const activeCopy = tabs.find((tab) => tab.value === activeTab) ?? tabs[0]
  const items = useMemo<AudioPresentationItem[]>(() => {
    if (activeTab === 'voice') {
      return data.voice.map((item) => ({
        key: `voice:${item.id}`,
        name: item.name,
        secondary: item.referenceText.trim()
          ? `参考文本：${item.referenceText.trim()}`
          : '未填写参考文本',
        audioUrl: resolveVoiceLibraryAudioUrl(item.audioUrl),
        action: { kind: 'voice', item },
      }))
    }
    if (activeTab === 'emotion') {
      return data.emotion.map((item) => ({
        key: `emotion:${item.id}`,
        name: item.name,
        secondary: item.description.trim() ? item.description.trim() : '未填写说明',
        audioUrl: resolveEmotionReferenceAudioUrl(item.audioUrl),
        action: { kind: 'emotion', item },
      }))
    }
    return data.bgm.map((item) => ({
      key: `bgm:${item.id}`,
      name: item.name,
      secondary: item.description.trim() ? item.description.trim() : '未填写说明',
      audioUrl: resolveBgmLibraryAudioUrl(item.audioUrl),
      action: { kind: 'bgm', item },
    }))
  }, [activeTab, data])

  const selectTab = (tab: VoiceTab) => {
    if (tab === activeTab) return
    stopAllAudio()
    setPlaybackErrorKey(null)
    setHeaderMenuOpen(false)
    const nextParams = new URLSearchParams(searchParams)
    nextParams.set('tab', tab)
    setSearchParams(nextParams, { replace: true })
  }

  const togglePlayback = async (item: AudioPresentationItem) => {
    const target = audioRefs.current.get(item.key)
    if (!target || !item.audioUrl) return

    if (playingKey === item.key) {
      target.pause()
      target.currentTime = 0
      setPlayingKey(null)
      return
    }

    audioRefs.current.forEach((audio) => {
      if (audio !== target) {
        audio.pause()
        audio.currentTime = 0
      }
    })
    setPlaybackErrorKey(null)
    try {
      await target.play()
      setPlayingKey(item.key)
    } catch {
      setPlayingKey(null)
      setPlaybackErrorKey(item.key)
    }
  }

  const recordDuration = (key: string, event: SyntheticEvent<HTMLAudioElement>) => {
    const seconds = event.currentTarget.duration
    if (!Number.isFinite(seconds) || seconds <= 0) return
    setDurations((current) => (
      current[key] === seconds ? current : { ...current, [key]: seconds }
    ))
  }

  const removeItem = (action: LibraryAction) => {
    setData((current) => ({
      ...current,
      [action.kind]: current[action.kind].filter((item) => item.id !== action.item.id),
    }))
  }

  return (
    <>
      <ModalPortal>
        <div className="fixed right-2 top-[calc(env(safe-area-inset-top)+11px)] z-20 flex h-11 items-center">
          <Link
            to={`/voices/new?type=${activeTab}`}
            className="flex h-11 -translate-x-[10px] items-center gap-1 rounded-full px-1 text-[11px] font-medium leading-[16px] text-slate-500 active:bg-slate-100"
          >
            <span className="flex h-[18px] w-[18px] items-center justify-center rounded-full bg-violet-600 text-white">
              <Plus size={12} strokeWidth={2.5} aria-hidden="true" />
            </span>
            <span className="hidden min-[360px]:inline">添加</span>
          </Link>
          <button
            type="button"
            aria-label="更多声音库操作"
            aria-expanded={headerMenuOpen}
            onClick={() => setHeaderMenuOpen((value) => !value)}
            className="flex h-11 w-11 items-center justify-center rounded-full text-slate-900 active:bg-slate-100"
          >
            <Ellipsis size={19} aria-hidden="true" />
          </button>
        </div>
      </ModalPortal>

      {headerMenuOpen ? (
        <>
          <button
            type="button"
            aria-label="关闭声音库操作菜单"
            className="fixed inset-0 z-[21] cursor-default"
            onClick={() => setHeaderMenuOpen(false)}
          />
          <div className="fixed right-3 top-[calc(env(safe-area-inset-top)+52px)] z-[22] w-44 overflow-hidden rounded-xl border border-slate-200 bg-white p-1.5 shadow-[0_14px_34px_rgba(15,23,42,0.16)]">
            <button
              type="button"
              disabled={data[activeTab].length === 0}
              onClick={() => {
                setHeaderMenuOpen(false)
                setClearOpen(true)
              }}
              className="flex min-h-11 w-full items-center gap-2 rounded-lg px-3 text-left text-sm font-bold text-red-600 active:bg-red-50 disabled:opacity-40"
            >
              <Trash2 size={17} aria-hidden="true" />
              清空{activeCopy.label}
            </button>
          </div>
        </>
      ) : null}

      <div className="flex min-h-[calc(100dvh-56px)] flex-col bg-white px-[18px] pb-8 pt-[22px] min-[640px]:px-6">
        <div role="tablist" aria-label="声音素材类型" className="grid h-[30px] w-[300px] max-w-full grid-cols-3 gap-2">
          {tabs.map((tab) => {
            const active = tab.value === activeTab
            const count = data[tab.value].length
            return (
              <span key={tab.value} className="relative h-[30px]">
                <button
                  type="button"
                  role="tab"
                  aria-selected={active}
                  onClick={() => selectTab(tab.value)}
                  className="absolute -top-[7px] left-0 flex h-11 w-full items-center text-[12px] font-semibold leading-[18px] transition focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-violet-500"
                >
                  <span className={`flex h-[30px] w-full items-center justify-center rounded-lg border px-1 ${
                    active
                      ? 'border-violet-200 bg-violet-50 text-violet-600 shadow-[inset_0_0_0_2px_rgba(139,92,246,0.08)]'
                      : 'border-slate-200 bg-white text-slate-500 active:bg-slate-50'
                  }`}>
                    {tab.label}&nbsp;<span className="tabular-nums">{loading ? '…' : count}</span>
                  </span>
                </button>
              </span>
            )
          })}
        </div>

        <div className="mt-6 flex items-center justify-between gap-4">
          <h2 className="text-[15px] font-[550] leading-[22px] text-slate-950">{activeCopy.title}</h2>
          {!loading && !error ? (
            <span className="shrink-0 text-[11px] font-medium leading-[18px] tabular-nums text-slate-500">{items.length} 个</span>
          ) : null}
        </div>
        <p className="mt-1 text-[11px] font-normal leading-[18px] text-slate-500">{activeCopy.description}</p>

        <div className="mt-2.5 min-h-0 flex-1">
          {loading ? (
            <VoiceListSkeleton />
          ) : error ? (
            <section aria-live="polite" className="flex min-h-64 flex-col items-center justify-center px-6 text-center">
              <span className="flex h-12 w-12 items-center justify-center rounded-full bg-rose-50 text-rose-600">
                <AlertCircle size={23} aria-hidden="true" />
              </span>
              <h3 className="mt-4 text-base font-semibold text-slate-900">暂时无法加载声音素材</h3>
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
          ) : items.length === 0 ? (
            <section className="flex min-h-64 flex-col items-center justify-center px-6 text-center">
              <span className="flex h-14 w-14 items-center justify-center rounded-2xl bg-violet-50 text-violet-600">
                {activeTab === 'voice'
                  ? <Mic2 size={27} aria-hidden="true" />
                  : activeTab === 'emotion'
                    ? <Heart size={27} aria-hidden="true" />
                    : <Music2 size={27} aria-hidden="true" />}
              </span>
              <h3 className="mt-4 text-base font-semibold text-slate-900">{activeCopy.emptyTitle}</h3>
              <p className="mt-2 max-w-sm text-[13px] leading-[22px] text-slate-500">{activeCopy.emptyDescription}</p>
              <Link
                to={`/voices/new?type=${activeTab}`}
                className="mt-5 inline-flex min-h-11 items-center gap-2 rounded-xl bg-violet-600 px-4 text-sm font-semibold text-white active:bg-violet-700"
              >
                <Plus size={18} aria-hidden="true" />
                添加{activeCopy.label}
              </Link>
            </section>
          ) : (
            <div className="divide-y divide-slate-100">
              {items.map((item) => {
                const playing = playingKey === item.key
                const playbackFailed = playbackErrorKey === item.key
                return (
                  <article key={item.key} className="flex min-h-[76px] items-center py-3">
                    <button
                      type="button"
                      disabled={!item.audioUrl}
                      aria-label={playing ? `停止${item.name}` : `播放${item.name}`}
                      onClick={() => void togglePlayback(item)}
                      className="flex h-11 w-11 shrink-0 items-center justify-center rounded-full transition focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-violet-500/20 disabled:cursor-not-allowed disabled:opacity-40"
                    >
                      <span className={`flex h-9 w-9 items-center justify-center rounded-full ${
                        playing
                          ? 'bg-gradient-to-br from-violet-600 to-indigo-600 text-white shadow-sm active:opacity-90'
                          : 'bg-violet-50 text-slate-900 active:scale-95 active:bg-violet-100'
                      }`}>
                      {playing
                        ? <Square size={15} fill="currentColor" aria-hidden="true" />
                        : <Play size={18} className="ml-0.5" fill="currentColor" aria-hidden="true" />}
                      </span>
                    </button>

                    <span className="ml-1 flex h-11 w-6 shrink-0 items-center justify-center text-violet-600" aria-hidden="true">
                      {playing ? <AudioLines size={23} strokeWidth={2.6} /> : null}
                    </span>

                    <div className="ml-2 min-w-0 flex-1">
                      <h3 className="truncate text-[15px] font-semibold leading-[22px] text-slate-950">{item.name}</h3>
                      <p className={`truncate text-[12px] font-normal leading-[18px] ${playbackFailed ? 'text-rose-600' : 'text-slate-500'}`}>
                        {playbackFailed ? '音频暂时无法播放' : item.secondary}
                      </p>
                    </div>

                    <span className={`ml-2 w-8 shrink-0 text-right text-[12px] font-medium leading-[18px] tabular-nums ${
                      playing ? 'text-violet-600' : 'text-slate-400'
                    }`}>
                      {formatDuration(durations[item.key])}
                    </span>

                    <button
                      type="button"
                      aria-label={`更多${item.name}操作`}
                      onClick={() => setActionItem(item.action)}
                      className="ml-1 flex h-11 w-11 shrink-0 items-center justify-center rounded-full text-slate-900 active:bg-slate-50"
                    >
                      <span className="flex h-7 w-7 translate-x-1 items-center justify-center rounded-full border border-slate-200">
                        <Ellipsis size={18} aria-hidden="true" />
                      </span>
                    </button>

                    <audio
                      ref={(node) => {
                        if (node) audioRefs.current.set(item.key, node)
                        else audioRefs.current.delete(item.key)
                      }}
                      src={item.audioUrl || undefined}
                      preload="metadata"
                      onLoadedMetadata={(event) => recordDuration(item.key, event)}
                      onEnded={() => {
                        setPlayingKey((current) => current === item.key ? null : current)
                      }}
                      onError={() => {
                        if (playingKey === item.key) {
                          setPlayingKey(null)
                          setPlaybackErrorKey(item.key)
                        }
                      }}
                      className="hidden"
                    />
                  </article>
                )
              })}
            </div>
          )}
        </div>

      </div>

      {!loading && !error && items.length > 0 ? (
        <ModalPortal>
          <p className="pointer-events-none fixed inset-x-0 bottom-[calc(75px+env(safe-area-inset-bottom))] z-10 text-center text-[11px] font-normal leading-[18px] text-slate-400">
            {activeCopy.footer}
          </p>
        </ModalPortal>
      ) : null}

      <LibraryActionSheet
        action={actionItem}
        onClose={() => setActionItem(null)}
        onEdit={(action) => {
          setActionItem(null)
          setEditItem(action)
        }}
        onDelete={(action) => {
          setActionItem(null)
          setDeleteItem(action)
        }}
      />

      <LibraryEditDialog
        action={editItem}
        onClose={() => setEditItem(null)}
        onSave={async (action, name, secondary) => {
          try {
            if (action.kind === 'voice') {
              const response = await updateVoiceLibraryItem(action.item.id, { name, referenceText: secondary })
              setData((current) => ({
                ...current,
                voice: current.voice.map((item) => item.id === action.item.id ? response.item : item),
              }))
            } else if (action.kind === 'emotion') {
              const response = await updateEmotionReferenceItem(action.item.id, { name, description: secondary })
              setData((current) => ({
                ...current,
                emotion: current.emotion.map((item) => item.id === action.item.id ? response.item : item),
              }))
            } else {
              const response = await updateBgmLibraryItem(action.item.id, { name, description: secondary })
              setData((current) => ({
                ...current,
                bgm: current.bgm.map((item) => item.id === action.item.id ? response.item : item),
              }))
            }
            setEditItem(null)
            showSuccess('声音素材已保存')
          } catch (saveError) {
            showError(errorMessage(saveError, '保存失败，请稍后重试。'))
          }
        }}
      />

      <ConfirmDialogB
        open={!!deleteItem}
        title="删除这条声音素材？"
        description={deleteItem ? `“${deleteItem.item.name}”删除后无法恢复。` : undefined}
        confirmLabel="确认删除"
        busyLabel="正在删除..."
        cancelLabel="取消"
        tone="danger"
        onCancel={() => setDeleteItem(null)}
        onConfirm={async () => {
          if (!deleteItem) return
          try {
            if (deleteItem.kind === 'voice') await deleteVoiceLibraryItem(deleteItem.item.id)
            else if (deleteItem.kind === 'emotion') await deleteEmotionReferenceItem(deleteItem.item.id)
            else await deleteBgmLibraryItem(deleteItem.item.id)
            stopAllAudio()
            removeItem(deleteItem)
            setDeleteItem(null)
            showSuccess('声音素材已删除')
          } catch (deleteError) {
            showError(errorMessage(deleteError, '删除失败，请稍后重试。'))
          }
        }}
      />

      <ConfirmDialogB
        open={clearOpen}
        title={`清空${activeCopy.label}？`}
        description={`当前分类中的 ${data[activeTab].length} 条素材将全部删除，此操作无法撤销。`}
        confirmLabel="确认清空"
        busyLabel="正在清空..."
        cancelLabel="取消"
        tone="danger"
        onCancel={() => setClearOpen(false)}
        onConfirm={async () => {
          try {
            if (activeTab === 'voice') await clearVoiceLibraryItems()
            else if (activeTab === 'emotion') await clearEmotionReferenceItems()
            else await clearBgmLibraryItems()
            stopAllAudio()
            setData((current) => ({ ...current, [activeTab]: [] }))
            setClearOpen(false)
            showSuccess(`${activeCopy.label}已清空`)
          } catch (clearError) {
            showError(errorMessage(clearError, '清空失败，请稍后重试。'))
          }
        }}
      />
    </>
  )
}

function LibraryActionSheet({
  action,
  onClose,
  onEdit,
  onDelete,
}: {
  action: LibraryAction | null
  onClose: () => void
  onEdit: (action: LibraryAction) => void
  onDelete: (action: LibraryAction) => void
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
          <button
            type="button"
            onClick={() => onEdit(action)}
            className="flex min-h-12 w-full items-center gap-3 rounded-xl px-3 text-sm font-bold text-slate-800 active:bg-slate-50"
          >
            <Pencil size={18} aria-hidden="true" />
            编辑名称与说明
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

function LibraryEditDialog({
  action,
  onClose,
  onSave,
}: {
  action: LibraryAction | null
  onClose: () => void
  onSave: (action: LibraryAction, name: string, secondary: string) => Promise<void>
}) {
  const [name, setName] = useState('')
  const [secondary, setSecondary] = useState('')
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    setName(action?.item.name ?? '')
    if (action?.kind === 'voice') setSecondary(action.item.referenceText)
    else setSecondary(action?.item.description ?? '')
    setBusy(false)
  }, [action])

  if (!action) return null
  const secondaryLabel = action.kind === 'voice' ? '参考文本' : '说明'
  return (
    <ModalPortal>
      <div className="fixed inset-0 z-[108] flex items-center justify-center bg-slate-950/55 px-4" onClick={() => !busy && onClose()}>
        <section
          role="dialog"
          aria-modal="true"
          aria-label="编辑声音素材"
          className="w-full max-w-sm rounded-2xl bg-white p-5 shadow-2xl"
          onClick={(event) => event.stopPropagation()}
        >
          <h3 className="text-lg font-semibold text-slate-950">编辑声音素材</h3>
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
          <label className="mt-4 block text-sm font-semibold text-slate-700">
            {secondaryLabel}
            <textarea
              value={secondary}
              onChange={(event) => setSecondary(event.target.value)}
              rows={3}
              className="mt-2 w-full resize-none rounded-xl border border-slate-200 px-3 py-2.5 text-sm outline-none focus:border-violet-500 focus:ring-4 focus:ring-violet-500/10"
            />
          </label>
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
                  await onSave(action, name.trim(), secondary.trim())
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
