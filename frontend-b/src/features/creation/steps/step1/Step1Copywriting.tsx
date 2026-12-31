import { useEffect, useMemo, useState } from 'react';
import { AlertCircle, ArrowRight, Check, FileText, Languages, ShieldCheck } from 'lucide-react';
import { useToast } from '../../../feedback/ToastContext';
import { updateProjectStep } from '../../../../api/project';
import ConfirmDialogB from '../../../feedback/ConfirmDialogB';
import {
  resolveSelectedFinalText,
  useCreation,
  type ExtractMode,
  type FinalCopySource,
  type Step1State,
} from '../../CreationContext';
import { serializeStep1, useStep1Persistence } from './hooks/useStep1Persistence';
import { useTitleTopics } from './hooks/useTitleTopics';
import { useCopyReview } from './hooks/useCopyReview';
import LinkPanel from './panels/LinkPanel';
import CustomPanel from './panels/CustomPanel';
import UploadPanel from './panels/UploadPanel';
import TopicPanel from './panels/TopicPanel';
import TitleTopicsBar from './shared/TitleTopicsBar';
import ForbiddenCheckModal from './shared/ForbiddenCheckModal';
import TranslationModal from './shared/TranslationModal';

type Props = {
  onBusyChange?: (busy: boolean, message?: { title: string; detail: string }) => void;
};

const SOURCE_SHORT_LABEL: Record<FinalCopySource, string> = {
  link_original: '链接 · 原文',
  link_rewrite: 'AI 仿写',
  video_original: '视频 · 原文',
  video_rewrite: 'AI 仿写',
  audio_original: '音频 · 原文',
  audio_rewrite: 'AI 仿写',
  custom: '自定义 · 原稿',
  custom_rewrite: '自定义 · AI 仿写',
  topic: 'AI 选题',
};

export default function Step1Copywriting({ onBusyChange }: Props) {
  const { showError, showInfo } = useToast();
  const { step1, projectName, requestProjectCreation, goToNextStep, markStep1Dirty, updateStep1 } = useCreation();
  useStep1Persistence();
  const [panelBusy, setPanelBusy] = useState(false);
  const [nextSaving, setNextSaving] = useState(false);
  const [uncheckedConfirmOpen, setUncheckedConfirmOpen] = useState(false);
  const { generating: titleBusy, generate: generateTitleTopics } = useTitleTopics({ showError, showSuccess: showInfo });
  const resolved = resolveSelectedFinalText(step1);
  const finalText = resolved.text;
  const review = useCopyReview({
    finalText,
    finalSource: resolved.source,
    showError,
    showSuccess: showInfo,
  });

  const handleBusyChange = (busy: boolean) => {
    setPanelBusy(busy);
  };

  const normalizedFinalText = finalText.trim();
  const hasContent = finalText.trim().length > 0;
  const normalizedLastCheckedText = step1.lastCheckedFinalCopyText.trim();
  const forbiddenChecked = Boolean(normalizedFinalText && normalizedLastCheckedText === normalizedFinalText);
  const forbiddenStale = Boolean(normalizedFinalText && normalizedLastCheckedText && normalizedLastCheckedText !== normalizedFinalText);
  const normalizedLastTranslatedText = step1.lastTranslatedFinalCopyText.trim();
  const translatedChecked = Boolean(normalizedFinalText && normalizedLastTranslatedText === normalizedFinalText);
  const translatedStale = Boolean(normalizedFinalText && normalizedLastTranslatedText && normalizedLastTranslatedText !== normalizedFinalText);
  const hasGeneratedTitleAssets = Boolean(step1.generatedTitle.trim() || step1.generatedTopics.length);
  const titleStale = Boolean(
    normalizedFinalText &&
    step1.titleSourceText.trim() &&
    step1.titleSourceText.trim() !== normalizedFinalText,
  );
  const nextWarnings = useMemo(() => {
    const warnings: string[] = [];
    if (!hasGeneratedTitleAssets) warnings.push('还没有生成标题/话题，需要手动点击生成。');
    else if (titleStale) warnings.push('文案内容已变化，当前标题/话题需要重新生成。');
    if (!forbiddenChecked) warnings.push(forbiddenStale ? '文案已修改，违禁词检查需要重查。' : '当前文案还没有做违禁词检查。');
    if (normalizedLastTranslatedText && !translatedChecked) warnings.push(translatedStale ? '文案已修改，翻译结果需要重译。' : '当前文案还没有采用翻译结果。');
    return warnings;
  }, [forbiddenChecked, forbiddenStale, hasGeneratedTitleAssets, normalizedLastTranslatedText, titleStale, translatedChecked, translatedStale]);
  const mode = step1.extractMode;

  const currentSourceFailed = (() => {
    if (mode === 'link' || mode === 'video' || mode === 'audio') {
      const draft = step1.drafts[mode];
      return draft.extractStatus === 'error' || draft.rewriteStatus === 'error';
    }
    if (mode === 'custom') return step1.customRewriteStatus === 'error';
    if (mode === 'topic') return step1.topic.ideasStatus === 'error' || step1.topic.copyStatus === 'error';
    return false;
  })();
  const showError_ = !hasContent && currentSourceFailed;
  const currentSourceBusy = (() => {
    if (mode === 'link' || mode === 'video' || mode === 'audio') {
      const draft = step1.drafts[mode];
      return draft.extractStatus === 'processing'
        || draft.rewriteStatus === 'processing'
        || Boolean(draft.extractTaskId)
        || Boolean(draft.rewriteTaskId);
    }
    if (mode === 'custom') return step1.customRewriteStatus === 'processing' || Boolean(step1.customRewriteTaskId);
    if (mode === 'topic') {
      return step1.topic.ideasStatus === 'processing'
        || step1.topic.copyStatus === 'processing'
        || Boolean(step1.topic.ideasTaskId)
        || Boolean(step1.topic.copyTaskId);
    }
    return false;
  })();
  const stepBusy = panelBusy || currentSourceBusy || titleBusy;
  const stepBusyMessage = useMemo(() => getStep1BusyMessage(mode, step1, titleBusy), [mode, step1, titleBusy]);

  useEffect(() => {
    onBusyChange?.(stepBusy, stepBusy ? stepBusyMessage : undefined);
  }, [onBusyChange, stepBusy, stepBusyMessage]);

  useEffect(() => {
    if (!normalizedFinalText && (step1.lastCheckedFinalCopyText || step1.lastTranslatedFinalCopyText)) {
      updateStep1({ lastCheckedFinalCopyText: '', lastTranslatedFinalCopyText: '' });
    }
  }, [normalizedFinalText, step1.lastCheckedFinalCopyText, step1.lastTranslatedFinalCopyText, updateStep1]);

  async function persistAndGoNext() {
    if (nextSaving) return;
    if (!projectName) {
      requestProjectCreation();
      showError('请先新建项目，当前文案会在创建项目后保存');
      return;
    }

    setNextSaving(true);
    try {
      await updateProjectStep(projectName, {
        step_key: 'step1_copywriting',
        updates: serializeStep1(step1, true),
      });
      markStep1Dirty(false);
    } catch (error) {
      showError(error instanceof Error ? error.message : '保存当前步骤失败');
      setNextSaving(false);
      return;
    }
    setNextSaving(false);
    goToNextStep();
  }

  async function handleNext() {
    if (!hasContent) {
      showError('请先准备好最终文案');
      return;
    }
    if (stepBusy) {
      showError('当前还有任务在运行，完成后再进入下一步');
      return;
    }
    if (nextWarnings.length > 0) {
      setUncheckedConfirmOpen(true);
      return;
    }
    await persistAndGoNext();
  }

  return (
    <div className="flex flex-col flex-1 min-h-0 overflow-hidden">
      <div className="flex flex-1 min-h-0 flex-col overflow-hidden">
        {mode === 'link' && <LinkPanel onBusyChange={handleBusyChange} />}
        {mode === 'custom' && <CustomPanel />}
        {mode === 'video' && <UploadPanel mode="video" onBusyChange={handleBusyChange} />}
        {mode === 'audio' && <UploadPanel mode="audio" onBusyChange={handleBusyChange} />}
        {mode === 'topic' && <TopicPanel />}
      </div>

      {hasContent && (
        <div className="shrink-0 border-t border-slate-200/70 bg-white pt-3">
          <TitleTopicsBar busy={titleBusy} stale={titleStale} onRegenerate={() => void generateTitleTopics(finalText)} />
        </div>
      )}

      <div className="shrink-0 border-t border-slate-200/70 bg-white px-7 py-3.5">
        <div className="flex min-h-10 items-center gap-4">
          {showError_ ? (
            <div className="flex min-w-0 flex-1 items-center gap-1.5">
              <AlertCircle size={14} className="shrink-0 text-rose-500" />
              <span className="min-w-0 truncate text-[13px] font-extrabold text-rose-500">提取失败，请重试</span>
            </div>
          ) : (
            <div className="flex min-w-0 flex-1 items-center gap-2">
              <FileText size={14} className={hasContent ? 'text-violet-500' : 'text-slate-300'} />
              <span className={`shrink-0 text-sm font-bold ${hasContent ? 'text-slate-800' : 'text-slate-400'}`}>
                {hasContent ? '最终文案' : '最终文案 · 待生成'}
              </span>
              {hasContent ? (
                <>
                  <span className="relative h-3 w-3 shrink-0 rounded-full bg-emerald-500">
                    <Check size={8} strokeWidth={3} className="absolute left-1/2 top-1/2 -translate-x-1/2 -translate-y-1/2 text-white" />
                  </span>
                  <span className="min-w-0 truncate text-[12px] font-medium text-slate-400">
                    {`来自 ${SOURCE_SHORT_LABEL[resolved.source]}${translatedChecked ? ' · 已采用译文' : ''} · ${finalText.length} 字`}
                  </span>
                </>
              ) : null}
            </div>
          )}
          <button
            type="button"
            disabled={!hasContent}
            onClick={review.openForbidden}
            title={
              forbiddenChecked
                ? '当前最终文案已完成违禁词检查；可点击重新检查'
                : forbiddenStale
                  ? '最终文案已修改，需要重新检查'
                  : '当前最终文案尚未做违禁词检查'
            }
            className={`flex h-9 items-center gap-1.5 rounded-lg px-3 text-[13px] font-bold transition disabled:text-slate-300 disabled:hover:bg-transparent ${
              forbiddenChecked
                ? 'bg-emerald-50 text-emerald-600 hover:bg-emerald-100'
                : forbiddenStale
                  ? 'bg-amber-50 text-amber-600 hover:bg-amber-100'
                : 'text-slate-500 hover:bg-violet-50 hover:text-violet-600'
            }`}
          >
            <ShieldCheck size={14} /> {forbiddenChecked ? '已检查' : forbiddenStale ? '需重查' : '违禁词检查'}
          </button>
          <button
            type="button"
            disabled={!hasContent}
            onClick={review.openTranslate}
            title={
              translatedChecked
                ? '当前最终文案来自翻译/方言改写'
                : translatedStale
                  ? '最终文案已修改，需要重新翻译'
                  : '当前最终文案未采用翻译结果'
            }
            className={`flex h-9 items-center gap-1.5 rounded-lg px-3 text-[13px] font-bold transition disabled:text-slate-300 disabled:hover:bg-transparent ${
              translatedChecked
                ? 'bg-sky-50 text-sky-600 hover:bg-sky-100'
                : translatedStale
                  ? 'bg-amber-50 text-amber-600 hover:bg-amber-100'
                : 'text-slate-500 hover:bg-violet-50 hover:text-violet-600'
            }`}
          >
            <Languages size={14} /> {translatedChecked ? '已翻译' : translatedStale ? '需重译' : '快速翻译'}
          </button>
          <button
            type="button"
            onClick={handleNext}
            disabled={!hasContent || stepBusy || nextSaving}
            className={`flex h-10 items-center gap-2 rounded-xl px-5 text-[13px] font-bold transition ${
              hasContent && !stepBusy && !nextSaving
                ? 'bg-gradient-to-r from-violet-500 to-purple-500 text-white shadow-lg shadow-violet-500/30 hover:-translate-y-0.5'
                : 'cursor-not-allowed bg-slate-100 text-slate-400'
            }`}
          >
            {nextSaving ? '保存中...' : '下一步：配音定制'} <ArrowRight size={14} />
          </button>
        </div>
      </div>

      <ForbiddenCheckModal {...review.forbidden} />
      <TranslationModal {...review.translate} />
      <ConfirmDialogB
        open={uncheckedConfirmOpen}
        title="进入下一步前还有待确认项"
        description={(
          <div className="space-y-2">
            <p>这些项目不会自动处理，请确认是否继续：</p>
            <ul className="list-disc space-y-1 pl-5">
              {nextWarnings.map((item) => (
                <li key={item}>{item}</li>
              ))}
            </ul>
          </div>
        )}
        confirmLabel="仍然继续"
        cancelLabel="返回处理"
        secondaryAction={!forbiddenChecked ? {
          label: (
            <>
              <ShieldCheck size={14} />
              立即检测违禁词
            </>
          ),
          onClick: () => {
            setUncheckedConfirmOpen(false);
            review.openForbidden();
          },
        } : undefined}
        onConfirm={async () => {
          setUncheckedConfirmOpen(false);
          await persistAndGoNext();
        }}
        onCancel={() => setUncheckedConfirmOpen(false)}
      />
    </div>
  );
}

function getStep1BusyMessage(
  mode: ExtractMode,
  step1: Step1State,
  titleBusy: boolean,
) {
  if (titleBusy) {
    return {
      title: '正在生成标题与话题',
      detail: '系统正在基于当前最终文案生成视频标题和话题标签，请稍候。',
    };
  }

  if (mode === 'topic') {
    if (step1.topic.copyStatus === 'processing' || step1.topic.copyTaskId) {
      return {
        title: '正在生成文案',
        detail: 'AI 正在根据选题和文案风格模板生成最终文案，完成前请不要切换或修改内容。',
      };
    }
    if (step1.topic.ideasStatus === 'processing' || step1.topic.ideasTaskId) {
      return {
        title: '正在生成选题',
        detail: 'AI 正在生成候选选题，完成前请保持当前页面。',
      };
    }
  }

  if (mode === 'custom' && (step1.customRewriteStatus === 'processing' || step1.customRewriteTaskId)) {
    return {
      title: '正在仿写文案',
      detail: 'AI 正在基于你的原稿生成仿写版本，请稍候。',
    };
  }

  if (mode === 'link' || mode === 'video' || mode === 'audio') {
    const draft = step1.drafts[mode];
    if (draft.extractStatus === 'processing' || draft.extractTaskId) {
      return {
        title: mode === 'link' ? '正在提取链接内容' : mode === 'video' ? '正在提取视频内容' : '正在提取音频内容',
        detail: '系统正在读取素材并准备原始文案，完成前请不要切换或修改当前步骤。',
      };
    }
    if (draft.rewriteStatus === 'processing' || draft.rewriteTaskId) {
      return {
        title: '正在仿写文案',
        detail: 'AI 正在按所选模板生成仿写文案，完成前请不要切换或修改内容。',
      };
    }
  }

  return {
    title: '处理中',
    detail: '当前步骤正在处理，请稍候。',
  };
}
