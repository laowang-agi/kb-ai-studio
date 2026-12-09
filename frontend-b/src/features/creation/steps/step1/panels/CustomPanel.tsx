import { useEffect, useRef, useState, type ReactNode } from 'react';
import { AlertCircle, CircleCheck, Columns2, Loader2, Pen, RefreshCw, Wand2 } from 'lucide-react';
import { rewriteText } from '../../../../../api/extract';
import { getRewriteTemplate, listRewriteTemplateNames } from '../../../../../api/settings';
import { useToast } from '../../../../feedback/ToastContext';
import { useCreation, type FinalCopySource } from '../../../CreationContext';
import { formatTaskPollErrorDetail, useTaskPolling } from '../../../../tasks/useTaskPolling';
import { requireProjectName } from '../hooks/projectGuard';
import { useCreationManagementNav } from '../hooks/useCreationManagementNav';
import { COPY_TEXT_LIMIT } from '../shared/copyLimits';
import TemplateSelect from '../shared/TemplateSelect';
import UseAsFinalPill from '../shared/UseAsFinalPill';

type ViewMode = 'original' | 'rewrite' | 'compare';

const POLL_INTERVAL_MS = 1500;

export default function CustomPanel() {
  const { showError, showInfo } = useToast();
  const { step1, projectName, updateStep1, markStep1Dirty } = useCreation();
  const { navigateToManagement } = useCreationManagementNav();
  const [view, setView] = useState<ViewMode>(step1.customRewriteText.trim() ? 'rewrite' : 'original');
  const [templates, setTemplates] = useState<string[]>([]);
  const [templatesLoading, setTemplatesLoading] = useState(false);
  const taskId = step1.customRewriteTaskId;
  const toastRef = useRef({ showError, showInfo });
  toastRef.current = { showError, showInfo };

  const busy = step1.customRewriteStatus === 'processing';
  const currentText = view === 'rewrite' ? step1.customRewriteText : step1.customText;
  const currentSource: FinalCopySource = view === 'rewrite' ? 'custom_rewrite' : 'custom';
  const isCurrentFinal = step1.finalCopySource === currentSource;

  useEffect(() => {
    let cancelled = false;
    setTemplatesLoading(true);
    listRewriteTemplateNames()
      .then(names => {
        if (!cancelled) setTemplates(names);
      })
      .catch(() => {
        if (!cancelled) setTemplates([]);
      })
      .finally(() => {
        if (!cancelled) setTemplatesLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  useTaskPolling<string>({
    taskId,
    intervalMs: POLL_INTERVAL_MS,
    onTask: (task) => {
      if (task.status === 'pending' || task.status === 'running') return;

      if (task.status === 'completed' && task.result) {
        updateStep1({
          customRewriteText: String(task.result),
          customRewriteStatus: 'success',
          customRewriteError: '',
          customRewriteTaskId: null,
          finalCopySource: 'custom_rewrite',
        });
        setView('rewrite');
        markStep1Dirty(true);
        toastRef.current.showInfo('自定义文案已完成 AI 仿写');
      } else {
        const message = task.error || 'AI 仿写失败';
        updateStep1({ customRewriteStatus: 'error', customRewriteError: message, customRewriteTaskId: null });
        toastRef.current.showError(message);
      }
    },
    onNoticeablePollError: (error) => {
      toastRef.current.showError(`AI 仿写任务状态查询失败，正在重试中${formatTaskPollErrorDetail(error)}`);
    },
  });

  async function launchRewrite() {
    const currentProjectName = requireProjectName(projectName, showError);
    if (!currentProjectName) return;
    const sourceText = step1.customText.trim();
    if (!sourceText) {
      showError('请先输入自定义文案');
      return;
    }

    let templateContent: string | undefined;
    if (step1.selectedRewriteTemplateName) {
      try {
        const tpl = await getRewriteTemplate(step1.selectedRewriteTemplateName);
        templateContent = tpl.content || undefined;
      } catch {
        templateContent = undefined;
      }
    }

    updateStep1({ customRewriteStatus: 'processing', customRewriteError: '', customRewriteTaskId: null });
    try {
      const task = await rewriteText({
        text: sourceText,
        template: templateContent,
        project_name: currentProjectName,
        step_key: 'step1_copywriting',
      });
      updateStep1({ customRewriteTaskId: task.task_id });
    } catch (error) {
      updateStep1({
        customRewriteStatus: 'error',
        customRewriteError: error instanceof Error ? error.message : 'AI 仿写提交失败',
      });
      showError(error instanceof Error ? error.message : 'AI 仿写提交失败');
    }
  }

  function updateCurrentText(value: string) {
    if (view === 'rewrite') {
      updateStep1({ customRewriteText: value, finalCopySource: 'custom_rewrite' });
    } else {
      updateStep1({ customText: value, finalCopySource: 'custom' });
    }
  }

  return (
    <div className="flex flex-1 min-h-0 flex-col px-7 py-4">
      <div className="flex h-full min-h-0 flex-col overflow-hidden rounded-2xl border border-violet-200 bg-white ring-1 ring-violet-100">
        <div className="flex shrink-0 items-center justify-between gap-3 border-b border-slate-100 px-4 py-2.5">
          <div className="inline-flex items-center gap-0.5 rounded-lg bg-slate-100 p-0.5">
            <ViewTab label="我的原稿" active={view === 'original'} onClick={() => setView('original')} />
            <ViewTab label="AI 仿写" active={view === 'rewrite'} onClick={() => setView('rewrite')} />
            <ViewTab label="对比" icon={<Columns2 size={12} />} active={view === 'compare'} onClick={() => setView('compare')} />
          </div>
          <div className="flex items-center gap-2">
            {step1.customRewriteStatus === 'error' && (
              <span className="hidden items-center gap-1 text-[11px] font-bold text-rose-500 md:flex">
                <AlertCircle size={12} /> {step1.customRewriteError || '仿写失败'}
              </span>
            )}
            <TemplateSelect
              value={step1.selectedRewriteTemplateName}
              options={templates}
              loading={templatesLoading}
              placeholder="不使用模板"
              variant="toolbar"
              onChange={(value) => updateStep1({ selectedRewriteTemplateName: value })}
              onManage={() => void navigateToManagement('/settings?section=templates&tab=rewrite')}
            />
            <button
              type="button"
              onClick={() => void launchRewrite()}
              disabled={busy || !step1.customText.trim()}
              className="flex h-9 items-center gap-1.5 rounded-lg bg-gradient-to-r from-violet-500 to-purple-500 px-3.5 text-[12px] font-bold text-white shadow-[0_8px_18px_rgba(139,92,246,0.24)] transition hover:-translate-y-0.5 hover:shadow-[0_10px_24px_rgba(139,92,246,0.32)] disabled:translate-y-0 disabled:cursor-not-allowed disabled:bg-none disabled:bg-slate-100 disabled:text-slate-300 disabled:shadow-none"
            >
              {busy ? <Loader2 size={12} className="animate-spin" /> : step1.customRewriteText ? <RefreshCw size={12} /> : <Wand2 size={12} />}
              {step1.customRewriteText ? '重新仿写' : 'AI 仿写一下'}
            </button>
            {view !== 'compare' && (
              <>
                <span className="rounded-lg border border-slate-200 bg-white px-2 py-1 text-[11px] font-bold text-slate-500">
                  {currentText.length} / {COPY_TEXT_LIMIT}
                </span>
                <button
                  type="button"
                  onClick={() => updateStep1({ finalCopySource: currentSource })}
                  disabled={!currentText.trim()}
                  className={`flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-[11px] font-bold transition disabled:cursor-not-allowed disabled:opacity-40 ${
                    isCurrentFinal
                      ? 'bg-violet-100 text-violet-700'
                      : 'border border-slate-200 bg-white text-slate-500 hover:border-violet-200 hover:text-violet-600'
                  }`}
                >
                  <CircleCheck size={13} /> {isCurrentFinal ? '当前最终文案' : '设为最终文案'}
                </button>
              </>
            )}
          </div>
        </div>

        {view === 'compare' ? (
          <div className="grid min-h-0 flex-1 grid-cols-2 gap-3 p-3">
            <CustomCompareColumn
              title="我的原稿"
              value={step1.customText}
              placeholder="在此输入或粘贴你的文案。"
              selected={step1.finalCopySource === 'custom'}
              disabled={!step1.customText.trim()}
              onChange={(value) => updateStep1({ customText: value })}
              onSelect={() => updateStep1({ finalCopySource: 'custom' })}
            />
            <CustomCompareColumn
              title="AI 仿写"
              value={step1.customRewriteText}
              placeholder={busy ? 'AI 正在仿写...' : '点击「AI 仿写一下」后，结果会显示在这里。'}
              selected={step1.finalCopySource === 'custom_rewrite'}
              disabled={!step1.customRewriteText.trim()}
              onChange={(value) => updateStep1({ customRewriteText: value })}
              onSelect={() => updateStep1({ finalCopySource: 'custom_rewrite' })}
            />
          </div>
        ) : (
          <textarea
            value={currentText}
            maxLength={COPY_TEXT_LIMIT}
            onChange={e => updateCurrentText(e.target.value)}
            readOnly={busy && view === 'rewrite'}
            placeholder={view === 'rewrite'
              ? '点击「AI 仿写一下」后，结果会显示在这里。'
              : '在此输入或粘贴你的文案……\n\n写好后可直接进入下一步，也可以先让 AI 仿写一版再对比选择。'}
            className="custom-scrollbar min-h-0 flex-1 resize-none bg-transparent p-5 text-[14px] leading-relaxed text-slate-700 placeholder-slate-400 outline-none"
          />
        )}
      </div>
    </div>
  );
}

function CustomCompareColumn({
  title,
  value,
  placeholder,
  selected,
  disabled,
  onChange,
  onSelect,
}: {
  title: string;
  value: string;
  placeholder: string;
  selected: boolean;
  disabled?: boolean;
  onChange: (value: string) => void;
  onSelect: () => void;
}) {
  return (
    <div className="flex min-h-0 flex-col overflow-hidden rounded-xl border border-slate-200 bg-slate-50/50">
      <div className="flex shrink-0 items-center justify-between gap-2 border-b border-slate-100 bg-white px-3 py-2">
        <span className="flex items-center gap-2 text-[12px] font-bold text-slate-700">
          <Pen size={13} className="text-violet-500" /> {title}
        </span>
        <UseAsFinalPill selected={selected} disabled={disabled} onClick={onSelect} />
      </div>
      <textarea
        value={value}
        maxLength={COPY_TEXT_LIMIT}
        onChange={event => onChange(event.target.value)}
        placeholder={placeholder}
        className="custom-scrollbar min-h-0 flex-1 resize-none bg-transparent p-4 text-[13px] leading-relaxed text-slate-700 placeholder-slate-400 outline-none"
      />
    </div>
  );
}

function ViewTab({
  label,
  icon,
  active,
  onClick,
}: {
  label: string;
  icon?: ReactNode;
  active: boolean;
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      className={`flex items-center gap-1.5 rounded-md px-3 py-1.5 text-[12px] font-bold transition ${
        active ? 'bg-white text-violet-700 shadow-sm' : 'text-slate-500 hover:text-slate-700'
      }`}
    >
      {icon}
      {label}
    </button>
  );
}
