import { useCallback, useRef, useState } from 'react';
import { generateTitle, type TitleResult } from '../../../../../api/title';
import { useCreation } from '../../../CreationContext';
import { formatTaskPollErrorDetail, useTaskPolling } from '../../../../tasks/useTaskPolling';
import { requireProjectName } from './projectGuard';

type Options = {
  showError: (msg: string) => void;
  showSuccess: (msg: string) => void;
};

const POLL_INTERVAL_MS = 1500;

/** Step 1 标题 & 话题生成：基于最终文案，提交 task → 轮询 → 写回 generatedTitle/Topics */
export function useTitleTopics({ showError, showSuccess }: Options) {
  const { projectName, step1, updateStep1, markStep1Dirty } = useCreation();
  const [taskId, setTaskId] = useState<string | null>(null);
  const [generating, setGenerating] = useState(false);
  const optsRef = useRef<Options>({ showError, showSuccess });
  optsRef.current = { showError, showSuccess };
  const activeTaskId = taskId || step1.titleTaskId;

  useTaskPolling<TitleResult>({
    taskId: activeTaskId,
    intervalMs: POLL_INTERVAL_MS,
    onTask: (task) => {
      if (task.status === 'pending' || task.status === 'running') return;

      if (task.status === 'completed' && task.result) {
        updateStep1({
          generatedTitle: task.result.title || '',
          generatedTopics: Array.isArray(task.result.topics) ? task.result.topics : [],
          titleTaskId: null,
        });
        markStep1Dirty(true);
        optsRef.current.showSuccess('已生成标题与话题');
      } else {
        updateStep1({ titleTaskId: null });
        optsRef.current.showError(task.error || '生成标题与话题失败');
      }
      setTaskId(null);
      setGenerating(false);
    },
    onNoticeablePollError: (error) => {
      optsRef.current.showError(`标题与话题任务状态查询失败，正在重试中${formatTaskPollErrorDetail(error)}`);
    },
  });

  const generate = useCallback(async (text: string) => {
    const currentProjectName = requireProjectName(projectName, optsRef.current.showError);
    if (!currentProjectName) return;
    const sourceText = text.trim();
    if (!sourceText) {
      optsRef.current.showError('请先准备好最终文案');
      return;
    }
    setGenerating(true);
    try {
      updateStep1({ generatedTitle: '', generatedTopics: [], titleSourceText: sourceText, titleTaskId: null });
      markStep1Dirty(true);
      const task = await generateTitle({ text: sourceText, project_name: currentProjectName, step_key: 'step1_copywriting' });
      setTaskId(task.task_id);
      updateStep1({ titleTaskId: task.task_id });
    } catch (err) {
      optsRef.current.showError(err instanceof Error ? err.message : '生成标题与话题提交失败');
      updateStep1({ titleTaskId: null });
      setGenerating(false);
    }
  }, [markStep1Dirty, projectName, updateStep1]);

  return { generating: generating || Boolean(activeTaskId), generate };
}
