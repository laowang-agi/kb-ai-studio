import { type ChangeEvent, useEffect, useMemo, useRef, useState } from 'react'
import { AlertCircle, Download, Image, Loader2, Plus, Save, Trash2, Upload, X } from 'lucide-react'
import { DEFAULT_COVER_STYLE, type CoverStyleDraft, type CoverTextLayout } from '../../api/cover'
import {
  clearCoverTemplates,
  buildCoverTemplatePreviewComposition,
  createCoverTemplate,
  deleteCoverTemplate,
  exportCoverTemplatePackage,
  getCoverTemplateLibrary,
  importCoverTemplatePackage,
  resolveCoverTemplateImageUrl,
  setDefaultCoverTemplate,
  updateCoverTemplate,
  uploadCoverTemplateImage,
  type CoverTemplate,
  type CoverTemplatePreviewCompositionResponse,
} from '../../api/coverTemplate'
import { DEFAULT_CUSTOM_TEMPLATE_LIMIT, type TemplateQuota } from '../../api/templateQuota'
import { listSubtitleFonts, type FontInfo } from '../../api/subtitleTemplate'
import { UPLOAD_LIMIT_BYTES, assertFileWithinLimit } from '../../api/uploadLimits'
import { HyperframesCoverEditorCanvas } from '../cover/HyperframesCoverEditorCanvas'
import { HyperframesCoverTemplatePreview } from '../cover/HyperframesCoverTemplatePreview'
import { CoverSettingsPanel } from '../cover/CoverSettingsPanel'
import { CoverTextLayersPanel } from '../cover/CoverTextLayersPanel'
import {
  createPrimaryCoverTextLayout,
  composeCoverLayerStyle,
  deriveLegacyCoverFields,
  normalizeCoverTextLayout,
  resolvePrimaryCoverLayer,
  toCoverTextLayerStyle,
  updateCoverTextLayer,
} from '../cover/coverTextLayout'
import { getCoverPreviewCompositionStructureKey } from '../cover/coverPreviewComposition'
import { createDefaultCoverStyle, mergeCoverStyle, PREVIEW_GRADIENT_OPTIONS, resolveTemplatePreviewCoverUrl } from '../cover/coverShared'
import { RangeSliderField } from '../controls/RangeSliderField'
import ConfirmDialogB from '../feedback/ConfirmDialogB'
import ModalPortal from '../feedback/ModalPortal'
import { useToast } from '../feedback/ToastContext'
import {
  UploadProgressModal,
  createInitialUploadProgressFromSize,
  type UploadProgressView,
} from '../feedback/UploadProgress'
import BackendDataUnavailable from './BackendDataUnavailable'
import { createId } from './storage'
import {
  TEMPLATE_CARD_FOOTER_CLASS,
  TEMPLATE_CARD_PREVIEW_ASPECT_RATIO,
  TEMPLATE_LIST_GRID_CLASS,
} from '../templatePreviewLayout'
import {
  createCoverTemplateDraftSignature,
  shouldShowCoverTemplateInitialLoadError,
  syncCoverTemplateDraftDefault,
} from './coverTemplateEditorState'
import {
  persistCoverTemplateThenUploadImage,
  toCoverTemplateUploadProgress,
} from './coverTemplateImageUploadWorkflow'
import { saveZipBlob } from './templatePackageDownload'

const MIN_COVER_TEMPLATE_FONT_SIZE = 12
const DEFAULT_COVER_TEMPLATE_PREVIEW_TITLE = '\u5c01\u9762\u6807\u9898'

function now() {
  const date = new Date()
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}-${String(date.getDate()).padStart(2, '0')} ${String(date.getHours()).padStart(2, '0')}:${String(date.getMinutes()).padStart(2, '0')}`
}

function normalizeCoverTemplateFontSize(value: unknown) {
  return Math.round(Math.max(MIN_COVER_TEMPLATE_FONT_SIZE, Number(value) || DEFAULT_COVER_STYLE.font_size))
}

function normalizeCoverTemplateStyle(style: Partial<CoverStyleDraft> | null | undefined): CoverStyleDraft {
  const merged = mergeCoverStyle({
    ...createDefaultCoverStyle(),
    ...(style || {}),
  })
  return {
    ...merged,
    font_size: normalizeCoverTemplateFontSize(merged.font_size),
  }
}

function normalizeCoverTemplate(template: CoverTemplate): CoverTemplate {
  const style = normalizeCoverTemplateStyle(template.style)
  const textLayout = normalizeCoverTextLayout(template.textLayout, style)
  return {
    ...template,
    style: deriveLegacyCoverFields(textLayout, template.previewTitleText || DEFAULT_COVER_TEMPLATE_PREVIEW_TITLE).style,
    layoutVersion: 2,
    textLayout,
    sourceMode: template.sourceMode || 'clean_first_frame',
    customCoverMode: template.customCoverMode || 'overlay_text',
    coverImagePath: template.coverImagePath || '',
    previewTitleText: template.previewTitleText || '',
    previewClassName: template.previewClassName || PREVIEW_GRADIENT_OPTIONS[0].value,
    compositionTemplate: template.compositionTemplate || 'classic-title',
  }
}

function createEmptyTemplate(): CoverTemplate {
  const style = normalizeCoverTemplateStyle(createDefaultCoverStyle())
  const textLayout = createPrimaryCoverTextLayout(style)
  return {
    id: createId('cover-template'),
    name: '\u672a\u547d\u540d\u5c01\u9762\u6a21\u677f',
    description: '',
    style,
    layoutVersion: 2,
    textLayout,
    sourceMode: 'clean_first_frame',
    customCoverMode: 'overlay_text',
    coverImagePath: '',
    previewTitleText: DEFAULT_COVER_TEMPLATE_PREVIEW_TITLE,
    previewClassName: PREVIEW_GRADIENT_OPTIONS[0].value,
    compositionTemplate: 'classic-title',
    isDefault: false,
    updatedAt: now(),
  }
}

function buildCoverTemplateDraftPayload(
  draftTemplate: CoverTemplate,
  draftPreviewText: string,
  draftTextLayout: CoverTextLayout | null,
): CoverTemplate {
  const textLayout = draftTextLayout
    || createPrimaryCoverTextLayout(draftTemplate.style)
  return {
    ...draftTemplate,
    name: draftTemplate.name.trim(),
    description: draftTemplate.description.trim(),
    sourceMode: draftTemplate.coverImagePath
      ? 'custom_image'
      : 'clean_first_frame',
    customCoverMode: draftTemplate.coverImagePath
      ? draftTemplate.customCoverMode
      : 'overlay_text',
    previewTitleText: draftPreviewText.trim(),
    layoutVersion: 2,
    textLayout,
    style: deriveLegacyCoverFields(
      textLayout,
      draftPreviewText,
    ).style,
    updatedAt: now(),
  }
}

function resolveCoverTemplatePreviewSource(
  template: Pick<CoverTemplate, 'id' | 'coverImagePath' | 'previewClassName' | 'updatedAt'>,
  imageVersion?: number,
) {
  return template.coverImagePath
    ? resolveCoverTemplateImageUrl(template.id, imageVersion ?? `${template.coverImagePath}:${template.updatedAt || ''}`)
    : resolveTemplatePreviewCoverUrl(template.previewClassName)
}

function CoverTemplatePreview({
  template,
  imageVersion,
  className = '',
}: {
  template: CoverTemplate
  imageVersion?: number
  className?: string
}) {
  return (
    <div
      className={`relative overflow-hidden bg-[#0a0a0a] ${className}`}
      style={{ aspectRatio: TEMPLATE_CARD_PREVIEW_ASPECT_RATIO }}
    >
      <HyperframesCoverTemplatePreview
        template={{ ...template, style: normalizeCoverTemplateStyle(template.style) }}
        baseImageUrl={resolveCoverTemplatePreviewSource(template, imageVersion)}
        titleText={template.previewTitleText || '\u5c01\u9762\u6807\u9898'}
        className="h-full w-full"
      />
      <div className="absolute left-3 top-3 z-20">
        {template.isDefault ? (
          <span className="inline-flex items-center rounded-full border border-white/35 bg-violet-600/90 px-2 py-1 text-[10px] font-bold text-white shadow-sm backdrop-blur-md">
            <i className="fa-solid fa-star mr-1 text-[9px]"></i>默认
          </span>
        ) : null}
      </div>
    </div>
  )
}

function getCoverEditorFocusableElements(container: HTMLElement) {
  return Array.from(
    container.querySelectorAll<HTMLElement>(
      'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [contenteditable="true"], [tabindex]:not([tabindex="-1"])',
    ),
  ).filter(
    (element) => (
      element.getAttribute('aria-hidden') !== 'true'
      && element.getClientRects().length > 0
    ),
  )
}

export default function CoverTemplatesPanel({ backendReady }: { backendReady: boolean | null }) {
  const { showError, showSuccess } = useToast()
  const [templates, setTemplates] = useState<CoverTemplate[]>([])
  const [templateQuota, setTemplateQuota] = useState<TemplateQuota>({
    customCount: 0,
    customLimit: DEFAULT_CUSTOM_TEMPLATE_LIMIT,
    remaining: DEFAULT_CUSTOM_TEMPLATE_LIMIT,
  })
  const [fontList, setFontList] = useState<FontInfo[]>([])
  const [loading, setLoading] = useState(false)
  const [loadError, setLoadError] = useState('')
  const [saving, setSaving] = useState(false)
  const [clearing, setClearing] = useState(false)
  const [exporting, setExporting] = useState(false)
  const [importing, setImporting] = useState(false)
  const [coverImageUploading, setCoverImageUploading] = useState(false)
  const [uploadProgress, setUploadProgress] = useState<UploadProgressView | null>(null)
  const [uploadProgressTitle, setUploadProgressTitle] = useState('正在上传封面模板')
  const [coverImageVersions, setCoverImageVersions] = useState<Record<string, number>>({})
  const [draftTemplate, setDraftTemplate] = useState<CoverTemplate | null>(null)
  const [draftPreviewText, setDraftPreviewText] = useState(DEFAULT_COVER_TEMPLATE_PREVIEW_TITLE)
  const [selectedDraftLayerId, setSelectedDraftLayerId] = useState<string | null>(null)
  const [draftComposition, setDraftComposition] = useState<CoverTemplatePreviewCompositionResponse | null>(null)
  const [draftCompositionLoading, setDraftCompositionLoading] = useState(false)
  const [draftCompositionError, setDraftCompositionError] = useState('')
  const [draftBaselineSignature, setDraftBaselineSignature] = useState('')
  const [discardDraftConfirmOpen, setDiscardDraftConfirmOpen] = useState(false)
  const [deleteTarget, setDeleteTarget] = useState<CoverTemplate | null>(null)
  const [clearConfirmOpen, setClearConfirmOpen] = useState(false)
  const coverImageInputRef = useRef<HTMLInputElement | null>(null)
  const importFileRef = useRef<HTMLInputElement | null>(null)
  const editorOverlayRef = useRef<HTMLDivElement | null>(null)
  const editorDialogRef = useRef<HTMLDivElement | null>(null)
  const editorCloseButtonRef = useRef<HTMLButtonElement | null>(null)
  const editorReturnFocusRef = useRef<HTMLElement | null>(null)
  const draftStyleRef = useRef<CoverStyleDraft | null>(null)
  draftStyleRef.current = draftTemplate?.style ?? null
  const draftTextLayoutRef = useRef<CoverTextLayout | null>(null)
  draftTextLayoutRef.current = draftTemplate?.textLayout || null

  const sortedTemplates = useMemo(
    () => [...templates].sort((a, b) => Number(b.isDefault) - Number(a.isDefault) || b.updatedAt.localeCompare(a.updatedAt)),
    [templates],
  )
  const draftPreviewSource = useMemo(
    () => draftTemplate ? resolveCoverTemplatePreviewSource(draftTemplate, coverImageVersions[draftTemplate.id]) : '',
    [coverImageVersions, draftTemplate],
  )
  const draftTextLayout = useMemo(
    () => draftTemplate ? normalizeCoverTextLayout(draftTemplate.textLayout, draftTemplate.style) : null,
    [draftTemplate],
  )
  const selectedDraftLayer = draftTextLayout?.layers.find((layer) => layer.id === selectedDraftLayerId) || null
  const selectedDraftStyle = selectedDraftLayer && draftTextLayout
    ? composeCoverLayerStyle(selectedDraftLayer.style, draftTextLayout.canvas.image_blur_strength)
    : draftTemplate?.style || DEFAULT_COVER_STYLE
  const draftCompositionKey = useMemo(() => draftTemplate ? getCoverPreviewCompositionStructureKey({
    contextId: draftTemplate.id,
    sourceKey: draftPreviewSource,
    titleText: draftPreviewText || DEFAULT_COVER_TEMPLATE_PREVIEW_TITLE,
    overlayText: draftTemplate.customCoverMode !== 'image_only',
    compositionTemplate: draftTemplate.compositionTemplate,
    templateId: draftTemplate.id,
    style: draftTemplate.style,
    textLayout: draftTextLayout || undefined,
  }) : '', [draftPreviewSource, draftPreviewText, draftTemplate, draftTextLayout])
  const editorOpen = Boolean(draftTemplate)
  const draftSignature = useMemo(
    () => draftTemplate
      ? createCoverTemplateDraftSignature(draftTemplate, draftPreviewText)
      : '',
    [draftPreviewText, draftTemplate],
  )
  const hasUnsavedDraftChanges = Boolean(
    draftTemplate
    && draftBaselineSignature
    && draftSignature !== draftBaselineSignature,
  )
  const showInitialLoadError = shouldShowCoverTemplateInitialLoadError(
    loadError,
    templates,
  )

  async function refreshData() {
    setLoading(true)
    try {
      const library = await getCoverTemplateLibrary()
      const normalizedTemplates = library.templates.map(
        normalizeCoverTemplate,
      )
      setTemplates(normalizedTemplates)
      setTemplateQuota(library.quota)
      setDraftTemplate((current) => (
        syncCoverTemplateDraftDefault(current, normalizedTemplates)
      ))
      setLoadError('')
      return normalizedTemplates
    } catch (error) {
      setLoadError(
        error instanceof Error
          ? error.message
          : '\u52a0\u8f7d\u5c01\u9762\u6a21\u677f\u5931\u8d25',
      )
      throw error
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    if (backendReady !== true) {
      setTemplates([])
      setTemplateQuota({
        customCount: 0,
        customLimit: DEFAULT_CUSTOM_TEMPLATE_LIMIT,
        remaining: DEFAULT_CUSTOM_TEMPLATE_LIMIT,
      })
      setLoadError('')
      return
    }
    void refreshData().catch(() => undefined)
    void listSubtitleFonts()
      .then(setFontList)
      .catch(() => setFontList([]))
  }, [backendReady])

  useEffect(() => {
    if (!draftTemplate || !draftPreviewSource || backendReady !== true) {
      setDraftComposition(null)
      setDraftCompositionLoading(false)
      setDraftCompositionError('')
      return
    }
    let cancelled = false
    setDraftCompositionLoading(true)
    setDraftCompositionError('')
    const timer = window.setTimeout(() => {
      const style = draftStyleRef.current
      const textLayout = draftTextLayoutRef.current
      if (!style || !textLayout) return
      void buildCoverTemplatePreviewComposition({
        style,
        text_layout: textLayout,
        title_text: draftPreviewText || DEFAULT_COVER_TEMPLATE_PREVIEW_TITLE,
        base_image_url: draftPreviewSource,
        composition_template: draftTemplate.compositionTemplate || 'classic-title',
        overlay_text: draftTemplate.customCoverMode !== 'image_only',
      }).then((result) => {
        if (!cancelled) setDraftComposition(result)
      }).catch((error) => {
        if (!cancelled) {
          setDraftCompositionError(error instanceof Error ? error.message : 'HTML \u5c01\u9762\u9884\u89c8\u52a0\u8f7d\u5931\u8d25')
        }
      }).finally(() => {
        if (!cancelled) setDraftCompositionLoading(false)
      })
    }, 250)
    return () => { cancelled = true; window.clearTimeout(timer) }
  }, [backendReady, draftCompositionKey])

  useEffect(() => {
    if (!editorOpen) return

    const returnFocus = editorReturnFocusRef.current
      || (document.activeElement instanceof HTMLElement ? document.activeElement : null)
    const previousOverflow = document.body.style.overflow
    let previousInert: Array<readonly [HTMLElement, boolean]> = []
    let isolationFrameId: number | null = null
    let disposed = false

    document.body.style.overflow = 'hidden'

    const applyModalIsolation = () => {
      if (disposed) return
      const overlay = editorOverlayRef.current
      if (!overlay) {
        isolationFrameId = window.requestAnimationFrame(applyModalIsolation)
        return
      }
      const inertTargets = Array.from(document.body.children).filter(
        (element): element is HTMLElement => (
          element instanceof HTMLElement
          && element !== overlay
          && !element.contains(overlay)
        ),
      )
      previousInert = inertTargets.map((element) => [element, element.inert] as const)
      inertTargets.forEach((element) => {
        element.inert = true
      })
      editorCloseButtonRef.current?.focus()
      if (document.activeElement !== editorCloseButtonRef.current) {
        editorDialogRef.current?.focus()
      }
    }

    isolationFrameId = window.requestAnimationFrame(applyModalIsolation)

    return () => {
      disposed = true
      if (isolationFrameId != null) window.cancelAnimationFrame(isolationFrameId)
      document.body.style.overflow = previousOverflow
      previousInert.forEach(([element, inert]) => {
        element.inert = inert
      })
      editorReturnFocusRef.current = null
      window.requestAnimationFrame(() => {
        if (returnFocus?.isConnected) returnFocus.focus()
      })
    }
  }, [editorOpen])

  useEffect(() => {
    if (!editorOpen) return

    const handleKeyDown = (event: KeyboardEvent) => {
      if (discardDraftConfirmOpen || uploadProgress) return
      if (event.key === 'Escape') {
        if (saving || coverImageUploading) return
        event.preventDefault()
        requestEditorClose()
        return
      }
      if (event.key !== 'Tab') return

      const dialog = editorDialogRef.current
      if (!dialog) return
      const focusable = getCoverEditorFocusableElements(dialog)
      if (!focusable.length) {
        event.preventDefault()
        dialog.focus()
        return
      }

      const first = focusable[0]
      const last = focusable[focusable.length - 1]
      if (!dialog.contains(document.activeElement)) {
        event.preventDefault()
        ;(event.shiftKey ? last : first).focus()
      } else if (event.shiftKey && document.activeElement === first) {
        event.preventDefault()
        last.focus()
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault()
        first.focus()
      }
    }

    window.addEventListener('keydown', handleKeyDown)
    return () => window.removeEventListener('keydown', handleKeyDown)
  }, [
    coverImageUploading,
    discardDraftConfirmOpen,
    editorOpen,
    hasUnsavedDraftChanges,
    saving,
    uploadProgress,
  ])

  function closeEditorWithoutPrompt() {
    setDiscardDraftConfirmOpen(false)
    setDraftTemplate(null)
    setDraftBaselineSignature('')
  }

  function requestEditorClose() {
    if (!draftTemplate || saving || coverImageUploading) return
    if (hasUnsavedDraftChanges) {
      setDiscardDraftConfirmOpen(true)
      return
    }
    closeEditorWithoutPrompt()
  }

  function openCreate() {
    if (templateQuota.remaining <= 0) {
      showError(`自定义封面模板最多可添加 ${templateQuota.customLimit} 个，系统模板不计入上限。`)
      return
    }
    const template = createEmptyTemplate()
    const previewText = template.previewTitleText
    editorReturnFocusRef.current = document.activeElement instanceof HTMLElement
      ? document.activeElement
      : null
    setDraftComposition(null)
    setDraftCompositionError('')
    setDraftCompositionLoading(backendReady === true)
    setDraftTemplate(template)
    setDraftPreviewText(previewText)
    setDraftBaselineSignature(createCoverTemplateDraftSignature(template, previewText))
    setDiscardDraftConfirmOpen(false)
    setSelectedDraftLayerId(resolvePrimaryCoverLayer(template.textLayout!)?.id || template.textLayout!.layers.at(-1)?.id || null)
  }

  function openEdit(template: CoverTemplate) {
    editorReturnFocusRef.current = document.activeElement instanceof HTMLElement
      ? document.activeElement
      : null
    setDraftComposition(null)
    setDraftCompositionError('')
    setDraftCompositionLoading(backendReady === true)
    const normalized = normalizeCoverTemplate(template)
    const previewText = template.previewTitleText || DEFAULT_COVER_TEMPLATE_PREVIEW_TITLE
    setDraftTemplate({
      ...normalized,
    })
    setDraftPreviewText(previewText)
    setDraftBaselineSignature(createCoverTemplateDraftSignature(normalized, previewText))
    setDiscardDraftConfirmOpen(false)
    setSelectedDraftLayerId(resolvePrimaryCoverLayer(normalized.textLayout!)?.id || normalized.textLayout!.layers.at(-1)?.id || null)
  }

  function updateDraftRoot<K extends keyof CoverTemplate>(field: K, value: CoverTemplate[K]) {
    setDraftTemplate((current) => current ? { ...current, [field]: value } : current)
  }

  function updateDraftStyle<K extends keyof CoverStyleDraft>(key: K, value: CoverStyleDraft[K]) {
    if (key === 'image_blur_strength') {
      updateDraftImageBlur(Number(value))
      return
    }
    if (!selectedDraftLayerId) return
    setDraftTemplate((current) => {
      if (!current) return current
      const currentLayout = normalizeCoverTextLayout(current.textLayout, current.style)
      const nextLayout = updateCoverTextLayer(currentLayout, selectedDraftLayerId, (layer) => layer.locked ? layer : {
        ...layer,
        style: toCoverTextLayerStyle({
          ...layer.style,
          [key]: key === 'font_size' ? normalizeCoverTemplateFontSize(value) : value,
        }),
      })
      return {
        ...current,
        layoutVersion: 2,
        textLayout: nextLayout,
        style: deriveLegacyCoverFields(nextLayout, draftPreviewText).style,
      }
    })
  }

  function updateDraftTextLayout(nextLayout: CoverTextLayout) {
    setDraftTemplate((current) => current ? {
      ...current,
      layoutVersion: 2,
      textLayout: nextLayout,
      style: deriveLegacyCoverFields(nextLayout, draftPreviewText).style,
    } : current)
  }

  function updateDraftImageBlur(value: number) {
    if (!draftTextLayout) return
    updateDraftTextLayout({ ...draftTextLayout, canvas: { ...draftTextLayout.canvas, image_blur_strength: value } })
  }

  async function saveDraft() {
    if (!draftTemplate || coverImageUploading) return
    if (!backendReady) {
      showError('\u540e\u7aef\u672a\u8fde\u63a5\uff0c\u6682\u65f6\u4e0d\u80fd\u4fdd\u5b58\u5c01\u9762\u6a21\u677f')
      return
    }

    const payload = buildCoverTemplateDraftPayload(
      draftTemplate,
      draftPreviewText,
      draftTextLayout,
    )
    if (!payload.name) {
      showError('\u8bf7\u8f93\u5165\u5c01\u9762\u6a21\u677f\u540d\u79f0')
      return
    }

    setSaving(true)
    try {
      const response = templates.some((template) => template.id === payload.id)
        ? await updateCoverTemplate(payload)
        : await createCoverTemplate(payload)
      const savedTemplate = normalizeCoverTemplate(response.template)
      setTemplates((current) => {
        const exists = current.some((template) => template.id === savedTemplate.id)
        return exists
          ? current.map((template) => (
              template.id === savedTemplate.id ? savedTemplate : template
            ))
          : [...current, savedTemplate]
      })
      setDraftTemplate(savedTemplate)
      setDraftPreviewText(savedTemplate.previewTitleText)
      setDraftBaselineSignature(
        createCoverTemplateDraftSignature(
          savedTemplate,
          savedTemplate.previewTitleText,
        ),
      )
      try {
        await refreshData()
      } catch {
        closeEditorWithoutPrompt()
        showError('\u5c01\u9762\u6a21\u677f\u5df2\u4fdd\u5b58\uff0c\u4f46\u5217\u8868\u5237\u65b0\u5931\u8d25\uff1b\u5df2\u4fdd\u7559\u672c\u5730\u6700\u65b0\u72b6\u6001\uff0c\u8bf7\u7a0d\u540e\u91cd\u65b0\u52a0\u8f7d\u3002')
        return
      }
      closeEditorWithoutPrompt()
      showSuccess('\u5c01\u9762\u6a21\u677f\u5df2\u4fdd\u5b58')
    } catch (error) {
      showError(error instanceof Error ? error.message : '\u4fdd\u5b58\u5c01\u9762\u6a21\u677f\u5931\u8d25')
    } finally {
      setSaving(false)
    }
  }

  async function handleUploadTemplateCoverImage(file: File) {
    if (!draftTemplate || saving || coverImageUploading) return
    if (!backendReady) {
      showError('\u540e\u7aef\u672a\u8fde\u63a5\uff0c\u6682\u65f6\u4e0d\u80fd\u4e0a\u4f20\u5c01\u9762\u56fe')
      return
    }
    try {
      assertFileWithinLimit(
        file,
        UPLOAD_LIMIT_BYTES.coverImage,
        '\u5c01\u9762\u56fe',
      )
    } catch (error) {
      showError(error instanceof Error ? error.message : '\u5c01\u9762\u56fe\u6587\u4ef6\u8fc7\u5927')
      return
    }
    const payload = buildCoverTemplateDraftPayload(
      draftTemplate,
      draftPreviewText,
      draftTextLayout,
    )
    if (!payload.name) {
      showError('\u8bf7\u5148\u8f93\u5165\u5c01\u9762\u6a21\u677f\u540d\u79f0')
      return
    }
    const alreadyPersisted = templates.some(
      (template) => template.id === payload.id,
    )
    let metadataPersisted = false
    setCoverImageUploading(true)
    setUploadProgressTitle('正在保存模板并上传封面图')
    setUploadProgress(createInitialUploadProgressFromSize(file.size))
    try {
      const result = await persistCoverTemplateThenUploadImage({
        template: payload,
        alreadyPersisted,
        createTemplate: async (template) => (
          await createCoverTemplate(template)
        ).template,
        updateTemplate: async (template) => (
          await updateCoverTemplate(template)
        ).template,
        onPersisted: (persistedTemplate) => {
          metadataPersisted = true
          const normalized = normalizeCoverTemplate(persistedTemplate)
          const persistedPreviewText = normalized.previewTitleText
          setTemplates((current) => {
            const exists = current.some(
              (template) => template.id === normalized.id,
            )
            return exists
              ? current.map((template) => (
                  template.id === normalized.id ? normalized : template
                ))
              : [...current, normalized]
          })
          setDraftTemplate((current) => (
            current?.id === normalized.id
              ? normalized
              : current
          ))
          setDraftPreviewText(persistedPreviewText)
          setDraftBaselineSignature(
            createCoverTemplateDraftSignature(normalized, persistedPreviewText),
          )
        },
        uploadImage: (templateId) => uploadCoverTemplateImage(
          templateId,
          file,
          {
            onUploadProgress: (progress) => (
              setUploadProgress(toCoverTemplateUploadProgress(progress))
            ),
          },
        ),
      })
      const response = result.upload
      const imageVersion = Date.now()
      const updatedAt = now()
      const templateId = result.template.id
      const nextCoverMode = payload.customCoverMode || 'overlay_text'
      const nextDraftTemplate = normalizeCoverTemplate({
        ...result.template,
        sourceMode: 'custom_image',
        coverImagePath: response.path,
        customCoverMode: result.template.customCoverMode || nextCoverMode,
        updatedAt,
      })
      const nextPreviewText = nextDraftTemplate.previewTitleText
      setCoverImageVersions((current) => ({
        ...current,
        [templateId]: imageVersion,
      }))
      setDraftTemplate((current) => (
        current?.id === templateId ? nextDraftTemplate : current
      ))
      setDraftPreviewText(nextPreviewText)
      setDraftBaselineSignature(
        createCoverTemplateDraftSignature(nextDraftTemplate, nextPreviewText),
      )
      setTemplates((current) => current.map((template) => template.id === templateId
        ? nextDraftTemplate
        : template))
      if (result.created) {
        setTemplateQuota((current) => {
          const customCount = Math.min(current.customLimit, current.customCount + 1)
          return {
            ...current,
            customCount,
            remaining: Math.max(0, current.customLimit - customCount),
          }
        })
      }
      showSuccess(result.created
        ? '\u5c01\u9762\u6a21\u677f\u5df2\u521b\u5efa\uff0c\u5c01\u9762\u56fe\u5df2\u4e0a\u4f20'
        : '\u6a21\u677f\u8bbe\u7f6e\u5df2\u4fdd\u5b58\uff0c\u5c01\u9762\u56fe\u5df2\u4e0a\u4f20')
    } catch (error) {
      const message = error instanceof Error
        ? error.message
        : '\u4e0a\u4f20\u6a21\u677f\u5c01\u9762\u56fe\u5931\u8d25'
      showError(metadataPersisted
        ? `\u6a21\u677f\u8bbe\u7f6e\u5df2\u4fdd\u5b58\uff0c\u4f46\u5c01\u9762\u56fe\u4e0a\u4f20\u5931\u8d25\uff1a${message}`
        : message)
    } finally {
      setCoverImageUploading(false)
      setUploadProgress(null)
    }
  }

  function clearDraftCoverImage() {
    setDraftTemplate((current) => current ? {
      ...current,
      sourceMode: 'clean_first_frame',
      coverImagePath: '',
      customCoverMode: 'overlay_text',
    } : current)
  }

  async function handleDelete() {
    if (!deleteTarget || !backendReady) return
    const target = deleteTarget
    setSaving(true)
    try {
      await deleteCoverTemplate(target.id)
      setTemplates((current) => current.filter(
        (template) => template.id !== target.id,
      ))
      if (draftTemplate?.id === target.id) {
        closeEditorWithoutPrompt()
      }
      setDeleteTarget(null)
      try {
        await refreshData()
      } catch {
        showError('\u5c01\u9762\u6a21\u677f\u5df2\u5220\u9664\uff0c\u4f46\u5217\u8868\u5237\u65b0\u5931\u8d25\uff1b\u5df2\u4fdd\u7559\u672c\u5730\u5220\u9664\u7ed3\u679c\uff0c\u8bf7\u7a0d\u540e\u91cd\u65b0\u52a0\u8f7d\u3002')
        return
      }
      showSuccess('\u5c01\u9762\u6a21\u677f\u5df2\u5220\u9664')
    } catch (error) {
      showError(error instanceof Error ? error.message : '\u5220\u9664\u5c01\u9762\u6a21\u677f\u5931\u8d25')
    } finally {
      setSaving(false)
    }
  }

  async function handleClear() {
    if (!backendReady) return
    setClearing(true)
    try {
      await clearCoverTemplates()
      closeEditorWithoutPrompt()
      setClearConfirmOpen(false)
      try {
        await refreshData()
      } catch {
        showError('自定义封面模板已清空，但列表刷新失败；系统模板仍保留，请稍后重新加载。')
        return
      }
      showSuccess('自定义封面模板已清空，系统模板已保留')
    } catch (error) {
      showError(error instanceof Error ? error.message : '\u6e05\u7a7a\u5c01\u9762\u6a21\u677f\u5931\u8d25')
    } finally {
      setClearing(false)
    }
  }

  async function handleSetDefault(template: CoverTemplate) {
    if (!backendReady) {
      showError('\u540e\u7aef\u672a\u8fde\u63a5\uff0c\u6682\u65f6\u4e0d\u80fd\u8bbe\u7f6e\u9ed8\u8ba4\u5c01\u9762\u6a21\u677f')
      return
    }
    try {
      await setDefaultCoverTemplate(template.id)
      setTemplates((current) => current.map((item) => ({
        ...item,
        isDefault: item.id === template.id,
      })))
      setDraftTemplate((current) => current ? {
        ...current,
        isDefault: current.id === template.id,
      } : current)
      try {
        await refreshData()
      } catch {
        showError('\u9ed8\u8ba4\u5c01\u9762\u6a21\u677f\u5df2\u66f4\u65b0\uff0c\u4f46\u5217\u8868\u5237\u65b0\u5931\u8d25\uff1b\u5df2\u4fdd\u7559\u672c\u5730\u6700\u65b0\u72b6\u6001\uff0c\u8bf7\u7a0d\u540e\u91cd\u65b0\u52a0\u8f7d\u3002')
        return
      }
      showSuccess('\u9ed8\u8ba4\u5c01\u9762\u6a21\u677f\u5df2\u66f4\u65b0')
    } catch (error) {
      showError(error instanceof Error ? error.message : '\u8bbe\u7f6e\u9ed8\u8ba4\u5c01\u9762\u6a21\u677f\u5931\u8d25')
    }
  }

  async function handleExportPackage() {
    setExporting(true)
    try {
      const blob = await exportCoverTemplatePackage()
      const stamp = new Date().toISOString().slice(0, 19).replace(/[:T]/g, '-')
      const result = await saveZipBlob(blob, `cover-templates-${stamp}.kbcovertpl`, '\u5c01\u9762\u6a21\u677f\u5305', ['.kbcovertpl'])
      if (result === 'saved') {
        showSuccess('\u5c01\u9762\u6a21\u677f\u5305\u5df2\u4fdd\u5b58')
      } else if (result === 'download-started') {
        showSuccess('\u5c01\u9762\u6a21\u677f\u5305\u5df2\u53d1\u9001\u5230\u6d4f\u89c8\u5668\u4e0b\u8f7d')
      }
    } catch (error) {
      showError(error instanceof Error ? error.message : '\u5c01\u9762\u6a21\u677f\u5bfc\u51fa\u5931\u8d25')
    } finally {
      setExporting(false)
    }
  }

  async function handleImportPackage(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0]
    event.target.value = ''
    if (!file) return
    setImporting(true)
    setUploadProgressTitle('正在导入封面模板包')
    setUploadProgress(createInitialUploadProgressFromSize(file.size))
    try {
      const result = await importCoverTemplatePackage(file, {
        onUploadProgress: (progress) => setUploadProgress(
          toCoverTemplateUploadProgress(progress),
        ),
      })
      try {
        await refreshData()
      } catch {
        showError('\u5c01\u9762\u6a21\u677f\u5305\u5df2\u5bfc\u5165\uff0c\u4f46\u5217\u8868\u5237\u65b0\u5931\u8d25\uff1b\u5df2\u4fdd\u7559\u539f\u5217\u8868\uff0c\u8bf7\u7a0d\u540e\u91cd\u65b0\u52a0\u8f7d\u3002')
        return
      }
      showSuccess(result.message || `\u5df2\u5bfc\u5165 ${result.imported} \u4e2a\u5c01\u9762\u6a21\u677f`)
    } catch (error) {
      showError(error instanceof Error ? error.message : '\u5c01\u9762\u6a21\u677f\u5bfc\u5165\u5931\u8d25')
    } finally {
      setImporting(false)
      setUploadProgress(null)
    }
  }

  if (backendReady === false && !templates.length) return <BackendDataUnavailable sectionLabel="\u5c01\u9762\u6a21\u677f" />
  if (loading) {
    return (
      <div className="flex h-full items-center justify-center">
        <Loader2 size={24} className="animate-spin text-purple-600" />
      </div>
    )
  }

  return (
    <div className="animate-fade-in flex h-full min-h-0 flex-col">
      <div className="mb-6 flex shrink-0 items-start justify-between border-b border-slate-200 pb-4">
        <div>
          <h3 className="flex items-center text-xl font-extrabold tracking-tight text-slate-800">
            <Image size={20} className="mr-2.5 text-violet-600" />
            全局封面模板
          </h3>
          <p className="ml-7 mt-1.5 text-xs font-medium text-slate-500">
            {'\u7ba1\u7406\u53e3\u64ad\u521b\u4f5c\u5c01\u9762\u73af\u8282\u53ef\u5957\u7528\u7684\u5168\u5c40\u6837\u5f0f\u3002'}
          </p>
          <div className="ml-7 mt-2 inline-flex items-center gap-2 rounded-full bg-violet-50 px-3 py-1 text-[11px] font-bold text-violet-700">
            <span>自定义 {templateQuota.customCount}/{templateQuota.customLimit}</span>
            <span className="font-medium text-slate-500">系统模板不计入</span>
          </div>
        </div>
        <div className="flex items-center gap-2">
          <input ref={importFileRef} type="file" accept=".kbcovertpl" className="hidden" onChange={(event) => void handleImportPackage(event)} />
          <button
            type="button"
            onClick={() => importFileRef.current?.click()}
            disabled={backendReady === false || importing || templateQuota.remaining <= 0}
            className="flex items-center rounded-xl border border-slate-200 bg-white px-3 py-2 text-xs font-bold text-slate-700 transition hover:border-slate-300 hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-50"
          >
            {importing ? <Loader2 size={12} className="mr-1.5 animate-spin" /> : <Upload size={12} className="mr-1.5" />}
            {importing ? '导入中...' : '导入模板包'}
          </button>
          <button
            type="button"
            onClick={() => void handleExportPackage()}
            disabled={backendReady === false || exporting || templateQuota.customCount <= 0}
            className="flex items-center rounded-xl border border-slate-200 bg-white px-3 py-2 text-xs font-bold text-slate-700 transition hover:border-slate-300 hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-50"
          >
            {exporting ? <Loader2 size={12} className="mr-1.5 animate-spin" /> : <Download size={12} className="mr-1.5" />}
            {exporting ? '导出中...' : '导出模板包'}
          </button>
          {templateQuota.customCount > 0 ? (
            <button
              type="button"
              onClick={() => setClearConfirmOpen(true)}
              disabled={loading || clearing}
              className="flex items-center rounded-xl border border-rose-100 bg-rose-50 px-3 py-2 text-xs font-bold text-rose-500 transition hover:border-rose-200 hover:bg-rose-100 disabled:cursor-not-allowed disabled:opacity-50"
            >
              {clearing ? <Loader2 size={12} className="mr-1.5 animate-spin" /> : <Trash2 size={12} className="mr-1.5" />}
              清空
            </button>
          ) : null}
          <button
            type="button"
            onClick={openCreate}
            disabled={backendReady === false || templateQuota.remaining <= 0}
            title={templateQuota.remaining <= 0 ? `已达到 ${templateQuota.customLimit} 个自定义模板上限` : undefined}
            className="flex items-center rounded-xl bg-gradient-to-br from-violet-500 to-indigo-600 px-4 py-2 text-xs font-bold text-white shadow-sm transition hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-60"
          >
            <Plus size={12} className="mr-1.5" />
            添加封面模板
          </button>
        </div>
      </div>

      <div className="min-h-0 flex-1 overflow-y-auto pb-4 custom-scrollbar">
        {showInitialLoadError ? (
          <div
            role="alert"
            className="flex h-full min-h-[360px] items-center justify-center rounded-2xl border border-rose-200 bg-rose-50/70 px-6 text-center"
          >
            <div className="max-w-md">
              <AlertCircle size={30} className="mx-auto text-rose-500" aria-hidden="true" />
              <p className="mt-3 text-sm font-bold text-rose-800">
                {'\u5c01\u9762\u6a21\u677f\u52a0\u8f7d\u5931\u8d25'}
              </p>
              <p className="mt-1 text-xs leading-5 text-rose-600">{loadError}</p>
              <button
                type="button"
                onClick={() => void refreshData().catch(() => undefined)}
                className="mt-4 h-10 rounded-lg border border-rose-200 bg-white px-5 text-xs font-bold text-rose-700 transition hover:bg-rose-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-rose-500 focus-visible:ring-offset-2"
              >
                {'\u91cd\u65b0\u52a0\u8f7d'}
              </button>
            </div>
          </div>
        ) : sortedTemplates.length ? (
          <div className={TEMPLATE_LIST_GRID_CLASS}>
            {sortedTemplates.map((template) => (
              <div
                key={template.id}
                className="group flex min-w-0 flex-col overflow-hidden rounded-xl border border-slate-200 bg-white text-left shadow-sm transition hover:border-purple-200 hover:shadow-md"
              >
                <button
                  type="button"
                  aria-label={template.isSystem
                    ? `\u7cfb\u7edf\u5c01\u9762\u6a21\u677f\uff1a${template.name}`
                    : `\u7f16\u8f91\u5c01\u9762\u6a21\u677f\uff1a${template.name}`}
                  onClick={template.isSystem ? undefined : () => openEdit(template)}
                  disabled={template.isSystem}
                  className="block w-full shrink-0 overflow-hidden bg-black text-left focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-violet-500 disabled:cursor-default"
                >
                  <CoverTemplatePreview template={template} imageVersion={coverImageVersions[template.id]} />
                </button>
                <div className={TEMPLATE_CARD_FOOTER_CLASS}>
                  <div className="min-w-0 flex-1 pr-2">
                    <div className="flex min-w-0 items-center gap-2">
                      <h4 className="truncate text-sm font-bold text-slate-900">{template.name}</h4>
                      {template.isSystem ? (
                        <span className="shrink-0 rounded-full bg-slate-100 px-2 py-0.5 text-[9px] font-bold text-slate-600">
                          系统模板
                        </span>
                      ) : null}
                    </div>
                    <p className="truncate text-[10px] text-slate-500">{template.description || '\u6682\u65e0\u63cf\u8ff0'}</p>
                    <p className="mt-0.5 text-[9px] font-bold text-violet-500">{template.textLayout?.layers.length || 1} 个文字图层</p>
                  </div>
                  {template.isSystem && !template.isDefault ? (
                    <button
                      type="button"
                      onClick={() => void handleSetDefault(template)}
                      className="flex h-8 shrink-0 items-center justify-center rounded-lg px-2 text-[10px] font-bold text-violet-600 transition hover:bg-violet-50"
                    >
                      设为默认
                    </button>
                  ) : !template.isSystem ? (
                    <div className="flex shrink-0 items-center gap-1 opacity-0 transition-opacity group-focus-within:opacity-100 group-hover:opacity-100">
                      <button
                        type="button"
                        aria-label={`\u5220\u9664\u5c01\u9762\u6a21\u677f\uff1a${template.name}`}
                        onClick={() => setDeleteTarget(template)}
                        className="flex h-8 w-8 items-center justify-center rounded text-slate-400 transition hover:bg-red-50 hover:text-red-500 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-rose-500 focus-visible:ring-offset-1"
                      >
                        <Trash2 size={14} aria-hidden="true" />
                      </button>
                    </div>
                  ) : null}
                </div>
              </div>
            ))}
          </div>
        ) : (
          <div className="flex h-full min-h-[360px] items-center justify-center rounded-2xl border border-dashed border-slate-200 bg-slate-50/70 text-center">
            <div>
              <Image size={30} className="mx-auto text-slate-300" />
              <p className="mt-3 text-sm font-bold text-slate-600">{'\u8fd8\u6ca1\u6709\u5c01\u9762\u6a21\u677f'}</p>
              <p className="mt-1 text-xs text-slate-400">{'\u53ef\u4ee5\u4ece\u521b\u4f5c\u6d41\u7a0b\u4fdd\u5b58\uff0c\u4e5f\u53ef\u4ee5\u5728\u8fd9\u91cc\u65b0\u5efa\u3002'}</p>
            </div>
          </div>
        )}

      </div>

      {draftTemplate ? (
        <ModalPortal>
          <div
            ref={editorOverlayRef}
            className="fixed inset-0 z-[110] flex items-center justify-center bg-black/40 px-6 py-6 backdrop-blur-sm"
            onClick={requestEditorClose}
          >
            <div
              ref={editorDialogRef}
              role="dialog"
              aria-modal="true"
              aria-labelledby="cover-template-editor-title"
              aria-describedby="cover-template-editor-description"
              aria-busy={saving || coverImageUploading}
              tabIndex={-1}
              className="flex h-full w-full max-w-[1180px] overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-[0_24px_80px_rgba(0,0,0,0.28)] outline-none"
              onClick={(event) => event.stopPropagation()}
            >
              <div className="flex flex-1 flex-col bg-[#0a0a0a]">
                <div className="shrink-0 border-b border-white/10 px-6 py-4">
                  <h4 className="text-sm font-black text-white">{'\u5c01\u9762\u9884\u89c8'}</h4>
                  <p className="mt-1 text-xs text-white/50">{'\u62d6\u52a8\u6587\u5b57\u53ef\u76f4\u63a5\u8c03\u6574\u4f4d\u7f6e\u3001\u7f29\u653e\u548c\u65cb\u8f6c\u3002'}</p>
                </div>
                <div className="flex min-h-0 flex-1 items-center justify-center p-8">
                  <div className="relative aspect-[9/16] h-full max-h-full overflow-hidden rounded-2xl border border-white/10 bg-black shadow-2xl">
                    {draftComposition?.html ? (
                      <HyperframesCoverEditorCanvas
                        html={draftComposition.html}
                        width={draftComposition.width}
                        height={draftComposition.height}
                        style={selectedDraftStyle}
                        textLayout={draftTextLayout || undefined}
                        selectedLayerId={selectedDraftLayerId}
                        interactive={draftTemplate.customCoverMode !== 'image_only'}
                        showSafeZone
                        className="h-full w-full"
                        onStyleChange={(patch) => {
                          if (!selectedDraftLayerId) return
                          setDraftTemplate((current) => {
                            if (!current) return current
                            const currentLayout = normalizeCoverTextLayout(current.textLayout, current.style)
                            const nextLayout = updateCoverTextLayer(currentLayout, selectedDraftLayerId, (layer) => (
                              layer.locked ? layer : { ...layer, style: toCoverTextLayerStyle({ ...layer.style, ...patch }) }
                            ))
                            return { ...current, textLayout: nextLayout, layoutVersion: 2, style: deriveLegacyCoverFields(nextLayout, draftPreviewText).style }
                          })
                        }}
                        onSelectedLayerIdChange={setSelectedDraftLayerId}
                      />
                    ) : (
                      <div className="flex h-full w-full flex-col items-center justify-center gap-2 text-center text-xs font-bold text-white/60">
                        <Loader2 size={20} className={draftCompositionLoading ? 'animate-spin text-violet-300' : 'text-amber-300'} />
                        <span>{draftCompositionError || '\u6b63\u5728\u51c6\u5907 HTML \u5c01\u9762\u9884\u89c8'}</span>
                      </div>
                    )}
                    {draftCompositionLoading && draftComposition?.html ? (
                      <span className="pointer-events-none absolute right-2 top-2 z-50 rounded bg-black/60 px-2 py-1 text-[9px] font-bold text-violet-100">更新中</span>
                    ) : null}
                    {draftComposition?.html && draftCompositionError ? (
                      <span data-hf-preview-error="true" className="pointer-events-none absolute left-2 top-2 z-50 max-w-[calc(100%-1rem)] rounded bg-amber-500/90 px-2 py-1 text-[9px] font-bold text-white shadow-sm">
                        {draftCompositionError}
                      </span>
                    ) : null}
                  </div>
                </div>
              </div>

              <div className="flex w-[520px] min-w-0 flex-col border-l border-slate-200">
                <div className="flex shrink-0 items-center justify-between border-b border-slate-100 p-5">
                  <div>
                    <h3 id="cover-template-editor-title" className="text-lg font-black text-slate-900">{'\u7f16\u8f91\u5c01\u9762\u6a21\u677f'}</h3>
                    <p id="cover-template-editor-description" className="mt-1 text-xs font-bold text-slate-500">{'\u4fee\u6539\u540d\u79f0\u3001\u5c01\u9762\u6765\u6e90\u548c\u6587\u5b57\u6837\u5f0f\u3002'}</p>
                  </div>
                  <button
                    ref={editorCloseButtonRef}
                    type="button"
                    aria-label={'\u5173\u95ed\u5c01\u9762\u6a21\u677f\u7f16\u8f91\u5668'}
                    onClick={requestEditorClose}
                    disabled={saving || coverImageUploading}
                    className="flex h-9 w-9 items-center justify-center rounded-full border border-slate-200 text-slate-400 transition hover:bg-slate-50 hover:text-slate-700 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-violet-500 focus-visible:ring-offset-2 disabled:cursor-not-allowed disabled:opacity-50"
                  >
                    <X size={16} aria-hidden="true" />
                  </button>
                </div>

                <div className="min-h-0 flex-1 overflow-y-auto p-5 custom-scrollbar">
                  <div className="mb-4 grid grid-cols-2 gap-3">
                    <label className="col-span-2 block">
                      <span className="mb-1.5 block text-xs font-bold text-slate-500">{'\u6a21\u677f\u540d\u79f0'}</span>
                      <input
                        value={draftTemplate.name}
                        onChange={(event) => updateDraftRoot('name', event.target.value)}
                        className="h-10 w-full rounded-lg border border-slate-200 bg-slate-50 px-3 text-sm font-bold text-slate-800 outline-none transition focus:border-purple-400 focus:bg-white"
                      />
                    </label>
                    <label className="block">
                      <span className="mb-1.5 block text-xs font-bold text-slate-500">{'\u6a21\u677f\u63cf\u8ff0'}</span>
                      <input
                        value={draftTemplate.description}
                        onChange={(event) => updateDraftRoot('description', event.target.value)}
                        placeholder={'\u4f8b\u5982\uff1a\u9192\u76ee\u63cf\u8fb9\u3001\u4fc3\u9500\u5f3a\u8c03'}
                        className="h-10 w-full rounded-lg border border-slate-200 bg-slate-50 px-3 text-sm text-slate-700 outline-none transition focus:border-purple-400 focus:bg-white"
                      />
                    </label>
                    <label className="block">
                      <span className="mb-1.5 block text-xs font-bold text-slate-500">{'\u9884\u89c8\u6587\u5b57'}</span>
                      <input
                        value={draftPreviewText}
                        maxLength={500}
                        onChange={(event) => setDraftPreviewText(event.target.value.slice(0, 500))}
                        placeholder={'\u8f93\u5165\u9884\u89c8\u7528\u6807\u9898'}
                        className="h-10 w-full rounded-lg border border-slate-200 bg-slate-50 px-3 text-sm text-slate-700 outline-none transition focus:border-purple-400 focus:bg-white"
                      />
                    </label>
                  </div>

                  {draftTextLayout ? (
                    <div className="mb-4 overflow-hidden rounded-xl border border-slate-200 bg-white">
                      <CoverTextLayersPanel
                        layout={draftTextLayout}
                        selectedLayerId={selectedDraftLayerId}
                        generatedTitle={draftPreviewText || DEFAULT_COVER_TEMPLATE_PREVIEW_TITLE}
                        primaryTitleText={draftPreviewText}
                        pureImageMode={draftTemplate.customCoverMode === 'image_only'}
                        onLayoutChange={updateDraftTextLayout}
                        onSelectedLayerIdChange={setSelectedDraftLayerId}
                        onPrimaryTitleTextChange={setDraftPreviewText}
                      />
                    </div>
                  ) : null}

                  <div className="mb-4 rounded-xl border border-slate-200 bg-slate-50 p-3">
                    <div className="mb-3 flex items-center justify-between gap-3">
                      <div>
                        <h4 className="text-sm font-black text-slate-800">{'\u5c01\u9762\u6765\u6e90'}</h4>
                        <p className="mt-0.5 text-[11px] text-slate-500">
                          {draftTemplate.coverImagePath
                            ? '\u5957\u7528\u6a21\u677f\u65f6\u4f7f\u7528\u8fd9\u5f20\u4e0a\u4f20\u5c01\u9762\u56fe\u3002'
                            : '\u5957\u7528\u6a21\u677f\u65f6\u4f7f\u7528\u5f53\u524d\u9879\u76ee\u89c6\u9891\u7b2c\u4e00\u5e27\u3002'}
                        </p>
                      </div>
                      <span className={`shrink-0 rounded-full px-2.5 py-1 text-[11px] font-bold ${draftTemplate.coverImagePath ? 'bg-emerald-50 text-emerald-600' : 'bg-slate-100 text-slate-500'}`}>
                        {draftTemplate.coverImagePath ? '\u4e0a\u4f20\u5c01\u9762\u56fe' : '\u9879\u76ee\u7b2c\u4e00\u5e27'}
                      </span>
                    </div>
                    <div className="flex items-center justify-between gap-3 rounded-lg border border-slate-200 bg-white p-3">
                      <div className="min-w-0">
                        <span className="block text-xs font-bold text-slate-500">{'\u5f53\u524d\u89c4\u5219'}</span>
                        <div className="mt-1 truncate text-sm font-bold text-slate-800">
                          {draftTemplate.coverImagePath ? '\u4f7f\u7528\u4e0a\u4f20\u5c01\u9762\u56fe' : '\u4f7f\u7528\u9879\u76ee\u7b2c\u4e00\u5e27'}
                        </div>
                      </div>
                      <div className="flex shrink-0 items-center gap-2">
                        <button
                          type="button"
                          onClick={() => coverImageInputRef.current?.click()}
                          disabled={saving || coverImageUploading}
                          className="rounded-lg border border-purple-100 bg-purple-50 px-3 py-2 text-xs font-bold text-purple-700 transition hover:bg-purple-100 disabled:cursor-not-allowed disabled:opacity-60"
                        >
                          {coverImageUploading ? '\u4e0a\u4f20\u4e2d...' : draftTemplate.coverImagePath ? '\u66ff\u6362\u5c01\u9762\u56fe' : '\u4e0a\u4f20\u5c01\u9762\u56fe'}
                        </button>
                        {draftTemplate.coverImagePath ? (
                          <button
                            type="button"
                            onClick={clearDraftCoverImage}
                            disabled={saving || coverImageUploading}
                            className="rounded-lg border border-slate-200 bg-white px-3 py-2 text-xs font-bold text-slate-600 transition hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-50"
                          >
                            {'\u79fb\u9664'}
                          </button>
                        ) : null}
                      </div>
                    </div>
                    {draftTemplate.coverImagePath ? (
                      <div className="mt-3 flex h-10 items-center justify-between gap-3 rounded-lg border border-slate-200 bg-white px-3">
                        <span className="text-sm font-bold text-slate-800">
                          {draftTemplate.customCoverMode === 'image_only' ? '\u4ec5\u7528\u56fe\u7247' : '\u53e0\u52a0\u6587\u5b57'}
                        </span>
                        <label className="relative inline-flex h-6 w-11 cursor-pointer items-center p-0.5">
                          <input
                            type="checkbox"
                            checked={draftTemplate.customCoverMode === 'image_only'}
                            onChange={(event) => updateDraftRoot('customCoverMode', event.target.checked ? 'image_only' : 'overlay_text')}
                            className="peer sr-only"
                          />
                          <span className="absolute inset-0 rounded-full bg-slate-200 transition peer-checked:bg-purple-500"></span>
                          <span className="relative h-5 w-5 rounded-full border border-slate-300 bg-white shadow-sm transition peer-checked:translate-x-5 peer-checked:border-white"></span>
                        </label>
                      </div>
                    ) : null}
                    <div className="mt-3 rounded-lg border border-slate-200 bg-white px-3 py-2">
                      <RangeSliderField
                        label="景深效果"
                        value={draftTextLayout?.canvas.image_blur_strength ?? draftTemplate.style.image_blur_strength}
                        min={0}
                        max={100}
                        step={1}
                        defaultValue={DEFAULT_COVER_STYLE.image_blur_strength}
                        onChange={updateDraftImageBlur}
                        disabled={draftTemplate.customCoverMode === 'image_only'}
                      />
                    </div>
                  </div>

                  <CoverSettingsPanel
                    variant="styleOnly"
                    styleContentScrollable={false}
                    hasCustomCover={Boolean(draftTemplate.coverImagePath)}
                    customCoverMode={draftTemplate.customCoverMode}
                    onCustomCoverModeChange={(mode) => updateDraftRoot('customCoverMode', mode)}
                    onClearCustomCover={() => undefined}
                    customCoverName=""
                    uploading={false}
                    fontList={fontList}
                    style={selectedDraftStyle}
                    styleDisabled={!selectedDraftLayer || selectedDraftLayer.locked}
                    styleTitle={selectedDraftLayer?.name || ''}
                    hasTextLayer={Boolean(selectedDraftLayer)}
                    onStyleChange={updateDraftStyle}
                    onUploadRequested={() => undefined}
                  />
                  <input
                    ref={coverImageInputRef}
                    type="file"
                    accept="image/png,image/jpeg,image/webp"
                    className="hidden"
                    onChange={(event) => {
                      const file = event.target.files?.[0]
                      event.target.value = ''
                      if (file) void handleUploadTemplateCoverImage(file)
                    }}
                  />
                </div>

                <div className="flex shrink-0 items-center justify-between border-t border-slate-100 p-5">
                  <div className="flex items-center gap-2">
                    {templates.some((template) => template.id === draftTemplate.id) ? (
                      <button
                        type="button"
                        onClick={() => setDeleteTarget(draftTemplate)}
                        disabled={saving || coverImageUploading}
                        className="rounded-lg border border-red-100 bg-red-50 px-4 py-2 text-xs font-bold text-red-600 transition hover:bg-red-100 disabled:cursor-not-allowed disabled:opacity-50"
                      >
                        {'\u5220\u9664'}
                      </button>
                    ) : null}
                    {!draftTemplate.isDefault ? (
                      <button
                        type="button"
                        onClick={() => void handleSetDefault(draftTemplate)}
                        disabled={
                          saving
                          || coverImageUploading
                          || !templates.some((template) => template.id === draftTemplate.id)
                        }
                        className="rounded-lg border border-slate-200 bg-white px-4 py-2 text-xs font-bold text-slate-600 transition hover:border-purple-200 hover:bg-purple-50 hover:text-purple-700 disabled:cursor-not-allowed disabled:opacity-50"
                      >
                        {'\u8bbe\u4e3a\u9ed8\u8ba4'}
                      </button>
                    ) : null}
                  </div>
                  <button
                    type="button"
                    onClick={() => void saveDraft()}
                    disabled={saving || coverImageUploading}
                    className="inline-flex items-center gap-2 rounded-lg bg-purple-600 px-6 py-2.5 text-sm font-bold text-white shadow-sm shadow-purple-500/20 transition hover:bg-purple-700 disabled:cursor-not-allowed disabled:opacity-60"
                  >
                    {saving ? <Loader2 size={15} className="animate-spin" /> : <Save size={15} />}
                    {saving ? '\u4fdd\u5b58\u4e2d...' : '\u4fdd\u5b58\u6a21\u677f'}
                  </button>
                </div>
              </div>
            </div>
          </div>
        </ModalPortal>
      ) : null}

      <ConfirmDialogB
        open={discardDraftConfirmOpen}
        title={'\u8981\u653e\u5f03\u672a\u4fdd\u5b58\u7684\u4fee\u6539\u5417\uff1f'}
        description={'\u5173\u95ed\u540e\uff0c\u672c\u6b21\u5bf9\u6a21\u677f\u7684\u4fee\u6539\u5c06\u4e0d\u4f1a\u4fdd\u5b58\u3002'}
        cancelLabel={'\u7ee7\u7eed\u7f16\u8f91'}
        confirmLabel={'\u653e\u5f03\u5e76\u5173\u95ed'}
        tone="danger"
        presentation="unsaved"
        zIndexClassName="z-[130]"
        onCancel={() => setDiscardDraftConfirmOpen(false)}
        onConfirm={closeEditorWithoutPrompt}
      />

      <ConfirmDialogB
        open={Boolean(deleteTarget)}
        title="删除封面模板"
        description={deleteTarget ? `确定删除「${deleteTarget.name}」吗？删除后创作流程里不再显示这个模板。` : undefined}
        confirmLabel="确认删除"
        busyLabel="删除中..."
        busy={saving}
        tone="danger"
        onCancel={() => setDeleteTarget(null)}
        onConfirm={() => void handleDelete()}
      />

      <ConfirmDialogB
        open={clearConfirmOpen}
        title="清空自定义封面模板"
        description="确定清空当前账号下的全部自定义封面模板吗？系统自带模板会保留，且不占用自定义模板名额。"
        confirmLabel="确认清空"
        busyLabel="清空中..."
        busy={clearing}
        tone="danger"
        onCancel={() => setClearConfirmOpen(false)}
        onConfirm={() => void handleClear()}
      />
      <UploadProgressModal
        open={Boolean(uploadProgress)}
        progress={uploadProgress}
        title={uploadProgressTitle}
        description="先保存模板设置，再显示浏览器到服务器的真实传输进度。"
        processingTitle="正在处理封面模板"
        processingDescription="上传完成，后端正在保存模板数据。"
      />
    </div>
  )
}
