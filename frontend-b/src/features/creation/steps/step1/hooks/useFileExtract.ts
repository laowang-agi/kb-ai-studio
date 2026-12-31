import { useRef, useState } from 'react';
import { extractTextFromAudio, extractTextFromVideo, rewriteText, type ExtractResult } from '../../../../../api/extract';
import type { UploadProgressInfo } from '../../../../../api/client';
import { getRewriteTemplate } from '../../../../../api/settings';
import { useCreation, type ExtractModeDraft, type FinalCopySource } from '../../../CreationContext';
import { formatTaskPollErrorDetail, useTaskPolling } from '../../../../tasks/useTaskPolling';
import { requireProjectName } from './projectGuard';

const POLL_INTERVAL_MS = 1500;

type Mode = 'video' | 'audio';
type Options = {
  showError: (msg: string) => void;
  showSuccess: (msg: string) => void;
  onUploadStart?: (file: File) => void;
  onUploadProgress?: (progress: UploadProgressInfo) => void;
  onUploadFinished?: () => void;
};

/** Step 1 视频/音频模式：上传文件 → 提取原文 → 自动仿写。写入 drafts[mode] */
export function useFileExtract(mode: Mode, opts: Options) {
  const { step1, projectName, updateDraft, updateStep1, markStep1Dirty } = useCreation();
  const draft = step1.drafts[mode];
  const optsRef = useRef(opts);
  const [uploading, setUploading] = useState(false);
  optsRef.current = opts;

  useTaskPolling<ExtractResult>({
    taskId: draft.extractTaskId,
    intervalMs: POLL_INTERVAL_MS,
    onTask: (task) => {
        if (task.status === 'pending' || task.status === 'running') return;

        if (task.status === 'completed' && task.result?.text) {
          optsRef.current.onUploadFinished?.();
          const text = task.result.text;
          updateDraft(mode, { originalText: text, extractStatus: 'success', extractError: '', extractTaskId: null });
          markStep1Dirty(true);
          optsRef.current.showSuccess('已提取原文，开始仿写');
          void launchRewrite(text);
        } else {
          optsRef.current.onUploadFinished?.();
          const msg = (task.result as any)?.error || task.error || '提取任务失败';
          updateDraft(mode, { extractStatus: 'error', extractError: msg, extractTaskId: null });
          optsRef.current.showError(msg);
        }
    },
    onNoticeablePollError: (error) => {
      optsRef.current.showError(`${mode === 'video' ? '视频' : '音频'}提取任务状态查询失败，正在重试中${formatTaskPollErrorDetail(error)}`);
    },
  });

  useTaskPolling<string>({
    taskId: draft.rewriteTaskId,
    intervalMs: POLL_INTERVAL_MS,
    onTask: (task) => {
        if (task.status === 'pending' || task.status === 'running') return;

        if (task.status === 'completed' && task.result) {
          updateDraft(mode, { rewriteText: String(task.result), rewriteStatus: 'success', rewriteError: '', rewriteTaskId: null });
          updateStep1({ finalCopySource: `${mode}_rewrite` as FinalCopySource });
          markStep1Dirty(true);
          optsRef.current.showSuccess('仿写完成');
        } else {
          const msg = (task.result as any)?.error || task.error || '仿写任务失败';
          updateDraft(mode, { rewriteStatus: 'error', rewriteError: msg, rewriteTaskId: null });
          optsRef.current.showError(msg);
        }
    },
    onNoticeablePollError: (error) => {
      optsRef.current.showError(`${mode === 'video' ? '视频' : '音频'}仿写任务状态查询失败，正在重试中${formatTaskPollErrorDetail(error)}`);
    },
  });

  async function launchExtract(file: File) {
    const currentProjectName = requireProjectName(projectName, optsRef.current.showError);
    if (!currentProjectName) return;
    updateStep1(mode === 'video' ? { videoFileName: file.name } : { audioFileName: file.name });
    updateDraft(mode, {
      extractStatus: 'idle',
      extractError: '',
      extractTaskId: null,
      rewriteStatus: 'idle',
      rewriteError: '',
      rewriteTaskId: null,
    });
    setUploading(true);
    optsRef.current.onUploadStart?.(file);
    try {
      const submit = mode === 'video' ? extractTextFromVideo : extractTextFromAudio;
      const task = await submit({ file, projectName: currentProjectName }, {
        onUploadProgress: optsRef.current.onUploadProgress,
      });
      optsRef.current.onUploadFinished?.();
      setUploading(false);
      updateDraft(mode, { extractStatus: 'processing', extractTaskId: task.task_id });
    } catch (err: any) {
      setUploading(false);
      optsRef.current.onUploadFinished?.();
      updateDraft(mode, { extractStatus: 'error', extractError: err?.message || '提取任务提交失败' });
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
      } catch { /* 无模板继续 */ }
    }
    updateDraft(mode, { rewriteStatus: 'processing', rewriteError: '' });
    try {
      const task = await rewriteText({ text: sourceText, template: templateContent, project_name: currentProjectName, step_key: 'step1_copywriting' });
      updateDraft(mode, { rewriteTaskId: task.task_id });
    } catch (err: any) {
      updateDraft(mode, { rewriteStatus: 'error', rewriteError: err?.message || '仿写任务提交失败' });
      optsRef.current.showError(err?.message || '仿写任务提交失败');
    }
  }

  const taskBusy = draft.extractStatus === 'processing'
    || draft.rewriteStatus === 'processing'
    || Boolean(draft.extractTaskId)
    || Boolean(draft.rewriteTaskId);

  return {
    draft,
    launchExtract,
    launchRewriteOnly: () => launchRewrite(draft.originalText),
    isBusy: uploading || taskBusy,
    isTaskBusy: taskBusy,
    isUploading: uploading,
  } satisfies {
    draft: ExtractModeDraft;
    launchExtract: (file: File) => Promise<void>;
    launchRewriteOnly: () => Promise<void>;
    isBusy: boolean;
    isTaskBusy: boolean;
    isUploading: boolean;
  };
}
