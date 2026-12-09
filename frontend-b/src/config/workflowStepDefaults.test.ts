import { describe, expect, it } from 'vitest';
import backendDefaults from '../../../backend/app/config/workflow_step_defaults.v2.json';
import { DEFAULT_SUBTITLE_STYLE } from '../features/subtitle/subtitleShared';
import {
  createWorkflowInitialSettings,
  createWorkflowStepInitialSettings,
  WORKFLOW_COVER_STYLE_DEFAULTS,
  WORKFLOW_DEFAULTS_VERSION,
  WORKFLOW_STEP_DEFAULTS,
  normalizeWorkflowTtsEngine,
} from './workflowStepDefaults';

describe('workflow UI defaults contract', () => {
  it('uses the versioned backend document as the frontend source of truth', () => {
    expect(WORKFLOW_DEFAULTS_VERSION).toBe(backendDefaults.defaults_version);
    expect(WORKFLOW_STEP_DEFAULTS).toEqual(backendDefaults.steps);
  });

  it('keeps the full subtitle and cover UI styles field-for-field identical', () => {
    expect(DEFAULT_SUBTITLE_STYLE).toEqual(backendDefaults.steps.step5_subtitle.style);
    expect(WORKFLOW_COVER_STYLE_DEFAULTS).toEqual(backendDefaults.steps.step7_cover.style);
  });

  it('materializes every persistable step setting field from the backend JSON', () => {
    const initialSettings = createWorkflowInitialSettings();
    const stepKeys = Object.keys(backendDefaults.steps) as Array<keyof typeof backendDefaults.steps>;

    expect(Object.keys(initialSettings)).toEqual(stepKeys);
    for (const stepKey of stepKeys) {
      expect(flattenLeafFields(initialSettings[stepKey])).toEqual(
        flattenLeafFields(backendDefaults.steps[stepKey]),
      );
      expect(createWorkflowStepInitialSettings(stepKey)).toEqual(backendDefaults.steps[stepKey]);
    }
  });

  it('returns isolated mutable drafts without mutating the authority document', () => {
    const first = createWorkflowInitialSettings();
    const second = createWorkflowInitialSettings();
    first.step2_tts.emotion_vector[0] = 0.75;
    (first.step5_subtitle.style.keywords as string[]).push('isolated');

    expect(second).toEqual(backendDefaults.steps);
    expect(WORKFLOW_STEP_DEFAULTS).toEqual(backendDefaults.steps);
  });

  it('uses scheme 2 only when no valid saved engine exists', () => {
    expect(normalizeWorkflowTtsEngine(undefined)).toBe('cosyvoice3');
    expect(normalizeWorkflowTtsEngine('')).toBe('cosyvoice3');
    expect(normalizeWorkflowTtsEngine('indextts2')).toBe('indextts2');
    expect(normalizeWorkflowTtsEngine('cosyvoice3')).toBe('cosyvoice3');
  });
});

function flattenLeafFields(value: unknown, prefix = ''): Record<string, unknown> {
  if (Array.isArray(value)) {
    return value.reduce<Record<string, unknown>>((fields, item, index) => ({
      ...fields,
      ...flattenLeafFields(item, `${prefix}[${index}]`),
    }), value.length ? {} : { [prefix]: [] });
  }
  if (value && typeof value === 'object') {
    const entries = Object.entries(value as Record<string, unknown>);
    return entries.reduce<Record<string, unknown>>((fields, [key, item]) => ({
      ...fields,
      ...flattenLeafFields(item, prefix ? `${prefix}.${key}` : key),
    }), entries.length ? {} : { [prefix]: {} });
  }
  return { [prefix]: value };
}
