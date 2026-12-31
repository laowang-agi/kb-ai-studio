import { useEffect, useMemo, useRef, useState, type ChangeEvent } from 'react'
import {
  Type, Plus, Loader2, Download, Upload, Trash2, Save, X,
} from 'lucide-react'
import {
  buildSubtitleTemplatePreviewComposition,
  clearSubtitleTemplates,
  createSubtitleTemplate,
  deleteSubtitleTemplate,
  exportSubtitleTemplatePackage,
  getSubtitleTemplateLibrary,
  importSubtitleTemplatePackage,
  listSubtitleFonts,
  resolveSubtitleTemplatePreviewCoverUrl,
  resolveSubtitleTemplatePreviewVideoUrl,
  setDefaultSubtitleTemplate,
  STANDARD_SUBTITLE_TEMPLATE_PREVIEW_SRT_PATH,
  updateSubtitleTemplate,
  type FontInfo,
  type SubtitleTemplate,
  type SubtitleTemplatePreviewCompositionResponse,
  type SubtitleTemplateStyle,
} from '../../api/subtitleTemplate'
import { DEFAULT_CUSTOM_TEMPLATE_LIMIT, type TemplateQuota } from '../../api/templateQuota'
import { getSubtitleSegments, type SubtitleSegment } from '../../api/subtitle'
import { useToast } from '../feedback/ToastContext'
import { useBackendHealth } from '../backend/BackendHealthContext'
import ModalPortal from '../feedback/ModalPortal'
import ConfirmDialogB from '../feedback/ConfirmDialogB'
import {
  UploadProgressModal,
  createInitialUploadProgressFromSize,
  toUploadProgressView,
  type UploadProgressView,
} from '../feedback/UploadProgress'
import SubtitleStyleSettingsPanel from '../subtitle/SubtitleStyleSettingsPanel'
import { HyperframesSubtitleEditorLayer } from '../subtitle/HyperframesSubtitleEditorLayer'
import SubtitleTemplatePreviewCard, { SubtitleTemplatePreviewCanvas } from '../subtitle/SubtitleTemplatePreviewCard'
import {
  resolveSubtitleAnimationReplayTime,
  resolveSubtitlePausedPreviewTime,
} from '../subtitle/subtitlePreviewAnimations'
import { FALLBACK_SUBTITLE_FONTS, mergeSubtitleStyle } from '../subtitle/subtitleShared'
import { normalizeSubtitleStyleFontIdentifiers } from '../subtitle/fontLoader'
import {
  TEMPLATE_PREVIEW_KEYWORDS,
  TEMPLATE_PREVIEW_SEGMENTS,
  TEMPLATE_PREVIEW_TITLE_TEXT,
} from '../subtitle/subtitleTemplatePreviewScene'
import BackendDataUnavailable from './BackendDataUnavailable'
import { createId } from './storage'
import { saveZipBlob } from './templatePackageDownload'
import { TEMPLATE_LIST_GRID_CLASS } from '../templatePreviewLayout'

type EditorTab = 'basic' | 'title' | 'highlight'

const SUBTITLE_REFERENCE_WIDTH = 1080
const SUBTITLE_REFERENCE_HEIGHT = 1920
const SUBTITLE_LANDSCAPE_REFERENCE_HEIGHT = 1080

function parseSubtitleAspectRatio(value: string): number {
  const parts = String(value || '').split('/').map((item) => Number.parseFloat(item.trim()))
  if (parts.length === 2 && parts[0] > 0 && parts[1] > 0) return parts[0] / parts[1]
  return SUBTITLE_REFERENCE_WIDTH / SUBTITLE_REFERENCE_HEIGHT
}

function resolveSubtitleRenderSize(aspectRatio: string): { width: number; height: number } {
  const aspect = parseSubtitleAspectRatio(aspectRatio)
  if (aspect >= 1) {
    const height = SUBTITLE_LANDSCAPE_REFERENCE_HEIGHT
    return { width: Math.max(1, Math.round(height * aspect)), height }
  }
  const width = SUBTITLE_REFERENCE_WIDTH
  return { width, height: Math.max(1, Math.round(width / aspect)) }
}

function now() {
  const date = new Date()
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}-${String(date.getDate()).padStart(2, '0')} ${String(date.getHours()).padStart(2, '0')}:${String(date.getMinutes()).padStart(2, '0')}`
}

function createEmptyTemplate(): SubtitleTemplate {
  return {
    id: createId('subtitle-template'),
    name: '未命名模板',
    description: '',
    style: mergeSubtitleStyle(),
    previewMode: 'standard',
    previewVideoPath: '',
    previewCoverPath: '',
    previewSrtPath: '',
    previewTitleText: '',
    previewDurationSec: 0,
    isDefault: false,
    updatedAt: now(),
  }
}

function findPreviewSegmentIndex(segments: SubtitleSegment[], currentTime: number) {
  return segments.findIndex(
    (segment) => currentTime >= Number(segment.start || 0) && currentTime < Number(segment.end || 0),
  )
}

export default function SubtitleTemplatesPanelB() {
  const { backendReady } = useBackendHealth()
  const { showError, showSuccess } = useToast()
  const [subtitleTemplates, setSubtitleTemplates] = useState<SubtitleTemplate[]>([])
  const [templateQuota, setTemplateQuota] = useState<TemplateQuota>({
    customCount: 0,
    customLimit: DEFAULT_CUSTOM_TEMPLATE_LIMIT,
    remaining: DEFAULT_CUSTOM_TEMPLATE_LIMIT,
  })
  const [fontList, setFontList] = useState<FontInfo[]>([])
  const [loading, setLoading] = useState(false)
  const [saving, setSaving] = useState(false)
  const [deleting, setDeleting] = useState(false)
  const [clearing, setClearing] = useState(false)
  const [exporting, setExporting] = useState(false)
  const [importing, setImporting] = useState(false)
  const [importUploadProgress, setImportUploadProgress] = useState<UploadProgressView | null>(null)
  const [clearConfirmOpen, setClearConfirmOpen] = useState(false)
  const [isModalOpen, setIsModalOpen] = useState(false)
  const [draftTemplate, setDraftTemplate] = useState<SubtitleTemplate | null>(null)
  const [deleteTarget, setDeleteTarget] = useState<SubtitleTemplate | null>(null)
  const [activeTab, setActiveTab] = useState<EditorTab>('basic')
  const [selectedCaptionLayer, setSelectedCaptionLayer] = useState<'main' | 'title' | null>('main')
  const [isPlaying, setIsPlaying] = useState(false)
  const [previewTimeSec, setPreviewTimeSec] = useState(0)
  const [previewSegments, setPreviewSegments] = useState<SubtitleSegment[]>(TEMPLATE_PREVIEW_SEGMENTS)
  const [previewVideoAspect, setPreviewVideoAspect] = useState('9 / 16')
  const [previewComposition, setPreviewComposition] = useState<SubtitleTemplatePreviewCompositionResponse | null>(null)
  const [previewCompositionLoading, setPreviewCompositionLoading] = useState(false)
  const [previewCompositionError, setPreviewCompositionError] = useState('')
  const [previewPlayerReady, setPreviewPlayerReady] = useState(false)
  const videoRef = useRef<HTMLVideoElement>(null)
  const importFileRef = useRef<HTMLInputElement | null>(null)
  const draftStyleRef = useRef<SubtitleTemplateStyle | null>(null)
  const pendingAnimationReplayRef = useRef<{ time: number; resume: boolean } | null>(null)
  draftStyleRef.current = draftTemplate?.style ?? null

  const effectiveFontList = fontList.length ? fontList : FALLBACK_SUBTITLE_FONTS
  const sortedTemplates = useMemo(
    () => [...subtitleTemplates].sort((a, b) => Number(b.isDefault) - Number(a.isDefault) || b.updatedAt.localeCompare(a.updatedAt)),
    [subtitleTemplates],
  )
  const previewRenderSize = useMemo(() => resolveSubtitleRenderSize(previewVideoAspect), [previewVideoAspect])
  const previewVideoIsLandscape = previewRenderSize.width >= previewRenderSize.height

  const activePreviewSegments = previewSegments.length ? previewSegments : TEMPLATE_PREVIEW_SEGMENTS
  const previewSegmentIndex = useMemo(
    () => findPreviewSegmentIndex(activePreviewSegments, previewTimeSec),
    [activePreviewSegments, previewTimeSec],
  )
  const previewCurrentSegment = activePreviewSegments[previewSegmentIndex] ?? activePreviewSegments[0] ?? null

  const previewTitleBaseText =
    draftTemplate?.previewMode === 'project_snapshot' && draftTemplate?.previewTitleText
      ? draftTemplate.previewTitleText
      : TEMPLATE_PREVIEW_TITLE_TEXT
  const previewMainAnimation = String(draftTemplate?.style.animation || 'none')
  const previewTitleAnimation = String(draftTemplate?.style.title_animation || 'none')
  const previewPausedAnimation = previewMainAnimation === 'none' && previewTitleAnimation !== 'none'
    ? previewTitleAnimation
    : previewMainAnimation
  const titleEditStart = Math.max(0, Number(draftTemplate?.style.title_start_time ?? 0) || 0)
  const titleEditDuration = Math.max(1 / 30, Number(draftTemplate?.style.title_duration ?? 5) || 5)
  const titleEditTime = titleEditStart + Math.min(0.6, Math.max(1 / 30, titleEditDuration * 0.5))
  const hyperframesPreviewTime = isPlaying
    ? previewTimeSec
    : activeTab === 'title' && draftTemplate?.style.title_enable
      ? titleEditTime
      : resolveSubtitlePausedPreviewTime(previewTimeSec, previewCurrentSegment, previewPausedAnimation)
  const previewCompositionStructureKey = useMemo(() => {
    if (!draftTemplate) return ''
    const style = draftTemplate.style
    return JSON.stringify({
      template_id: draftTemplate.id,
      preview_mode: draftTemplate.previewMode || 'standard',
      preview_video_path: draftTemplate.previewVideoPath || '',
      preview_srt_path: draftTemplate.previewSrtPath || '',
      font_name: style.font_name,
      title_font_name: style.title_font_name,
      keyword_font_name: style.keyword_font_name,
      keyword_enable: style.keyword_enable,
      keywords: style.keywords,
      title_enable: style.title_enable,
      title_start_time: style.title_start_time,
      title_duration: style.title_duration,
      title_text: previewTitleBaseText,
    })
  }, [draftTemplate, previewTitleBaseText])
  const previewUsesHyperframes = Boolean(previewComposition?.html && previewPlayerReady)

  useEffect(() => {
    if (backendReady !== true) return
    void refreshData()
    void listSubtitleFonts()
      .then(setFontList)
      .catch(() => setFontList([]))
  }, [backendReady])

  useEffect(() => {
    if (!draftTemplate || !fontList.length) return
    setDraftTemplate((current) => {
      if (!current) return current
      const normalizedStyle = normalizeSubtitleStyleFontIdentifiers(current.style, fontList, mergeSubtitleStyle())
      if (
        normalizedStyle.font_name === current.style.font_name
        && normalizedStyle.title_font_name === current.style.title_font_name
        && normalizedStyle.keyword_font_name === current.style.keyword_font_name
      ) {
        return current
      }
      return { ...current, style: normalizedStyle }
    })
  }, [draftTemplate?.id, fontList])

  useEffect(() => {
    if (!draftTemplate) {
      setPreviewSegments(TEMPLATE_PREVIEW_SEGMENTS)
      return
    }
    const previewSrtPath = draftTemplate.previewMode === 'project_snapshot'
      ? draftTemplate.previewSrtPath
      : STANDARD_SUBTITLE_TEMPLATE_PREVIEW_SRT_PATH
    if (!previewSrtPath) {
      setPreviewSegments(TEMPLATE_PREVIEW_SEGMENTS)
      return
    }

    let cancelled = false
    void getSubtitleSegments({ srt_path: previewSrtPath })
      .then((result) => {
        if (cancelled) return
        setPreviewSegments(Array.isArray(result.segments) && result.segments.length ? result.segments : TEMPLATE_PREVIEW_SEGMENTS)
      })
      .catch(() => {
        if (cancelled) return
        setPreviewSegments(TEMPLATE_PREVIEW_SEGMENTS)
      })

    return () => {
      cancelled = true
    }
  }, [draftTemplate?.id, draftTemplate?.previewMode, draftTemplate?.previewSrtPath])

  useEffect(() => {
    if (!draftTemplate || backendReady !== true) {
      setPreviewComposition(null)
      setPreviewCompositionLoading(false)
      setPreviewCompositionError('')
      setPreviewPlayerReady(false)
      return
    }

    let cancelled = false
    // Keep the official player visible during a structural rebuild so no local
    // text renderer is exposed while the composition is being replaced.
    setPreviewCompositionLoading(true)
    setPreviewCompositionError('')
    const timer = window.setTimeout(() => {
      const style = draftStyleRef.current
      if (!style) return
      void buildSubtitleTemplatePreviewComposition({
        template_id: draftTemplate.previewMode === 'project_snapshot' ? draftTemplate.id : undefined,
        preview_mode: draftTemplate.previewMode || 'standard',
        style,
        title_text: previewTitleBaseText,
      })
        .then((result) => {
          if (cancelled) return
          setPreviewComposition(result)
        })
        .catch((error) => {
          if (cancelled) return
          setPreviewCompositionError(error instanceof Error ? error.message : 'HTML 字幕预览加载失败')
        })
        .finally(() => {
          if (!cancelled) setPreviewCompositionLoading(false)
        })
    }, 250)

    return () => {
      cancelled = true
      window.clearTimeout(timer)
    }
  }, [backendReady, draftTemplate?.id, draftTemplate?.previewMode, previewCompositionStructureKey, previewTitleBaseText])

  async function refreshData() {
    setLoading(true)
    try {
      const library = await getSubtitleTemplateLibrary()
      setSubtitleTemplates(library.templates)
      setTemplateQuota(library.quota)
    } catch (error: unknown) {
      showError(error instanceof Error ? error.message : '加载字幕模板失败')
    } finally {
      setLoading(false)
    }
  }

  function openCreate() {
    if (templateQuota.remaining <= 0) {
      showError(`自定义字幕模板最多可添加 ${templateQuota.customLimit} 个，系统模板不计入上限。`)
      return
    }
    pendingAnimationReplayRef.current = null
    setDraftTemplate(createEmptyTemplate())
    setActiveTab('basic')
    setPreviewTimeSec(0)
    setPreviewVideoAspect('9 / 16')
    setPreviewComposition(null)
    setPreviewCompositionError('')
    setPreviewPlayerReady(false)
    setIsModalOpen(true)
  }

  function openEdit(template: SubtitleTemplate) {
    pendingAnimationReplayRef.current = null
    setDraftTemplate({ ...template, style: mergeSubtitleStyle(template.style) })
    setActiveTab('basic')
    setPreviewTimeSec(0)
    setPreviewVideoAspect('9 / 16')
    setPreviewComposition(null)
    setPreviewCompositionError('')
    setPreviewPlayerReady(false)
    setIsModalOpen(true)
  }

  function closeEditor() {
    pendingAnimationReplayRef.current = null
    setIsModalOpen(false)
    setDraftTemplate(null)
    setIsPlaying(false)
    setPreviewTimeSec(0)
    setPreviewVideoAspect('9 / 16')
    setPreviewComposition(null)
    setPreviewCompositionLoading(false)
    setPreviewCompositionError('')
    setPreviewPlayerReady(false)
    if (videoRef.current) {
      videoRef.current.pause()
      videoRef.current.currentTime = 0
    }
  }

  async function saveTemplate() {
    if (!draftTemplate) return
    setSaving(true)
    try {
      const payload = { ...draftTemplate, updatedAt: now() }
      if (subtitleTemplates.some((template) => template.id === payload.id)) {
        await updateSubtitleTemplate(payload)
      } else {
        await createSubtitleTemplate(payload)
      }
      await refreshData()
      closeEditor()
      showSuccess('模板保存成功')
    } catch (error: unknown) {
      showError(error instanceof Error ? error.message : '保存模板失败')
    } finally {
      setSaving(false)
    }
  }

  async function handleSetDefault(template: SubtitleTemplate) {
    if (!subtitleTemplates.some((item) => item.id === template.id)) return
    setSaving(true)
    try {
      await setDefaultSubtitleTemplate(template.id)
      await refreshData()
      setDraftTemplate((current) => current ? { ...current, isDefault: true } : current)
      showSuccess('默认字幕模板已更新')
    } catch (error: unknown) {
      showError(error instanceof Error ? error.message : '设置默认字幕模板失败')
    } finally {
      setSaving(false)
    }
  }

  async function confirmDelete() {
    if (!deleteTarget) return
    setDeleting(true)
    try {
      await deleteSubtitleTemplate(deleteTarget.id)
      await refreshData()
      if (draftTemplate?.id === deleteTarget.id) closeEditor()
      showSuccess('模板删除成功')
    } catch (error: unknown) {
      showError(error instanceof Error ? error.message : '删除模板失败')
    } finally {
      setDeleting(false)
      setDeleteTarget(null)
    }
  }

  async function confirmClearAll() {
    setClearing(true)
    try {
      await clearSubtitleTemplates()
      await refreshData()
      setDeleteTarget(null)
      setClearConfirmOpen(false)
      showSuccess('自定义字幕模板已清空，系统模板已保留')
    } catch (error: unknown) {
      showError(error instanceof Error ? error.message : '全部清空失败')
    } finally {
      setClearing(false)
    }
  }

  async function handleExportPackage() {
    setExporting(true)
    try {
      const blob = await exportSubtitleTemplatePackage()
      const stamp = new Date().toISOString().slice(0, 19).replace(/[:T]/g, '-')
      const result = await saveZipBlob(blob, `subtitle-templates-${stamp}.kbsubtpl`, '字幕模板包', ['.kbsubtpl'])
      if (result === 'saved') {
        showSuccess('字幕模板包已保存')
      } else if (result === 'download-started') {
        showSuccess('字幕模板包已发送到浏览器下载')
      }
    } catch (error: unknown) {
      showError(error instanceof Error ? error.message : '字幕模板导出失败')
    } finally {
      setExporting(false)
    }
  }

  async function handleImportPackage(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0]
    event.target.value = ''
    if (!file) return
    setImporting(true)
    setImportUploadProgress(createInitialUploadProgressFromSize(file.size))
    try {
      const result = await importSubtitleTemplatePackage(file, {
        onUploadProgress: (progress) => setImportUploadProgress(toUploadProgressView(progress)),
      })
      await refreshData()
      showSuccess(result.message || `已导入 ${result.imported} 个字幕模板`)
    } catch (error: unknown) {
      showError(error instanceof Error ? error.message : '字幕模板导入失败')
    } finally {
      setImporting(false)
      setImportUploadProgress(null)
    }
  }

  function startPreview() {
    pendingAnimationReplayRef.current = null
    setPreviewTimeSec(0)
    if (videoRef.current) {
      videoRef.current.currentTime = 0
      void videoRef.current.play().catch(() => undefined)
    }
  }

  function stopPreview() {
    pendingAnimationReplayRef.current = null
    setPreviewTimeSec(0)
    if (videoRef.current) {
      videoRef.current.pause()
      videoRef.current.currentTime = 0
    }
  }

  function updateDraftRoot<K extends keyof SubtitleTemplate>(field: K, value: SubtitleTemplate[K]) {
    setDraftTemplate((current) => current ? { ...current, [field]: value } : current)
  }

  function queueAnimationReplay(updates: Partial<SubtitleTemplateStyle>) {
    const style = draftTemplate?.style
    const video = videoRef.current
    if (!style || !video || video.paused || video.ended) return

    const mainChanged = updates.animation !== undefined
      && String(updates.animation || 'none') !== String(style.animation || 'none')
    const titleChanged = updates.title_animation !== undefined
      && String(updates.title_animation || 'none') !== String(style.title_animation || 'none')
    const replayMain = mainChanged && String(updates.animation || 'none') !== 'none'
    const replayTitle = titleChanged && String(updates.title_animation || 'none') !== 'none'
    if (!replayMain && !replayTitle) return

    const time = replayMain
      ? resolveSubtitleAnimationReplayTime(activePreviewSegments, video.currentTime)
      : Math.max(0, Number(updates.title_start_time ?? style.title_start_time ?? 0) || 0)
    pendingAnimationReplayRef.current = { time, resume: true }
  }

  function handlePreviewStyleApplied() {
    const replay = pendingAnimationReplayRef.current
    if (!replay) return
    pendingAnimationReplayRef.current = null
    const video = videoRef.current
    if (!video || video.ended) return
    video.currentTime = replay.time
    setPreviewTimeSec(replay.time)
    if (replay.resume && video.paused) void video.play().catch(() => undefined)
  }

  function updateDraftStyleInfo(field: string, value: any) {
    queueAnimationReplay({ [field]: value } as Partial<SubtitleTemplateStyle>)
    setDraftTemplate((current) => {
      if (!current) return current
      const updated = {
        ...current,
        style: {
          ...current.style,
          [field]: value,
        } as SubtitleTemplateStyle,
      }
      // When highlighting is toggled ON and keywords are empty,
      // auto-fill with built-in preview keywords (standard mode)
      // or keep existing keywords (project_snapshot mode)
      if (
        field === 'keyword_enable' &&
        value === true &&
        (!updated.style.keywords || updated.style.keywords.length === 0) &&
        updated.previewMode !== 'project_snapshot'
      ) {
        updated.style = { ...updated.style, keywords: [...TEMPLATE_PREVIEW_KEYWORDS] }
      }
      return updated
    })
  }

  function applyDraftStyleUpdates(updates: Partial<SubtitleTemplateStyle>) {
    queueAnimationReplay(updates)
    setDraftTemplate((current) => current ? {
      ...current,
      style: {
        ...current.style,
        ...updates,
      },
    } : current)
  }

  if (backendReady === false) return <BackendDataUnavailable sectionLabel="字幕模板" />
  if (loading) {
    return (
      <div className="flex flex-col items-center justify-center py-16 text-slate-400">
        <Loader2 size={28} className="animate-spin mb-3 text-violet-500" />
        <p className="text-sm">正在加载字幕模板...</p>
      </div>
    )
  }

  return (
    <div className="flex-1 min-h-0 flex flex-col animate-fade-in-up">
      {/* B 风格 Section header */}
      <div className="flex justify-between items-start mb-6 pb-4 border-b border-slate-200 shrink-0">
        <div>
          <h3 className="text-xl font-extrabold text-slate-800 tracking-tight flex items-center">
            <Type size={20} className="mr-2.5 text-violet-600" /> 全局字幕模板
          </h3>
          <p className="text-xs font-medium text-slate-500 mt-1.5 ml-7">
            全局新建模板使用内置视频与 SRT 预览；从口播创作保存的模板会显示项目快照效果
          </p>
          <div className="ml-7 mt-2 inline-flex items-center gap-2 rounded-full bg-violet-50 px-3 py-1 text-[11px] font-bold text-violet-700">
            <span>自定义 {templateQuota.customCount}/{templateQuota.customLimit}</span>
            <span className="font-medium text-slate-500">系统模板不计入</span>
          </div>
        </div>
        <div className="flex items-center gap-2">
          <input
            ref={importFileRef}
            type="file"
            accept=".kbsubtpl,.zip,application/zip"
            className="hidden"
            onChange={handleImportPackage}
          />
          <button
            type="button"
            onClick={() => importFileRef.current?.click()}
            disabled={importing || templateQuota.remaining <= 0}
            className="px-3 py-2 rounded-xl border border-slate-200 bg-white text-xs font-bold text-slate-700 transition hover:border-slate-300 hover:bg-slate-50 disabled:opacity-50 flex items-center"
          >
            {importing ? <Loader2 size={12} className="animate-spin mr-1.5" /> : <Upload size={12} className="mr-1.5" />}
            {importing ? '导入中...' : '导入模板包'}
          </button>
          <button
            type="button"
            onClick={() => void handleExportPackage()}
            disabled={exporting || templateQuota.customCount <= 0}
            className="px-3 py-2 rounded-xl border border-slate-200 bg-white text-xs font-bold text-slate-700 transition hover:border-slate-300 hover:bg-slate-50 disabled:opacity-50 flex items-center"
          >
            {exporting ? <Loader2 size={12} className="animate-spin mr-1.5" /> : <Download size={12} className="mr-1.5" />}
            {exporting ? '导出中...' : '导出模板包'}
          </button>
          {templateQuota.customCount > 0 && (
            <button
              type="button"
              onClick={() => setClearConfirmOpen(true)}
              disabled={loading || clearing}
              className="px-3 py-2 rounded-xl border border-rose-100 bg-rose-50 text-xs font-bold text-rose-500 transition hover:border-rose-200 hover:bg-rose-100 disabled:cursor-not-allowed disabled:opacity-50 flex items-center"
            >
              {clearing ? <Loader2 size={12} className="animate-spin mr-1.5" /> : <Trash2 size={12} className="mr-1.5" />}
              清空
            </button>
          )}
          <button
            onClick={openCreate}
            disabled={templateQuota.remaining <= 0}
            title={templateQuota.remaining <= 0 ? `已达到 ${templateQuota.customLimit} 个自定义模板上限` : undefined}
            className="px-4 py-2 rounded-xl font-bold text-xs text-white bg-gradient-to-br from-violet-500 to-indigo-600 hover:opacity-90 shadow-sm transition flex items-center disabled:cursor-not-allowed disabled:opacity-50"
          >
            <Plus size={12} className="mr-1.5" /> 添加字幕模板
          </button>
        </div>
      </div>

      <div className="min-h-0 flex-1 overflow-y-auto custom-scrollbar pb-10">
        {sortedTemplates.length ? (
          <div className={TEMPLATE_LIST_GRID_CLASS}>
            {sortedTemplates.map((template) => (
              <SubtitleTemplatePreviewCard
                key={template.id}
                template={template}
                fontList={effectiveFontList}
                onClick={template.isSystem ? undefined : () => openEdit(template)}
                onDelete={template.isSystem ? undefined : () => setDeleteTarget(template)}
                onSetDefault={template.isSystem && !template.isDefault
                  ? () => void handleSetDefault(template)
                  : undefined}
              />
            ))}
          </div>
        ) : (
          <div className="flex h-full min-h-[360px] items-center justify-center rounded-2xl border border-dashed border-slate-200 bg-slate-50/70 text-center">
            <div>
              <Type size={30} className="mx-auto text-slate-300" />
              <p className="mt-3 text-sm font-bold text-slate-600">还没有字幕模板</p>
              <p className="mt-1 text-xs text-slate-400">可以从创作流程保存，也可以点击右上角添加字幕模板。</p>
            </div>
          </div>
        )}
      </div>

      {isModalOpen && draftTemplate ? (
        <ModalPortal>
          <div className="fixed inset-0 z-[110] flex items-center justify-center bg-black/40 px-6 py-6 backdrop-blur-sm">
            <div className="flex h-full w-full max-w-[1180px] overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-[0_24px_80px_rgba(0,0,0,0.28)]">
              <div className="relative flex min-w-0 flex-1 items-center justify-center border-r border-slate-800 bg-slate-950">
                <div className="absolute inset-0 bg-[radial-gradient(circle_at_center,rgba(124,58,237,0.16),transparent_42%)] pointer-events-none" />
                <div className="relative flex h-full w-full flex-col items-center justify-center gap-4 px-8 py-8">
                  <SubtitleTemplatePreviewCanvas
                    videoRef={videoRef}
                    videoSrc={resolveSubtitleTemplatePreviewVideoUrl(draftTemplate)}
                    coverSrc={resolveSubtitleTemplatePreviewCoverUrl(draftTemplate)}
                    videoVisible
                    aspectRatio={`${previewRenderSize.width} / ${previewRenderSize.height}`}
                    renderWidth={previewRenderSize.width}
                    renderHeight={previewRenderSize.height}
                    onVideoLoad={(width, height) => setPreviewVideoAspect(`${width} / ${height}`)}
                    onCoverImageLoad={(width, height) => setPreviewVideoAspect(`${width} / ${height}`)}
                    className={`relative shrink-0 overflow-hidden rounded-2xl border border-white/12 shadow-[0_22px_70px_rgba(0,0,0,0.45)] ${
                      previewVideoIsLandscape
                        ? 'w-[88%] max-w-[88%]'
                        : 'h-[84%] max-h-[84%]'
                    }`}
                    mediaFit="contain"
                    onVideoCurrentTimeChange={setPreviewTimeSec}
                    onVideoPlayStateChange={setIsPlaying}
                    onVideoEnded={() => {
                      setPreviewTimeSec(0)
                      if (videoRef.current) videoRef.current.currentTime = 0
                    }}
                    captionOverlaySlot={
                      previewComposition?.html ? (
                        <HyperframesSubtitleEditorLayer
                          html={previewComposition.html}
                          width={previewComposition.width}
                          height={previewComposition.height}
                          currentTime={hyperframesPreviewTime}
                          style={draftTemplate.style}
                          playbackVideoRef={videoRef}
                          interactive
                          controlsVisible={!isPlaying}
                          activeLayer={activeTab === 'title' ? 'title' : 'main'}
                          selectedLayer={selectedCaptionLayer}
                          entry="template-subtitle"
                          renderWidth={previewComposition.width}
                          renderHeight={previewComposition.height}
                          className="h-full w-full"
                          onActiveLayerChange={(layer) => setActiveTab(layer === 'title' ? 'title' : 'basic')}
                          onSelectedLayerChange={setSelectedCaptionLayer}
                          onStyleCommit={(patch) => {
                            setDraftTemplate((current) => current ? {
                              ...current,
                              style: { ...current.style, ...patch } as SubtitleTemplateStyle,
                            } : current)
                          }}
                          onStyleApplied={handlePreviewStyleApplied}
                          onReadyChange={(ready) => {
                            setPreviewPlayerReady(ready)
                            if (ready) setPreviewCompositionError('')
                          }}
                          onError={(message, context) => {
                            if (!context?.hasActive) {
                              setPreviewPlayerReady(false)
                              setPreviewCompositionError(message)
                            }
                          }}
                        />
                      ) : undefined
                    }
                    overlaySlot={
                      <>
                        {previewCompositionLoading && !previewUsesHyperframes ? (
                          <div className="absolute left-1/2 top-4 -translate-x-1/2 rounded-full bg-slate-950/65 px-3 py-1.5 text-[10px] font-bold text-white/75 backdrop-blur-sm">
                            正在准备统一字幕预览...
                          </div>
                        ) : null}
                        {previewCompositionError ? (
                          <div className="absolute left-1/2 top-4 -translate-x-1/2 whitespace-nowrap rounded-full bg-amber-500/90 px-3 py-1.5 text-[10px] font-bold text-white shadow-lg">
                            HTML 字幕预览暂不可用，请稍后重试
                          </div>
                        ) : null}
                        <div className="absolute bottom-3 left-0 right-0 text-center z-30 pointer-events-none">
                          <span className="rounded-full bg-slate-950/45 px-3 py-1 text-[10px] font-medium text-white/55 backdrop-blur-sm">
                            模板预览统一使用内置视频和内置 SRT
                          </span>
                        </div>
                      </>
                    }
                  />
                  <button
                    onClick={() => (isPlaying ? stopPreview() : startPreview())}
                    className={`pointer-events-auto inline-flex items-center gap-2 rounded-full border px-4 py-2 text-xs font-bold shadow-lg transition ${
                      isPlaying
                        ? 'border-rose-400/30 bg-rose-500 text-white hover:bg-rose-600'
                        : 'border-white bg-white text-slate-700 hover:bg-violet-50 hover:text-violet-600'
                    }`}
                  >
                    <i className={`fa-solid ${isPlaying ? 'fa-stop' : 'fa-play'} text-xs`}></i>
                    {isPlaying ? '停止预览' : '播放预览'}
                  </button>
                </div>
              </div>

              <div className="flex w-[520px] min-w-0 flex-col border-l border-slate-200 bg-white">
                <div className="flex shrink-0 items-center justify-between border-b border-slate-100 p-5">
                  <div>
                    <h3 className="text-lg font-black text-slate-900">编辑字幕模板</h3>
                    <p className="mt-1 text-xs font-bold text-slate-500">修改名称、预览内容和字幕样式。</p>
                  </div>
                  <button
                    type="button"
                    onClick={closeEditor}
                    disabled={saving}
                    className="flex h-9 w-9 items-center justify-center rounded-full border border-slate-200 text-slate-400 transition hover:bg-slate-50 hover:text-slate-700 disabled:cursor-not-allowed disabled:opacity-50"
                  >
                    <X size={16} />
                  </button>
                </div>

                <div className="min-h-0 flex-1 overflow-y-auto p-5 custom-scrollbar">
                  <div className="mb-4 grid grid-cols-2 gap-3">
                    <label className="col-span-2 block">
                      <span className="mb-1.5 block text-xs font-bold text-slate-500">模板名称</span>
                      <input
                        type="text"
                        value={draftTemplate.name}
                        onChange={(event) => updateDraftRoot('name', event.target.value)}
                        className="h-10 w-full rounded-lg border border-slate-200 bg-slate-50 px-3 text-sm font-bold text-slate-800 outline-none transition focus:border-purple-400 focus:bg-white"
                        placeholder="输入模板名称"
                      />
                    </label>
                    <label className="col-span-2 block">
                      <span className="mb-1.5 block text-xs font-bold text-slate-500">模板描述</span>
                      <input
                        type="text"
                        value={draftTemplate.description}
                        onChange={(event) => updateDraftRoot('description', event.target.value)}
                        className="h-10 w-full rounded-lg border border-slate-200 bg-slate-50 px-3 text-sm text-slate-700 outline-none transition focus:border-purple-400 focus:bg-white"
                        placeholder="模板描述（选填）"
                      />
                    </label>
                  </div>

                  <SubtitleStyleSettingsPanel
                    style={draftTemplate.style}
                    fontList={effectiveFontList}
                    activeTab={activeTab}
                    onTabChange={(tab) => {
                      setActiveTab(tab)
                      setSelectedCaptionLayer(tab === 'title' ? 'title' : 'main')
                    }}
                    selectedLayer={selectedCaptionLayer}
                    updateDraftStyleInfo={updateDraftStyleInfo}
                    applyDraftStyleUpdates={applyDraftStyleUpdates}
                  />
                </div>

                <div className="flex shrink-0 items-center justify-between border-t border-slate-100 p-5">
                  <div className="flex items-center gap-2">
                    {subtitleTemplates.some((template) => template.id === draftTemplate.id) ? (
                      <button
                        type="button"
                        onClick={() => setDeleteTarget(draftTemplate)}
                        className="rounded-lg border border-red-100 bg-red-50 px-4 py-2 text-xs font-bold text-red-600 transition hover:bg-red-100"
                      >
                        删除
                      </button>
                    ) : null}
                    {draftTemplate.isDefault ? (
                      <span className="rounded-lg border border-purple-100 bg-purple-50 px-4 py-2 text-xs font-bold text-purple-700">
                        默认模板
                      </span>
                    ) : (
                      <button
                        type="button"
                        onClick={() => void handleSetDefault(draftTemplate)}
                        disabled={saving || !subtitleTemplates.some((template) => template.id === draftTemplate.id)}
                        className="rounded-lg border border-slate-200 bg-white px-4 py-2 text-xs font-bold text-slate-600 transition hover:border-purple-200 hover:bg-purple-50 hover:text-purple-700 disabled:cursor-not-allowed disabled:opacity-50"
                      >
                        设为默认
                      </button>
                    )}
                  </div>
                  <button
                    type="button"
                    onClick={() => void saveTemplate()}
                    disabled={saving || !draftTemplate.name.trim()}
                    className="inline-flex items-center gap-2 rounded-lg bg-purple-600 px-6 py-2.5 text-sm font-bold text-white shadow-sm shadow-purple-500/20 transition hover:bg-purple-700 disabled:cursor-not-allowed disabled:opacity-60"
                  >
                    {saving ? <Loader2 size={15} className="animate-spin" /> : <Save size={15} />}
                    {saving ? '保存中...' : '保存模板'}
                  </button>
                </div>
              </div>
            </div>
          </div>
        </ModalPortal>
      ) : null}

      <ConfirmDialogB
        open={clearConfirmOpen}
        title="清空自定义字幕模板"
        description="确定清空当前账号的全部自定义字幕模板吗？系统自带模板会保留，且不占用自定义模板名额。"
        confirmLabel={clearing ? '清空中...' : '确认清空'}
        tone="danger"
        onConfirm={confirmClearAll}
        onCancel={() => setClearConfirmOpen(false)}
      />

      <ConfirmDialogB
        open={deleteTarget !== null}
        title="删除字幕模板"
        description={
          <>
            确定要删除模板 <span className="font-bold text-slate-700">"{deleteTarget?.name ?? ''}"</span> 吗？此操作无法撤销。
          </>
        }
        confirmLabel={deleting ? '删除中...' : '确认删除'}
        tone="danger"
        onConfirm={confirmDelete}
        onCancel={() => setDeleteTarget(null)}
      />
      <UploadProgressModal
        open={Boolean(importUploadProgress)}
        progress={importUploadProgress}
        title="正在导入字幕模板包"
        description="模板包正在传输到服务器，请保持页面打开。"
        processingTitle="正在处理字幕模板包"
        processingDescription="上传完成，后端正在保存模板数据。"
      />
    </div>
  )
}
