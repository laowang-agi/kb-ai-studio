import { useCallback, useEffect, useState } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { AlertTriangle, Cpu, Image as ImageIcon, Images, Sliders, Terminal, Type, Users } from 'lucide-react';
import { useBackendHealth } from '../features/backend/BackendHealthContext';
import SidebarEngineStatus from '../features/backend/SidebarEngineStatus';
import GeneralSettingsPanelB from '../features/settings/GeneralSettingsPanelB';
import TemplatesPanelB from '../features/settings/TemplatesPanelB';
import AccountsPanelB from '../features/settings/AccountsPanelB';
import MaterialsPanelB from '../features/settings/MaterialsPanelB';
import SubtitleTemplatesPanelB from '../features/settings/SubtitleTemplatesPanelB';
import CoverTemplatesPanel from '../features/settings/CoverTemplatesPanel';
import BusyOverlay from '../features/feedback/BusyOverlay';
import ModalPortal from '../features/feedback/ModalPortal';
import { getWorkflowReturnTo } from '../features/navigation/workflowReturn';
import LogOutputShortcut from '../features/tasks/LogOutputShortcut';
import TaskLogDrawer from '../features/tasks/TaskLogDrawer';
import { addReleaseReloadGuard } from '../features/updates/releaseUpdateState';

type Section = 'templates' | 'accounts' | 'general' | 'materials' | 'subtitleTemplates' | 'coverTemplates';
type SettingsBusySource = 'templates' | 'materials';

const sections: Array<{ key: Section; label: string; icon: React.ElementType }> = [
  { key: 'templates', label: 'AI 模板管理', icon: Cpu },
  { key: 'accounts', label: '发布账号管理', icon: Users },
  { key: 'general', label: '核心模型设置', icon: Sliders },
  { key: 'materials', label: '画中画素材库', icon: ImageIcon },
  { key: 'subtitleTemplates', label: '全局字幕模板', icon: Type },
  { key: 'coverTemplates', label: '全局封面模板', icon: Images },
];

export default function SettingsB() {
  const { backendReady } = useBackendHealth();
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();
  const workflowReturnTo = getWorkflowReturnTo(searchParams);
  const initialSection = sections.some((section) => section.key === searchParams.get('section'))
    ? (searchParams.get('section') as Section)
    : 'templates';
  const [activeSection, setActiveSection] = useState<Section>(initialSection);
  const [backendOutputOpen, setBackendOutputOpen] = useState(false);
  const [returnConfirmOpen, setReturnConfirmOpen] = useState(false);
  const [settingsBusyMap, setSettingsBusyMap] = useState<Record<SettingsBusySource, { busy: boolean; detail: string }>>({
    templates: { busy: false, detail: '正在处理 AI 模板任务，请稍候...' },
    materials: { busy: false, detail: '正在处理画中画素材，请稍候...' },
  });
  // dirty 状态仅用于显示红点（templates / general 两个面板上报）
  const [dirtyMap, setDirtyMap] = useState<Record<Section, boolean>>({
    templates: false,
    accounts: false,
    general: false,
    materials: false,
    subtitleTemplates: false,
    coverTemplates: false,
  });

  useEffect(() => {
    const nextSection = searchParams.get('section');
    if (sections.some((section) => section.key === nextSection) && nextSection !== activeSection) {
      setActiveSection(nextSection as Section);
    }
  }, [activeSection, searchParams]);

  const setDirty = useCallback(
    (key: Section) => (dirty: boolean) => {
      setDirtyMap(cur => (cur[key] === dirty ? cur : { ...cur, [key]: dirty }));
    },
    [],
  );
  const settingsBusyEntry = settingsBusyMap.materials.busy
    ? settingsBusyMap.materials
    : settingsBusyMap.templates.busy
      ? settingsBusyMap.templates
      : null;
  const settingsBusy = Boolean(settingsBusyEntry);
  const settingsBusyDetail = settingsBusyEntry?.detail || '正在处理中，请稍候...';
  const updateSettingsBusy = useCallback((source: SettingsBusySource, busy: boolean, detail?: string) => {
    setSettingsBusyMap(current => ({
      ...current,
      [source]: {
        busy,
        detail: detail || (source === 'materials' ? '正在处理画中画素材，请稍候...' : '正在处理 AI 模板任务，请稍候...'),
      },
    }));
  }, []);
  const handleTemplateBusyChange = useCallback((busy: boolean, detail?: string) => {
    updateSettingsBusy('templates', busy, detail);
  }, [updateSettingsBusy]);
  const handleMaterialBusyChange = useCallback((busy: boolean, detail?: string) => {
    updateSettingsBusy('materials', busy, detail);
  }, [updateSettingsBusy]);
  const hasDirtySettings = Object.values(dirtyMap).some(Boolean);

  useEffect(
    () => addReleaseReloadGuard(
      hasDirtySettings || settingsBusy,
      settingsBusy ? '设置中心仍有任务正在处理，请完成后再刷新' : '设置中心有未保存修改，请保存后再刷新',
    ),
    [hasDirtySettings, settingsBusy],
  );

  const handleReturnToWorkflow = useCallback(() => {
    if (!workflowReturnTo || settingsBusy) return;
    if (hasDirtySettings) {
      setReturnConfirmOpen(true);
      return;
    }
    navigate(workflowReturnTo);
  }, [hasDirtySettings, navigate, settingsBusy, workflowReturnTo]);

  const confirmReturnToWorkflow = useCallback(() => {
    if (!workflowReturnTo) return;
    setReturnConfirmOpen(false);
    navigate(workflowReturnTo);
  }, [navigate, workflowReturnTo]);

  useEffect(() => {
    const handleWorkflowReturnRequest = (event: Event) => {
      if (!workflowReturnTo) return;
      event.preventDefault();
      handleReturnToWorkflow();
    };
    window.addEventListener('workflow-return-request', handleWorkflowReturnRequest);
    return () => window.removeEventListener('workflow-return-request', handleWorkflowReturnRequest);
  }, [handleReturnToWorkflow, workflowReturnTo]);

  return (
    <div className="w-full max-w-[1400px] mx-auto pb-12 relative z-10">
      {/* 单层实卡（顶部由 HeroTitleB 提供大标题，与口播创作 / 声音克隆 / 数字人页一致） */}
      <div className="relative flex min-h-[700px] flex-col overflow-hidden rounded-3xl border border-slate-200 bg-white shadow-[0_8px_40px_rgba(31,38,135,0.06)] md:h-[calc(100vh-15rem)] md:max-h-[760px] md:flex-row">
        {/* 左 sidebar */}
        <nav className="flex w-full shrink-0 flex-col border-b border-slate-200 bg-slate-50/60 p-3 md:w-56 md:border-b-0 md:border-r">
          <div className="grid grid-cols-2 gap-2 md:block md:flex-1">
            {sections.map((section) => {
              const Icon = section.icon;
              const isActive = activeSection === section.key;
              const isDirty = dirtyMap[section.key];
              return (
                <button
                  key={section.key}
                  disabled={settingsBusy}
                  onClick={() => {
                    setActiveSection(section.key);
                    const next = new URLSearchParams(searchParams);
                    next.set('section', section.key);
                    setSearchParams(next);
                  }}
                  className={`group relative flex w-full items-center rounded-xl px-3 py-2.5 text-sm font-bold transition-all duration-200 md:mb-1 md:px-4 md:py-3 ${
                    isActive
                      ? 'bg-white text-violet-700 shadow-[0_2px_10px_rgba(0,0,0,0.04)] border border-slate-200'
                      : 'text-slate-500 hover:bg-white/70 hover:text-slate-800 border border-transparent'
                  } disabled:cursor-not-allowed disabled:opacity-50`}
                >
                  {isActive && (
                    <span className="absolute left-0 top-1/2 -translate-y-1/2 w-1 h-5 bg-violet-500 rounded-r-full" />
                  )}
                  <Icon size={16} className={`mr-3 ${isActive ? 'text-violet-500' : 'text-slate-400'}`} />
                  <span className="tracking-wide flex-1 text-left">{section.label}</span>
                  {isDirty && (
                    <span
                      className="ml-2 inline-block w-1.5 h-1.5 rounded-full bg-rose-500 shadow-[0_0_0_3px_rgba(244,63,94,0.12)]"
                      title="有未保存修改"
                    />
                  )}
                </button>
              );
            })}
          </div>

          {/* sidebar 底部：后端状态 */}
          <div className="hidden md:block">
            <LogOutputShortcut />
            <div className="border-t border-slate-200/70 px-2 pt-3">
              <SidebarEngineStatus />
            </div>
          </div>
        </nav>

        {/* 右内容区 —— 5 个面板始终挂载，仅用 CSS 切换显示，
            这样切换 section 时未保存的本地 state（如新建未保存的对标库）不会丢失，
            与 frontend-a 的"全部 state 在父组件、JSX 条件渲染"行为一致。 */}
        <div className="flex-1 min-w-0 overflow-hidden">
          <div className="flex h-full min-h-[560px] flex-col p-4 sm:p-6 md:min-h-0 md:p-8">
            <div className={activeSection === 'templates' ? 'flex-1 min-h-0 flex flex-col' : 'hidden'}>
              <TemplatesPanelB onDirtyChange={setDirty('templates')} onBusyChange={handleTemplateBusyChange} />
            </div>
            <div className={activeSection === 'accounts' ? 'flex-1 min-h-0 flex flex-col' : 'hidden'}>
              <AccountsPanelB />
            </div>
            <div className={activeSection === 'general' ? 'flex-1 min-h-0 flex flex-col' : 'hidden'}>
              <GeneralSettingsPanelB onDirtyChange={setDirty('general')} />
            </div>
            <div className={activeSection === 'materials' ? 'flex-1 min-h-0 flex flex-col' : 'hidden'}>
              <MaterialsPanelB onBusyChange={handleMaterialBusyChange} />
            </div>
            <div className={activeSection === 'subtitleTemplates' ? 'flex-1 min-h-0 flex flex-col' : 'hidden'}>
              <SubtitleTemplatesPanelB />
            </div>
            <div className={activeSection === 'coverTemplates' ? 'flex-1 min-h-0 flex flex-col' : 'hidden'}>
              <CoverTemplatesPanel backendReady={backendReady} />
            </div>
          </div>
        </div>
      </div>
      {settingsBusy && (
        <ModalPortal>
          <BusyOverlay
            className="fixed inset-0 z-[120]"
            variant="bar"
            title={settingsBusyMap.materials.busy ? '画中画素材处理中' : 'AI 模板任务处理中'}
            detail={settingsBusyDetail}
            action={
              <button
                type="button"
                onClick={() => setBackendOutputOpen(true)}
                className="inline-flex h-9 items-center gap-2 rounded-xl border border-violet-100 bg-violet-50 px-3 text-xs font-semibold text-violet-700 transition hover:border-violet-200 hover:bg-violet-100 focus:outline-none focus:ring-2 focus:ring-violet-400/20"
              >
                <Terminal size={14} />
                查看详情
              </button>
            }
          />
        </ModalPortal>
      )}
      {backendOutputOpen ? <TaskLogDrawer onClose={() => setBackendOutputOpen(false)} /> : null}
      {returnConfirmOpen && (
        <ModalPortal>
          <div className="fixed inset-0 z-[130] flex items-center justify-center bg-slate-950/35 px-4 backdrop-blur-sm">
            <div className="w-full max-w-md rounded-3xl border border-slate-200 bg-white p-6 shadow-[0_24px_80px_rgba(15,23,42,0.22)]">
              <div className="flex items-start gap-3">
                <div className="mt-0.5 flex h-10 w-10 shrink-0 items-center justify-center rounded-2xl bg-amber-50 text-amber-600">
                  <AlertTriangle size={20} />
                </div>
                <div>
                  <h3 className="text-lg font-extrabold text-slate-900">返回口播制作？</h3>
                  <p className="mt-2 text-sm leading-6 text-slate-600">
                    当前设置页还有未保存的改动，直接返回会丢失这些改动。
                  </p>
                </div>
              </div>
              <div className="mt-6 flex justify-end gap-2">
                <button
                  type="button"
                  onClick={() => setReturnConfirmOpen(false)}
                  className="rounded-xl border border-slate-200 px-4 py-2 text-sm font-bold text-slate-600 transition hover:bg-slate-50"
                >
                  继续编辑
                </button>
                <button
                  type="button"
                  onClick={confirmReturnToWorkflow}
                  className="rounded-xl bg-violet-600 px-4 py-2 text-sm font-bold text-white shadow-sm transition hover:bg-violet-700"
                >
                  确认返回
                </button>
              </div>
            </div>
          </div>
        </ModalPortal>
      )}
    </div>
  );
}
