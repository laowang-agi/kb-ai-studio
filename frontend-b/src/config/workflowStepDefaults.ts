import defaultsDocument from '../../../backend/app/config/workflow_step_defaults.v2.json';

export type WorkflowStepKey = keyof typeof defaultsDocument.steps;
export type WorkflowInitialStepSettings = typeof defaultsDocument.steps;

/**
 * The backend-owned JSON document is the only source of workflow defaults.
 * The frontend imports it at build time so UI initialization and snapshot
 * materialization cannot drift independently.
 */
export const WORKFLOW_DEFAULTS_VERSION = defaultsDocument.defaults_version;
export const WORKFLOW_STEP_DEFAULTS = defaultsDocument.steps;
export type WorkflowTtsEngine = 'indextts2' | 'cosyvoice3';

export function normalizeWorkflowTtsEngine(value: unknown): WorkflowTtsEngine {
  if (value === 'indextts2' || value === 'cosyvoice3') {
    return value;
  }
  return WORKFLOW_STEP_DEFAULTS.step2_tts.engine as WorkflowTtsEngine;
}

export const WORKFLOW_SUBTITLE_STYLE_DEFAULTS = {
  ...defaultsDocument.steps.step5_subtitle.style,
  keywords: [...defaultsDocument.steps.step5_subtitle.style.keywords],
};
export const WORKFLOW_COVER_STYLE_DEFAULTS = {
  ...defaultsDocument.steps.step7_cover.style,
};

export function getWorkflowStepDefaults<K extends WorkflowStepKey>(stepKey: K): (typeof defaultsDocument.steps)[K] {
  return defaultsDocument.steps[stepKey];
}

/**
 * Materialize a mutable frontend draft from the backend-owned defaults.
 *
 * Components must never re-declare persistable defaults next to their local
 * state. Returning a deep clone also keeps one editor from mutating the shared
 * JSON import through nested arrays or style objects.
 */
export function createWorkflowInitialSettings(): WorkflowInitialStepSettings {
  return cloneDefaults(defaultsDocument.steps);
}

export function createWorkflowStepInitialSettings<K extends WorkflowStepKey>(
  stepKey: K,
): WorkflowInitialStepSettings[K] {
  return cloneDefaults(defaultsDocument.steps[stepKey]);
}

function cloneDefaults<T>(value: T): T {
  return JSON.parse(JSON.stringify(value)) as T;
}
