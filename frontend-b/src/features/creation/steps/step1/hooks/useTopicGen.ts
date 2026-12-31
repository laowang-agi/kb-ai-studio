import { useRef } from 'react';
import { rewriteText } from '../../../../../api/extract';
import { useCreation } from '../../../CreationContext';
import { formatTaskPollErrorDetail, useTaskPolling } from '../../../../tasks/useTaskPolling';
import { requireProjectName } from './projectGuard';
import { parseTopicIdeas } from '../topicGeneration';

const POLL_INTERVAL_MS = 1500;

type Options = {
  showError: (msg: string) => void;
  showSuccess: (msg: string) => void;
};

/** AI 选题：生成选题列表 / 生成文案（均复用 /rewrite），含轮询、解析、写回 topic */
export function useTopicGen({ showError, showSuccess }: Options) {
  const { step1, projectName, updateTopic, updateStep1, markStep1Dirty } = useCreation();
  const topic = step1.topic;
  const optsRef = useRef({ showError, showSuccess });
  optsRef.current = { showError, showSuccess };

  // 选题列表轮询
  useTaskPolling<string>({
    taskId: topic.ideasTaskId,
    intervalMs: POLL_INTERVAL_MS,
    onTask: (task) => {
      if (task.status === 'pending' || task.status === 'running') return;
      if (task.status === 'completed' && task.result) {
        const ideas = parseTopicIdeas(String(task.result));
        updateTopic({ ideas, selectedIdea: ideas[0] ?? '', ideasStatus: ideas.length ? 'success' : 'error', ideasError: ideas.length ? '' : '未解析到选题，请重试', ideasTaskId: null, ideasGenerationToken: '' });
        markStep1Dirty(true);
        if (ideas.length) optsRef.current.showSuccess('已生成选题');
        else optsRef.current.showError('未解析到选题，请重试');
      } else {
        updateTopic({ ideasStatus: 'error', ideasError: task.error || '生成选题失败', ideasTaskId: null, ideasGenerationToken: '' });
        optsRef.current.showError(task.error || '生成选题失败');
      }
    },
    onNoticeablePollError: (error) => {
      optsRef.current.showError(`选题任务状态查询失败，正在重试中${formatTaskPollErrorDetail(error)}`);
    },
  });

  // 文案轮询
  useTaskPolling<string>({
    taskId: topic.copyTaskId,
    intervalMs: POLL_INTERVAL_MS,
    onTask: (task) => {
      if (task.status === 'pending' || task.status === 'running') return;
      if (task.status === 'completed' && task.result) {
        updateTopic({ generatedCopy: String(task.result), copyStatus: 'success', copyError: '', copyTaskId: null, copyGenerationToken: '' });
        updateStep1({ finalCopySource: 'topic' });
        markStep1Dirty(true);
        optsRef.current.showSuccess('已生成文案');
      } else {
        updateTopic({ copyStatus: 'error', copyError: task.error || '生成文案失败', copyTaskId: null, copyGenerationToken: '' });
        optsRef.current.showError(task.error || '生成文案失败');
      }
    },
    onNoticeablePollError: (error) => {
      optsRef.current.showError(`文案任务状态查询失败，正在重试中${formatTaskPollErrorDetail(error)}`);
    },
  });

  async function generateIdeas(text: string, template: string) {
    const currentProjectName = requireProjectName(projectName, optsRef.current.showError);
    if (!currentProjectName) return;
    updateTopic({ ideasStatus: 'processing', ideasError: '', ideas: [], selectedIdea: '', generatedCopy: '', copyStatus: 'idle', ideasGenerationToken: '', copyGenerationToken: '' });
    try {
      const task = await rewriteText({ text, template, project_name: currentProjectName, step_key: 'step1_copywriting' });
      updateTopic({ ideasTaskId: task.task_id, ideasGenerationToken: '' });
    } catch (err) {
      updateTopic({ ideasStatus: 'error', ideasError: err instanceof Error ? err.message : '生成选题提交失败' });
      optsRef.current.showError(err instanceof Error ? err.message : '生成选题提交失败');
    }
  }

  async function generateCopy(text: string, template: string) {
    const currentProjectName = requireProjectName(projectName, optsRef.current.showError);
    if (!currentProjectName) return;
    updateTopic({ copyStatus: 'processing', copyError: '', generatedCopy: '', copyGenerationToken: '' });
    try {
      const task = await rewriteText({ text, template, project_name: currentProjectName, step_key: 'step1_copywriting' });
      updateTopic({ copyTaskId: task.task_id, copyGenerationToken: '' });
    } catch (err) {
      updateTopic({ copyStatus: 'error', copyError: err instanceof Error ? err.message : '生成文案提交失败' });
      optsRef.current.showError(err instanceof Error ? err.message : '生成文案提交失败');
    }
  }

  return { generateIdeas, generateCopy };
}
