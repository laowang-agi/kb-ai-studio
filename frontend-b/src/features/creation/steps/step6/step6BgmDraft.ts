import { WORKFLOW_STEP_DEFAULTS } from '../../../../config/workflowStepDefaults';

const STEP_DEFAULTS = WORKFLOW_STEP_DEFAULTS.step6_bgm;

export function resolveBgmDraftSelection(step: Record<string, unknown>) {
  const useRandom = step.use_random_bgm === undefined
    ? STEP_DEFAULTS.use_random_bgm
    : Boolean(step.use_random_bgm);
  const hasManualEntry = !useRandom && Boolean(String(step.bgm_library_entry_id || '').trim());
  return {
    useRandom,
    entryId: hasManualEntry ? String(step.bgm_library_entry_id || '') : STEP_DEFAULTS.bgm_library_entry_id,
    name: hasManualEntry ? String(step.bgm_name || '') : STEP_DEFAULTS.bgm_name,
    audioPath: hasManualEntry ? String(step.bgm_audio_path || '') : '',
  };
}
