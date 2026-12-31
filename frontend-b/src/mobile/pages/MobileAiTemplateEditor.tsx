import {
  AlertCircle,
  BookOpenText,
  FileText,
  Info,
  Loader2,
  MonitorUp,
  Plus,
  RefreshCw,
  RotateCcw,
  Save,
  ShieldAlert,
  Trash2,
} from 'lucide-react'
import {
  useCallback,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from 'react'
import {
  Link,
  useLocation,
  useNavigate,
  useParams,
} from 'react-router-dom'

import {
  deleteBenchmarkLibrary,
  fetchBenchmarkVideos,
  listBenchmarkLibraries,
  saveBenchmarkLibrary,
  type BenchmarkLibrary,
  type BenchmarkVideosResponse,
} from '../../api/benchmark'
import { getApiUserId } from '../../api/client'
import {
  deleteForbiddenWordTemplate,
  deleteRewriteTemplate,
  deleteTitleTemplate,
  getForbiddenWordTemplate,
  getRewriteTemplate,
  getTitleTemplate,
  listForbiddenWordDictionary,
  listForbiddenWordTemplateNames,
  listRewriteTemplateNames,
  listTitleTemplateNames,
  replaceForbiddenWordDictionary,
  saveForbiddenWordTemplate,
  saveRewriteTemplate,
  saveTitleTemplate,
  type NamedTemplate,
} from '../../api/settings'
import {
  analyzeStyleTemplate,
  deleteStyleTemplate,
  listStyleTemplates,
  saveStyleTemplate,
  type StyleTemplate,
} from '../../api/styleTemplate'
import BusyOverlay from '../../features/feedback/BusyOverlay'
import ConfirmDialogB from '../../features/feedback/ConfirmDialogB'
import ModalPortal from '../../features/feedback/ModalPortal'
import { useToast } from '../../features/feedback/ToastContext'
import {
  addWorkflowReturnTo,
  getWorkflowReturnTo,
} from '../../features/navigation/workflowReturn'
import {
  MOBILE_RECOVERY_CONTEXT_VERSION,
  clearFeature as clearRecoveryFeature,
  read as readRecoveryContext,
  write as writeRecoveryContext,
} from '../../features/tasks/mobileRecoveryContext'
import {
  formatTaskPollErrorDetail,
  useTaskPolling,
} from '../../features/tasks/useTaskPolling'
import useMobileUnsavedNavigationGuard from '../components/MobileUnsavedNavigationGuard'
import {
  buildMobileTemplateEditorPath,
  getMobileTemplateCategory,
  normalizeBenchmarkTitle,
  parseDictionaryWords,
  type MobileTemplateCategoryKey,
} from './mobileSettingsPresentation'

type NamedTemplateCategory = 'rewrite' | 'title' | 'forbidden'

const namedTemplateConfig = {
  rewrite: {
    label: '仿写模板',
    singularLabel: '仿写模板',
    helper: '用于 AI 仿写时约束表达方式。',
    systemName: '系统默认模板',
    single: false,
    list: listRewriteTemplateNames,
    get: getRewriteTemplate,
    save: saveRewriteTemplate,
    remove: deleteRewriteTemplate,
  },
  title: {
    label: '标题话题模板',
    singularLabel: '标题话题模板',
    helper: '用于生成标题和话题时约束输出。',
    systemName: '系统默认模板',
    single: true,
    list: listTitleTemplateNames,
    get: getTitleTemplate,
    save: saveTitleTemplate,
    remove: deleteTitleTemplate,
  },
  forbidden: {
    label: '违禁词检测模板',
    singularLabel: '违禁词检测模板',
    helper: '用于检测文案中的高风险和违禁表达。',
    systemName: '系统默认模板',
    single: true,
    list: listForbiddenWordTemplateNames,
    get: getForbiddenWordTemplate,
    save: saveForbiddenWordTemplate,
    remove: deleteForbiddenWordTemplate,
  },
} satisfies Record<NamedTemplateCategory, {
  label: string
  singularLabel: string
  helper: string
  systemName: string
  single: boolean
  list: () => Promise<string[]>
  get: (name: string) => Promise<NamedTemplate>
  save: (template: NamedTemplate) => Promise<unknown>
  remove: (name: string) => Promise<unknown>
}>

function errorText(error: unknown, fallback: string) {
  return error instanceof Error && error.message.trim()
    ? error.message
    : fallback
}

function serializeNamedTemplate(template: NamedTemplate) {
  return JSON.stringify({
    name: template.name.trim(),
    content: template.content.trim(),
  })
}

function resolveTemplateRoute(
  params: Readonly<Record<string, string | undefined>>,
  pathname: string,
) {
  const parts = pathname.split('/').filter(Boolean)
  return {
    categoryValue: params.category ?? parts[2] ?? '',
    templateId: params.templateId ?? parts[3] ?? '',
  }
}

export default function MobileAiTemplateEditor() {
  const params = useParams()
  const location = useLocation()
  const { categoryValue, templateId } = resolveTemplateRoute(params, location.pathname)
  const category = getMobileTemplateCategory(categoryValue)
  const returnTo = getWorkflowReturnTo(new URLSearchParams(location.search))

  if (!category) {
    return (
      <PageError
        title="无法打开该模板分类"
        message="这个地址不属于当前支持的六类 AI 模板。"
        action={(
          <Link
            to={returnTo
              ? addWorkflowReturnTo('/settings/templates', returnTo)
              : '/settings/templates'}
            className="mt-5 inline-flex min-h-11 items-center rounded-xl bg-violet-600 px-4 text-sm font-semibold text-white"
          >
            返回模板分类
          </Link>
        )}
      />
    )
  }

  if (category.key === 'dictionary') return <DictionaryEditor />
  if (category.key === 'benchmark') {
    return <BenchmarkEditor templateId={templateId} returnTo={returnTo} />
  }
  if (category.key === 'style') {
    return <StyleTemplateEditor templateId={templateId} returnTo={returnTo} />
  }
  return (
    <NamedTemplateEditor
      category={category.key}
      templateId={templateId}
      returnTo={returnTo}
    />
  )
}

function NamedTemplateEditor({
  category,
  templateId,
  returnTo,
}: {
  category: NamedTemplateCategory
  templateId: string
  returnTo: string
}) {
  const config = namedTemplateConfig[category]
  const navigate = useNavigate()
  const { showError, showSuccess } = useToast()
  const [names, setNames] = useState<string[]>([])
  const [template, setTemplate] = useState<NamedTemplate | null>(null)
  const [original, setOriginal] = useState<NamedTemplate | null>(null)
  const [draft, setDraft] = useState(false)
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  const [deleting, setDeleting] = useState(false)
  const [error, setError] = useState('')
  const [confirmDiscard, setConfirmDiscard] = useState(false)
  const [confirmDelete, setConfirmDelete] = useState(false)

  const dirty = useMemo(() => {
    if (!template || !original) return false
    return serializeNamedTemplate(template) !== serializeNamedTemplate(original)
  }, [original, template])
  const {
    dialog: unsavedNavigationDialog,
    navigateWithoutBlocking,
  } = useMobileUnsavedNavigationGuard(dirty)

  const load = useCallback(async () => {
    setLoading(true)
    setError('')
    try {
      const nextNames = await config.list()
      setNames(nextNames)

      if (templateId === 'new' && !config.single) {
        const next = { name: '新仿写模板', content: '' }
        setTemplate(next)
        setOriginal(next)
        setDraft(true)
        return
      }

      if (templateId && !nextNames.includes(templateId)) {
        throw new Error('该模板不存在或已被删除。')
      }

      const selectedName = templateId || nextNames[0]
      if (!selectedName) {
        if (config.single) {
          const next = { name: config.systemName, content: '' }
          setTemplate(next)
          setOriginal(next)
          setDraft(true)
        } else {
          setTemplate(null)
          setOriginal(null)
          setDraft(false)
        }
        return
      }

      const loaded = await config.get(selectedName)
      setTemplate(loaded)
      setOriginal(loaded)
      setDraft(false)
    } catch (loadError) {
      setError(errorText(loadError, `加载${config.label}失败，请稍后重试。`))
      setTemplate(null)
      setOriginal(null)
    } finally {
      setLoading(false)
    }
  }, [config, templateId])

  useEffect(() => {
    void load()
  }, [load])

  const openTemplate = (name: string) => {
    if (name === template?.name && !draft) return
    navigate(buildMobileTemplateEditorPath(category, name, returnTo), { replace: true })
  }

  const createTemplate = () => {
    navigate(buildMobileTemplateEditorPath(category, 'new', returnTo), { replace: true })
  }

  const save = async () => {
    if (!template) return
    const payload = {
      name: template.name.trim(),
      content: template.content.trim(),
    }
    if (!payload.name) {
      showError('模板名称不能为空。')
      return
    }
    if (!payload.content) {
      showError('模板内容不能为空。')
      return
    }

    setSaving(true)
    try {
      await config.save(payload)
      const nextNames = await config.list()
      setNames(nextNames)
      setTemplate(payload)
      setOriginal(payload)
      setDraft(false)
      showSuccess(`${config.singularLabel}已保存`)
      navigateWithoutBlocking(() => {
        navigate(
          buildMobileTemplateEditorPath(category, payload.name, returnTo),
          { replace: true },
        )
      })
    } catch (saveError) {
      showError(errorText(saveError, '保存模板失败，请稍后重试。'))
    } finally {
      setSaving(false)
    }
  }

  const discard = () => {
    if (draft) {
      navigateWithoutBlocking(() => {
        navigate(
          buildMobileTemplateEditorPath(category, undefined, returnTo),
          { replace: true },
        )
      })
    } else if (original) {
      setTemplate(original)
    }
    setConfirmDiscard(false)
  }

  const remove = async () => {
    if (!template || draft || template.name === config.systemName) return
    setDeleting(true)
    try {
      await config.remove(template.name)
      showSuccess(`${config.singularLabel}已删除`)
      setConfirmDelete(false)
      navigateWithoutBlocking(() => {
        navigate(
          buildMobileTemplateEditorPath(category, undefined, returnTo),
          { replace: true },
        )
      })
    } catch (deleteError) {
      showError(errorText(deleteError, '删除模板失败，请稍后重试。'))
    } finally {
      setDeleting(false)
    }
  }

  if (loading) return <PageLoading label={`正在加载${config.label}`} />
  if (error) {
    return (
      <PageError
        title={`暂时无法加载${config.label}`}
        message={error}
        action={<RetryButton onClick={() => void load()} />}
      />
    )
  }

  if (!template) {
    return (
      <PageEmpty
        title={`还没有${config.label}`}
        message={config.single
          ? '当前没有可编辑的系统模板。'
          : '可以先在手机新建一个仿写模板，保存后会同步到其他端。'}
        action={!config.single ? (
          <button
            type="button"
            onClick={createTemplate}
            className="mt-5 inline-flex min-h-11 items-center gap-2 rounded-xl bg-violet-600 px-4 text-sm font-semibold text-white"
          >
            <Plus size={18} aria-hidden="true" />
            新建模板
          </button>
        ) : undefined}
      />
    )
  }

  const systemTemplate = template.name === config.systemName
  const canDelete = !draft && !systemTemplate
  const prototypeLayout = Boolean(templateId) || config.single

  return (
    <>
      <EditorPage
        eyebrow={config.label}
        title={draft ? `新建${config.singularLabel}` : `编辑${config.singularLabel}`}
        description={config.helper}
        status={dirty ? '未保存' : draft ? '新草稿' : '已同步'}
        compact={prototypeLayout}
      >
        {!config.single && !prototypeLayout && (
          <TemplatePicker
            label="当前模板"
            items={names.map((name) => ({ id: name, label: name }))}
            activeItem={draft ? '' : template.name}
            onSelect={openTemplate}
            onCreate={createTemplate}
          />
        )}

        <div className={prototypeLayout ? 'mt-0' : 'mt-6 space-y-5'}>
          <label className="block">
            <span className={`mb-1 block font-semibold text-slate-900 ${
              prototypeLayout ? 'text-[13px] leading-5' : 'text-sm'
            }`}>
              模板名称
            </span>
            <input
              value={template.name}
              onChange={(event) => setTemplate({
                ...template,
                name: event.target.value,
              })}
              disabled={systemTemplate || config.single || !draft}
              className={`w-full border border-slate-300 bg-white px-3.5 text-slate-900 outline-none transition focus:border-violet-500 focus:ring-2 focus:ring-violet-500/10 disabled:bg-white disabled:text-slate-700 ${
                prototypeLayout
                  ? 'h-10 rounded-lg text-[14px] font-normal'
                  : 'h-12 rounded-xl text-base font-semibold'
              }`}
            />
          </label>

          <label className={`block ${prototypeLayout ? 'mt-[25px]' : ''}`}>
            <span className={`mb-1 block font-semibold text-slate-900 ${
              prototypeLayout ? 'text-[13px] leading-5' : 'text-sm'
            }`}>
              模板内容
            </span>
            <textarea
              value={template.content}
              onChange={(event) => setTemplate({
                ...template,
                content: event.target.value,
              })}
              placeholder="输入这类 AI 任务需要遵循的规则与表达要求"
              className={`w-full border border-slate-300 bg-white text-slate-900 outline-none transition placeholder:text-slate-400 focus:border-violet-500 focus:ring-2 focus:ring-violet-500/10 ${
                prototypeLayout
                  ? 'h-[336px] resize-none rounded-lg px-3.5 py-2.5 text-[14px] leading-[26px]'
                  : 'min-h-[330px] resize-y rounded-2xl p-4 text-base leading-7'
              }`}
            />
            <span className={`mt-1.5 block text-xs font-medium tabular-nums text-slate-400 ${
              prototypeLayout ? 'pl-0.5' : 'text-right'
            }`}>
              {template.content.length} 字
            </span>
          </label>

          <InfoNote compact={prototypeLayout}>{config.helper}</InfoNote>
        </div>

        <StickyActions compact={prototypeLayout}>
          {canDelete && prototypeLayout && (
            <button
              type="button"
              onClick={() => setConfirmDelete(true)}
              className="flex min-h-12 items-center justify-center gap-2 rounded-md border border-rose-200 bg-white px-4 text-sm font-semibold text-rose-600"
            >
              <Trash2 size={17} aria-hidden="true" />
              删除模板
            </button>
          )}
          {dirty && !prototypeLayout && (
            <button
              type="button"
              onClick={() => {
                if (draft) {
                  navigate(
                    buildMobileTemplateEditorPath(category, undefined, returnTo),
                    { replace: true },
                  )
                } else {
                  setConfirmDiscard(true)
                }
              }}
              className="flex min-h-12 items-center justify-center gap-2 rounded-2xl border border-slate-300 bg-white px-4 text-sm font-semibold text-slate-600"
            >
              <RotateCcw size={17} aria-hidden="true" />
              放弃修改
            </button>
          )}
          <button
            type="button"
            onClick={() => void save()}
            disabled={!dirty || saving}
            className={`flex min-h-12 flex-1 items-center justify-center px-5 text-sm font-semibold text-white transition active:scale-[0.985] disabled:cursor-not-allowed disabled:bg-slate-300 ${
              prototypeLayout
                ? 'rounded-md bg-gradient-to-r from-violet-600 to-violet-700'
                : 'gap-2 rounded-2xl bg-violet-600 shadow-lg shadow-violet-200 disabled:shadow-none'
            }`}
          >
            {saving ? (
              <Loader2 size={18} className="mr-2 animate-spin" aria-hidden="true" />
            ) : !prototypeLayout ? (
              <Save size={18} aria-hidden="true" />
            ) : null}
            {saving ? '保存中' : '保存模板'}
          </button>
        </StickyActions>

        {canDelete && !prototypeLayout && (
          <button
            type="button"
            onClick={() => setConfirmDelete(true)}
            className="mx-auto mt-3 flex min-h-11 items-center justify-center gap-2 rounded-xl px-4 text-sm font-semibold text-rose-600"
          >
            <Trash2 size={17} aria-hidden="true" />
            删除模板
          </button>
        )}
      </EditorPage>

      {unsavedNavigationDialog}
      <ConfirmDialogB
        open={confirmDiscard}
        title="放弃未保存的修改？"
        description="内容会恢复到上次保存的版本。"
        cancelLabel="继续编辑"
        confirmLabel="放弃修改"
        tone="danger"
        onConfirm={discard}
        onCancel={() => setConfirmDiscard(false)}
      />
      <ConfirmDialogB
        open={confirmDelete}
        title={`删除${config.singularLabel}`}
        description={(
          <>
            确定删除 <span className="font-semibold text-slate-800">“{template.name}”</span> 吗？
            删除后不可恢复。
          </>
        )}
        confirmLabel="确认删除"
        busyLabel="删除中"
        busy={deleting}
        tone="danger"
        onConfirm={remove}
        onCancel={() => {
          if (!deleting) setConfirmDelete(false)
        }}
      />
    </>
  )
}

function DictionaryEditor() {
  const { showError, showSuccess } = useToast()
  const [text, setText] = useState('')
  const [savedText, setSavedText] = useState('')
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  const [confirmDiscard, setConfirmDiscard] = useState(false)
  const [confirmClear, setConfirmClear] = useState(false)

  const parsedWords = useMemo(() => parseDictionaryWords(text), [text])
  const savedWords = useMemo(() => parseDictionaryWords(savedText), [savedText])
  const dirty = JSON.stringify(parsedWords) !== JSON.stringify(savedWords)
  const { dialog: unsavedNavigationDialog } = useMobileUnsavedNavigationGuard(dirty)

  const load = useCallback(async () => {
    setLoading(true)
    setError('')
    try {
      const words = await listForbiddenWordDictionary()
      const next = words.join('\n')
      setText(next)
      setSavedText(next)
    } catch (loadError) {
      setError(errorText(loadError, '加载违禁词库失败，请稍后重试。'))
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    void load()
  }, [load])

  const save = async () => {
    setSaving(true)
    try {
      const words = await replaceForbiddenWordDictionary(parsedWords)
      const next = words.join('\n')
      setText(next)
      setSavedText(next)
      setConfirmClear(false)
      showSuccess('违禁词库已保存')
    } catch (saveError) {
      showError(errorText(saveError, '保存违禁词库失败，请稍后重试。'))
    } finally {
      setSaving(false)
    }
  }

  if (loading) return <PageLoading label="正在加载违禁词库" />
  if (error) {
    return (
      <PageError
        title="暂时无法加载违禁词库"
        message={error}
        action={<RetryButton onClick={() => void load()} />}
      />
    )
  }

  return (
    <>
      <EditorPage
        eyebrow="AI 模板"
        title="编辑违禁词库"
        description="一行一个词，保存时会清理前导符号、空行和重复项。"
        status={dirty ? '未保存' : `${savedWords.length} 条`}
      >
        <Field label="违禁词" detail={`${parsedWords.length} 条`}>
          <textarea
            value={text}
            onChange={(event) => setText(event.target.value)}
            placeholder={'每行一个违禁词，例如：\n稳赚不赔\n100%\n绝对'}
            className="min-h-[420px] w-full resize-y rounded-2xl border border-slate-300 bg-white p-4 text-base leading-7 text-slate-900 outline-none transition placeholder:text-slate-400 focus:border-violet-500 focus:ring-4 focus:ring-violet-500/10"
          />
        </Field>
        {parsedWords.length === 0 && savedWords.length === 0 && (
          <div className="mt-4 rounded-2xl border border-dashed border-slate-300 px-4 py-5 text-center">
            <p className="text-sm font-semibold text-slate-700">当前词库为空</p>
            <p className="mt-1 text-xs leading-5 text-slate-500">
              添加词语后保存，即可在违禁词检测中使用。
            </p>
          </div>
        )}

        <StickyActions>
          {dirty && (
            <button
              type="button"
              onClick={() => setConfirmDiscard(true)}
              className="flex min-h-12 items-center justify-center gap-2 rounded-2xl border border-slate-300 bg-white px-4 text-sm font-semibold text-slate-600"
            >
              <RotateCcw size={17} aria-hidden="true" />
              放弃修改
            </button>
          )}
          <button
            type="button"
            onClick={() => {
              if (parsedWords.length === 0 && savedWords.length > 0) {
                setConfirmClear(true)
              } else {
                void save()
              }
            }}
            disabled={!dirty || saving}
            className="flex min-h-12 flex-1 items-center justify-center gap-2 rounded-2xl bg-violet-600 px-5 text-sm font-semibold text-white shadow-lg shadow-violet-200 disabled:cursor-not-allowed disabled:bg-slate-300 disabled:shadow-none"
          >
            {saving
              ? <Loader2 size={18} className="animate-spin" aria-hidden="true" />
              : <Save size={18} aria-hidden="true" />}
            {saving ? '保存中' : '保存词库'}
          </button>
        </StickyActions>
      </EditorPage>

      {unsavedNavigationDialog}
      <ConfirmDialogB
        open={confirmDiscard}
        title="放弃未保存的修改？"
        description="词库会恢复到上次保存的内容。"
        cancelLabel="继续编辑"
        confirmLabel="放弃修改"
        tone="danger"
        onConfirm={() => {
          setText(savedText)
          setConfirmDiscard(false)
        }}
        onCancel={() => setConfirmDiscard(false)}
      />
      <ConfirmDialogB
        open={confirmClear}
        title="清空违禁词库？"
        description="保存空内容会删除词库中的全部词语，这个操作不可撤销。"
        cancelLabel="继续编辑"
        confirmLabel="清空并保存"
        busyLabel="保存中"
        busy={saving}
        tone="danger"
        onConfirm={save}
        onCancel={() => {
          if (!saving) setConfirmClear(false)
        }}
      />
    </>
  )
}

function BenchmarkEditor({
  templateId,
  returnTo,
}: {
  templateId: string
  returnTo: string
}) {
  const navigate = useNavigate()
  const { showError, showSuccess } = useToast()
  const userId = useMemo(() => getApiUserId() || 'anonymous', [])
  const [libraries, setLibraries] = useState<BenchmarkLibrary[]>([])
  const [library, setLibrary] = useState<BenchmarkLibrary | null>(null)
  const [original, setOriginal] = useState<BenchmarkLibrary | null>(null)
  const [draft, setDraft] = useState(false)
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  const [deleting, setDeleting] = useState(false)
  const [fetching, setFetching] = useState(false)
  const [fetchTaskId, setFetchTaskId] = useState('')
  const [fetchMessage, setFetchMessage] = useState('正在准备解析主页...')
  const [fetchProgress, setFetchProgress] = useState<number | null>(null)
  const [fetchProgressVisible, setFetchProgressVisible] = useState(false)
  const [error, setError] = useState('')
  const [confirmDiscard, setConfirmDiscard] = useState(false)
  const [confirmDelete, setConfirmDelete] = useState(false)

  const serialize = useCallback((value: BenchmarkLibrary) => JSON.stringify({
    name: value.name.trim(),
    platform: value.platform.trim(),
    sourceCreatorUrl: value.sourceCreatorUrl.trim(),
    titles: value.titles.map(normalizeBenchmarkTitle).filter(Boolean),
  }), [])
  const dirty = Boolean(
    library
    && original
    && serialize(library) !== serialize(original),
  )
  const {
    dialog: unsavedNavigationDialog,
    navigateWithoutBlocking,
  } = useMobileUnsavedNavigationGuard(dirty)

  const load = useCallback(async () => {
    setLoading(true)
    setError('')
    try {
      const items = (await listBenchmarkLibraries()).map((item) => ({
        ...item,
        titles: item.titles.map(normalizeBenchmarkTitle).filter(Boolean),
      }))
      setLibraries(items)

      if (templateId === 'new') {
        const next: BenchmarkLibrary = {
          id: `bench_${Date.now()}_${Math.random().toString(36).slice(2, 6)}`,
          name: '新选题库',
          platform: items[0]?.platform || '抖音',
          sourceCreatorUrl: '',
          titles: [],
          updatedAt: new Date().toISOString(),
        }
        setLibrary(next)
        setOriginal(next)
        setDraft(true)
        return
      }

      if (templateId && !items.some((item) => item.id === templateId)) {
        throw new Error('该选题对标库不存在或已被删除。')
      }
      const selected = items.find((item) => item.id === templateId) ?? items[0] ?? null
      setLibrary(selected)
      setOriginal(selected)
      setDraft(false)
    } catch (loadError) {
      setError(errorText(loadError, '加载选题对标库失败，请稍后重试。'))
      setLibrary(null)
      setOriginal(null)
    } finally {
      setLoading(false)
    }
  }, [templateId])

  useEffect(() => {
    void load()
  }, [load])

  useEffect(() => {
    if (!library || fetchTaskId) return
    const recovery = readRecoveryContext(userId, 'benchmark_template')
    const currentDraftId = draft ? 'new' : library.id
    if (
      recovery?.phase !== 'processing'
      || !recovery.task_id
      || recovery.draft_id !== currentDraftId
    ) return
    setFetching(true)
    setFetchMessage('正在恢复主页解析任务...')
    setFetchProgress(null)
    setFetchProgressVisible(false)
    setFetchTaskId(recovery.task_id)
  }, [draft, fetchTaskId, library, userId])

  const navigateTo = (id: string) => {
    navigate(buildMobileTemplateEditorPath('benchmark', id, returnTo), { replace: true })
  }

  const requestSelect = (id: string) => {
    if (id === library?.id && !draft) return
    navigateTo(id)
  }

  const requestCreate = () => {
    navigateTo('new')
  }

  const fetchSource = async () => {
    if (!library) return
    const sourceText = library.sourceCreatorUrl.trim()
    if (!sourceText) {
      showError('请先粘贴抖音主页链接或作品分享内容。')
      return
    }
    if (
      !/https?:\/\//i.test(sourceText)
      && !/MS4wLjABAAAA[A-Za-z0-9_-]+/.test(sourceText)
    ) {
      showError('分享内容里没有找到链接，请从抖音重新复制完整分享口令。')
      return
    }

    setFetching(true)
    setFetchMessage('正在提交主页解析任务...')
    setFetchProgress(null)
    setFetchProgressVisible(false)
    try {
      const response = await fetchBenchmarkVideos({
        url: sourceText,
        max_pages: 5,
      })
      writeRecoveryContext({
        version: MOBILE_RECOVERY_CONTEXT_VERSION,
        user_id: userId,
        feature: 'benchmark_template',
        phase: 'processing',
        task_id: response.task_id,
        draft_id: draft ? 'new' : library.id,
        updated_at: new Date().toISOString(),
      })
      setFetchTaskId(response.task_id)
    } catch (fetchError) {
      setFetching(false)
      showError(errorText(fetchError, '获取目标主页数据失败，请稍后重试。'))
    }
  }

  useTaskPolling<BenchmarkVideosResponse>({
    taskId: fetchTaskId,
    intervalMs: 2000,
    onTask: (task) => {
      setFetchMessage(task.message || '正在解析主页并提取选题...')
      setFetchProgress(typeof task.progress === 'number' ? task.progress : null)
      setFetchProgressVisible(Boolean(task.progress_visible))
      if (task.status === 'pending' || task.status === 'running') return

      clearRecoveryFeature(userId, 'benchmark_template')
      setFetchTaskId('')
      setFetching(false)
      if (task.status === 'completed' && task.result?.success) {
        const titles = task.result.videos
          .map((video) => normalizeBenchmarkTitle(video.desc))
          .filter(Boolean)
        setLibrary((current) => current ? { ...current, titles } : current)
        showSuccess(`成功解析 ${titles.length} 条选题，请确认后保存`)
      } else {
        showError(task.result?.error || task.error || '获取目标主页数据失败。')
      }
    },
    onNoticeablePollError: (pollError) => {
      showError(`主页解析任务状态查询失败，正在重试${formatTaskPollErrorDetail(pollError)}`)
    },
  })

  const save = async () => {
    if (!library) return
    if (!library.name.trim()) {
      showError('请填写选题库名称。')
      return
    }
    const payload: BenchmarkLibrary = {
      ...library,
      name: library.name.trim(),
      platform: library.platform.trim(),
      sourceCreatorUrl: library.sourceCreatorUrl.trim(),
      titles: library.titles.map(normalizeBenchmarkTitle).filter(Boolean),
      updatedAt: new Date().toISOString(),
    }

    setSaving(true)
    try {
      const response = await saveBenchmarkLibrary(payload)
      const saved = response.library ?? payload
      setLibrary(saved)
      setOriginal(saved)
      setDraft(false)
      setLibraries((current) => {
        const existing = current.some((item) => item.id === saved.id)
        return existing
          ? current.map((item) => item.id === saved.id ? saved : item)
          : [saved, ...current]
      })
      showSuccess('选题对标库已保存')
      navigateWithoutBlocking(() => {
        navigate(
          buildMobileTemplateEditorPath('benchmark', saved.id, returnTo),
          { replace: true },
        )
      })
    } catch (saveError) {
      showError(errorText(saveError, '保存选题对标库失败，请稍后重试。'))
    } finally {
      setSaving(false)
    }
  }

  const remove = async () => {
    if (!library || draft) return
    setDeleting(true)
    try {
      await deleteBenchmarkLibrary(library.id)
      showSuccess('选题对标库已删除')
      setConfirmDelete(false)
      navigateWithoutBlocking(() => {
        navigate(
          buildMobileTemplateEditorPath('benchmark', undefined, returnTo),
          { replace: true },
        )
      })
    } catch (deleteError) {
      showError(errorText(deleteError, '删除选题对标库失败，请稍后重试。'))
    } finally {
      setDeleting(false)
    }
  }

  if (loading) return <PageLoading label="正在加载选题对标库" />
  if (error) {
    return (
      <PageError
        title="暂时无法加载选题对标库"
        message={error}
        action={<RetryButton onClick={() => void load()} />}
      />
    )
  }
  if (!library) {
    return (
      <PageEmpty
        title="还没有选题对标库"
        message="手机可以输入主页链接智能解析，也可以手动维护单个选题库。"
        action={(
          <button
            type="button"
            onClick={requestCreate}
            className="mt-5 inline-flex min-h-11 items-center gap-2 rounded-xl bg-violet-600 px-4 text-sm font-semibold text-white"
          >
            <Plus size={18} aria-hidden="true" />
            新建选题库
          </button>
        )}
      />
    )
  }

  const normalizedTitleCount = library.titles
    .map(normalizeBenchmarkTitle)
    .filter(Boolean)
    .length

  return (
    <>
      <EditorPage
        eyebrow="AI 模板"
        title={draft ? '新建选题对标库' : '编辑选题对标库'}
        description="粘贴抖音主页链接或作品分享口令，识别作者并解析选题。"
        status={dirty ? '未保存' : draft ? '新草稿' : `${normalizedTitleCount} 条`}
      >
        <TemplatePicker
          label="当前选题库"
          items={libraries.map((item) => ({ id: item.id, label: item.name }))}
          activeItem={draft ? '' : library.id}
          onSelect={requestSelect}
          onCreate={requestCreate}
        />

        <div className="mt-6 space-y-5">
          <Field label="选题库名称">
            <input
              value={library.name}
              onChange={(event) => setLibrary({ ...library, name: event.target.value })}
              className="h-12 w-full rounded-xl border border-slate-300 bg-white px-4 text-base font-semibold text-slate-900 outline-none focus:border-violet-500 focus:ring-4 focus:ring-violet-500/10"
            />
          </Field>
          <Field label="内容平台">
            <input
              value={library.platform}
              onChange={(event) => setLibrary({ ...library, platform: event.target.value })}
              placeholder="例如：抖音"
              className="h-12 w-full rounded-xl border border-slate-300 bg-white px-4 text-base text-slate-900 outline-none focus:border-violet-500 focus:ring-4 focus:ring-violet-500/10"
            />
          </Field>
          <Field label="抖音主页或作品分享" optional>
            <div className="space-y-3">
              <input
                type="text"
                inputMode="url"
                value={library.sourceCreatorUrl}
                onChange={(event) => setLibrary({
                  ...library,
                  sourceCreatorUrl: event.target.value,
                })}
                placeholder="粘贴主页链接或带链接的作品分享口令"
                className="h-12 w-full rounded-xl border border-slate-300 bg-white px-4 text-base text-slate-900 outline-none placeholder:text-slate-400 focus:border-violet-500 focus:ring-4 focus:ring-violet-500/10"
              />
              <button
                type="button"
                onClick={() => void fetchSource()}
                disabled={!library.sourceCreatorUrl.trim() || fetching || Boolean(fetchTaskId)}
                className="flex min-h-11 w-full items-center justify-center gap-2 rounded-xl border border-violet-200 bg-violet-50 px-4 text-sm font-semibold text-violet-700 disabled:border-slate-200 disabled:bg-slate-100 disabled:text-slate-400"
              >
                {fetching || fetchTaskId
                  ? <Loader2 size={17} className="animate-spin" aria-hidden="true" />
                  : <RefreshCw size={17} aria-hidden="true" />}
                {fetching || fetchTaskId ? '正在识别并解析' : '智能识别并解析'}
              </button>
              <p className="text-xs leading-5 text-slate-500">
                作品链接会先识别作者，再获取该作者的公开选题；确认无误后保存。
              </p>
            </div>
          </Field>
          <Field label="选题标题" detail={`${normalizedTitleCount} 条`}>
            <textarea
              value={library.titles.join('\n')}
              onChange={(event) => setLibrary({
                ...library,
                titles: event.target.value.split(/\r?\n/),
              })}
              placeholder={'一行一个标题\n手机适合少量校对'}
              className="min-h-[300px] w-full resize-y rounded-2xl border border-slate-300 bg-white p-4 text-base leading-7 text-slate-900 outline-none placeholder:text-slate-400 focus:border-violet-500 focus:ring-4 focus:ring-violet-500/10"
            />
          </Field>
          <DesktopHandoff>
            手机支持主页链接和作品分享口令；批量导入与复杂去重请使用电脑端。
          </DesktopHandoff>
        </div>

        <StickyActions>
          {dirty && (
            <button
              type="button"
              onClick={() => {
                if (draft) {
                  navigate(
                    buildMobileTemplateEditorPath('benchmark', undefined, returnTo),
                    { replace: true },
                  )
                } else {
                  setConfirmDiscard(true)
                }
              }}
              className="flex min-h-12 items-center justify-center gap-2 rounded-2xl border border-slate-300 bg-white px-4 text-sm font-semibold text-slate-600"
            >
              <RotateCcw size={17} aria-hidden="true" />
              放弃修改
            </button>
          )}
          <button
            type="button"
            onClick={() => void save()}
            disabled={!dirty || saving}
            className="flex min-h-12 flex-1 items-center justify-center gap-2 rounded-2xl bg-violet-600 px-5 text-sm font-semibold text-white shadow-lg shadow-violet-200 disabled:bg-slate-300 disabled:shadow-none"
          >
            {saving
              ? <Loader2 size={18} className="animate-spin" aria-hidden="true" />
              : <Save size={18} aria-hidden="true" />}
            {saving ? '保存中' : '保存选题库'}
          </button>
        </StickyActions>

        {!draft && (
          <DangerButton onClick={() => setConfirmDelete(true)}>
            删除选题库
          </DangerButton>
        )}
      </EditorPage>

      {(fetching || Boolean(fetchTaskId)) && (
        <BusyOverlay
          variant="bar"
          title="正在识别作者并解析选题"
          detail="正在识别抖音账号并获取公开作品，请稍候。"
          message={fetchMessage}
          nextMessage="解析完成后请检查标题并保存"
          progress={fetchProgress}
          progressVisible={fetchProgressVisible}
        />
      )}
      {unsavedNavigationDialog}
      <ConfirmDialogB
        open={confirmDiscard}
        title="放弃未保存的修改？"
        description="内容会恢复到上次保存的版本。"
        cancelLabel="继续编辑"
        confirmLabel="放弃修改"
        tone="danger"
        onConfirm={() => {
          if (original) setLibrary(original)
          setConfirmDiscard(false)
        }}
        onCancel={() => setConfirmDiscard(false)}
      />
      <ConfirmDialogB
        open={confirmDelete}
        title="删除选题对标库"
        description={(
          <>
            确定删除 <span className="font-semibold text-slate-800">“{library.name}”</span> 吗？
            库内标题会一并删除。
          </>
        )}
        confirmLabel="确认删除"
        busyLabel="删除中"
        busy={deleting}
        tone="danger"
        onConfirm={remove}
        onCancel={() => {
          if (!deleting) setConfirmDelete(false)
        }}
      />
    </>
  )
}

function StyleTemplateEditor({
  templateId,
  returnTo,
}: {
  templateId: string
  returnTo: string
}) {
  const navigate = useNavigate()
  const { showError, showSuccess } = useToast()
  const userId = useMemo(() => getApiUserId() || 'anonymous', [])
  const [templates, setTemplates] = useState<StyleTemplate[]>([])
  const [template, setTemplate] = useState<StyleTemplate | null>(null)
  const [original, setOriginal] = useState<StyleTemplate | null>(null)
  const [draft, setDraft] = useState(false)
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  const [deleting, setDeleting] = useState(false)
  const [analyzing, setAnalyzing] = useState(false)
  const [analysisTaskId, setAnalysisTaskId] = useState('')
  const [analysisMessage, setAnalysisMessage] = useState('正在准备解析视频...')
  const [analysisProgress, setAnalysisProgress] = useState<number | null>(null)
  const [analysisProgressVisible, setAnalysisProgressVisible] = useState(false)
  const [error, setError] = useState('')
  const [confirmDiscard, setConfirmDiscard] = useState(false)
  const [confirmDelete, setConfirmDelete] = useState(false)

  const serialize = useCallback((value: StyleTemplate) => JSON.stringify({
    name: value.name.trim(),
    sourceLink: value.sourceLink.trim(),
    prompt: value.prompt.trim(),
    notes: value.notes.trim(),
    sourceText: value.sourceText.trim(),
    platform: value.platform.trim(),
  }), [])
  const dirty = Boolean(
    template
    && original
    && serialize(template) !== serialize(original),
  )
  const {
    dialog: unsavedNavigationDialog,
    navigateWithoutBlocking,
  } = useMobileUnsavedNavigationGuard(dirty)

  const load = useCallback(async () => {
    setLoading(true)
    setError('')
    try {
      const items = await listStyleTemplates()
      setTemplates(items)

      if (templateId === 'new') {
        const next: StyleTemplate = {
          id: `style_${Date.now()}_${Math.random().toString(36).slice(2, 6)}`,
          name: '新风格模板',
          sourceLink: '',
          prompt: '',
          notes: '',
          sourceText: '',
          platform: '',
          updatedAt: new Date().toISOString(),
        }
        setTemplate(next)
        setOriginal(next)
        setDraft(true)
        return
      }

      if (templateId && !items.some((item) => item.id === templateId)) {
        throw new Error('该文案风格模板不存在或已被删除。')
      }
      const selected = items.find((item) => item.id === templateId) ?? items[0] ?? null
      setTemplate(selected)
      setOriginal(selected)
      setDraft(false)
    } catch (loadError) {
      setError(errorText(loadError, '加载文案风格模板失败，请稍后重试。'))
      setTemplate(null)
      setOriginal(null)
    } finally {
      setLoading(false)
    }
  }, [templateId])

  useEffect(() => {
    void load()
  }, [load])

  useEffect(() => {
    if (!template || analysisTaskId) return
    const recovery = readRecoveryContext(userId, 'style_template')
    const currentDraftId = draft ? 'new' : template.id
    if (
      recovery?.phase !== 'processing'
      || !recovery.task_id
      || recovery.draft_id !== currentDraftId
    ) return
    setAnalyzing(true)
    setAnalysisMessage('正在恢复风格解析任务...')
    setAnalysisProgress(null)
    setAnalysisProgressVisible(false)
    setAnalysisTaskId(recovery.task_id)
  }, [analysisTaskId, draft, template, userId])

  const navigateTo = (id: string) => {
    navigate(buildMobileTemplateEditorPath('style', id, returnTo), { replace: true })
  }

  const requestSelect = (id: string) => {
    if (id === template?.id && !draft) return
    navigateTo(id)
  }

  const requestCreate = () => {
    navigateTo('new')
  }

  const analyzeSource = async () => {
    if (!template) return
    if (!template.sourceLink.trim()) {
      showError('请先输入爆款视频链接。')
      return
    }

    setAnalyzing(true)
    setAnalysisMessage('正在提交风格解析任务...')
    setAnalysisProgress(null)
    setAnalysisProgressVisible(false)
    try {
      const response = await analyzeStyleTemplate(template.sourceLink.trim())
      writeRecoveryContext({
        version: MOBILE_RECOVERY_CONTEXT_VERSION,
        user_id: userId,
        feature: 'style_template',
        phase: 'processing',
        task_id: response.task_id,
        draft_id: draft ? 'new' : template.id,
        updated_at: new Date().toISOString(),
      })
      setAnalysisTaskId(response.task_id)
    } catch (analysisError) {
      setAnalyzing(false)
      showError(errorText(analysisError, '解析文案风格失败，请稍后重试。'))
    }
  }

  useTaskPolling<{
    success?: boolean
    prompt: string
    sourceText: string
    platform: string
    model: string
  }>({
    taskId: analysisTaskId,
    intervalMs: 2000,
    onTask: (task) => {
      setAnalysisMessage(task.message || '正在提取原文并分析文案风格...')
      setAnalysisProgress(typeof task.progress === 'number' ? task.progress : null)
      setAnalysisProgressVisible(Boolean(task.progress_visible))
      if (task.status === 'pending' || task.status === 'running') return

      clearRecoveryFeature(userId, 'style_template')
      setAnalysisTaskId('')
      setAnalyzing(false)
      if (
        task.status === 'completed'
        && task.result
        && task.result.success !== false
      ) {
        setTemplate((current) => current ? {
          ...current,
          prompt: task.result?.prompt || '',
          sourceText: task.result?.sourceText || '',
          platform: task.result?.platform || '',
        } : current)
        showSuccess('风格解析完成，请确认后保存')
      } else {
        showError(task.error || '解析文案风格失败。')
      }
    },
    onNoticeablePollError: (pollError) => {
      showError(`风格解析任务状态查询失败，正在重试${formatTaskPollErrorDetail(pollError)}`)
    },
  })

  const save = async () => {
    if (!template) return
    if (!template.name.trim()) {
      showError('请填写风格模板名称。')
      return
    }
    const payload: StyleTemplate = {
      ...template,
      name: template.name.trim(),
      sourceLink: template.sourceLink.trim(),
      prompt: template.prompt.trim(),
      notes: template.notes.trim(),
      updatedAt: new Date().toISOString(),
    }

    setSaving(true)
    try {
      const response = await saveStyleTemplate(payload)
      const saved = response.template ?? payload
      setTemplate(saved)
      setOriginal(saved)
      setDraft(false)
      setTemplates((current) => {
        const existing = current.some((item) => item.id === saved.id)
        return existing
          ? current.map((item) => item.id === saved.id ? saved : item)
          : [saved, ...current]
      })
      showSuccess('文案风格模板已保存')
      navigateWithoutBlocking(() => {
        navigate(
          buildMobileTemplateEditorPath('style', saved.id, returnTo),
          { replace: true },
        )
      })
    } catch (saveError) {
      showError(errorText(saveError, '保存文案风格模板失败，请稍后重试。'))
    } finally {
      setSaving(false)
    }
  }

  const remove = async () => {
    if (!template || draft) return
    setDeleting(true)
    try {
      await deleteStyleTemplate(template.id)
      showSuccess('文案风格模板已删除')
      setConfirmDelete(false)
      navigateWithoutBlocking(() => {
        navigate(
          buildMobileTemplateEditorPath('style', undefined, returnTo),
          { replace: true },
        )
      })
    } catch (deleteError) {
      showError(errorText(deleteError, '删除文案风格模板失败，请稍后重试。'))
    } finally {
      setDeleting(false)
    }
  }

  if (loading) return <PageLoading label="正在加载文案风格模板" />
  if (error) {
    return (
      <PageError
        title="暂时无法加载文案风格模板"
        message={error}
        action={<RetryButton onClick={() => void load()} />}
      />
    )
  }
  if (!template) {
    return (
      <PageEmpty
        title="还没有文案风格模板"
        message="手机可以粘贴视频链接智能解析，也可以手动维护风格提示词。"
        action={(
          <button
            type="button"
            onClick={requestCreate}
            className="mt-5 inline-flex min-h-11 items-center gap-2 rounded-xl bg-violet-600 px-4 text-sm font-semibold text-white"
          >
            <Plus size={18} aria-hidden="true" />
            新建风格模板
          </button>
        )}
      />
    )
  }

  return (
    <>
      <EditorPage
        eyebrow="AI 模板"
        title={draft ? '新建文案风格模板' : '编辑文案风格模板'}
        description="输入爆款视频链接，智能提取原文并生成可复用的风格提示词。"
        status={dirty ? '未保存' : draft ? '新草稿' : '已同步'}
      >
        <TemplatePicker
          label="当前风格模板"
          items={templates.map((item) => ({ id: item.id, label: item.name }))}
          activeItem={draft ? '' : template.id}
          onSelect={requestSelect}
          onCreate={requestCreate}
        />

        <div className="mt-6 space-y-5">
          <Field label="模板名称">
            <input
              value={template.name}
              onChange={(event) => setTemplate({ ...template, name: event.target.value })}
              className="h-12 w-full rounded-xl border border-slate-300 bg-white px-4 text-base font-semibold text-slate-900 outline-none focus:border-violet-500 focus:ring-4 focus:ring-violet-500/10"
            />
          </Field>
          <Field label="来源视频链接" optional>
            <div className="space-y-3">
              <input
                type="url"
                value={template.sourceLink}
                onChange={(event) => setTemplate({ ...template, sourceLink: event.target.value })}
                placeholder="粘贴抖音、快手或小红书视频链接"
                className="h-12 w-full rounded-xl border border-slate-300 bg-white px-4 text-base text-slate-900 outline-none placeholder:text-slate-400 focus:border-violet-500 focus:ring-4 focus:ring-violet-500/10"
              />
              <button
                type="button"
                onClick={() => void analyzeSource()}
                disabled={!template.sourceLink.trim() || analyzing || Boolean(analysisTaskId)}
                className="flex min-h-11 w-full items-center justify-center gap-2 rounded-xl border border-violet-200 bg-violet-50 px-4 text-sm font-semibold text-violet-700 disabled:border-slate-200 disabled:bg-slate-100 disabled:text-slate-400"
              >
                {analyzing || analysisTaskId
                  ? <Loader2 size={17} className="animate-spin" aria-hidden="true" />
                  : <RefreshCw size={17} aria-hidden="true" />}
                {analyzing || analysisTaskId ? '正在智能解析' : '智能解析文案风格'}
              </button>
              <p className="text-xs leading-5 text-slate-500">
                解析结果会回填原文、平台和风格提示词，确认内容无误后再保存。
              </p>
            </div>
          </Field>
          <Field label="风格提示词" detail={`${template.prompt.length} 字`}>
            <textarea
              value={template.prompt}
              onChange={(event) => setTemplate({ ...template, prompt: event.target.value })}
              placeholder="描述文案节奏、语气、结构和表达风格"
              className="min-h-[300px] w-full resize-y rounded-2xl border border-slate-300 bg-white p-4 text-base leading-7 text-slate-900 outline-none placeholder:text-slate-400 focus:border-violet-500 focus:ring-4 focus:ring-violet-500/10"
            />
          </Field>
          <Field label="备注" optional>
            <textarea
              value={template.notes}
              onChange={(event) => setTemplate({ ...template, notes: event.target.value })}
              placeholder="记录适用场景或使用提醒"
              className="min-h-28 w-full resize-y rounded-2xl border border-slate-300 bg-white p-4 text-base leading-7 text-slate-900 outline-none placeholder:text-slate-400 focus:border-violet-500 focus:ring-4 focus:ring-violet-500/10"
            />
          </Field>
          {(template.platform || template.sourceText) && (
            <section className="border-t border-slate-200 pt-5">
              <h3 className="text-sm font-semibold text-slate-900">解析来源（只读）</h3>
              {template.platform && (
                <p className="mt-2 text-sm text-slate-500">平台：{template.platform}</p>
              )}
              {template.sourceText && (
                <p className="mt-3 whitespace-pre-wrap text-sm leading-6 text-slate-600">
                  {template.sourceText}
                </p>
              )}
            </section>
          )}
          <DesktopHandoff>
            手机支持单条视频智能解析；批量整理和复杂模板维护请使用电脑端。
          </DesktopHandoff>
        </div>

        <StickyActions>
          {dirty && (
            <button
              type="button"
              onClick={() => {
                if (draft) {
                  navigate(
                    buildMobileTemplateEditorPath('style', undefined, returnTo),
                    { replace: true },
                  )
                } else {
                  setConfirmDiscard(true)
                }
              }}
              className="flex min-h-12 items-center justify-center gap-2 rounded-2xl border border-slate-300 bg-white px-4 text-sm font-semibold text-slate-600"
            >
              <RotateCcw size={17} aria-hidden="true" />
              放弃修改
            </button>
          )}
          <button
            type="button"
            onClick={() => void save()}
            disabled={!dirty || saving}
            className="flex min-h-12 flex-1 items-center justify-center gap-2 rounded-2xl bg-violet-600 px-5 text-sm font-semibold text-white shadow-lg shadow-violet-200 disabled:bg-slate-300 disabled:shadow-none"
          >
            {saving
              ? <Loader2 size={18} className="animate-spin" aria-hidden="true" />
              : <Save size={18} aria-hidden="true" />}
            {saving ? '保存中' : '保存风格模板'}
          </button>
        </StickyActions>

        {!draft && (
          <DangerButton onClick={() => setConfirmDelete(true)}>
            删除风格模板
          </DangerButton>
        )}
      </EditorPage>

      {(analyzing || Boolean(analysisTaskId)) && (
        <BusyOverlay
          variant="bar"
          title="正在解析文案风格"
          detail="正在提取视频原文并分析表达结构，请稍候。"
          message={analysisMessage}
          nextMessage="解析完成后请检查提示词并保存"
          progress={analysisProgress}
          progressVisible={analysisProgressVisible}
        />
      )}
      {unsavedNavigationDialog}
      <ConfirmDialogB
        open={confirmDiscard}
        title="放弃未保存的修改？"
        description="内容会恢复到上次保存的版本。"
        cancelLabel="继续编辑"
        confirmLabel="放弃修改"
        tone="danger"
        onConfirm={() => {
          if (original) setTemplate(original)
          setConfirmDiscard(false)
        }}
        onCancel={() => setConfirmDiscard(false)}
      />
      <ConfirmDialogB
        open={confirmDelete}
        title="删除文案风格模板"
        description={(
          <>
            确定删除 <span className="font-semibold text-slate-800">“{template.name}”</span> 吗？
            删除后不可恢复。
          </>
        )}
        confirmLabel="确认删除"
        busyLabel="删除中"
        busy={deleting}
        tone="danger"
        onConfirm={remove}
        onCancel={() => {
          if (!deleting) setConfirmDelete(false)
        }}
      />
    </>
  )
}

function EditorPage({
  eyebrow,
  title,
  description,
  status,
  compact = false,
  children,
}: {
  eyebrow: string
  title: string
  description: string
  status: string
  compact?: boolean
  children: ReactNode
}) {
  if (compact) {
    return (
      <div className="flex min-h-[calc(100dvh-76px)] flex-col px-5 pb-[max(28px,env(safe-area-inset-bottom))] pt-[23px]">
        <ModalPortal>
          <div className="pointer-events-none fixed inset-x-0 top-[max(28px,calc(env(safe-area-inset-top)+8px))] z-20 mx-auto h-14 w-full max-w-[1023px]">
            <h1 className="pointer-events-none absolute inset-x-16 inset-y-0 flex items-center justify-center bg-white text-center text-[17px] font-semibold text-slate-950">
              {title}
            </h1>
            <span className={`absolute inset-y-0 right-4 flex items-center bg-white text-[14px] font-medium ${
              status === '未保存' || status === '新草稿'
                ? 'text-amber-500'
                : 'text-emerald-600'
            }`}>
              {status}
            </span>
          </div>
        </ModalPortal>
        {children}
      </div>
    )
  }

  return (
    <div className="px-4 pb-6 pt-5 min-[640px]:px-6">
      <div className="flex items-start justify-between gap-4">
        <div className="min-w-0">
          <p className="text-[11px] font-semibold uppercase tracking-[0.16em] text-violet-600">
            {eyebrow}
          </p>
          <h2 className="mt-1 text-[23px] font-semibold tracking-tight text-slate-950">
            {title}
          </h2>
          <p className="mt-1 text-sm font-medium leading-6 text-slate-500">
            {description}
          </p>
        </div>
        <span className={`mt-1 shrink-0 rounded-full px-2.5 py-1 text-[11px] font-semibold ${
          status === '未保存' || status === '新草稿'
            ? 'bg-amber-50 text-amber-700'
            : 'bg-emerald-50 text-emerald-700'
        }`}>
          {status}
        </span>
      </div>
      {children}
    </div>
  )
}

function TemplatePicker({
  label,
  items,
  activeItem,
  onSelect,
  onCreate,
}: {
  label: string
  items: Array<{ id: string; label: string }>
  activeItem: string
  onSelect: (id: string) => void
  onCreate: () => void
}) {
  return (
    <section className="mt-6 border-y border-slate-200 py-4">
      <div className="flex items-center justify-between gap-3">
        <h3 className="text-xs font-semibold text-slate-500">{label}</h3>
        <button
          type="button"
          onClick={onCreate}
          className="flex min-h-11 items-center gap-1.5 rounded-xl px-3 text-xs font-semibold text-violet-700 transition active:bg-violet-50"
        >
          <Plus size={16} aria-hidden="true" />
          新建
        </button>
      </div>
      {items.length === 0 ? (
        <p className="mt-2 text-sm text-slate-400">还没有已保存的项目</p>
      ) : (
        <div className="-mx-4 mt-2 flex snap-x gap-2 overflow-x-auto px-4 pb-1">
          {items.map((item) => {
            const active = item.id === activeItem
            return (
              <button
                key={item.id}
                type="button"
                onClick={() => onSelect(item.id)}
                className={`min-h-11 max-w-[70vw] shrink-0 snap-start truncate rounded-xl border px-4 text-sm font-semibold transition ${
                  active
                    ? 'border-violet-300 bg-violet-50 text-violet-700'
                    : 'border-slate-200 bg-white text-slate-600 active:bg-slate-50'
                }`}
              >
                {item.label || '未命名'}
              </button>
            )
          })}
        </div>
      )}
    </section>
  )
}

function Field({
  label,
  detail,
  optional = false,
  children,
}: {
  label: string
  detail?: string
  optional?: boolean
  children: ReactNode
}) {
  return (
    <label className="block">
      <span className="mb-2 flex items-center justify-between gap-3">
        <span className="text-sm font-semibold text-slate-900">
          {label}
          {optional && <span className="ml-1 font-semibold text-slate-400">选填</span>}
        </span>
        {detail && (
          <span className="text-xs font-semibold tabular-nums text-slate-400">{detail}</span>
        )}
      </span>
      {children}
    </label>
  )
}

function InfoNote({
  children,
  compact = false,
}: {
  children: ReactNode
  compact?: boolean
}) {
  if (compact) {
    return (
      <div className="mt-2 flex min-h-[43px] items-center gap-2 rounded-lg bg-violet-50/80 px-3 text-[12px] font-medium text-slate-600">
        <Info size={16} className="shrink-0 text-violet-600" aria-hidden="true" />
        <span>{children}</span>
      </div>
    )
  }

  return (
    <div className="flex items-start gap-2 rounded-2xl bg-violet-50 px-4 py-3 text-sm font-medium leading-6 text-violet-800">
      <FileText size={17} className="mt-1 shrink-0" aria-hidden="true" />
      <span>{children}</span>
    </div>
  )
}

function DesktopHandoff({ children }: { children: ReactNode }) {
  return (
    <Link
      to="/download"
      className="flex min-h-14 items-center gap-3 rounded-2xl border border-slate-200 bg-white px-4 py-3 text-sm font-semibold leading-6 text-slate-600"
    >
      <MonitorUp size={19} className="shrink-0 text-violet-600" aria-hidden="true" />
      <span className="min-w-0 flex-1">{children}</span>
    </Link>
  )
}

function StickyActions({
  children,
  compact = false,
}: {
  children: ReactNode
  compact?: boolean
}) {
  if (compact) {
    return (
      <div className="mt-auto flex w-full gap-2 pt-6">
        {children}
      </div>
    )
  }

  return (
    <div className="sticky bottom-0 z-10 -mx-4 mt-8 flex gap-2 border-t border-slate-200 bg-[#f8fafc]/95 px-4 pb-[max(1rem,env(safe-area-inset-bottom))] pt-3 backdrop-blur-xl min-[640px]:-mx-6 min-[640px]:px-6">
      {children}
    </div>
  )
}

function DangerButton({
  onClick,
  children,
}: {
  onClick: () => void
  children: ReactNode
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      className="mx-auto mt-3 flex min-h-11 items-center justify-center gap-2 rounded-xl px-4 text-sm font-semibold text-rose-600"
    >
      <Trash2 size={17} aria-hidden="true" />
      {children}
    </button>
  )
}

function PageLoading({ label }: { label: string }) {
  return (
    <div
      role="status"
      className="flex min-h-[54dvh] flex-col items-center justify-center px-6 text-center"
    >
      <Loader2 size={28} className="animate-spin text-violet-600" aria-hidden="true" />
      <p className="mt-4 text-sm font-semibold text-slate-700">{label}...</p>
    </div>
  )
}

function PageError({
  title,
  message,
  action,
}: {
  title: string
  message: string
  action?: ReactNode
}) {
  return (
    <section
      role="alert"
      className="flex min-h-[54dvh] flex-col items-center justify-center px-6 text-center"
    >
      <span className="flex h-14 w-14 items-center justify-center rounded-2xl bg-rose-50 text-rose-600">
        <AlertCircle size={26} aria-hidden="true" />
      </span>
      <h2 className="mt-4 text-lg font-semibold text-slate-950">{title}</h2>
      <p className="mt-2 max-w-sm text-sm font-medium leading-6 text-slate-500">{message}</p>
      {action}
    </section>
  )
}

function PageEmpty({
  title,
  message,
  action,
}: {
  title: string
  message: string
  action?: ReactNode
}) {
  return (
    <section className="flex min-h-[54dvh] flex-col items-center justify-center px-6 text-center">
      <span className="flex h-14 w-14 items-center justify-center rounded-2xl bg-violet-50 text-violet-600">
        <BookOpenText size={26} aria-hidden="true" />
      </span>
      <h2 className="mt-4 text-lg font-semibold text-slate-950">{title}</h2>
      <p className="mt-2 max-w-sm text-sm font-medium leading-6 text-slate-500">{message}</p>
      {action}
    </section>
  )
}

function RetryButton({ onClick }: { onClick: () => void }) {
  return (
    <button
      type="button"
      onClick={onClick}
      className="mt-5 inline-flex min-h-11 items-center gap-2 rounded-xl border border-slate-300 bg-white px-4 text-sm font-semibold text-slate-700"
    >
      <RefreshCw size={17} aria-hidden="true" />
      重新加载
    </button>
  )
}
