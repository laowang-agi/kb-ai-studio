import { useState, useEffect, useMemo, useCallback } from 'react';
import { Loader2, Save, Trash2, Plus, Edit3, Zap } from 'lucide-react';
import { useToast } from '../../feedback/ToastContext';
import { useBackendHealth } from '../../backend/BackendHealthContext';
import ConfirmDialogB from '../../feedback/ConfirmDialogB';
import {
  listRewriteTemplateNames, getRewriteTemplate, saveRewriteTemplate, restoreRewriteSystemTemplate, deleteRewriteTemplate,
  listTitleTemplateNames, getTitleTemplate, saveTitleTemplate, restoreTitleSystemTemplate, deleteTitleTemplate,
  listForbiddenWordTemplateNames, getForbiddenWordTemplate, saveForbiddenWordTemplate,
  deleteForbiddenWordTemplate, restoreForbiddenWordSystemTemplate,
  listTopicTemplateNames, getTopicTemplate, saveTopicTemplate, deleteTopicTemplate,
} from '../../../api/settings';
import { REWRITE_SYSTEM_DEFAULT } from '../promptDefaults';

const REWRITE_DRAFT_PREFIX = '__draft_rewrite_template__';
const TITLE_DRAFT_PREFIX = '__draft_title_template__';
const TOPIC_COPY_DRAFT_PREFIX = '__draft_topic_copy_template__';
const FORBIDDEN_DRAFT_PREFIX = '__draft_forbidden_template__';
const REWRITE_DRAFT_LABEL = '新仿写模板';
const TITLE_DRAFT_LABEL = '新标题模板';
const TOPIC_COPY_DRAFT_LABEL = '新选题文案模板';
const FORBIDDEN_DRAFT_LABEL = '新违禁词模板';
const SYSTEM_TEMPLATE_NAME_REWRITE = '系统默认模板';
const SYSTEM_TEMPLATE_NAME_TITLE = '系统默认模板';
const SYSTEM_TEMPLATE_NAME_TOPIC_COPY = '选题文案模板';
const SYSTEM_TEMPLATE_NAME_FORBIDDEN = '系统默认模板';

type PromptType = 'rewrite' | 'title' | 'topicCopy' | 'forbidden';

type Draft = { key: string; name: string; content: string };
type Buffer = { name: string; content: string };

interface PromptTabBProps {
  type: PromptType;
  onDirtyChange?: (dirty: boolean) => void;
}

const TYPE_LABELS: Record<PromptType, string> = {
  rewrite: '仿写',
  title: '标题话题',
  topicCopy: '选题文案',
  forbidden: '违禁词检测',
};

const SYSTEM_DEFAULT_OF: Record<PromptType, string> = {
  rewrite: REWRITE_SYSTEM_DEFAULT,
  title: '',
  topicCopy: '',
  forbidden: '',
};

function serializePromptTemplate(template: Buffer): string {
  return JSON.stringify({
    name: template.name.trim(),
    content: template.content.trim(),
  });
}

function createDraftKey(prefix: string): string {
  return `${prefix}${Date.now()}_${Math.random().toString(36).slice(2, 6)}`;
}

export default function PromptTabB({ type, onDirtyChange }: PromptTabBProps) {
  const { showSuccess, showError } = useToast();
  const { backendReady } = useBackendHealth();
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [deleteTargetKey, setDeleteTargetKey] = useState('');
  const [deleting, setDeleting] = useState(false);

  // 服务器返回的已保存模板名列表
  const [names, setNames] = useState<string[]>([]);
  // name → 已保存时的序列化快照（用于 dirty 比对）
  const [savedMap, setSavedMap] = useState<Record<string, string>>({});
  // name → 当前编辑中的 buffer（编辑保存模板 A 后切到 B，A 的编辑保留在这里，与 frontend-a 一致）
  const [bufferMap, setBufferMap] = useState<Record<string, Buffer>>({});
  // 未保存的草稿（多个可共存）
  const [drafts, setDrafts] = useState<Draft[]>([]);
  // 当前选中的 key（已保存模板名 OR 草稿.key）
  const [selectedKey, setSelectedKey] = useState<string>('');

  const isTitleMode = type === 'title';
  const isSingleTemplateMode = type === 'title' || type === 'forbidden';
  const draftPrefix =
    type === 'title' ? TITLE_DRAFT_PREFIX :
    type === 'topicCopy' ? TOPIC_COPY_DRAFT_PREFIX :
    type === 'forbidden' ? FORBIDDEN_DRAFT_PREFIX :
    REWRITE_DRAFT_PREFIX;
  const draftLabel =
    type === 'title' ? TITLE_DRAFT_LABEL :
    type === 'topicCopy' ? TOPIC_COPY_DRAFT_LABEL :
    type === 'forbidden' ? FORBIDDEN_DRAFT_LABEL :
    REWRITE_DRAFT_LABEL;
  const systemTemplateName =
    type === 'title' ? SYSTEM_TEMPLATE_NAME_TITLE :
    type === 'topicCopy' ? SYSTEM_TEMPLATE_NAME_TOPIC_COPY :
    type === 'forbidden' ? SYSTEM_TEMPLATE_NAME_FORBIDDEN :
    SYSTEM_TEMPLATE_NAME_REWRITE;

  const isDraft = selectedKey.startsWith(draftPrefix);
  const currentDraft = isDraft ? drafts.find(d => d.key === selectedKey) : undefined;
  const currentBuffer = !isDraft && selectedKey ? bufferMap[selectedKey] : undefined;
  const isSystem = selectedKey === systemTemplateName;

  const name = currentDraft?.name ?? currentBuffer?.name ?? '';
  const content = currentDraft?.content ?? currentBuffer?.content ?? '';

  const dirtyMap = useMemo<Record<string, boolean>>(() => {
    const m: Record<string, boolean> = {};
    for (const n of names) {
      const buf = bufferMap[n];
      const snap = savedMap[n];
      if (!buf || !snap) m[n] = false;
      else m[n] = serializePromptTemplate(buf) !== snap;
    }
    for (const d of drafts) m[d.key] = true; // 草稿恒 dirty
    return m;
  }, [names, bufferMap, savedMap, drafts]);

  const dirty = backendReady === true && !!dirtyMap[selectedKey];
  const hasAnyDirty = useMemo(
    () => backendReady === true && Object.values(dirtyMap).some(Boolean),
    [backendReady, dirtyMap],
  );

  useEffect(() => { onDirtyChange?.(hasAnyDirty); }, [hasAnyDirty, onDirtyChange]);

  const loadList = useCallback(async () => {
    if (backendReady !== true) {
      setLoading(false);
      return;
    }
    setLoading(true);
    try {
      const list =
        type === 'rewrite' ? await listRewriteTemplateNames() :
        type === 'title' ? await listTitleTemplateNames() :
        type === 'forbidden' ? await listForbiddenWordTemplateNames() :
        await listTopicTemplateNames('copy');
      setNames(list);
      if (list.length > 0) {
        await selectSavedTemplate(list[0], { listOverride: list });
      } else if (type === 'forbidden') {
        await restoreForbiddenSystemTemplate();
      } else if (drafts[0]) {
        setSelectedKey(drafts[0].key);
      } else {
        setSelectedKey('');
      }
    } catch (error: any) {
      showError(`加载模板列表失败: ${error.message}`);
    } finally {
      setLoading(false);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [type, backendReady]);

  useEffect(() => {
    void loadList();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [type, backendReady]);

  // 选择已保存模板：若 buffer 已有则直接切（保留之前的编辑）；否则从 API 拉取
  const selectSavedTemplate = async (
    tmplName: string,
    options?: { listOverride?: string[] },
  ) => {
    if (!tmplName) return;
    const list = options?.listOverride ?? names;
    if (!list.includes(tmplName)) {
      // 列表中没这个名字（被外部刷新过），不再 fetch
      setSelectedKey(tmplName);
      return;
    }
    if (bufferMap[tmplName]) {
      setSelectedKey(tmplName);
      return;
    }
    try {
      const tmpl =
        type === 'rewrite' ? await getRewriteTemplate(tmplName) :
        type === 'title' ? await getTitleTemplate(tmplName) :
        type === 'forbidden' ? await getForbiddenWordTemplate(tmplName) :
        await getTopicTemplate(tmplName, 'copy');
      const buf: Buffer = { name: tmpl.name, content: tmpl.content || '' };
      setBufferMap(cur => ({ ...cur, [tmplName]: buf }));
      setSavedMap(cur => ({ ...cur, [tmplName]: serializePromptTemplate(buf) }));
      setSelectedKey(tmplName);
    } catch (error: any) {
      console.warn('Get template error:', error);
      const buf: Buffer = { name: tmplName, content: '' };
      setBufferMap(cur => ({ ...cur, [tmplName]: buf }));
      setSavedMap(cur => ({ ...cur, [tmplName]: serializePromptTemplate(buf) }));
      setSelectedKey(tmplName);
    }
  };

  const setNameValue = (value: string) => {
    if (currentDraft) {
      setDrafts(cur => cur.map(d => d.key === currentDraft.key ? { ...d, name: value } : d));
    } else if (selectedKey) {
      setBufferMap(cur => ({
        ...cur,
        [selectedKey]: { name: value, content: cur[selectedKey]?.content ?? '' },
      }));
    }
  };

  const setContentValue = (value: string) => {
    if (currentDraft) {
      setDrafts(cur => cur.map(d => d.key === currentDraft.key ? { ...d, content: value } : d));
    } else if (selectedKey) {
      setBufferMap(cur => ({
        ...cur,
        [selectedKey]: { name: cur[selectedKey]?.name ?? selectedKey, content: value },
      }));
    }
  };

  const handleSave = async () => {
    if (backendReady !== true) {
      showError('后端未启动，无法保存模板');
      return;
    }
    const activeName = name.trim();
    const activeContent = content.trim();
    if (!activeName) { showError('模板名称不能为空'); return; }
    if (!activeContent) { showError('模板内容不能为空'); return; }
    setSaving(true);
    try {
      const payload: Buffer = { name: activeName, content: activeContent };
      if (type === 'rewrite') await saveRewriteTemplate(payload);
      else if (type === 'title') await saveTitleTemplate(payload);
      else if (type === 'forbidden') await saveForbiddenWordTemplate(payload);
      else await saveTopicTemplate(payload, 'copy');

      // 刷新列表，保持当前编辑 buffer
      const next =
        type === 'rewrite' ? await listRewriteTemplateNames() :
        type === 'title' ? await listTitleTemplateNames() :
        type === 'forbidden' ? await listForbiddenWordTemplateNames() :
        await listTopicTemplateNames('copy');
      setNames(next);
      // 草稿转为已保存：从 drafts 移除；若是将已有保存模板另存为新名称，清理原名称的未保存编辑缓存
      if (currentDraft) {
        setDrafts(cur => cur.filter(d => d.key !== currentDraft.key));
      }
      setBufferMap(cur => {
        const nextBuf = { ...cur, [activeName]: payload };
        if (!currentDraft && selectedKey && selectedKey !== activeName) {
          delete nextBuf[selectedKey];
        }
        return nextBuf;
      });
      setSavedMap(cur => ({ ...cur, [activeName]: serializePromptTemplate(payload) }));
      setSelectedKey(activeName);
      showSuccess('保存成功');
    } catch (error: any) {
      showError(`保存失败: ${error.message}`);
    } finally {
      setSaving(false);
    }
  };

  const handleDelete = async (targetKey: string): Promise<boolean> => {
    // 草稿：本地移除
    if (targetKey.startsWith(draftPrefix)) {
      const remainingDrafts = drafts.filter(d => d.key !== targetKey);
      setDrafts(remainingDrafts);
      if (selectedKey === targetKey) {
        if (remainingDrafts[0]) setSelectedKey(remainingDrafts[0].key);
        else if (names[0]) await selectSavedTemplate(names[0]);
        else setSelectedKey('');
      }
      return true;
    }
    // 已保存：禁止删系统默认
    if (targetKey === systemTemplateName) return false;
    if (backendReady !== true) {
      showError('后端未启动，无法删除模板');
      return false;
    }
    try {
      if (type === 'rewrite') await deleteRewriteTemplate(targetKey);
      else if (type === 'title') await deleteTitleTemplate(targetKey);
      else if (type === 'forbidden') await deleteForbiddenWordTemplate(targetKey);
      else await deleteTopicTemplate(targetKey, 'copy');
      const next =
        type === 'rewrite' ? await listRewriteTemplateNames() :
        type === 'title' ? await listTitleTemplateNames() :
        type === 'forbidden' ? await listForbiddenWordTemplateNames() :
        await listTopicTemplateNames('copy');
      setNames(next);
      // 清理 buffer / savedMap 里这个 name
      setBufferMap(cur => {
        const { [targetKey]: _, ...rest } = cur;
        return rest;
      });
      setSavedMap(cur => {
        const { [targetKey]: _, ...rest } = cur;
        return rest;
      });
      if (selectedKey === targetKey) {
        if (next[0]) await selectSavedTemplate(next[0], { listOverride: next });
        else if (drafts[0]) setSelectedKey(drafts[0].key);
        else setSelectedKey('');
      }
      showSuccess('删除成功');
      return true;
    } catch (error: any) {
      showError(`删除失败: ${error.message}`);
      return false;
    }
  };

  const handleConfirmDelete = async () => {
    if (!deleteTargetKey) return;
    setDeleting(true);
    try {
      const ok = await handleDelete(deleteTargetKey);
      if (ok) setDeleteTargetKey('');
    } finally {
      setDeleting(false);
    }
  };

  const handleCreateNew = () => {
    if (isSingleTemplateMode) return;
    if (backendReady !== true) {
      showError('后端未启动，无法新建模板');
      return;
    }
    const key = createDraftKey(draftPrefix);
    setDrafts(cur => [{ key, name: draftLabel, content: '' }, ...cur]);
    setSelectedKey(key);
  };

  const restoreForbiddenSystemTemplate = async () => {
    if (backendReady !== true) return;
    setSaving(true);
    try {
      const template = await restoreForbiddenWordSystemTemplate();
      setNames((current) => current.includes(template.name) ? current : [template.name, ...current]);
      setBufferMap((current) => ({ ...current, [template.name]: template }));
      setSavedMap((current) => ({ ...current, [template.name]: serializePromptTemplate(template) }));
      setSelectedKey(template.name);
      showSuccess('已恢复系统默认');
    } catch (error: any) {
      showError(`恢复失败: ${error.message}`);
    } finally {
      setSaving(false);
    }
  };

  const restoreTitleTemplate = async () => {
    if (backendReady !== true) return;
    setSaving(true);
    try {
      const template = await restoreTitleSystemTemplate();
      setNames((current) => current.includes(template.name) ? current : [template.name, ...current]);
      setBufferMap((current) => ({ ...current, [template.name]: template }));
      setSavedMap((current) => ({ ...current, [template.name]: serializePromptTemplate(template) }));
      setSelectedKey(template.name);
      showSuccess('已恢复系统默认');
    } catch (error: any) {
      showError(`恢复失败: ${error.message}`);
    } finally {
      setSaving(false);
    }
  };

  const restoreRewriteTemplate = async () => {
    if (backendReady !== true) return;
    setSaving(true);
    try {
      const template = await restoreRewriteSystemTemplate();
      setNames((current) => current.includes(template.name) ? current : [template.name, ...current]);
      setBufferMap((current) => ({ ...current, [template.name]: template }));
      setSavedMap((current) => ({ ...current, [template.name]: serializePromptTemplate(template) }));
      setSelectedKey(template.name);
      showSuccess('已恢复系统默认');
    } catch (error: any) {
      showError(`恢复失败: ${error.message}`);
    } finally {
      setSaving(false);
    }
  };

  const handleRestore = () => {
    if (type === 'rewrite' && isSystem) {
      void restoreRewriteTemplate();
      return;
    }
    if (type === 'title') {
      void restoreTitleTemplate();
      return;
    }
    if (type === 'forbidden') {
      void restoreForbiddenSystemTemplate();
      return;
    }
    setContentValue(SYSTEM_DEFAULT_OF[type]);
  };

  // 列表项：先草稿（最新在前），再已保存（系统默认始终在最前）
  const itemsView = useMemo(() => {
    const draftItems = drafts.map(d => ({ key: d.key, label: d.name || draftLabel, isDraft: true }));
    const savedItems = names.map(n => ({ key: n, label: n, isDraft: false }));
    // 系统默认排前
    const sortedSaved = [...savedItems].sort((a, b) => {
      if (a.key === systemTemplateName) return -1;
      if (b.key === systemTemplateName) return 1;
      return 0;
    });
    return [...draftItems, ...sortedSaved];
  }, [drafts, names, draftLabel, systemTemplateName]);

  if (loading) {
    return (
      <div className="flex flex-col items-center justify-center py-16 text-slate-400">
        <Loader2 size={28} className="animate-spin mb-3 text-violet-500" />
        <p className="text-sm">正在加载模板...</p>
      </div>
    );
  }

  const canEdit = backendReady === true;
  const canDeleteCurrent = canEdit && !!selectedKey && (isDraft || (selectedKey !== systemTemplateName && names.includes(selectedKey)));
  const deleteTargetItem = itemsView.find(item => item.key === deleteTargetKey);
  const deleteTargetLabel = deleteTargetItem?.label || deleteTargetKey || '当前模板';
  const deleteTargetIsDraft = deleteTargetKey.startsWith(draftPrefix);

  return (
    <>
    <div className="flex-1 flex gap-5 min-h-0">
      {!isSingleTemplateMode && (
        <div className="w-64 shrink-0 flex flex-col overflow-hidden rounded-xl border border-slate-200 bg-slate-50/80">
          <div className="flex items-center justify-between border-b border-slate-200/80 p-4">
            <h4 className="text-sm font-bold text-slate-800">{TYPE_LABELS[type]}模板</h4>
            <button
              onClick={handleCreateNew}
              disabled={!canEdit}
              className="flex items-center gap-1.5 rounded-full border border-violet-100 bg-violet-50 px-3 py-1.5 text-xs font-bold text-violet-600 shadow-sm transition hover:border-violet-200 hover:bg-violet-100 disabled:cursor-not-allowed disabled:opacity-50"
            >
              <Plus size={12} /> 新建
            </button>
          </div>

          <div className="flex-1 min-h-0 overflow-y-auto p-3 space-y-2 custom-scrollbar">
            {itemsView.length === 0 && (
              <div className="text-xs text-slate-400 text-center py-6">暂无模板</div>
            )}
            {itemsView.map(item => {
              const isActive = selectedKey === item.key;
              const isDirty = !!dirtyMap[item.key];
              return (
                <div
                  key={item.key}
                  className={`group rounded-lg border p-3 transition ${
                    isActive
                      ? 'bg-white border-violet-300 shadow-sm ring-1 ring-violet-500/10'
                      : 'border-transparent hover:border-slate-200 hover:bg-white'
                  }`}
                >
                  <button
                    onClick={() => item.isDraft ? setSelectedKey(item.key) : void selectSavedTemplate(item.key)}
                    className="w-full min-w-0 text-left"
                  >
                    <div className="mb-1 flex items-center gap-2">
                      <span className={`min-w-0 flex-1 truncate text-sm font-bold ${isActive ? 'text-violet-700' : 'text-slate-800'}`}>
                        {item.label}
                      </span>
                      {isDirty ? (
                        <span className="shrink-0 inline-block h-1.5 w-1.5 rounded-full bg-rose-500 shadow-[0_0_0_3px_rgba(244,63,94,0.12)]" />
                      ) : null}
                    </div>
                  </button>
                </div>
              );
            })}
          </div>
        </div>
      )}

      {/* 编辑器 */}
      <div className="relative flex-1 min-h-0">
        <div className="flex h-full min-h-0 flex-col overflow-hidden rounded-xl border border-slate-200 bg-white shadow-sm">
        {!selectedKey ? (
          <div className="flex-1 flex flex-col items-center justify-center text-slate-400">
            <Edit3 size={36} className="mb-3 opacity-40" />
            <p className="text-sm">{canEdit ? '请选择或新建一个模板' : '后端未启动，暂时不能编辑模板'}</p>
          </div>
        ) : (
          <>
            <div className="shrink-0 border-b border-slate-100 px-6 py-4">
              <div className="flex items-center gap-3">
                <Edit3 size={15} className="shrink-0 text-violet-500" />
                <input
                  type="text"
                  value={name}
                  onChange={e => setNameValue(e.target.value)}
                  disabled={isSystem || isSingleTemplateMode || !canEdit}
                  placeholder="模板名称"
                  className="min-w-0 flex-1 bg-transparent border-b-2 border-transparent px-1 py-1 text-lg font-black text-slate-800 outline-none transition-all hover:border-slate-200 focus:border-violet-500 disabled:cursor-default disabled:opacity-70 disabled:hover:border-transparent"
                />
                {isSystem && (
                  <span className="shrink-0 rounded-full border border-slate-200 bg-slate-100 px-2.5 py-0.5 text-[11px] font-bold text-slate-500">
                    系统模板
                  </span>
                )}
                {canDeleteCurrent && (
                  <button
                    onClick={() => setDeleteTargetKey(selectedKey)}
                    className="flex shrink-0 items-center gap-1.5 rounded-lg border border-transparent px-3 py-1.5 text-xs font-bold text-rose-500 transition hover:border-rose-200 hover:bg-rose-50"
                  >
                    <Trash2 size={12} />
                    删除
                  </button>
                )}
                <button
                  onClick={handleSave}
                  disabled={saving || !name.trim() || !dirty || !canEdit}
                  className={`relative flex shrink-0 items-center gap-1.5 rounded-lg px-3.5 py-1.5 text-xs font-bold transition disabled:cursor-not-allowed ${
                    dirty
                      ? 'bg-violet-600 text-white shadow-sm hover:bg-violet-700 disabled:bg-violet-300'
                      : 'border border-slate-200 bg-white text-slate-400 hover:border-slate-300 disabled:opacity-60'
                  }`}
                  title={dirty ? '保存修改' : '没有未保存的修改'}
                >
                  {saving ? <Loader2 size={13} className="animate-spin" /> : <Save size={13} />}
                  {saving ? '保存中' : '保存'}
                  {dirty && (
                    <span className="absolute -right-1 -top-1 h-2 w-2 rounded-full bg-rose-500 shadow-[0_0_0_3px_rgba(244,63,94,0.18)]" aria-hidden />
                  )}
                </button>
              </div>
            </div>

            <div className="flex min-h-0 flex-1 flex-col overflow-hidden p-6">
              <div className="mb-4 flex shrink-0 items-center justify-between gap-3">
                <div className="flex min-w-0 items-center gap-2">
                  <label className="text-sm font-black text-slate-800">{TYPE_LABELS[type]}提示词内容</label>
                  <span className="shrink-0 rounded-full border border-violet-100 bg-violet-50 px-2 py-0.5 text-[11px] font-bold text-violet-600">
                    Prompt
                  </span>
                </div>
                <button
                  onClick={handleRestore}
                  disabled={!canEdit}
                  className="flex shrink-0 items-center gap-1 text-xs font-bold text-violet-600 transition hover:text-violet-700 disabled:cursor-not-allowed disabled:opacity-50"
                >
                  <Zap size={12} /> 恢复系统默认
                </button>
              </div>

              <textarea
                value={content}
                onChange={e => setContentValue(e.target.value)}
                disabled={!canEdit}
                className="min-h-[360px] flex-1 w-full resize-none rounded-lg border border-slate-200 bg-slate-50 p-4 font-mono text-sm leading-relaxed text-slate-700 outline-none transition custom-scrollbar focus:border-violet-400 focus:bg-white focus:ring-2 focus:ring-violet-100 disabled:bg-slate-100 disabled:text-slate-500"
                placeholder={canEdit ? '输入 AI 提示词...' : '后端未启动，暂时无法编辑'}
              />
            </div>
          </>
        )}
        </div>
      </div>
    </div>
    <ConfirmDialogB
      open={!!deleteTargetKey}
      title={`删除${TYPE_LABELS[type]}模板`}
      description={(
        <>
          确定要删除
          <span className="mx-1 font-bold text-slate-700">{deleteTargetLabel}</span>
          吗？{deleteTargetIsDraft ? '未保存草稿只会从当前页面移除。' : '删除后需要重新创建或导入。'}
        </>
      )}
      confirmLabel="确认删除"
      busyLabel="删除中..."
      busy={deleting}
      tone="danger"
      onConfirm={handleConfirmDelete}
      onCancel={() => {
        if (!deleting) setDeleteTargetKey('');
      }}
    />
    </>
  );
}
