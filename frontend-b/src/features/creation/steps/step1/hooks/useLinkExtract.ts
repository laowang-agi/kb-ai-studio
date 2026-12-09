import { useRef } from 'react';
import { extractTextFromLink, rewriteText, type ExtractResult } from '../../../../../api/extract';
import { getRewriteTemplate } from '../../../../../api/settings';
import { useCreation, type ExtractModeDraft } from '../../../CreationContext';
import { formatTaskPollErrorDetail, useTaskPolling } from '../../../../tasks/useTaskPolling';
import { requireProjectName } from './projectGuard';

const POLL_INTERVAL_MS = 1500;

type Options = {
  onSuccess?: (text: string) => void;
  onError?: (msg: string) => void;
  showError: (msg: string) => void;
  showSuccess: (msg: string) => void;
};

/** Step 1 链接模式抽取 + 自动仿写。封装 task 提交、轮询、状态 → drafts.link */
export function useLinkExtract(opts: Options) {
  const { step1, projectName, updateDraft, updateStep1, markStep1Dirty } = useCreation();
  const draft = step1.drafts.link;
  const optsRef = useRef(opts);
  optsRef.current = opts;

  // 抽取轮询
  useTaskPolling<ExtractResult>({
    taskId: draft.extractTaskId,
    intervalMs: POLL_INTERVAL_MS,
    onTask: (task) => {
        if (task.status === 'pending' || task.status === 'running') return;

        if (task.status === 'completed' && task.result?.text) {
          const text = task.result.text;
          const platform = task.result.platform ?? '';
          updateDraft('link', {
            originalText: text,
            platform,
            extractStatus: 'success',
            extractError: '',
            extractTaskId: null,
          });
          markStep1Dirty(true);
          optsRef.current.showSuccess('已提取原文，开始仿写');
          // 抽取成功 → 自动仿写（如果选了模板）
          void launchRewrite(text);
        } else {
          const msg = (task.result as any)?.error || task.error || '提取任务失败';
          updateDraft('link', { extractStatus: 'error', extractError: msg, extractTaskId: null });
          optsRef.current.showError(msg);
        }
    },
    onNoticeablePollError: (error) => {
      optsRef.current.showError(`链接提取任务状态查询失败，正在重试中${formatTaskPollErrorDetail(error)}`);
    },
  });

  // 仿写轮询
  useTaskPolling<string>({
    taskId: draft.rewriteTaskId,
    intervalMs: POLL_INTERVAL_MS,
    onTask: (task) => {
        if (task.status === 'pending' || task.status === 'running') return;

        if (task.status === 'completed' && task.result) {
          const text = String(task.result);
          updateDraft('link', {
            rewriteText: text,
            rewriteStatus: 'success',
            rewriteError: '',
            rewriteTaskId: null,
          });
          updateStep1({ finalCopySource: 'link_rewrite' });
          markStep1Dirty(true);
          optsRef.current.showSuccess('仿写完成');
          optsRef.current.onSuccess?.(text);
        } else {
          const msg = (task.result as any)?.error || task.error || '仿写任务失败';
          updateDraft('link', { rewriteStatus: 'error', rewriteError: msg, rewriteTaskId: null });
          optsRef.current.showError(msg);
        }
    },
    onNoticeablePollError: (error) => {
      optsRef.current.showError(`链接仿写任务状态查询失败，正在重试中${formatTaskPollErrorDetail(error)}`);
    },
  });

  async function launchExtract() {
    const currentProjectName = requireProjectName(projectName, optsRef.current.showError);
    if (!currentProjectName) return;
    if (!step1.linkUrl.trim()) {
      optsRef.current.showError('请粘贴目标视频链接');
      return;
    }
    updateDraft('link', {
      extractStatus: 'processing',
      extractError: '',
      rewriteStatus: 'idle',
      rewriteError: '',
    });
    try {
      const task = await extractTextFromLink({
        url: step1.linkUrl.trim(),
        projectName: currentProjectName,
      });
      updateDraft('link', { extractTaskId: task.task_id });
    } catch (err: any) {
      updateDraft('link', { extractStatus: 'error', extractError: err?.message || '提取任务提交失败' });
      optsRef.current.showError(err?.message || '提取任务提交失败');
    }
  }

  async function launchRewrite(sourceText: string) {
    const currentProjectName = requireProjectName(projectName, optsRef.current.showError);
    if (!currentProjectName) return;
    if (!sourceText.trim()) return;
    let templateContent: string | undefined;
    if (step1.selectedRewriteTemplateName) {
      try {
        const tpl = await getRewriteTemplate(step1.selectedRewriteTemplateName);
        templateContent = tpl.content || undefined;
      } catch { /* fallback：无模板继续 */ }
    }
    updateDraft('link', { rewriteStatus: 'processing', rewriteError: '' });
    try {
      const task = await rewriteText({
        text: sourceText,
        template: templateContent,
        project_name: currentProjectName,
        step_key: 'step1_copywriting',
      });
      updateDraft('link', { rewriteTaskId: task.task_id });
    } catch (err: any) {
      updateDraft('link', { rewriteStatus: 'error', rewriteError: err?.message || '仿写任务提交失败' });
      optsRef.current.showError(err?.message || '仿写任务提交失败');
    }
  }

  return {
    draft,
    launchExtract,
    /** 仅手动重新仿写当前 original */
    launchRewriteOnly: () => launchRewrite(draft.originalText),
    isBusy: draft.extractStatus === 'processing' || draft.rewriteStatus === 'processing',
  } satisfies {
    draft: ExtractModeDraft;
    launchExtract: () => Promise<void>;
    launchRewriteOnly: () => Promise<void>;
    isBusy: boolean;
  };
}
