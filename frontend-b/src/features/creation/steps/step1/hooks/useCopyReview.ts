import { useEffect, useRef, useState } from 'react';
import { checkForbiddenWords, type ForbiddenWordCheckResult } from '../../../../../api/forbiddenWord';
import { updateProjectStep } from '../../../../../api/project';
import { listTargetLanguages, translateText, type TargetLanguage, type TranslationResult } from '../../../../../api/translation';
import { useCreation, type FinalCopySource, type StepStatus } from '../../../CreationContext';
import { formatTaskPollErrorDetail, useTaskPolling } from '../../../../tasks/useTaskPolling';
import { requireProjectName } from './projectGuard';

const POLL_INTERVAL_MS = 1500;

type Options = {
  finalText: string;
  finalSource: FinalCopySource;
  showError: (msg: string) => void;
  showSuccess: (msg: string) => void;
};

function isDialectTranslationTarget(target: Pick<TargetLanguage, 'code' | 'type'> | null | undefined) {
  if (!target) return false;
  return target.type === 'dialect' || String(target.code || '').startsWith('dialect:');
}

function isDialectTranslationResult(result: TranslationResult | null | undefined) {
  if (!result) return false;
  return result.target_type === 'dialect' || String(result.target_code || '').startsWith('dialect:');
}

/** Step 1 文案复核：敏感词排查 + 快速翻译，含提交/轮询/采用写回 */
export function useCopyReview({ finalText, finalSource, showError, showSuccess }: Options) {
  const { projectName, step1, updateDraft, updateStep1, updateTopic, markStep1Dirty } = useCreation();
  const ctxRef = useRef({ finalText, finalSource });
  ctxRef.current = { finalText, finalSource };
  const toastRef = useRef({ showError, showSuccess });
  toastRef.current = { showError, showSuccess };

  function applyText(text: string) {
    switch (ctxRef.current.finalSource) {
      case 'link_original': updateDraft('link', { originalText: text }); break;
      case 'link_rewrite': updateDraft('link', { rewriteText: text }); break;
      case 'video_original': updateDraft('video', { originalText: text }); break;
      case 'video_rewrite': updateDraft('video', { rewriteText: text }); break;
      case 'audio_original': updateDraft('audio', { originalText: text }); break;
      case 'audio_rewrite': updateDraft('audio', { rewriteText: text }); break;
      case 'custom': updateStep1({ customText: text }); break;
      case 'custom_rewrite': updateStep1({ customRewriteText: text }); break;
      case 'topic': updateTopic({ generatedCopy: text }); break;
      default: break;
    }
    markStep1Dirty(true);
  }

  // ===== 敏感词排查 =====
  const [fbOpen, setFbOpen] = useState(false);
  const [fbLoading, setFbLoading] = useState(false);
  const [fbResult, setFbResult] = useState<ForbiddenWordCheckResult | null>(null);
  const [fbSource, setFbSource] = useState('');
  const [fbTaskId, setFbTaskId] = useState<string | null>(null);

  useTaskPolling<ForbiddenWordCheckResult>({
    taskId: fbTaskId,
    intervalMs: POLL_INTERVAL_MS,
    onTask: (task) => {
      if (task.status === 'pending' || task.status === 'running') return;
      if (task.status === 'completed' && task.result) {
        setFbResult(task.result);
      } else {
        toastRef.current.showError(task.error || '敏感词排查失败');
      }
      setFbLoading(false);
      setFbTaskId(null);
    },
    onNoticeablePollError: (error) => {
      toastRef.current.showError(`敏感词排查任务状态查询失败，正在重试中${formatTaskPollErrorDetail(error)}`);
    },
  });

  function openForbidden() {
    const currentProjectName = requireProjectName(projectName, toastRef.current.showError);
    if (!currentProjectName) return;
    const text = ctxRef.current.finalText;
    if (!text.trim()) { toastRef.current.showError('请先准备好最终文案'); return; }
    setFbSource(text);
    setFbResult(null);
    setFbOpen(true);
    setFbLoading(true);
    checkForbiddenWords({ text, project_name: currentProjectName, step_key: 'step1_copywriting' })
      .then(t => setFbTaskId(t.task_id))
      .catch(err => { toastRef.current.showError(err instanceof Error ? err.message : '敏感词排查提交失败'); setFbLoading(false); });
  }

  function acceptForbidden() {
    if (fbResult) {
      const nextText = fbResult.revised_text.trim() || fbSource;
      const shouldKeepTranslatedState = step1.lastTranslatedFinalCopyText.trim() === fbSource.trim()
        && nextText.trim() === fbSource.trim();
      applyText(nextText);
      updateStep1({
        lastCheckedFinalCopyText: nextText,
        lastTranslatedFinalCopyText: shouldKeepTranslatedState ? step1.lastTranslatedFinalCopyText : '',
      });
      toastRef.current.showSuccess(fbResult.is_clean ? '文案已通过敏感词排查' : '已采用替换后文案');
    }
    setFbOpen(false);
  }

  function keepForbiddenOriginal() {
    if (fbResult) {
      updateStep1({ lastCheckedFinalCopyText: fbSource });
      toastRef.current.showSuccess(fbResult.is_clean ? '文案已通过敏感词排查' : '已保留原文，检查状态已记录');
    }
    setFbOpen(false);
  }

  // ===== 快速翻译 =====
  const [trOpen, setTrOpen] = useState(false);
  const [languages, setLanguages] = useState<TargetLanguage[]>([]);
  const [trCode, setTrCode] = useState('');
  const [trStatus, setTrStatus] = useState<StepStatus>('idle');
  const [trResult, setTrResult] = useState<TranslationResult | null>(null);
  const [trSource, setTrSource] = useState('');
  const [trTaskId, setTrTaskId] = useState<string | null>(null);

  useTaskPolling<TranslationResult>({
    taskId: trTaskId,
    intervalMs: POLL_INTERVAL_MS,
    onTask: (task) => {
      if (task.status === 'pending' || task.status === 'running') return;
      if (task.status === 'completed' && task.result) {
        setTrResult(task.result);
        setTrStatus('success');
      } else {
        setTrStatus('error');
        toastRef.current.showError(task.error || '翻译失败');
      }
      setTrTaskId(null);
    },
    onNoticeablePollError: (error) => {
      toastRef.current.showError(`翻译任务状态查询失败，正在重试中${formatTaskPollErrorDetail(error)}`);
    },
  });

  function submitTranslate(code: string, text: string) {
    const currentProjectName = requireProjectName(projectName, toastRef.current.showError);
    if (!currentProjectName) return;
    setTrStatus('processing');
    setTrResult(null);
    translateText({ text, target_language_code: code, project_name: currentProjectName, step_key: 'step1_copywriting' })
      .then(t => setTrTaskId(t.task_id))
      .catch(err => { setTrStatus('error'); toastRef.current.showError(err instanceof Error ? err.message : '翻译提交失败'); });
  }

  function openTranslate() {
    const text = ctxRef.current.finalText;
    if (!text.trim()) { toastRef.current.showError('请先准备好最终文案'); return; }
    setTrSource(text);
    setTrResult(null);
    setTrStatus('idle');
    setTrCode('');
    setTrOpen(true);
    const run = languages.length ? Promise.resolve(languages) : listTargetLanguages();
    run
      .then(langs => {
        setLanguages(langs);
      })
      .catch(err => toastRef.current.showError(err instanceof Error ? err.message : '加载目标语言失败'));
  }

  function changeCode(code: string) {
    setTrCode(code);
    submitTranslate(code, trSource || ctxRef.current.finalText);
  }

  function acceptTranslate() {
    if (trResult?.translated_text) {
      const translated = trResult.translated_text.trim();
      if (!translated) {
        toastRef.current.showError('译文为空，无法采用。');
        return;
      }
      applyText(translated);
      updateStep1({
        lastCheckedFinalCopyText: step1.lastCheckedFinalCopyText.trim() === translated ? step1.lastCheckedFinalCopyText : '',
        lastTranslatedFinalCopyText: translated,
      });
      const isDialectResult = isDialectTranslationResult(trResult);
      toastRef.current.showSuccess(`已采用${trResult.target_name}${isDialectResult ? '方言文案' : '译文'}`);
      if (projectName) {
        const updates = isDialectResult || trResult.target_code !== 'zh'
          ? { engine: 'cosyvoice3' }
          : null;
        if (updates) {
          void updateProjectStep(projectName, { step_key: 'step2_tts', updates })
            .then(() => {
              toastRef.current.showSuccess('已自动切换为TTS方案二 · 全球语言');
            })
            .catch(() => { /* 不阻断采用译文，下一步仍可手动选择 */ });
        }
      }
    }
    setTrOpen(false);
  }

  return {
    openForbidden,
    openTranslate,
    forbidden: {
      open: fbOpen,
      sourceText: fbSource,
      loading: fbLoading,
      result: fbResult,
      onAccept: acceptForbidden,
      onKeepOriginal: keepForbiddenOriginal,
      onClose: () => setFbOpen(false),
    },
    translate: {
      open: trOpen,
      sourceText: trSource,
      languages,
      selectedCode: trCode,
      status: trStatus,
      result: trResult,
      onChangeCode: changeCode,
      onAccept: acceptTranslate,
      onClose: () => { if (trStatus !== 'processing') setTrOpen(false); },
    },
  };
}
