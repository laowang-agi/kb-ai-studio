export const PROJECT_REQUIRED_MESSAGE = '请先新建或选择项目，再开始生成';

export function requireProjectName(
  projectName: string | null | undefined,
  showError: (message: string) => void,
  setLocalError?: (message: string) => void,
) {
  const currentProjectName = (projectName ?? '').trim();
  if (currentProjectName) return currentProjectName;

  setLocalError?.(PROJECT_REQUIRED_MESSAGE);
  showError(PROJECT_REQUIRED_MESSAGE);
  return '';
}
