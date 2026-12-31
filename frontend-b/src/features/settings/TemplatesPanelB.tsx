import { useState, useCallback, useEffect, useMemo } from 'react';
import { useSearchParams } from 'react-router-dom';
import { BookOpenText, FileText, PenTool, LayoutTemplate, Heading, Cpu, ShieldAlert } from 'lucide-react';

import BenchmarkTabB from './templates/BenchmarkTabB';
import StyleTabB from './templates/StyleTabB';
import PromptTabB from './templates/PromptTabB';
import ForbiddenDictionaryTabB from './templates/ForbiddenDictionaryTabB';

type Tab = 'benchmark' | 'style' | 'rewrite' | 'title' | 'forbidden' | 'dictionary';

type Props = {
  onDirtyChange?: (dirty: boolean) => void;
  onBusyChange?: (busy: boolean, detail?: string) => void;
};

const tabs: Array<{ key: Tab; label: string; icon: React.ElementType }> = [
  { key: 'benchmark', label: '选题对标库', icon: LayoutTemplate },
  { key: 'style', label: '文案风格模板', icon: PenTool },
  { key: 'rewrite', label: '仿写模板', icon: FileText },
  { key: 'title', label: '标题话题模板', icon: Heading },
  { key: 'forbidden', label: '违禁词检测模板', icon: ShieldAlert },
  { key: 'dictionary', label: '违禁词库', icon: BookOpenText },
];

export default function TemplatesPanelB({ onDirtyChange, onBusyChange }: Props) {
  const [searchParams, setSearchParams] = useSearchParams();
  const initialTab = tabs.some((tab) => tab.key === searchParams.get('tab'))
    ? (searchParams.get('tab') as Tab)
    : 'benchmark';
  const [activeTab, setActiveTab] = useState<Tab>(initialTab);
  const [dirtyMap, setDirtyMap] = useState<Record<Tab, boolean>>({
    benchmark: false,
    style: false,
    rewrite: false,
    title: false,
    forbidden: false,
    dictionary: false,
  });
  const [busyMap, setBusyMap] = useState<Partial<Record<Tab, string>>>({});

  const setDirty = useCallback((key: Tab) => (dirty: boolean) => {
    setDirtyMap(cur => (cur[key] === dirty ? cur : { ...cur, [key]: dirty }));
  }, []);

  const setBusy = useCallback((key: Tab) => (busy: boolean, detail?: string) => {
    setBusyMap(cur => {
      if (!busy) {
        if (!cur[key]) return cur;
        const next = { ...cur };
        delete next[key];
        return next;
      }
      const nextDetail = detail || '正在处理 AI 模板任务，请稍候...';
      return cur[key] === nextDetail ? cur : { ...cur, [key]: nextDetail };
    });
  }, []);

  const aggregateDirty = useMemo(() => Object.values(dirtyMap).some(Boolean), [dirtyMap]);
  useEffect(() => { onDirtyChange?.(aggregateDirty); }, [aggregateDirty, onDirtyChange]);

  const busyDetail = busyMap.benchmark || busyMap.style || '';
  useEffect(() => {
    onBusyChange?.(Boolean(busyDetail), busyDetail || undefined);
  }, [busyDetail, onBusyChange]);

  useEffect(() => {
    const nextTab = searchParams.get('tab');
    if (tabs.some((tab) => tab.key === nextTab) && nextTab !== activeTab) {
      setActiveTab(nextTab as Tab);
    }
  }, [activeTab, searchParams]);

  const switchTab = useCallback((tab: Tab) => {
    setActiveTab(tab);
    const next = new URLSearchParams(searchParams);
    next.set('section', 'templates');
    next.set('tab', tab);
    setSearchParams(next);
  }, [searchParams, setSearchParams]);

  return (
    <div className="flex-1 min-h-0 flex flex-col overflow-hidden animate-fade-in-up">
      {/* Section header + tabs */}
      <div className="mb-5 flex min-w-0 flex-col gap-3 border-b border-slate-200 lg:flex-row lg:items-end lg:justify-between">
        <div className="shrink-0 pb-3">
          <h3 className="text-xl font-extrabold text-slate-800 tracking-tight flex items-center">
            <Cpu size={20} className="mr-2.5 text-violet-600" /> AI 模板管理
          </h3>
          <p className="text-xs font-medium text-slate-500 mt-1.5 ml-7">维护工作流提示词与对标内容</p>
        </div>
        <div className="flex min-w-0 flex-wrap items-end justify-start gap-x-1 gap-y-1 lg:justify-end">
          {tabs.map((tab) => {
            const Icon = tab.icon;
            const isActive = activeTab === tab.key;
            const isDirty = dirtyMap[tab.key];
            return (
              <button
                key={tab.key}
                onClick={() => switchTab(tab.key)}
                className={`relative flex items-center gap-1.5 px-3 py-3 font-bold text-sm transition-colors whitespace-nowrap ${
                  isActive ? 'text-violet-700' : 'text-slate-500 hover:text-slate-800'
                }`}
              >
                <Icon size={14} className={isActive ? 'text-violet-600' : 'text-slate-400'} />
                {tab.label}
                {isDirty && !isActive && (
                  <span
                    className="inline-block w-1.5 h-1.5 rounded-full bg-rose-500 shadow-[0_0_0_3px_rgba(244,63,94,0.12)]"
                    title="有未保存修改"
                  />
                )}
                {isActive && (
                  <span className="absolute bottom-0 left-0 right-0 h-0.5 bg-violet-600 rounded-t-md" />
                )}
              </button>
            );
          })}
        </div>
      </div>

      {/* tab 始终挂载，仅用 CSS 切换显示——切换 tab 时未保存的本地 state
          （如新建未保存的对标库 / 风格模板 / 仿写模板）不会丢失，与 frontend-a 一致 */}
      <div className="flex-1 min-h-0 flex flex-col">
        <div className={activeTab === 'benchmark' ? 'flex-1 flex flex-col min-h-0' : 'hidden'}>
          <BenchmarkTabB onDirtyChange={setDirty('benchmark')} onBusyChange={setBusy('benchmark')} />
        </div>
        <div className={activeTab === 'style' ? 'flex-1 flex flex-col min-h-0' : 'hidden'}>
          <StyleTabB onDirtyChange={setDirty('style')} onBusyChange={setBusy('style')} />
        </div>
        <div className={activeTab === 'rewrite' ? 'flex-1 flex flex-col min-h-0' : 'hidden'}>
          <PromptTabB type="rewrite" onDirtyChange={setDirty('rewrite')} />
        </div>
        <div className={activeTab === 'title' ? 'flex-1 flex flex-col min-h-0' : 'hidden'}>
          <PromptTabB type="title" onDirtyChange={setDirty('title')} />
        </div>
        <div className={activeTab === 'forbidden' ? 'flex-1 flex flex-col min-h-0' : 'hidden'}>
          <PromptTabB type="forbidden" onDirtyChange={setDirty('forbidden')} />
        </div>
        <div className={activeTab === 'dictionary' ? 'flex-1 flex flex-col min-h-0' : 'hidden'}>
          <ForbiddenDictionaryTabB onDirtyChange={setDirty('dictionary')} />
        </div>
      </div>
    </div>
  );
}
