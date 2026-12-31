import { useState, useEffect, useMemo } from 'react';
import { Loader2, Plus, Download, Save, Trash2, Edit3, Link as LinkIcon, RefreshCw, X } from 'lucide-react';
import { useToast } from '../../feedback/ToastContext';
import { useBackendHealth } from '../../backend/BackendHealthContext';
import ModalPortal from '../../feedback/ModalPortal';
import ConfirmDialogB from '../../feedback/ConfirmDialogB';
import {
  listBenchmarkLibraries, fetchBenchmarkVideos, saveBenchmarkLibrary, deleteBenchmarkLibrary,
  type BenchmarkLibrary, type BenchmarkVideosResponse,
} from '../../../api/benchmark';
import { formatTaskPollErrorDetail, useTaskPolling } from '../../tasks/useTaskPolling';

function createId() {
  return `bench_${new Date().getTime()}_${Math.random().toString(36).substring(2, 6)}`;
}

function normalizeTitle(value: string): string {
  return value.replace(/(?:\s*#[^\s#]*)+\s*$/g, '').replace(/\s+/g, ' ').trim();
}

function serialize(lib: BenchmarkLibrary): string {
  return JSON.stringify({
    name: lib.name.trim(),
    platform: lib.platform.trim(),
    sourceCreatorUrl: lib.sourceCreatorUrl.trim(),
    titles: (lib.titles ?? []).map(normalizeTitle),
  });
}

const DUPLICATE_GROUP_TONES = [
  {
    row: 'bg-amber-50/55 hover:bg-amber-50',
    marker: 'bg-amber-400',
    badge: 'bg-amber-100 text-amber-700',
    chip: 'bg-amber-500 text-white',
    text: 'text-amber-700/90',
  },
  {
    row: 'bg-sky-50/60 hover:bg-sky-50',
    marker: 'bg-sky-400',
    badge: 'bg-sky-100 text-sky-700',
    chip: 'bg-sky-500 text-white',
    text: 'text-sky-700/90',
  },
  {
    row: 'bg-emerald-50/60 hover:bg-emerald-50',
    marker: 'bg-emerald-400',
    badge: 'bg-emerald-100 text-emerald-700',
    chip: 'bg-emerald-500 text-white',
    text: 'text-emerald-700/90',
  },
  {
    row: 'bg-rose-50/55 hover:bg-rose-50',
    marker: 'bg-rose-400',
    badge: 'bg-rose-100 text-rose-700',
    chip: 'bg-rose-500 text-white',
    text: 'text-rose-700/90',
  },
  {
    row: 'bg-indigo-50/60 hover:bg-indigo-50',
    marker: 'bg-indigo-400',
    badge: 'bg-indigo-100 text-indigo-700',
    chip: 'bg-indigo-500 text-white',
    text: 'text-indigo-700/90',
  },
] as const;

type DuplicateGroupTone = (typeof DUPLICATE_GROUP_TONES)[number];

type Props = {
  onDirtyChange?: (dirty: boolean) => void;
  onBusyChange?: (busy: boolean, detail?: string) => void;
};

export default function BenchmarkTabB({ onDirtyChange, onBusyChange }: Props) {
  const { showSuccess, showError } = useToast();
  const { backendReady } = useBackendHealth();
  const [loading, setLoading] = useState(true);
  const [libs, setLibs] = useState<BenchmarkLibrary[]>([]);
  const [savedMap, setSavedMap] = useState<Record<string, string>>({});
  const [activeId, setActiveId] = useState<string>('');

  const [fetching, setFetching] = useState(false);
  const [taskId, setTaskId] = useState('');
  const [saving, setSaving] = useState(false);
  const [deleteTargetId, setDeleteTargetId] = useState('');
  const [deleting, setDeleting] = useState(false);

  // 添加标题 modal
  const [addModalOpen, setAddModalOpen] = useState(false);
  const [singleText, setSingleText] = useState('');
  const [bulkText, setBulkText] = useState('');

  const activeLib = libs.find(l => l.id === activeId);
  const deleteTargetLib = libs.find(l => l.id === deleteTargetId);
  const canEdit = backendReady === true && !!activeLib;

  const dirtyMap = useMemo(() => {
    const m: Record<string, boolean> = {};
    for (const lib of libs) {
      m[lib.id] = savedMap[lib.id] !== serialize(lib);
    }
    return m;
  }, [libs, savedMap]);

  const hasDirty = useMemo(() => Object.values(dirtyMap).some(Boolean), [dirtyMap]);
  useEffect(() => { onDirtyChange?.(hasDirty); }, [hasDirty, onDirtyChange]);

  const activeDirty = activeLib ? dirtyMap[activeLib.id] : false;
  useEffect(() => {
    onBusyChange?.(fetching || Boolean(taskId), '正在获取对标主页内容，请稍候...');
  }, [fetching, onBusyChange, taskId]);
  const titleCount = useMemo(
    () => activeLib?.titles.map(normalizeTitle).filter(Boolean).length ?? 0,
    [activeLib?.titles],
  );
  const duplicateInfo = useMemo(() => {
    const byTitle = new Map<string, { display: string; indexes: number[] }>();
    for (const [index, title] of (activeLib?.titles ?? []).entries()) {
      const value = normalizeTitle(title);
      if (!value) continue;
      const key = value.toLowerCase();
      const item = byTitle.get(key);
      if (item) item.indexes.push(index);
      else byTitle.set(key, { display: value, indexes: [index] });
    }

    const duplicateIndexes = new Set<number>();
    const duplicateTitles: string[] = [];
    const groupByIndex = new Map<number, { label: string; peers: number[]; tone: DuplicateGroupTone }>();
    let ordinal = 0;
    for (const item of byTitle.values()) {
      if (item.indexes.length <= 1) continue;
      duplicateTitles.push(item.display);
      const label = ordinal < 26 ? String.fromCharCode(65 + ordinal) : `${ordinal + 1}`;
      const tone = DUPLICATE_GROUP_TONES[ordinal % DUPLICATE_GROUP_TONES.length];
      for (const index of item.indexes) {
        duplicateIndexes.add(index);
        groupByIndex.set(index, {
          label,
          peers: item.indexes.filter(i => i !== index),
          tone,
        });
      }
      ordinal += 1;
    }

    return {
      count: Array.from(byTitle.values()).reduce((sum, item) => sum + Math.max(0, item.indexes.length - 1), 0),
      indexes: duplicateIndexes,
      titles: duplicateTitles,
      groupByIndex,
    };
  }, [activeLib]);
  const duplicateCount = duplicateInfo.count;
  const duplicateGroupCount = duplicateInfo.titles.length;
  const duplicateTitleHint = duplicateInfo.titles.length
    ? duplicateInfo.titles.map((title, index) => `${index + 1}. ${title}`).join('\n')
    : '';
  const bulkPreviewCount = useMemo(
    () => bulkText.split(/\r?\n/).map(normalizeTitle).filter(Boolean).length,
    [bulkText],
  );

  useEffect(() => {
    void loadData();
  }, []);

  const loadData = async () => {
    setLoading(true);
    try {
      const data = await listBenchmarkLibraries();
      const normalized = data.map(lib => ({
        ...lib,
        titles: (lib.titles ?? []).map(normalizeTitle).filter(Boolean),
      }));
      setLibs(normalized);
      setSavedMap(Object.fromEntries(normalized.map(d => [d.id, serialize(d)])));
      if (normalized.length > 0) {
        setActiveId(normalized[0].id);
      }
    } catch (error: any) {
      showError(`加载对标库失败: ${error.message}`);
    } finally {
      setLoading(false);
    }
  };

  const handleCreate = () => {
    if (backendReady !== true) {
      showError('后端未启动，无法创建选题库');
      return;
    }
    const newLib: BenchmarkLibrary = {
      id: createId(),
      name: '新选题库',
      platform: activeLib?.platform || '抖音',
      sourceCreatorUrl: '',
      titles: [],
      updatedAt: new Date().toISOString(),
    };
    setLibs([newLib, ...libs]);
    setActiveId(newLib.id);
  };

  const updateActiveLib = (updates: Partial<BenchmarkLibrary>) => {
    setLibs(current => current.map(l => l.id === activeId ? { ...l, ...updates } : l));
  };

  const setTitleAt = (index: number, value: string) => {
    if (!activeLib) return;
    setLibs(current => current.map(l => l.id === activeId
      ? { ...l, titles: l.titles.map((t, i) => i === index ? value : t) }
      : l));
  };

  const removeTitleAt = (index: number) => {
    if (!activeLib) return;
    setLibs(current => current.map(l => l.id === activeId
      ? { ...l, titles: l.titles.filter((_, i) => i !== index) }
      : l));
  };

  const handleFetch = async () => {
    if (!canEdit) {
      showError(backendReady !== true ? '后端未启动，无法获取目标主页数据' : '请先选择对标库');
      return;
    }
    if (!activeLib) return;
    if (!activeLib.sourceCreatorUrl.trim()) {
      showError('请先输入目标主页链接');
      return;
    }
    setFetching(true);
    try {
      const res = await fetchBenchmarkVideos({ url: activeLib.sourceCreatorUrl, max_pages: 5 });
      setTaskId(res.task_id);
    } catch (error: any) {
      setFetching(false);
      showError(error.message || '获取目标主页数据失败');
    }
  };

  useTaskPolling<BenchmarkVideosResponse>({
    taskId,
    intervalMs: 2000,
    onTask: (task) => {
      if (task.status === 'pending' || task.status === 'running') return;

      setTaskId('');
      setFetching(false);

      if (task.status === 'completed' && task.result?.success) {
        const titles = task.result.videos.map(v => normalizeTitle(v.desc)).filter(Boolean);
        updateActiveLib({ titles });
        showSuccess(`成功获取 ${titles.length} 条数据，请确认后保存`);
      } else {
        showError(task.result?.error || task.error || '获取目标主页数据失败');
      }
    },
    onNoticeablePollError: (error) => {
      showError(`对标库抓取任务状态查询失败，正在重试中${formatTaskPollErrorDetail(error)}`);
    },
  });

  const handleSave = async () => {
    if (backendReady !== true) {
      showError('后端未启动，无法保存到数据库');
      return;
    }
    if (!activeLib) return;
    if (!activeLib.name.trim()) {
      showError('请填写对标库名称');
      return;
    }
    setSaving(true);
    try {
      // 保存前 normalize titles，与 frontend-a 一致
      const payload: BenchmarkLibrary = {
        ...activeLib,
        titles: activeLib.titles.map(normalizeTitle).filter(Boolean),
        updatedAt: new Date().toISOString(),
      };
      const res = await saveBenchmarkLibrary(payload);
      // 与 frontend-a 一致：用服务端返回的 library 写回（可能含 server-set updatedAt 等字段）
      const saved = res.library ?? payload;
      setLibs(cur => cur.map(l => l.id === activeLib.id ? saved : l));
      setSavedMap(cur => ({ ...cur, [saved.id]: serialize(saved) }));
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
      showError('后端未启动，无法删除选题库');
      return;
    }
    const wasSaved = !!savedMap[id];
    setDeleting(true);
    try {
      if (wasSaved) {
        await deleteBenchmarkLibrary(id);
      }
      const newLibs = libs.filter(l => l.id !== id);
      setLibs(newLibs);
      setSavedMap(cur => {
        const { [id]: _, ...rest } = cur;
        return rest;
      });
      if (activeId === id) setActiveId(newLibs[0]?.id ?? '');
      setDeleteTargetId('');
      showSuccess('删除成功');
    } catch (error: any) {
      showError(`删除失败: ${error.message}`);
    } finally {
      setDeleting(false);
    }
  };

  const openAddModal = () => {
    setSingleText('');
    setBulkText('');
    setAddModalOpen(true);
  };

  const closeAddModal = () => {
    setAddModalOpen(false);
    setSingleText('');
    setBulkText('');
  };

  const addSingleTitle = () => {
    const value = normalizeTitle(singleText);
    if (!value || !activeLib) return;
    setLibs(current => current.map(l => l.id === activeId
      ? { ...l, titles: [value, ...l.titles] }
      : l));
    setSingleText('');
  };

  const applyBulk = () => {
    if (!activeLib) return;
    const lines = bulkText.split(/\r?\n/).map(normalizeTitle).filter(Boolean);
    if (!lines.length) return;
    // 与 frontend-a 一致：直接拼接，不去重
    updateActiveLib({ titles: [...lines, ...activeLib.titles] });
    showSuccess(`已新增 ${lines.length} 条标题`);
    closeAddModal();
  };

  const dedupeTitles = () => {
    if (!activeLib) return;
    const seen = new Set<string>();
    const nextTitles: string[] = [];
    let removed = 0;

    for (const title of activeLib.titles) {
      const value = normalizeTitle(title);
      const key = value.toLowerCase();
      if (!value || seen.has(key)) {
        removed += 1;
        continue;
      }
      seen.add(key);
      nextTitles.push(value);
    }

    if (!removed) {
      showSuccess('当前没有重复标题');
      return;
    }
    updateActiveLib({ titles: nextTitles });
    showSuccess(`已去除 ${removed} 条重复或空标题`);
  };

  if (loading) {
    return (
      <div className="flex flex-col items-center justify-center py-16 text-slate-400">
        <Loader2 size={28} className="animate-spin mb-3 text-violet-500" />
        <p className="text-sm">正在加载选题对标库...</p>
      </div>
    );
  }

  return (
    <div className="flex-1 min-h-0 overflow-hidden flex gap-5 items-stretch">
      {/* 左：库列表 */}
      <div className="w-[260px] shrink-0 flex flex-col rounded-xl border border-slate-200 bg-slate-50/70 overflow-hidden">
        <div className="p-4 border-b border-slate-200 bg-white flex items-center justify-between">
          <h4 className="text-sm font-bold text-slate-800">选题库列表</h4>
          <button
            onClick={handleCreate}
            className="flex items-center gap-1.5 rounded-full border border-violet-100 bg-violet-50 px-3 py-1.5 text-xs font-bold text-violet-600 shadow-sm transition hover:border-violet-200 hover:bg-violet-100 disabled:cursor-not-allowed disabled:opacity-50"
            disabled={backendReady !== true}
          >
            <Plus size={12} /> 新建
          </button>
        </div>

        <div className="flex-1 min-h-0 overflow-y-auto p-3 space-y-2 custom-scrollbar">
          {libs.length === 0 ? (
            <div className="text-xs text-slate-400 text-center py-6">暂无对标库</div>
          ) : libs.map(lib => {
            const isActive = activeId === lib.id;
            const isDirty = dirtyMap[lib.id];
            return (
              <div
                key={lib.id}
                className={`group flex items-center gap-2 rounded-lg border p-3 transition ${
                  isActive
                    ? 'bg-white border-violet-300 shadow-sm ring-1 ring-violet-500/10'
                    : 'border-transparent hover:border-slate-200 hover:bg-white'
                }`}
              >
                <button
                  type="button"
                  onClick={() => setActiveId(lib.id)}
                  className="min-w-0 flex-1 text-left"
                >
                  <div className="mb-1 flex items-center gap-2">
                    <span className={`truncate text-sm font-bold ${isActive ? 'text-violet-700' : 'text-slate-800'}`}>
                      {lib.name || '未命名选题库'}
                    </span>
                    {isDirty && <span className="shrink-0 inline-block h-1.5 w-1.5 rounded-full bg-rose-500 shadow-[0_0_0_3px_rgba(244,63,94,0.12)]" />}
                  </div>
                  <div className="text-xs font-medium text-slate-400">包含 {lib.titles.map(normalizeTitle).filter(Boolean).length} 条数据</div>
                </button>
                <button
                  type="button"
                  onClick={() => setDeleteTargetId(lib.id)}
                  disabled={backendReady !== true}
                  className={`flex h-8 w-8 shrink-0 items-center justify-center rounded-full text-slate-300 transition hover:bg-rose-50 hover:text-rose-500 disabled:cursor-not-allowed disabled:opacity-40 ${
                    isActive ? 'opacity-100' : 'opacity-0 group-hover:opacity-100'
                  }`}
                  title="删除对标库"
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
        {!activeLib ? (
          <div className="flex-1 flex flex-col items-center justify-center text-slate-400">
            <RefreshCw size={36} className="mb-3 opacity-40" />
            <p className="text-sm">请选择或新建一个对标库</p>
          </div>
        ) : (
          <>
            {/* 紧凑头：名称 + 保存（行1）／来源链接 + 一键获取（行2） */}
            <div className="shrink-0 border-b border-slate-100 px-6 py-4 space-y-3">
              <div className="flex items-center gap-3">
                <Edit3 size={15} className="shrink-0 text-violet-500" />
                <input
                  type="text"
                  value={activeLib.name}
                  onChange={e => updateActiveLib({ name: e.target.value })}
                  disabled={!canEdit}
                  placeholder="对标库名称"
                  className="min-w-0 flex-1 bg-transparent border-b-2 border-transparent px-1 py-1 text-lg font-black text-slate-800 outline-none transition-all hover:border-slate-200 focus:border-violet-500 disabled:cursor-not-allowed disabled:text-slate-400"
                />
                <button
                  onClick={handleSave}
                  disabled={!canEdit || saving || !activeLib.name.trim() || !activeDirty}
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
                  value={activeLib.sourceCreatorUrl}
                  onChange={e => updateActiveLib({ sourceCreatorUrl: e.target.value })}
                  disabled={!canEdit}
                  placeholder="目标主页链接，例如 https://v.douyin.com/..."
                  className="min-w-0 flex-1 rounded-md border border-slate-200 bg-slate-50 px-3 py-1.5 text-xs text-slate-700 outline-none transition focus:border-violet-400 focus:bg-white focus:ring-2 focus:ring-violet-100 disabled:cursor-not-allowed disabled:bg-slate-100 disabled:text-slate-400"
                />
                <button
                  onClick={handleFetch}
                  disabled={!canEdit || fetching || !activeLib.sourceCreatorUrl.trim()}
                  className="flex shrink-0 items-center gap-1.5 rounded-md border border-violet-200 bg-violet-50 px-3 py-1.5 text-xs font-bold text-violet-700 transition hover:border-violet-300 hover:bg-violet-100 disabled:cursor-not-allowed disabled:opacity-50"
                >
                  {fetching ? <Loader2 size={12} className="animate-spin" /> : <Download size={12} />}
                  {fetching ? '获取中...' : '一键获取'}
                </button>
              </div>
            </div>

            <div className="flex min-h-0 flex-1 flex-col overflow-hidden">
              {/* 标题表格 */}
              <div className="flex flex-1 min-h-0 flex-col">
                <div className="flex flex-1 min-h-0 flex-col overflow-hidden">
                  <div className="flex-1 min-h-0 overflow-y-auto custom-scrollbar">
                  <table className="w-full text-left border-collapse">
                    <thead className="sticky top-0 z-10 border-b border-slate-200 bg-slate-50/90 text-xs text-slate-500 backdrop-blur">
                      <tr>
                        <th className="p-3 font-bold w-12 text-center">#</th>
                        <th className="p-3 font-bold">
                          <div className="flex min-w-0 items-center gap-2">
                            <span className="text-sm font-black text-slate-800">目标主页视频标题</span>
                            <span className="shrink-0 rounded-full border border-slate-200 bg-white px-2 py-0.5 text-[11px] font-bold text-slate-500">
                              {titleCount} 条
                            </span>
                            {duplicateGroupCount > 0 && (
                              <span
                                className="shrink-0 rounded-full border border-amber-200 bg-amber-50 px-2 py-0.5 text-[11px] font-bold text-amber-700"
                                title={duplicateTitleHint}
                              >
                                {duplicateGroupCount} 组重复
                              </span>
                            )}
                          </div>
                        </th>
                        <th className="p-2.5 font-bold w-44">
                          <div className="flex justify-end gap-2">
                            {duplicateCount > 0 && (
                              <button
                                type="button"
                                onClick={dedupeTitles}
                                disabled={!canEdit}
                                className="rounded border border-amber-200 bg-amber-50 px-3 py-1.5 text-xs font-bold text-amber-700 transition hover:bg-amber-100 disabled:cursor-not-allowed disabled:opacity-50"
                              >
                                去重
                              </button>
                            )}
                            <button
                              onClick={openAddModal}
                              disabled={!canEdit}
                              className="flex items-center gap-1.5 rounded border border-violet-100 bg-violet-50 px-3 py-1.5 text-xs font-bold text-violet-600 transition hover:bg-violet-100 disabled:cursor-not-allowed disabled:opacity-50"
                            >
                              <Plus size={12} /> 手动添加
                            </button>
                          </div>
                        </th>
                      </tr>
                    </thead>
                    <tbody className="text-sm text-slate-700 divide-y divide-slate-100">
                      {activeLib.titles.length === 0 ? (
                        <tr>
                          <td colSpan={3} className="h-[220px] p-6 text-center text-sm text-slate-400">
                            暂无数据，请输入主页链接后点击"一键获取"，或手动添加
                          </td>
                        </tr>
                      ) : activeLib.titles.map((t, i) => {
                        const groupInfo = duplicateInfo.groupByIndex.get(i);
                        const peerLabel = groupInfo
                          ? `与 #${(groupInfo.peers[0] ?? -1) + 1}${groupInfo.peers.length > 1 ? ` +${groupInfo.peers.length - 1}` : ''} 重复`
                          : '';
                        const peerTitle = groupInfo
                          ? `重复组 ${groupInfo.label} · 与第 ${groupInfo.peers.map(p => p + 1).join('、')} 条重复`
                          : '';
                        return (
                        <tr
                          key={`${activeLib.id}-${i}`}
                          className={`group transition ${groupInfo ? groupInfo.tone.row : 'hover:bg-violet-50/40'}`}
                        >
                          <td className="relative p-3 text-center text-slate-400 font-mono text-xs">
                            {groupInfo && (
                              <span className={`absolute left-0 top-0 bottom-0 w-1 ${groupInfo.tone.marker}`} aria-hidden />
                            )}
                            {i + 1}
                          </td>
                          <td className="p-3">
                            <div className="flex items-center gap-2">
                              <input
                                value={t}
                                onChange={e => setTitleAt(i, e.target.value)}
                                disabled={!canEdit}
                                placeholder={`第 ${i + 1} 条标题`}
                                className="w-full flex-1 rounded border border-transparent bg-transparent px-2 py-1.5 text-sm text-slate-800 transition hover:border-slate-200 hover:bg-white focus:border-violet-300 focus:bg-white focus:outline-none disabled:cursor-not-allowed disabled:text-slate-400"
                              />
                              {groupInfo && (
                                <span
                                  className={`shrink-0 inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 text-[10px] font-bold tabular-nums ${groupInfo.tone.badge}`}
                                  title={peerTitle}
                                >
                                  <span className={`inline-flex h-4 min-w-[16px] items-center justify-center rounded px-1 text-[10px] font-black ${groupInfo.tone.chip}`}>
                                    {groupInfo.label}
                                  </span>
                                  <span className={`font-medium ${groupInfo.tone.text}`}>{peerLabel}</span>
                                </span>
                              )}
                            </div>
                          </td>
                          <td className="px-2.5 py-1.5 text-center">
                            <button
                              onClick={() => removeTitleAt(i)}
                              disabled={!canEdit}
                              className="rounded-lg p-1.5 text-slate-300 opacity-0 transition hover:bg-rose-50 hover:text-rose-500 group-hover:opacity-100 disabled:cursor-not-allowed disabled:opacity-50"
                              title="删除该条"
                            >
                              <Trash2 size={12} />
                            </button>
                          </td>
                        </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
                <div className="shrink-0 border-t border-slate-100 px-4 py-1.5 text-[11px] text-slate-500">
                  共收录 {titleCount} 条数据
                </div>
              </div>
            </div>
            </div>
          </>
        )}
        </div>
      </div>

      <ConfirmDialogB
        open={!!deleteTargetId}
        title="删除选题对标库"
        description={(
          <>
            确定要删除
            <span className="mx-1 font-bold text-slate-700">{deleteTargetLib?.name || '未命名选题库'}</span>
            吗？库内标题数据也会一起删除。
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

      {/* 添加标题 modal（单条 + 批量二合一） */}
      {addModalOpen && (
        <ModalPortal>
          <div
            className="fixed inset-0 z-[120] bg-black/40 backdrop-blur-sm flex items-center justify-center p-4"
            onClick={closeAddModal}
          >
            <div
              className="w-full max-w-2xl bg-white/95 backdrop-blur-xl rounded-[2rem] shadow-2xl border border-white/50 overflow-hidden flex flex-col"
              onClick={e => e.stopPropagation()}
            >
            <div className="px-7 py-5 border-b border-slate-200/70 flex items-center justify-between">
              <div>
                <h3 className="text-base font-bold text-slate-800">添加标题</h3>
                <p className="text-xs text-slate-500 mt-0.5">支持单条快速添加，也支持批量粘贴，一行一个。</p>
              </div>
              <button
                onClick={closeAddModal}
                className="p-1 rounded-lg text-slate-400 hover:text-slate-700 hover:bg-slate-100 transition"
              >
                <X size={16} />
              </button>
            </div>

            <div className="px-7 py-5 flex flex-col gap-5">
              {/* 单条添加 */}
              <div>
                <label className="text-xs font-bold text-slate-700 mb-2 block">单条添加</label>
                <div className="flex gap-2">
                  <input
                    value={singleText}
                    onChange={e => setSingleText(e.target.value)}
                    onKeyDown={e => {
                      if (e.key === 'Enter') {
                        e.preventDefault();
                        addSingleTitle();
                      }
                    }}
                    disabled={!canEdit}
                    placeholder="输入一条标题，按 Enter 直接添加"
                    className="flex-1 bg-white border border-slate-200 rounded-lg px-3 py-2.5 text-sm text-slate-800 outline-none focus:border-violet-400 focus:ring-2 focus:ring-violet-100 transition disabled:bg-slate-100 disabled:text-slate-400 disabled:cursor-not-allowed"
                  />
                  <button
                    onClick={addSingleTitle}
                    disabled={!canEdit || !normalizeTitle(singleText)}
                    className="px-4 py-2.5 rounded-lg bg-gradient-to-br from-violet-500 to-indigo-600 text-white font-bold text-xs hover:opacity-90 shadow-sm transition disabled:opacity-50 disabled:cursor-not-allowed"
                  >
                    添加
                  </button>
                </div>
              </div>

              {/* 批量添加 */}
              <div>
                <label className="text-xs font-bold text-slate-700 mb-2 block">批量添加</label>
                <textarea
                  value={bulkText}
                  onChange={e => setBulkText(e.target.value)}
                  disabled={!canEdit}
                  rows={8}
                  placeholder={'每行输入一条标题\n例如：\n炸机捞不出来怎么办\n擦料塔为什么走线总是乱'}
                  className="w-full bg-white border border-slate-200 rounded-lg p-3 text-sm text-slate-700 outline-none focus:border-violet-400 focus:ring-2 focus:ring-violet-100 transition resize-none custom-scrollbar leading-relaxed disabled:bg-slate-100 disabled:text-slate-400 disabled:cursor-not-allowed"
                />
                <div className="mt-2.5 flex items-center justify-between">
                  <span className="text-xs text-slate-500">预计新增 {bulkPreviewCount} 条</span>
                  <div className="flex gap-2">
                    <button
                      onClick={closeAddModal}
                      className="px-4 py-2 rounded-lg border border-slate-200 text-slate-600 font-bold text-xs hover:bg-slate-50 transition"
                    >
                      取消
                    </button>
                    <button
                      onClick={applyBulk}
                      disabled={!canEdit || !bulkPreviewCount}
                      className="px-4 py-2 rounded-lg bg-gradient-to-br from-violet-500 to-indigo-600 text-white font-bold text-xs hover:opacity-90 shadow-sm transition disabled:opacity-50 disabled:cursor-not-allowed"
                    >
                      确认导入
                    </button>
                  </div>
                </div>
              </div>
            </div>
            </div>
          </div>
        </ModalPortal>
      )}

    </div>
  );
}
