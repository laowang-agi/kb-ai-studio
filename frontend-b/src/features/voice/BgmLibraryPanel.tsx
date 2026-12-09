import { useEffect, useRef, useState, type ChangeEvent, type DragEvent } from 'react'

import {
  clearBgmLibraryItems,
  createBgmLibraryItem,
  deleteBgmLibraryItem,
  discardTempBgmAudio,
  getBgmTaskResult,
  listBgmLibraryItems,
  processBgmReferenceAudio,
  resolveBgmLibraryAudioUrl,
  updateBgmLibraryItem,
  type ProcessBgmReferenceResult,
  type BgmLibraryItem,
} from '../../api/bgmLibrary'
import { UPLOAD_LIMIT_BYTES, assertFileWithinLimit } from '../../api/uploadLimits'
import ModalPortal from '../feedback/ModalPortal'
import { useToast } from '../feedback/ToastContext'
import {
  UploadProgressModal,
  createInitialUploadProgressFromSize,
  toUploadProcessingProgress,
  toUploadProgressView,
  type UploadProgressView,
} from '../feedback/UploadProgress'

type UploadDraft = {
  id: string
  file: File
  name: string
  description: string
  tempAudioId: string
  audioUrl: string
  sourceAudioFilename: string
}

const ACCEPTED_AUDIO_TYPES = '.mp3,.wav,.m4a,.aac,.flac,.ogg'
const ACCEPTED_EXTENSIONS = new Set(['mp3', 'wav', 'm4a', 'aac', 'flac', 'ogg'])

export default function BgmLibraryPanel() {
  const { showError, showInfo, showSuccess } = useToast()
  const listAudioRef = useRef<HTMLAudioElement | null>(null)
  const detailAudioRef = useRef<HTMLAudioElement | null>(null)
  const fileInputRef = useRef<HTMLInputElement | null>(null)

  const [items, setItems] = useState<BgmLibraryItem[]>([])
  const [itemsLoading, setItemsLoading] = useState(false)
  const [audioDurations, setAudioDurations] = useState<Record<string, string>>({})
  const [playingAudioId, setPlayingAudioId] = useState<string | null>(null)

  const [uploadModalOpen, setUploadModalOpen] = useState(false)
  const [uploadDrafts, setUploadDrafts] = useState<UploadDraft[]>([])
  const [uploadError, setUploadError] = useState('')
  const [uploadBusy, setUploadBusy] = useState(false)
  const [uploadProgress, setUploadProgress] = useState<UploadProgressView | null>(null)
  const [dragActive, setDragActive] = useState(false)

  const [detailTarget, setDetailTarget] = useState<BgmLibraryItem | null>(null)
  const [detailName, setDetailName] = useState('')
  const [detailDescription, setDetailDescription] = useState('')
  const [detailSaving, setDetailSaving] = useState(false)
  const [detailAudioPlaying, setDetailAudioPlaying] = useState(false)
  const [detailAudioDurationSeconds, setDetailAudioDurationSeconds] = useState(0)
  const [detailAudioCurrentTimeSeconds, setDetailAudioCurrentTimeSeconds] = useState(0)

  const [deleteTarget, setDeleteTarget] = useState<BgmLibraryItem | null>(null)
  const [deleteBusy, setDeleteBusy] = useState(false)
  const [clearConfirmOpen, setClearConfirmOpen] = useState(false)
  const [clearBusy, setClearBusy] = useState(false)

  useEffect(() => {
    void loadItems()
  }, [])

  useEffect(() => {
    if (!items.length) return
    let cancelled = false
    items.forEach((item) => {
      if (audioDurations[item.id]) return
      const audio = new Audio(resolveBgmLibraryAudioUrl(item.audioUrl))
      audio.preload = 'metadata'
      audio.onloadedmetadata = () => {
        if (cancelled) return
        setAudioDurations((current) => ({
          ...current,
          [item.id]: formatDuration(audio.duration),
        }))
      }
    })
    return () => {
      cancelled = true
    }
  }, [items, audioDurations])

  useEffect(() => {
    const audio = listAudioRef.current
    if (!audio) return

    const handleEnded = () => {
      setPlayingAudioId(null)
      audio.currentTime = 0
    }

    audio.addEventListener('ended', handleEnded)
    return () => {
      audio.removeEventListener('ended', handleEnded)
    }
  }, [])

  useEffect(() => {
    const audio = detailAudioRef.current
    if (!audio || !detailTarget) return

    const handleLoadedMetadata = () => {
      setDetailAudioDurationSeconds(audio.duration || 0)
    }
    const handleTimeUpdate = () => {
      setDetailAudioCurrentTimeSeconds(audio.currentTime || 0)
    }
    const handleEnded = () => {
      setDetailAudioPlaying(false)
      setDetailAudioCurrentTimeSeconds(0)
      audio.currentTime = 0
    }

    audio.addEventListener('loadedmetadata', handleLoadedMetadata)
    audio.addEventListener('timeupdate', handleTimeUpdate)
    audio.addEventListener('ended', handleEnded)

    if (audio.readyState >= 1) {
      handleLoadedMetadata()
    }

    return () => {
      audio.removeEventListener('loadedmetadata', handleLoadedMetadata)
      audio.removeEventListener('timeupdate', handleTimeUpdate)
      audio.removeEventListener('ended', handleEnded)
    }
  }, [detailTarget])

  async function loadItems() {
    setItemsLoading(true)
    try {
      setItems(await listBgmLibraryItems())
    } catch (error) {
      showError(error instanceof Error ? error.message : '加载背景音乐失败')
    } finally {
      setItemsLoading(false)
    }
  }

  function openUploadModal() {
    setUploadDrafts([])
    setUploadError('')
    setUploadProgress(null)
    setDragActive(false)
    setUploadModalOpen(true)
  }

  function closeUploadModal(saved = false) {
    if (uploadBusy) return
    if (!saved && uploadDrafts.length > 0) {
      uploadDrafts.forEach((draft) => {
        if (draft.tempAudioId) void discardTempBgmAudio(draft.tempAudioId)
      })
    }
    setUploadModalOpen(false)
    setUploadDrafts([])
    setUploadError('')
    setUploadProgress(null)
    setDragActive(false)
  }

  async function appendFiles(fileList: FileList | File[]) {
    if (uploadBusy) return
    const files = Array.from(fileList)
    const validFiles = files.filter((file) => isSupportedAudio(file.name))

    if (!validFiles.length) {
      const message = '请选择支持的音频格式：mp3 / wav / m4a / aac / flac / ogg'
      setUploadError(message)
      showError(message)
      return
    }

    if (validFiles.length < files.length) {
      showInfo(`已跳过 ${files.length - validFiles.length} 个不支持的文件`)
    }

    const acceptedFiles: File[] = []
    const sizeErrors: string[] = []
    validFiles.forEach((file) => {
      try {
        assertFileWithinLimit(file, UPLOAD_LIMIT_BYTES.bgm, 'BGM')
        acceptedFiles.push(file)
      } catch (error) {
        sizeErrors.push(error instanceof Error ? error.message : 'BGM 文件超过大小限制')
      }
    })

    if (sizeErrors.length) {
      const message = sizeErrors.length === 1 ? sizeErrors[0] : `已跳过 ${sizeErrors.length} 个超过大小限制的 BGM 文件`
      setUploadError(message)
      showError(message)
    }
    if (!acceptedFiles.length) {
      return
    }
    setUploadError('')
    setUploadBusy(true)
    try {
      for (const file of acceptedFiles) {
        setUploadProgress(createInitialUploadProgressFromSize(file.size))
        const createdTask = await processBgmReferenceAudio({ file }, {
          onUploadProgress: (progress) => setUploadProgress(toUploadProgressView(progress)),
        })
        setUploadProgress((current) => toUploadProcessingProgress(current, [file]))
        const taskResult = await waitForBgmTask(createdTask.task_id)
        if (!taskResult?.tempAudioId) {
          throw new Error('BGM 处理完成后缺少 tempAudioId')
        }

        setUploadDrafts((current) => [
          ...current,
          {
            id: createDraftId(),
            file,
            name: getDefaultBgmName(file.name),
            description: '',
            tempAudioId: taskResult.tempAudioId,
            audioUrl: taskResult.audioUrl,
            sourceAudioFilename: taskResult.sourceAudioFilename || file.name,
          },
        ])
      }
      showSuccess(acceptedFiles.length === 1 ? '背景音乐已上传，可确认添加' : `已上传 ${acceptedFiles.length} 首背景音乐，可确认添加`)
    } catch (error) {
      const message = error instanceof Error ? error.message : '上传背景音乐失败'
      setUploadError(message)
      showError(message)
    } finally {
      setUploadBusy(false)
      setUploadProgress(null)
    }
  }

  function handleFileInputChange(event: ChangeEvent<HTMLInputElement>) {
    if (event.target.files?.length) {
      void appendFiles(event.target.files)
      event.target.value = ''
    }
  }

  function handleDrop(event: DragEvent<HTMLDivElement>) {
    event.preventDefault()
    setDragActive(false)
    if (event.dataTransfer.files?.length) {
      void appendFiles(event.dataTransfer.files)
    }
  }

  async function waitForBgmTask(taskId: string): Promise<ProcessBgmReferenceResult> {
    while (true) {
      const task = await getBgmTaskResult<ProcessBgmReferenceResult>(taskId)
      if (task.status === 'completed' && task.result) {
        return task.result
      }
      if (task.status === 'failed') {
        throw new Error(extractTaskError(task.error) || 'BGM 处理失败')
      }
      await sleep(1200)
    }
  }

  async function handleUpload() {
    if (!uploadDrafts.length) {
      const message = '请先选择要上传的 BGM 文件'
      setUploadError(message)
      showInfo(message)
      return
    }
    if (uploadDrafts.some((item) => !item.name.trim())) {
      const message = '每个 BGM 都需要填写命名'
      setUploadError(message)
      showError(message)
      return
    }
    try {
      uploadDrafts.forEach((draft) => assertFileWithinLimit(draft.file, UPLOAD_LIMIT_BYTES.bgm, 'BGM'))
    } catch (error) {
      const message = error instanceof Error ? error.message : 'BGM 文件超过大小限制'
      setUploadError(message)
      showError(message)
      return
    }
    setUploadError('')

    setUploadBusy(true)
    try {
      for (const draft of uploadDrafts) {
        if (!draft.tempAudioId) {
          throw new Error('BGM 尚未上传完成，请重新选择文件')
        }

        await createBgmLibraryItem({
          name: draft.name.trim(),
          description: draft.description.trim(),
          tempAudioId: draft.tempAudioId,
        })
      }
      await loadItems()
      showSuccess(uploadDrafts.length === 1 ? '背景音乐已上传' : `已批量上传 ${uploadDrafts.length} 首背景音乐`)
      closeUploadModal(true)
    } catch (error) {
      showError(error instanceof Error ? error.message : '上传背景音乐失败')
    } finally {
      setUploadBusy(false)
    }
  }

  async function toggleListAudio(itemId: string, audioUrl: string) {
    const audio = listAudioRef.current
    if (!audio) return

    if (playingAudioId === itemId) {
      audio.pause()
      audio.currentTime = 0
      setPlayingAudioId(null)
      return
    }

    try {
      if (detailAudioRef.current && !detailAudioRef.current.paused) {
        detailAudioRef.current.pause()
        detailAudioRef.current.currentTime = 0
        setDetailAudioPlaying(false)
        setDetailAudioCurrentTimeSeconds(0)
      }
      audio.pause()
      audio.currentTime = 0
      audio.src = audioUrl
      await audio.play()
      setPlayingAudioId(itemId)
    } catch (error) {
      setPlayingAudioId(null)
      showError(error instanceof Error ? error.message : '播放背景音乐失败')
    }
  }

  function openDetailModal(item: BgmLibraryItem) {
    setDetailTarget(item)
    setDetailName(item.name)
    setDetailDescription(item.description || '')
    setDetailAudioPlaying(false)
    setDetailAudioDurationSeconds(0)
    setDetailAudioCurrentTimeSeconds(0)
  }

  function closeDetailModal() {
    if (detailSaving) return
    if (detailAudioRef.current) {
      detailAudioRef.current.pause()
      detailAudioRef.current.currentTime = 0
    }
    setDetailTarget(null)
    setDetailName('')
    setDetailDescription('')
    setDetailAudioPlaying(false)
    setDetailAudioDurationSeconds(0)
    setDetailAudioCurrentTimeSeconds(0)
  }

  async function toggleDetailAudio() {
    const audio = detailAudioRef.current
    if (!audio) return

    if (detailAudioPlaying) {
      audio.pause()
      audio.currentTime = 0
      setDetailAudioPlaying(false)
      setDetailAudioCurrentTimeSeconds(0)
      return
    }

    try {
      if (listAudioRef.current && !listAudioRef.current.paused) {
        listAudioRef.current.pause()
        listAudioRef.current.currentTime = 0
        setPlayingAudioId(null)
      }
      await audio.play()
      setDetailAudioPlaying(true)
    } catch (error) {
      showError(error instanceof Error ? error.message : '播放背景音乐失败')
    }
  }

  async function handleSaveDetail() {
    if (!detailTarget) return
    if (!detailName.trim()) {
      showError('BGM 命名不能为空')
      return
    }

    setDetailSaving(true)
    try {
      const response = await updateBgmLibraryItem(detailTarget.id, {
        name: detailName.trim(),
        description: detailDescription.trim(),
      })
      setItems((current) => current.map((item) => (item.id === detailTarget.id ? response.item : item)))
      showSuccess(response.message || '背景音乐信息已更新')
      closeDetailModal()
    } catch (error) {
      showError(error instanceof Error ? error.message : '更新背景音乐失败')
    } finally {
      setDetailSaving(false)
    }
  }

  async function handleDelete() {
    if (!deleteTarget) return
    setDeleteBusy(true)
    try {
      const response = await deleteBgmLibraryItem(deleteTarget.id)
      setItems((current) => current.filter((item) => item.id !== deleteTarget.id))
      setDeleteTarget(null)
      showSuccess(response.message || '背景音乐已删除')
    } catch (error) {
      showError(error instanceof Error ? error.message : '删除背景音乐失败')
    } finally {
      setDeleteBusy(false)
    }
  }

  async function handleClearAll() {
    setClearBusy(true)
    try {
      const response = await clearBgmLibraryItems()
      listAudioRef.current?.pause()
      detailAudioRef.current?.pause()
      setItems([])
      setAudioDurations({})
      setPlayingAudioId(null)
      setDetailTarget(null)
      setDeleteTarget(null)
      setClearConfirmOpen(false)
      showSuccess(response.message || '背景音乐库已全部清空')
    } catch (error) {
      showError(error instanceof Error ? error.message : '全部清空背景音乐失败')
    } finally {
      setClearBusy(false)
    }
  }

  return (
    <>
    <div className="animate-fade-in flex h-full flex-col">
      <BgmSectionHeader
        itemsCount={items.length}
        onAdd={openUploadModal}
        onClear={items.length > 0 ? () => setClearConfirmOpen(true) : undefined}
        clearDisabled={itemsLoading || clearBusy}
      />

      {itemsLoading ? (
        <BgmLibraryLoadingState />
      ) : items.length === 0 ? (
        <BgmLibraryEmptyState onAdd={openUploadModal} />
      ) : (
        <div className="flex flex-col gap-3 pb-6">
          {items.map((item) => (
            <BgmLibraryRow
              key={item.id}
              item={item}
              duration={audioDurations[item.id] || '--:--'}
              accent="emerald"
              playing={playingAudioId === item.id}
              onPlay={() => void toggleListAudio(item.id, resolveBgmLibraryAudioUrl(item.audioUrl))}
              onEdit={() => openDetailModal(item)}
              onDelete={() => setDeleteTarget(item)}
            />
          ))}
        </div>
      )}

      <audio ref={listAudioRef} className="hidden" />
    </div>

      <ModalPortal>
        {uploadModalOpen ? (
          <AddBgmModal
            fileInputRef={fileInputRef}
            drafts={uploadDrafts}
            error={uploadError}
            dragActive={dragActive}
            busy={uploadBusy}
            onClose={() => closeUploadModal()}
            onChooseFile={() => fileInputRef.current?.click()}
            onFileChange={handleFileInputChange}
            onDragEnter={() => setDragActive(true)}
            onDragLeave={() => setDragActive(false)}
            onDrop={handleDrop}
            onRemoveDraft={(draftId) => setUploadDrafts((current) => {
              const target = current.find((item) => item.id === draftId)
              if (target?.tempAudioId) void discardTempBgmAudio(target.tempAudioId)
              return current.filter((item) => item.id !== draftId)
            })}
            onDraftNameChange={(draftId, value) => setUploadDrafts((current) => current.map((item) => (item.id === draftId ? { ...item, name: value } : item)))}
            onDraftDescriptionChange={(draftId, value) => setUploadDrafts((current) => current.map((item) => (item.id === draftId ? { ...item, description: value } : item)))}
            onConfirm={() => void handleUpload()}
          />
        ) : null}

        {detailTarget ? (
          <BgmDetailModal
            item={detailTarget}
            audioRef={detailAudioRef}
            playing={detailAudioPlaying}
            durationLabel={formatDuration(detailAudioDurationSeconds)}
            progressPercent={detailAudioDurationSeconds > 0 ? Math.min((detailAudioCurrentTimeSeconds / detailAudioDurationSeconds) * 100, 100) : 0}
            busy={detailSaving}
            name={detailName}
            description={detailDescription}
            onClose={closeDetailModal}
            onToggleAudio={() => void toggleDetailAudio()}
            onNameChange={setDetailName}
            onDescriptionChange={setDetailDescription}
            onSave={() => void handleSaveDetail()}
          />
        ) : null}

        {deleteTarget ? (
          <ConfirmDialog
            title="删除背景音乐"
            description={`确定要删除“${deleteTarget.name}”吗？`}
            busy={deleteBusy}
            onClose={() => setDeleteTarget(null)}
            onConfirm={() => void handleDelete()}
          />
        ) : null}

        {clearConfirmOpen ? (
          <ConfirmDialog
            title="全部清空背景音乐"
            description="确定清空当前全部背景音乐吗？这会同时删除背景音乐记录和相关音频文件，且无法恢复。"
            busy={clearBusy}
            confirmLabel="确认清空"
            busyLabel="清空中..."
            onClose={() => !clearBusy && setClearConfirmOpen(false)}
            onConfirm={() => void handleClearAll()}
          />
        ) : null}
      </ModalPortal>
      <UploadProgressModal
        open={Boolean(uploadProgress)}
        progress={uploadProgress}
        title="背景音乐上传中"
        description="文件正在传输到服务器，请保持页面打开"
        processingTitle="上传完成，正在处理背景音乐"
        processingDescription="后端正在处理背景音乐，请稍候"
        accent="emerald"
      />
    </>
  )
}

function AddBgmModal({
  fileInputRef,
  drafts,
  error,
  dragActive,
  busy,
  onClose,
  onChooseFile,
  onFileChange,
  onDragEnter,
  onDragLeave,
  onDrop,
  onRemoveDraft,
  onDraftNameChange,
  onDraftDescriptionChange,
  onConfirm,
}: {
  fileInputRef: React.RefObject<HTMLInputElement | null>
  drafts: UploadDraft[]
  error: string
  dragActive: boolean
  busy: boolean
  onClose: () => void
  onChooseFile: () => void
  onFileChange: (event: ChangeEvent<HTMLInputElement>) => void
  onDragEnter: () => void
  onDragLeave: () => void
  onDrop: (event: DragEvent<HTMLDivElement>) => void
  onRemoveDraft: (draftId: string) => void
  onDraftNameChange: (draftId: string, value: string) => void
  onDraftDescriptionChange: (draftId: string, value: string) => void
  onConfirm: () => void
}) {
  return (
    <div className="fixed inset-0 z-[96] flex items-center justify-center bg-slate-900/45 px-4 py-6 backdrop-blur-[6px]">
      <div className="flex w-full max-w-[720px] flex-col overflow-hidden rounded-3xl border border-white/80 bg-white shadow-[0_24px_80px_rgba(15,23,42,0.25)]">
        <div className="flex items-center justify-between border-b border-slate-100 bg-white px-6 py-5">
          <h3 className="flex items-center gap-2.5 text-base font-extrabold text-slate-900">
            <span className="flex h-8 w-8 items-center justify-center rounded-xl bg-emerald-50 text-emerald-600">
              <i className="fa-solid fa-music text-sm"></i>
            </span>
            添加背景音乐
          </h3>
          <button onClick={onClose} disabled={busy} className="flex h-9 w-9 items-center justify-center rounded-xl text-slate-400 transition hover:bg-slate-100 hover:text-slate-700 disabled:opacity-50">
            <i className="fa-solid fa-xmark"></i>
          </button>
        </div>

        <input ref={fileInputRef} type="file" multiple accept={ACCEPTED_AUDIO_TYPES} className="hidden" onChange={onFileChange} />

        <div className="max-h-[78vh] space-y-5 overflow-y-auto px-6 py-5 custom-scrollbar">
          <div>
            <label className="block text-sm font-bold text-gray-700 mb-2">上传 BGM 音频 <span className="text-red-500">*</span></label>
            <div
              onClick={onChooseFile}
              onDragOver={(event) => {
                event.preventDefault()
                onDragEnter()
              }}
              onDragLeave={(event) => {
                event.preventDefault()
                onDragLeave()
              }}
              onDrop={(event) => {
                event.preventDefault()
                onDrop(event)
              }}
              className={`group flex h-40 cursor-pointer flex-col items-center justify-center rounded-2xl border border-dashed transition ${
                dragActive ? 'border-emerald-300 bg-emerald-50/80' : 'border-slate-200 bg-slate-50/80 hover:border-emerald-300 hover:bg-emerald-50/70'
              }`}
            >
              <i className="fa-solid fa-cloud-arrow-up mb-3 text-3xl text-slate-400 transition-colors group-hover:text-emerald-500"></i>
              <span className="text-sm font-bold text-slate-700 transition-colors group-hover:text-emerald-700">点击或拖拽上传</span>
              <span className="mt-2 text-xs text-slate-400">支持 MP3 / WAV / M4A / AAC / FLAC / OGG</span>
              <span className="mt-1 rounded-full bg-white px-2.5 py-0.5 text-[10px] font-bold text-slate-400 ring-1 ring-slate-200">支持批量上传，默认读取文件名作为 BGM 命名</span>
            </div>
            {error ? (
              <div className="mt-3 rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-sm font-bold text-rose-600">
                {error}
              </div>
            ) : null}
          </div>

          {drafts.length ? (
            <div className="space-y-3">
              {drafts.map((draft) => (
                <div key={draft.id} className="rounded-2xl border border-slate-200 bg-slate-50/70 p-4 transition-all">
                  <div className="flex items-center justify-between gap-3 mb-4">
                    <div className="min-w-0">
                      <div className="truncate text-base font-extrabold text-slate-900">{draft.file.name}</div>
                      <div className="mt-1 text-xs font-medium text-slate-400">{(draft.file.size / 1024 / 1024).toFixed(2)} MB</div>
                    </div>
                    <button type="button" onClick={() => onRemoveDraft(draft.id)} disabled={busy} className="flex h-8 w-8 items-center justify-center rounded-lg text-slate-300 transition-colors hover:bg-rose-50 hover:text-rose-500 disabled:opacity-50">
                      <i className="fa-regular fa-trash-can"></i>
                    </button>
                  </div>

                  <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
                    <div>
                      <label className="block text-sm font-bold text-gray-700 mb-2">BGM 命名 <span className="text-red-500">*</span></label>
                      <input
                        type="text"
                        value={draft.name}
                        onChange={(event) => onDraftNameChange(draft.id, event.target.value)}
                        placeholder="给这个 BGM 起个名字"
                        className="w-full rounded-xl border border-slate-200 bg-white px-4 py-2.5 font-bold text-slate-900 shadow-sm transition focus:border-violet-500 focus:outline-none focus:ring-2 focus:ring-violet-500/20"
                      />
                    </div>
                    <div>
                      <label className="block text-sm font-bold text-gray-700 mb-2">补充说明</label>
                      <textarea
                        rows={3}
                        value={draft.description}
                        onChange={(event) => onDraftDescriptionChange(draft.id, event.target.value)}
                        placeholder="简要描述节奏、氛围或适用场景"
                        className="w-full resize-none rounded-xl border border-slate-200 bg-white px-4 py-3 text-sm text-slate-800 shadow-sm transition focus:border-violet-500 focus:outline-none focus:ring-2 focus:ring-violet-500/20"
                      ></textarea>
                    </div>
                  </div>
                </div>
              ))}
            </div>
          ) : null}
        </div>

        <div className="flex justify-end gap-3 border-t border-slate-100 bg-white px-6 py-4">
          <button onClick={onClose} disabled={busy} className="rounded-xl border border-slate-200 px-4 py-2 text-sm font-bold text-slate-600 transition hover:bg-slate-50 disabled:opacity-50">
            取消
          </button>
          <button
            onClick={onConfirm}
            disabled={busy || !drafts.length}
            className={`flex items-center gap-2 rounded-xl px-5 py-2 text-sm font-bold transition ${
              busy || !drafts.length
                ? 'cursor-not-allowed bg-slate-200 text-slate-400'
                : 'bg-violet-600 text-white shadow-[0_8px_18px_rgba(124,58,237,0.22)] hover:bg-violet-700'
            }`}
          >
            {busy
              ? <><i className="fa-solid fa-spinner fa-spin"></i> 上传中...</>
              : drafts.length
                ? <><i className="fa-solid fa-check"></i> 确认添加</>
                : '请先上传音频'}
          </button>
        </div>
      </div>
    </div>
  )
}

function BgmDetailModal({
  item,
  audioRef,
  playing,
  durationLabel,
  progressPercent,
  busy,
  name,
  description,
  onClose,
  onToggleAudio,
  onNameChange,
  onDescriptionChange,
  onSave,
}: {
  item: BgmLibraryItem
  audioRef: React.RefObject<HTMLAudioElement | null>
  playing: boolean
  durationLabel: string
  progressPercent: number
  busy: boolean
  name: string
  description: string
  onClose: () => void
  onToggleAudio: () => void
  onNameChange: (value: string) => void
  onDescriptionChange: (value: string) => void
  onSave: () => void
}) {
  return (
    <div className="fixed inset-0 z-[96] flex items-center justify-center bg-black/45 px-4 backdrop-blur-sm">
      <div className="bg-white rounded-2xl shadow-2xl w-full max-w-[720px] overflow-hidden flex flex-col">
        <div className="px-6 py-4 border-b border-gray-100 flex justify-between items-center bg-gray-50/50">
          <h3 className="text-lg font-black text-gray-800 flex items-center gap-2">
            <i className="fa-solid fa-pen-to-square text-emerald-500"></i> 背景音乐详情
          </h3>
          <button onClick={onClose} disabled={busy} className="text-gray-400 hover:text-gray-700 transition w-8 h-8 rounded-full hover:bg-gray-200 flex items-center justify-center disabled:opacity-50">
            <i className="fa-solid fa-xmark"></i>
          </button>
        </div>

        <div className="p-6 space-y-6">
          <div>
            <label className="block text-sm font-bold text-gray-700 mb-2">音频预览</label>
            <div className="flex items-center gap-4 bg-emerald-50 p-4 rounded-xl border border-emerald-100">
              <button type="button" onClick={onToggleAudio} className="w-10 h-10 rounded-full bg-emerald-500 text-white flex items-center justify-center shadow-md hover:bg-emerald-600 transition">
                <i className={`fa-solid ${playing ? 'fa-stop text-xs' : 'fa-play ml-1'}`}></i>
              </button>
              <div className="flex-1">
                <div className="flex justify-between text-xs font-bold text-emerald-700 mb-1.5">
                  <span>{item.sourceAudioFilename || item.name}</span>
                  <span>{durationLabel}</span>
                </div>
                <div className="h-1.5 bg-emerald-200 rounded-full overflow-hidden">
                  <div className="h-full bg-emerald-500 transition-[width] duration-150" style={{ width: `${progressPercent}%` }}></div>
                </div>
              </div>
              <audio ref={audioRef} src={resolveBgmLibraryAudioUrl(item.audioUrl)} className="hidden" />
            </div>
          </div>

          <div>
            <label className="block text-sm font-bold text-gray-700 mb-2">补充说明</label>
            <textarea
              value={description}
              onChange={(event) => onDescriptionChange(event.target.value)}
              rows={4}
              className="w-full bg-white border border-gray-300 rounded-lg px-4 py-3 text-sm text-gray-800 focus:outline-none focus:border-emerald-500 focus:ring-1 focus:ring-emerald-500 transition resize-none shadow-sm"
              placeholder="这里可以补充节奏、情绪、适用场景等说明"
            ></textarea>
          </div>

          <div>
            <label className="block text-sm font-bold text-gray-700 mb-2">BGM 命名 <span className="text-red-500">*</span></label>
            <input
              type="text"
              value={name}
              onChange={(event) => onNameChange(event.target.value)}
              placeholder="给这个背景音乐起个名字"
              className="w-full bg-white border border-gray-300 rounded-lg px-4 py-2.5 text-gray-900 focus:outline-none focus:border-emerald-500 focus:ring-1 focus:ring-emerald-500 transition shadow-sm font-bold"
            />
          </div>
        </div>

        <div className="px-6 py-4 border-t border-gray-100 bg-gray-50 flex justify-end gap-3">
          <button onClick={onClose} disabled={busy} className="px-5 py-2 rounded-full font-bold text-gray-600 hover:bg-gray-200 transition disabled:opacity-50">
            取消
          </button>
          <button
            onClick={onSave}
            disabled={busy || !name.trim()}
            className={`px-8 py-2 rounded-full font-bold transition flex items-center gap-2 ${
              busy || !name.trim()
                ? 'bg-emerald-300 text-white cursor-not-allowed'
                : 'bg-gradient-to-r from-emerald-500 to-cyan-500 text-white shadow-lg shadow-emerald-500/30 transform hover:-translate-y-0.5'
            }`}
          >
            {busy ? <><i className="fa-solid fa-spinner fa-spin mr-1"></i> 保存中...</> : <><i className="fa-solid fa-check"></i> 保存修改</>}
          </button>
        </div>
      </div>
    </div>
  )
}

function BgmSectionHeader({
  itemsCount,
  onAdd,
  onClear,
  clearDisabled,
}: {
  itemsCount: number
  onAdd: () => void
  onClear?: () => void
  clearDisabled?: boolean
}) {
  return (
    <div className="mb-7 border-b border-slate-100 pb-5">
      <div className="flex items-start justify-between gap-5">
        <div className="min-w-0">
          <h3 className="text-xl font-extrabold text-slate-800 tracking-tight flex items-center">
            <i className="fa-solid fa-music mr-2.5 text-violet-600"></i>
            我的背景音乐库
            <span className="ml-2 inline-flex items-center rounded-full bg-slate-100 px-2 py-0.5 text-xs font-bold text-slate-600">
              {itemsCount}
            </span>
          </h3>
          <p className="text-xs font-medium text-slate-500 mt-1.5 ml-7">管理常用 BGM 资产，支持批量上传、试听、命名和补充说明。</p>
        </div>
        <div className="flex shrink-0 items-center gap-2">
          {onClear ? (
            <button
              type="button"
              onClick={onClear}
              disabled={clearDisabled}
              className="inline-flex items-center gap-2 rounded-xl border border-rose-100 bg-rose-50 px-3.5 py-2 text-xs font-bold text-rose-500 transition hover:border-rose-200 hover:bg-rose-100 disabled:cursor-not-allowed disabled:opacity-50"
            >
              <i className="fa-regular fa-trash-can text-[11px]"></i>
              清空
            </button>
          ) : null}
          <button
            type="button"
            onClick={onAdd}
            className="inline-flex items-center gap-2 rounded-xl bg-gradient-to-br from-emerald-500 to-cyan-500 px-4 py-2 text-xs font-bold text-white shadow-[0_8px_18px_rgba(16,185,129,0.22)] transition hover:opacity-90"
          >
            <i className="fa-solid fa-plus text-[11px]"></i>
            添加背景音乐
          </button>
        </div>
      </div>
    </div>
  )
}

function BgmLibraryRow({
  item,
  accent,
  duration,
  playing,
  onPlay,
  onEdit,
  onDelete,
}: {
  item: BgmLibraryItem
  accent: 'emerald' | 'blue'
  duration: string
  playing: boolean
  onPlay: () => void
  onEdit: () => void
  onDelete: () => void
}) {
  const accentClass = accent === 'emerald'
    ? {
        button: playing ? 'bg-emerald-500 text-white border-emerald-500' : 'bg-emerald-50 text-emerald-600 hover:bg-emerald-100 border-emerald-100',
        wave: 'text-emerald-500',
        tag: 'bg-emerald-50 text-emerald-600 border-emerald-100',
      }
    : {
        button: playing ? 'bg-blue-500 text-white border-blue-500 play-pulse-blue' : 'bg-blue-50 text-blue-600 hover:bg-blue-100 border-blue-100',
        wave: 'text-blue-500',
        tag: 'bg-blue-50 text-blue-600 border-blue-100',
      }

  return (
    <div className="audio-asset-row group flex w-full items-center justify-between px-4 py-3.5">
      <div className="flex min-w-0 flex-1 items-center gap-4">
        <button type="button" onClick={onPlay} className={`flex h-11 w-11 shrink-0 items-center justify-center rounded-full border shadow-sm transition ${accentClass.button}`}>
          <i className={`fa-solid ${playing ? 'fa-stop text-xs' : 'fa-play text-sm ml-0.5'}`}></i>
        </button>
        <div className="min-w-0 flex-1 pr-4">
          <div className="mb-1 flex items-center gap-2">
            <h4 className="truncate text-base font-extrabold text-slate-900">{item.name}</h4>
            <span className={`shrink-0 rounded-full border px-2 py-0.5 text-[10px] font-bold ${accentClass.tag}`}>BGM</span>
          </div>
          <p className="truncate text-xs font-medium text-slate-500">
            <span className="mr-1 font-bold text-slate-400">补充说明</span>
            {item.description || '未填写补充说明'}
          </p>
        </div>
      </div>
      <div className="flex shrink-0 items-center gap-5 border-l border-slate-100 pl-4">
        <div className="flex w-24 items-center justify-end gap-3">
          <span className="mt-0.5 font-mono text-xs text-slate-400">{duration}</span>
          <div className={`sound-wave ${accentClass.wave} scale-75 origin-right ${playing ? 'active' : ''}`}>
            <div className="bar"></div><div className="bar"></div><div className="bar"></div><div className="bar"></div><div className="bar"></div>
          </div>
        </div>
        <button type="button" onClick={onEdit} className="flex h-8 w-8 items-center justify-center rounded-lg text-slate-400 transition-colors hover:bg-violet-50 hover:text-violet-600" title="查看详情并编辑">
          <i className="fa-regular fa-pen-to-square"></i>
        </button>
        <button type="button" onClick={onDelete} className="flex h-8 w-8 items-center justify-center rounded-lg text-slate-400 transition-colors hover:bg-rose-50 hover:text-rose-500" title="删除背景音乐">
          <i className="fa-regular fa-trash-can"></i>
        </button>
      </div>
    </div>
  )
}

function BgmLibraryLoadingState() {
  return (
    <div className="rounded-2xl border border-dashed border-slate-200 bg-slate-50/70 py-16 text-center text-sm font-bold text-slate-500">
      <i className="fa-solid fa-spinner fa-spin mr-2 text-emerald-500"></i>
      正在加载背景音乐...
    </div>
  )
}

function BgmLibraryEmptyState({ onAdd }: { onAdd: () => void }) {
  return (
    <div className="rounded-2xl border border-dashed border-slate-200 bg-slate-50/70 px-6 py-16 text-center">
      <div className="mx-auto mb-4 flex h-14 w-14 items-center justify-center rounded-2xl bg-emerald-50 text-emerald-600">
        <i className="fa-solid fa-music text-xl"></i>
      </div>
      <h5 className="text-lg font-extrabold text-slate-900">还没有保存的背景音乐</h5>
      <p className="mt-2 text-sm font-medium text-slate-500">添加第一首 BGM 后，后续工作流里就能直接复用。</p>
      <button type="button" onClick={onAdd} className="mt-5 rounded-xl bg-gradient-to-br from-emerald-500 to-cyan-500 px-4 py-2.5 text-sm font-bold text-white shadow-[0_8px_18px_rgba(16,185,129,0.22)] transition hover:opacity-90">
        <i className="fa-solid fa-plus mr-2"></i>
        添加背景音乐
      </button>
    </div>
  )
}

function ConfirmDialog({
  title,
  description,
  busy,
  confirmLabel = '确认删除',
  busyLabel = '删除中...',
  onClose,
  onConfirm,
}: {
  title: string
  description: string
  busy: boolean
  confirmLabel?: string
  busyLabel?: string
  onClose: () => void
  onConfirm: () => void
}) {
  return (
    <div className="fixed inset-0 z-[96] flex items-center justify-center bg-black/45 px-4 backdrop-blur-sm">
      <div className="w-full max-w-md rounded-2xl border border-white/10 bg-white text-gray-900 shadow-[0_24px_80px_rgba(0,0,0,0.35)]">
        <div className="flex items-center justify-between border-b border-gray-100 px-6 py-5">
          <div>
            <h3 className="text-lg font-black">{title}</h3>
            <p className="mt-1 text-xs text-gray-500">{description}</p>
          </div>
          <button onClick={onClose} disabled={busy} className="h-9 w-9 rounded-full border border-gray-200 text-gray-400 transition hover:bg-gray-50 hover:text-gray-700 disabled:opacity-50">
            <i className="fa-solid fa-xmark"></i>
          </button>
        </div>
        <div className="flex items-center justify-end gap-2 px-6 py-5">
          <button onClick={onClose} disabled={busy} className="rounded-lg border border-gray-200 px-4 py-2 text-sm font-bold text-gray-600 transition hover:bg-gray-50 disabled:opacity-50">
            取消
          </button>
          <button onClick={onConfirm} disabled={busy} className="rounded-lg bg-red-500 px-4 py-2 text-sm font-bold text-white transition hover:bg-red-600 disabled:opacity-50">
            {busy ? <><i className="fa-solid fa-spinner fa-spin mr-1"></i>{busyLabel}</> : confirmLabel}
          </button>
        </div>
      </div>
    </div>
  )
}

function formatDuration(durationSeconds: number) {
  if (!Number.isFinite(durationSeconds) || durationSeconds <= 0) return '--:--'
  const mins = Math.floor(durationSeconds / 60)
  const secs = Math.floor(durationSeconds % 60)
  return `${String(mins).padStart(2, '0')}:${String(secs).padStart(2, '0')}`
}

function createDraftId() {
  return `${Date.now()}-${Math.random().toString(16).slice(2)}`
}

function getDefaultBgmName(fileName: string) {
  return fileName.replace(/\.[^.]+$/, '').trim() || fileName
}

function isSupportedAudio(fileName: string) {
  const ext = fileName.split('.').pop()?.toLowerCase() || ''
  return ACCEPTED_EXTENSIONS.has(ext)
}

function extractTaskError(error: string | null | undefined) {
  if (!error) return ''
  const lines = error.split(/\r?\n/).map((line) => line.trim()).filter(Boolean)
  return lines.at(-1) ?? error
}

function sleep(ms: number) {
  return new Promise((resolve) => window.setTimeout(resolve, ms))
}
