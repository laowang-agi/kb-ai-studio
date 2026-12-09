import { useEffect, useState } from 'react';
import { AlertCircle, Link as LinkIcon, Loader2, RotateCw, Wand2 } from 'lucide-react';
import { useToast } from '../../../../feedback/ToastContext';
import { useBackendHealth } from '../../../../backend/BackendHealthContext';
import { listRewriteTemplateNames } from '../../../../../api/settings';
import { useCreation } from '../../../CreationContext';
import { useLinkExtract } from '../hooks/useLinkExtract';
import { useCreationManagementNav } from '../hooks/useCreationManagementNav';
import CopyEditor from '../shared/CopyEditor';
import SourceBar from '../shared/SourceBar';
import TemplateSelect from '../shared/TemplateSelect';

type Props = {
  onBusyChange?: (busy: boolean) => void;
};

export default function LinkPanel({ onBusyChange }: Props) {
  const { showSuccess, showError } = useToast();
  const { backendReady } = useBackendHealth();
  const { step1, updateStep1, updateDraft } = useCreation();
  const { navigateToManagement } = useCreationManagementNav();

  const [templateNames, setTemplateNames] = useState<string[]>([]);
  const [templateLoading, setTemplateLoading] = useState(false);

  useEffect(() => {
    if (backendReady !== true) return;
    let cancelled = false;
    setTemplateLoading(true);
    listRewriteTemplateNames()
      .then(names => {
        if (cancelled) return;
        setTemplateNames(names);
        if (!step1.selectedRewriteTemplateName && names.length > 0) {
          updateStep1({ selectedRewriteTemplateName: names[0] });
        }
      })
      .catch(err => { if (!cancelled) showError(`加载仿写模板失败: ${err.message}`); })
      .finally(() => { if (!cancelled) setTemplateLoading(false); });
    return () => { cancelled = true; };
  }, [backendReady]); // eslint-disable-line react-hooks/exhaustive-deps

  const { draft, launchExtract, launchRewriteOnly, isBusy } = useLinkExtract({ showError, showSuccess });

  useEffect(() => { onBusyChange?.(isBusy); }, [isBusy, onBusyChange]);

  const canSubmit = backendReady === true && !isBusy && step1.linkUrl.trim().length > 0;
  const hasResult = Boolean(draft.originalText.trim() || draft.rewriteText.trim());
  const hasEditorContext = hasResult || draft.extractStatus === 'success' || draft.rewriteStatus === 'success';
  const extracting = draft.extractStatus === 'processing';
  const rewriting = draft.rewriteStatus === 'processing';
  const extractFailed = draft.extractStatus === 'error' && !hasResult;

  function resetToExtractForm() {
    updateDraft('link', {
      originalText: '',
      rewriteText: '',
      platform: '',
      extractStatus: 'idle',
      rewriteStatus: 'idle',
      extractError: '',
      rewriteError: '',
      extractTaskId: null,
      rewriteTaskId: null,
    });
    updateStep1({ finalCopySource: 'link_original' });
  }

  // ===== 空态：居中输入 hero =====
  if (!hasEditorContext && !extracting && !rewriting && !extractFailed) {
    return (
      <div className="flex flex-1 min-h-0 flex-col items-center justify-center px-8">
        <div className="w-full max-w-[660px]">
          <div className="mb-6 text-center">
            <div className="mx-auto mb-3 flex h-16 w-16 items-center justify-center rounded-2xl border border-violet-100 bg-violet-50 text-2xl text-violet-500">
              <LinkIcon size={26} />
            </div>
            <h3 className="text-lg font-black text-slate-800">从链接提取文案</h3>
            <p className="mt-1.5 text-[13px] text-slate-400">粘贴抖音 / 快手 / 小红书分享链接，AI 自动提取原文并仿写</p>
          </div>
          <div className="flex items-center gap-2 rounded-xl border border-slate-200 bg-white px-4 py-3 shadow-sm transition focus-within:border-violet-300">
            <LinkIcon size={16} className="shrink-0 text-slate-400" />
            <input
              type="text"
              value={step1.linkUrl}
              onChange={e => updateStep1({ linkUrl: e.target.value })}
              onKeyDown={e => { if (e.key === 'Enter' && canSubmit) void launchExtract(); }}
              placeholder="https://v.douyin.com/..."
              className="min-w-0 flex-1 bg-transparent text-sm text-slate-800 outline-none placeholder:text-slate-300"
            />
          </div>
          <div className="mt-3 flex items-center gap-2">
            <TemplateSelect
              value={step1.selectedRewriteTemplateName}
              options={templateNames}
              placeholder="不使用模板"
              onChange={v => updateStep1({ selectedRewriteTemplateName: v })}
              onManage={() => void navigateToManagement('/settings?section=templates&tab=rewrite')}
              manageLabel="模板库管理"
              disabled={isBusy}
              loading={templateLoading}
            />
            <div className="flex-1" />
            <button
              type="button"
              onClick={() => void launchExtract()}
              disabled={!canSubmit}
              className="flex h-11 items-center gap-2 rounded-xl bg-gradient-to-r from-violet-500 to-purple-500 px-7 text-[14px] font-bold text-white shadow-lg shadow-violet-500/30 transition hover:-translate-y-0.5 disabled:cursor-not-allowed disabled:from-slate-100 disabled:to-slate-100 disabled:text-slate-400 disabled:shadow-none disabled:hover:translate-y-0"
            >
              <Wand2 size={16} /> 一键提取并仿写
            </button>
          </div>
          <p className="mt-4 text-center text-[11px] font-medium text-slate-300">
            也可切到“自定义文案”直接手写，或用“AI 选题”生成灵感
          </p>
        </div>
      </div>
    );
  }

  // ===== 结果 / 处理中 / 失败：来源细条 + 文案区 =====
  return (
    <div className="flex flex-1 min-h-0 flex-col overflow-hidden">
      <SourceBar
        className="mx-7 mt-4"
        icon={<LinkIcon size={13} />}
        label={draft.platform ? `${draft.platform}链接` : '链接'}
        detail={step1.linkUrl}
        meta={step1.selectedRewriteTemplateName ? `模板：${step1.selectedRewriteTemplateName}` : '不使用模板'}
        actions={
          <button
            type="button"
            onClick={resetToExtractForm}
            disabled={isBusy}
            className="flex h-8 shrink-0 items-center gap-1.5 rounded-lg px-3 text-[12px] font-bold text-slate-500 transition hover:bg-white hover:text-violet-600 disabled:opacity-40 disabled:cursor-not-allowed"
          >
            <RotateCw size={12} /> 重新提取
          </button>
        }
      />

      <div className="flex flex-1 min-h-0 px-7 py-4">
        {extracting || (rewriting && !draft.rewriteText.trim()) ? (
          <div className="flex flex-1 min-h-0 flex-col items-center justify-center rounded-2xl border border-violet-200 bg-white text-center ring-1 ring-violet-100">
            <div className="mb-3 flex h-14 w-14 items-center justify-center rounded-full border border-violet-100 bg-violet-50 text-violet-500">
              <Loader2 size={22} className="animate-spin" />
            </div>
            <div className="text-[14px] font-bold text-slate-700">{extracting ? '正在提取原文，请稍候…' : 'AI 正在仿写…'}</div>
            <div className="mt-1 text-[12px] text-slate-400">{extracting ? '提取完成后会自动按所选模板仿写' : '稍候即可在下方查看并编辑'}</div>
          </div>
        ) : extractFailed ? (
          <div className="flex flex-1 min-h-0 flex-col items-center justify-center rounded-2xl border border-rose-200 bg-rose-50/30 px-6 text-center">
            <div className="mb-3 flex h-14 w-14 items-center justify-center rounded-full border border-rose-200 bg-rose-50 text-rose-500">
              <AlertCircle size={22} />
            </div>
            <div className="text-[14px] font-black text-slate-800">提取失败</div>
            <div className="mt-1 max-w-[420px] text-[12px] text-slate-500">{draft.extractError || '链接无法访问或内容已失效，请检查链接后重试。'}</div>
            <button
              type="button"
              onClick={() => void launchExtract()}
              className="mt-4 flex h-10 items-center gap-2 rounded-xl bg-gradient-to-r from-violet-500 to-purple-500 px-5 text-[13px] font-bold text-white shadow-lg shadow-violet-500/30 transition hover:-translate-y-0.5"
            >
              <RotateCw size={14} /> 重新提取
            </button>
          </div>
        ) : (
          <CopyEditor
            mode="link"
            draft={draft}
            platformChip={draft.platform || null}
            finalSource={step1.finalCopySource}
            busy={isBusy}
            onChangeOriginal={v => {
              updateDraft('link', { originalText: v });
              updateStep1({ finalCopySource: 'link_original' });
            }}
            onChangeRewrite={v => {
              updateDraft('link', { rewriteText: v });
              updateStep1({ finalCopySource: 'link_rewrite' });
            }}
            onSetFinal={source => updateStep1({ finalCopySource: source })}
            onRegenerate={() => void launchRewriteOnly()}
          />
        )}
      </div>

      {draft.rewriteStatus === 'error' && draft.rewriteText.trim() === '' && hasResult && (
        <div className="mx-7 mb-4 flex items-center gap-1.5 rounded-lg border border-rose-100 bg-rose-50/60 px-3 py-2 text-[12px] font-bold text-rose-600">
          <AlertCircle size={13} /> {draft.rewriteError || '仿写失败'}
          <button type="button" onClick={() => void launchRewriteOnly()} className="ml-2 underline hover:text-rose-700">重新仿写</button>
        </div>
      )}
    </div>
  );
}
