import { useNavigate } from 'react-router-dom';
import { updateProjectStep } from '../../../../../api/project';
import { addWorkflowReturnTo, buildWorkflowReturnTo } from '../../../../navigation/workflowReturn';
import { useToast } from '../../../../feedback/ToastContext';
import { useCreation } from '../../../CreationContext';
import { serializeStep1 } from './useStep1Persistence';

export function useCreationManagementNav() {
  const navigate = useNavigate();
  const { showError, showSuccess } = useToast();
  const { currentStep, projectName, step1, markStep1Dirty } = useCreation();

  async function navigateToManagement(targetPath: string) {
    const targetWithReturn = addWorkflowReturnTo(targetPath, buildWorkflowReturnTo(projectName, currentStep));

    if (!projectName?.trim()) {
      navigate(targetWithReturn);
      return;
    }

    try {
      await updateProjectStep(projectName, {
        step_key: 'step1_copywriting',
        updates: serializeStep1(step1),
      });
      markStep1Dirty(false);
      showSuccess('当前草稿已保存，正在前往管理中心');
      navigate(targetWithReturn);
    } catch (error) {
      showError(error instanceof Error ? error.message : '保存当前草稿失败，请保存成功后再前往管理中心');
    }
  }

  return { navigateToManagement };
}
