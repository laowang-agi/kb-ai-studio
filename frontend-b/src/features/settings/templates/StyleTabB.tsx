import { useState, useEffect, useMemo } from 'react';
import { Loader2, Plus, Zap, Save, Trash2, Edit3, Link as LinkIcon, RefreshCw, AlignLeft } from 'lucide-react';
import { useToast } from '../../feedback/ToastContext';
import { useBackendHealth } from '../../backend/BackendHealthContext';
import ConfirmDialogB from '../../feedback/ConfirmDialogB';
import {
  listStyleTemplates, analyzeStyleTemplate, saveStyleTemplate, deleteStyleTemplate,
  type StyleTemplate,
} from '../../../api/styleTemplate';
import { formatTaskPollErrorDetail, useTaskPolling } from '../../tasks/useTaskPolling';

function createId() {
  return `style_${new Date().getTime()}_${Math.random().toString(36).substring(2, 6)}`;
}

function serialize(tpl: StyleTemplate): string {
  return JSON.stringify({
    name: tpl.name,
    sourceLink: tpl.sourceLink,
    prompt: tpl.prompt,
    notes: tpl.notes,
    sourceText: tpl.sourceText,
    platform: tpl.platform,
  });
}

type Props = {
  onDirtyChange?: (dirty: boolean) => void;
  onBusyChange?: (busy: boolean, detail?: string) => void;
};

export default function StyleTabB({ onDirtyChange, onBusyChange }: Props) {
  const { showSuccess, showError } = useToast();
  const { backendReady } = useBackendHealth();
  const [loading, setLoading] = useState(true);
  const [tpls, setTpls] = useState<StyleTemplate[]>([]);
  const [savedMap, setSavedMap] = useState<Record<string, string>>({});
  const [activeId, setActiveId] = useState<string>('');

  const [analyzing, setAnalyzing] = useState(false);
  const [taskId, setTaskId] = useState('');
  const [saving, setSaving] = useState(false);
  const [deleteTargetId, setDeleteTargetId] = useState('');
  const [deleting, setDeleting] = useState(false);

  const activeTpl = tpls.find(t => t.id === activeId);
  const deleteTargetTpl = tpls.find(t => t.id === deleteTargetId);
  const canEdit = backendReady === true && !!activeTpl;

  const dirtyMap = useMemo(() => {
    const m: Record<string, boolean> = {};
    for (const tpl of tpls) {
      m[tpl.id] = savedMap[tpl.id] !== serialize(tpl);
    }
    return m;
  }, [tpls, savedMap]);

  const hasDirty = useMemo(() => Object.values(dirtyMap).some(Boolean), [dirtyMap]);
  useEffect(() => { onDirtyChange?.(hasDirty); }, [hasDirty, onDirtyChange]);

  const activeDirty = activeTpl ? dirtyMap[activeTpl.id] : false;
  useEffect(() => {
    onBusyChange?.(analyzing || Boolean(taskId), '正在解析文案风格，请稍候...');
  }, [analyzing, onBusyChange, taskId]);

  useEffect(() => {
    void loadData();
  }, []);

  const loadData = async () => {
    setLoading(true);
    try {
      const data = await listStyleTemplates();
      setTpls(data);
      setSavedMap(Object.fromEntries(data.map(d => [d.id, serialize(d)])));
      if (data.length > 0) setActiveId(data[0].id);
    } catch (error: any) {
      showError(`加载风格模板失败: ${error.message}`);
    } finally {
      setLoading(false);
    }
  };

  const handleCreate = () => {
    if (backendReady !== true) {
      showError('后端未启动，无法创建风格模板');
      return;
    }
    const newTpl: StyleTemplate = {
      id: createId(),
      name: '新风格模板',
      sourceLink: '',
      prompt: '',
      notes: '',
      sourceText: '',
      platform: '',
      updatedAt: new Date().toISOString(),
    };
    setTpls([newTpl, ...tpls]);
    setActiveId(newTpl.id);
  };

  const updateActiveTpl = (updates: Partial<StyleTemplate>) => {
    setTpls(current => current.map(t => t.id === activeId ? { ...t, ...updates } : t));
  };

  const handleAnalyze = async () => {
    if (backendReady !== true) {
      showError('后端未启动，无法解析风格');
      return;
    }
    if (!activeTpl) return;
    if (!activeTpl.sourceLink.trim()) {
      showError('请先输入爆款视频链接');
      return;
    }
    setAnalyzing(true);
    try {
      const res = await analyzeStyleTemplate(activeTpl.sourceLink);
      setTaskId(res.task_id);
    } catch (error: any) {
      setAnalyzing(false);
      showError(`解析失败: ${error.message}`);
    }
  };

  useTaskPolling<{ success: boolean; prompt: string; sourceText: string; platform: string; model: string }>({
    taskId,
    intervalMs: 2000,
    onTask: (task) => {
      if (task.status === 'pending' || task.status === 'running') return;

      setTaskId('');
      setAnalyzing(false);

      if (task.status === 'completed' && task.result) {
        updateActiveTpl({
          prompt: task.result.prompt,
          sourceText: task.result.sourceText,
          platform: task.result.platform,
        });
        showSuccess('风格解析完成，请确认后保存');
      } else {
        showError(`解析失败: ${task.error || '未知错误'}`);
      }
    },
    onNoticeablePollError: (error) => {
      showError(`风格解析任务状态查询失败，正在重试中${formatTaskPollErrorDetail(error)}`);
    },
  });

  const handleSave = async () => {
    if (backendReady !== true) {
      showError('后端未启动，无法保存风格模板');
      return;
    }
    if (!activeTpl) return;
    if (!activeTpl.name.trim()) {
      showError('请填写风格模板名称');
      return;
    }
    setSaving(true);
    try {
      const payload: StyleTemplate = { ...activeTpl, updatedAt: new Date().toISOString() };
      const res = await saveStyleTemplate(payload);
      const saved = res.template ?? payload;
      setTpls(cur => cur.map(t => t.id === activeTpl.id ? saved : t));
      setSavedMap(cur => ({ ...cur, [saved.id]: serialize(saved) }));
      setActiveId(saved.id);
      showSuccess('已保存到后端');
    } catch (error: any) {
      showError(`保存失败: ${error.message}`);
    } finally {
      setSaving(false);
    }
  };

  const handleDelete = async () => {
    const id = deleteTargetId;
    if (!id) return;
    if (backendReady !== true) {
      showError('后端未启动，无法删除风格模板');
      return;
    }
    const wasSaved = !!savedMap[id];
    setDeleting(true);
    try {
      if (wasSaved) {
        await deleteStyleTemplate(id);
      }
      const newTpls = tpls.filter(t => t.id !== id);
      setTpls(newTpls);
      setSavedMap(cur => {
        const { [id]: _, ...rest } = cur;
        return rest;
      });
      if (activeId === id) setActiveId(newTpls[0]?.id ?? '');
      setDeleteTargetId('');
      showSuccess('删除成功');
    } catch (error: any) {
      showError(`删除失败: ${error.message}`);
    } finally {
      setDeleting(false);
    }
  };

  if (loading) {
    return (
      <div className="flex flex-col items-center justify-center py-16 text-slate-400">
        <Loader2 size={28} className="animate-spin mb-3 text-violet-500" />
        <p className="text-sm">正在加载风格模板...</p>
      </div>
    );
  }

  return (
    <div className="flex-1 flex gap-5 min-h-0">
      {/* 左：模板列表 */}
      <div className="w-64 shrink-0 flex flex-col overflow-hidden rounded-xl border border-slate-200 bg-slate-50/80">
        <div className="flex items-center justify-between border-b border-slate-200/80 p-4">
          <h4 className="text-sm font-bold text-slate-800">风格模板</h4>
          <button
            onClick={handleCreate}
            disabled={backendReady !== true}
            className="flex items-center gap-1.5 rounded-full border border-violet-100 bg-violet-50 px-3 py-1.5 text-xs font-bold text-violet-600 shadow-sm transition hover:border-violet-200 hover:bg-violet-100 disabled:cursor-not-allowed disabled:opacity-50"
          >
            <Plus size={12} /> 新建
          </button>
        </div>

        <div className="flex-1 min-h-0 overflow-y-auto p-3 space-y-2 custom-scrollbar">
          {tpls.length === 0 ? (
            <div className="text-xs text-slate-400 text-center py-6">暂无风格模板</div>
          ) : tpls.map(tpl => {
            const isActive = activeId === tpl.id;
            const isDirty = dirtyMap[tpl.id];
            return (
              <div
                key={tpl.id}
                className={`group flex items-center gap-2 rounded-lg border p-3 transition ${
                  isActive
                    ? 'bg-white border-violet-300 shadow-sm ring-1 ring-violet-500/10'
                    : 'border-transparent hover:border-slate-200 hover:bg-white'
                }`}
              >
                <button
                  type="button"
                  onClick={() => setActiveId(tpl.id)}
                  className="min-w-0 flex-1 text-left"
                >
                  <div className="mb-1 flex items-center gap-2">
                    <span className={`truncate text-sm font-bold ${isActive ? 'text-violet-700' : 'text-slate-800'}`}>
                      {tpl.name || '未命名风格'}
                    </span>
                    {isDirty && <span className="shrink-0 inline-block h-1.5 w-1.5 rounded-full bg-rose-500 shadow-[0_0_0_3px_rgba(244,63,94,0.12)]" />}
                  </div>
                </button>
                <button
                  type="button"
                  onClick={() => setDeleteTargetId(tpl.id)}
                  disabled={backendReady !== true}
                  className={`flex h-8 w-8 shrink-0 items-center justify-center rounded-full text-slate-300 transition hover:bg-rose-50 hover:text-rose-500 disabled:cursor-not-allowed disabled:opacity-40 ${
                    isActive ? 'opacity-100' : 'opacity-0 group-hover:opacity-100'
                  }`}
                  title="删除风格模板"
                >
                  <Trash2 size={13} />
                </button>
              </div>
            );
          })}
        </div>
      </div>

      {/* 右：编辑器 */}
      <div className="relative flex-1 min-h-0">
        <div className="flex h-full min-h-0 flex-col overflow-hidden rounded-xl border border-slate-200 bg-white shadow-sm">
        {!activeTpl ? (
          <div className="flex-1 flex flex-col items-center justify-center text-slate-400">
            <RefreshCw size={36} className="mb-3 opacity-40" />
            <p className="text-sm">请选择或新建一个风格模板</p>
          </div>
        ) : (
          <>
            <div className="shrink-0 border-b border-slate-100 px-6 py-4 space-y-3">
              <div className="flex items-center gap-3">
                <Edit3 size={15} className="shrink-0 text-violet-500" />
                <input
                  type="text"
                  value={activeTpl.name}
                  onChange={e => updateActiveTpl({ name: e.target.value })}
                  disabled={!canEdit}
                  placeholder="风格模板名称"
                  className="min-w-0 flex-1 bg-transparent border-b-2 border-transparent px-1 py-1 text-lg font-black text-slate-800 outline-none transition-all hover:border-slate-200 focus:border-violet-500 disabled:cursor-not-allowed disabled:text-slate-400"
                />
                <button
                  onClick={handleSave}
                  disabled={!canEdit || saving || !activeTpl.name.trim() || !activeDirty}
                  className={`relative flex shrink-0 items-center gap-1.5 rounded-lg px-3.5 py-1.5 text-xs font-bold transition disabled:cursor-not-allowed ${
                    activeDirty
                      ? 'bg-violet-600 text-white shadow-sm hover:bg-violet-700 disabled:bg-violet-300'
                      : 'border border-slate-200 bg-white text-slate-400 hover:border-slate-300 disabled:opacity-60'
                  }`}
                  title={activeDirty ? '保存修改' : '没有未保存的修改'}
                >
                  {saving ? <Loader2 size={13} className="animate-spin" /> : <Save size={13} />}
                  {saving ? '保存中' : '保存'}
                  {activeDirty && (
                    <span className="absolute -right-1 -top-1 h-2 w-2 rounded-full bg-rose-500 shadow-[0_0_0_3px_rgba(244,63,94,0.18)]" aria-hidden />
                  )}
                </button>
              </div>
              <div className="flex items-center gap-2">
                <LinkIcon size={13} className="shrink-0 text-slate-400" />
                <input
                  type="text"
                  value={activeTpl.sourceLink}
                  onChange={e => updateActiveTpl({ sourceLink: e.target.value })}
                  disabled={!canEdit}
                  placeholder="爆款视频链接，例如 https://v.douyin.com/..."
                  className="min-w-0 flex-1 rounded-md border border-slate-200 bg-slate-50 px-3 py-1.5 text-xs text-slate-700 outline-none transition focus:border-violet-400 focus:bg-white focus:ring-2 focus:ring-violet-100 disabled:cursor-not-allowed disabled:bg-slate-100 disabled:text-slate-400"
                />
                <button
                  onClick={handleAnalyze}
                  disabled={!canEdit || analyzing || !activeTpl.sourceLink.trim()}
                  className="flex shrink-0 items-center gap-1.5 rounded-md border border-violet-200 bg-violet-50 px-3 py-1.5 text-xs font-bold text-violet-700 transition hover:border-violet-300 hover:bg-violet-100 disabled:cursor-not-allowed disabled:opacity-50"
                >
                  {analyzing ? <Loader2 size={12} className="animate-spin" /> : <Zap size={12} />}
                  {analyzing ? '解析中' : '智能解析'}
                </button>
              </div>
            </div>

            <div className="grid min-h-0 flex-1 grid-cols-[minmax(0,1.15fr)_minmax(320px,0.85fr)] gap-5 overflow-hidden p-6 pt-4">
              <section className="flex min-h-0 flex-col">
                <div className="mb-2 flex items-center justify-between gap-3">
                  <label className="text-sm font-black text-slate-800">生成的风格提示词 (Prompt)</label>
                  <span className="text-xs font-medium text-slate-500">用于口播创作时，根据选题生成文案</span>
                </div>
                <textarea
                  value={activeTpl.prompt}
                  onChange={e => updateActiveTpl({ prompt: e.target.value })}
                  disabled={!canEdit}
                  placeholder="AI 提取的风格特点与提示词，后续生成文案时会使用这里的内容..."
                  className="min-h-0 w-full flex-1 resize-none overflow-y-auto rounded-lg border border-slate-200 bg-white p-4 text-sm leading-relaxed text-slate-700 outline-none transition custom-scrollbar focus:border-violet-400 focus:ring-2 focus:ring-violet-100 disabled:cursor-not-allowed disabled:bg-slate-100 disabled:text-slate-400"
                />
              </section>

              <section className="flex min-h-0 flex-col">
                <div className="mb-2 flex items-center justify-between gap-3">
                  <label className="text-sm font-black text-slate-800">提取视频原文案</label>
                  <span className="text-xs font-medium text-slate-500">这里显示从视频中提取到的原始文案</span>
                </div>
                <textarea
                  value={activeTpl.sourceText}
                  readOnly
                  placeholder="视频提取出的原始文案，仅作为风格解析参考..."
                  className="min-h-0 w-full flex-1 resize-none overflow-y-auto rounded-lg border border-slate-200 bg-slate-50 p-4 text-sm leading-relaxed text-slate-600 outline-none transition custom-scrollbar focus:border-slate-300 focus:ring-2 focus:ring-slate-100"
                />
              </section>
            </div>
          </>
        )}
        </div>
      </div>

      <ConfirmDialogB
        open={!!deleteTargetId}
        title="删除风格模板"
        description={(
          <>
            确定要删除
            <span className="mx-1 font-bold text-slate-700">{deleteTargetTpl?.name || '未命名风格模板'}</span>
            吗？删除后需要重新创建或导入。
          </>
        )}
        confirmLabel="确认删除"
        busyLabel="删除中..."
        busy={deleting}
        tone="danger"
        onConfirm={handleDelete}
        onCancel={() => {
          if (!deleting) setDeleteTargetId('');
        }}
      />

    </div>
  );
}
