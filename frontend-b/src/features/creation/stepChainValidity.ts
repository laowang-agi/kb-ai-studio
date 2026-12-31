import type { ProjectState } from '../../api/project';

type RawStepMap = Record<string, Record<string, unknown>>;

export function normalizeSourceSignatureText(value: string): string {
  return String(value || '').replace(/\s+/g, ' ').trim();
}

export function normalizeAudioPathForCompare(value: string): string {
  return String(value || '')
    .trim()
    .replace(/\\/g, '/')
    .replace(/[?#].*$/, '')
    .replace(/^https?:\/\/[^/]+/i, '')
    .toLowerCase();
}

export function normalizeVideoPathForCompare(value: string): string {
  return String(value || '').replace(/\\/g, '/').replace(/[?#].*$/, '').trim();
}

export function videoPathMatchesSource(sourcePath: string, expectedPath: string): boolean {
  if (!sourcePath) return true;
  if (!expectedPath) return false;
  const source = normalizeVideoPathForCompare(sourcePath);
  const expected = normalizeVideoPathForCompare(expectedPath);
  if (source === expected) return true;
  const sourceName = source.split('/').filter(Boolean).pop();
  const expectedName = expected.split('/').filter(Boolean).pop();
  return Boolean(sourceName && expectedName && sourceName === expectedName);
}

export function readGeneratedAt(step: Record<string, unknown> | undefined): number | null {
  return step && typeof step.generated_at === 'number' ? step.generated_at : null;
}

export function readSourceGeneratedAt(step: Record<string, unknown> | undefined): number | null {
  return step && typeof step.source_generated_at === 'number' ? step.source_generated_at : null;
}

export function sourceVersionMatches(
  step: Record<string, unknown> | undefined,
  expectedGeneratedAt: number | null,
): boolean {
  if (!step) return false;
  if (expectedGeneratedAt === null) return true;
  const sourceGeneratedAt = readSourceGeneratedAt(step);
  if (sourceGeneratedAt !== null) return sourceGeneratedAt === expectedGeneratedAt;
  const generatedAt = readGeneratedAt(step);
  return generatedAt !== null && generatedAt >= expectedGeneratedAt;
}

function getStep(steps: RawStepMap | undefined, key: string): Record<string, unknown> {
  const raw = steps?.[key];
  return raw && typeof raw === 'object' ? raw : {};
}

export function resolveStep1EffectiveText(
  steps: RawStepMap | undefined,
  liveStep1TextOverride?: string | null,
): string {
  if (typeof liveStep1TextOverride === 'string') {
    return liveStep1TextOverride;
  }
  const step1 = getStep(steps, 'step1_copywriting');
  return String(step1.final_copy_text || step1.rewrite_text || step1.original_text || '');
}

export function isStep2TtsUsable(
  steps: RawStepMap | undefined,
  liveStep1TextOverride?: string | null,
): boolean {
  const step2 = getStep(steps, 'step2_tts');
  const audioPath = String(step2.project_audio_path || step2.generated_audio_url || '').trim();
  if (!audioPath) return false;
  if (step2.status === 'stale' || step2.generated_stale === true) return false;
  if (step2.completed === false) return false;

  const step1Text = normalizeSourceSignatureText(resolveStep1EffectiveText(steps, liveStep1TextOverride));
  const savedSourceText = normalizeSourceSignatureText(String(step2.source_text || ''));
  if (step1Text && savedSourceText && step1Text !== savedSourceText) {
    return false;
  }
  if (!step1Text && typeof liveStep1TextOverride === 'string' && savedSourceText) {
    return false;
  }
  return true;
}

export function isStep3MetahumanUsable(
  steps: RawStepMap | undefined,
  liveStep1TextOverride?: string | null,
): boolean {
  if (!isStep2TtsUsable(steps, liveStep1TextOverride)) return false;

  const step2 = getStep(steps, 'step2_tts');
  const step3 = getStep(steps, 'step3_metahuman');
  const videoPath = String(step3.project_video_path || step3.generated_video_url || '').trim();
  if (!videoPath) return false;
  if (step3.completed !== true) return false;
  if (step3.status === 'stale' || step3.generated_stale === true) return false;
  const status = String(step3.status || '').trim().toLowerCase();
  if (status && ['processing', 'pending', 'running', 'error', 'failed', 'draft'].includes(status)) {
    return false;
  }

  const currentSourceAudioPath = String(step2.project_audio_path || step2.generated_audio_url || '').trim();
  const restoredSourceAudioPath = String(step3.source_audio_path || '').trim();
  if (
    currentSourceAudioPath
    && restoredSourceAudioPath
    && normalizeAudioPathForCompare(restoredSourceAudioPath) !== normalizeAudioPathForCompare(currentSourceAudioPath)
  ) {
    return false;
  }

  const step2GeneratedAt = readGeneratedAt(step2);
  const step3SourceGeneratedAt = readSourceGeneratedAt(step3);
  const step3GeneratedAt = readGeneratedAt(step3);
  if (step2GeneratedAt !== null) {
    if (step3SourceGeneratedAt !== null) {
      if (step3SourceGeneratedAt !== step2GeneratedAt) return false;
    } else if (step3GeneratedAt === null || step3GeneratedAt < step2GeneratedAt) {
      return false;
    }
  }

  return true;
}

export function computeEffectiveCompletedSteps(
  project: ProjectState | null | undefined,
  liveStep1TextOverride?: string | null,
): boolean[] {
  const steps = (project?.steps ?? {}) as RawStepMap;
  const step1 = getStep(steps, 'step1_copywriting');
  const step2 = getStep(steps, 'step2_tts');
  const step3 = getStep(steps, 'step3_metahuman');
  const step4 = getStep(steps, 'step4_smart_edit');
  const step5 = getStep(steps, 'step5_subtitle');
  const step6 = getStep(steps, 'step6_bgm');
  const step7 = getStep(steps, 'step7_cover');
  const step8 = getStep(steps, 'step8_publish');

  const step1Text = normalizeSourceSignatureText(resolveStep1EffectiveText(steps, liveStep1TextOverride));
  const step1Done = typeof liveStep1TextOverride === 'string'
    ? Boolean(step1Text)
    : step1.completed === true;

  const step2Done = step1Done && step2.completed === true && isStep2TtsUsable(steps, liveStep1TextOverride);
  const step3Done = step2Done && isStep3MetahumanUsable(steps, liveStep1TextOverride);

  const metahumanPath = step3Done ? String(step3.project_video_path || step3.generated_video_url || '').trim() : '';
  const metahumanGeneratedAt = step3Done ? readGeneratedAt(step3) : null;

  const step4Skip = Boolean(step4.skip_smart_edit);
  const smartEditPath = String(step4.project_video_path || step4.generated_video_url || '').trim();
  const smartEditGeneratedAt = readGeneratedAt(step4);
  const smartEditUsable = step3Done
    && !step4Skip
    && step4.completed === true
    && Boolean(smartEditPath)
    && videoPathMatchesSource(String(step4.source_video_path || ''), metahumanPath)
    && sourceVersionMatches(step4, metahumanGeneratedAt);
  const step4Done = step3Done && step4.completed === true && (step4Skip || smartEditUsable);

  const subtitleExpectedSourcePath = smartEditUsable ? smartEditPath : metahumanPath;
  const subtitleExpectedSourceGeneratedAt = smartEditUsable ? smartEditGeneratedAt : metahumanGeneratedAt;
  const step5Skip = Boolean(step5.skip_subtitle);
  const subtitlePath = String(step5.project_video_path || step5.generated_video_url || '').trim();
  const subtitleGeneratedAt = readGeneratedAt(step5);
  const subtitleUsable = step3Done
    && !step5Skip
    && step5.completed === true
    && Boolean(subtitlePath)
    && videoPathMatchesSource(String(step5.source_video_path || ''), subtitleExpectedSourcePath)
    && sourceVersionMatches(step5, subtitleExpectedSourceGeneratedAt);
  const step5Done = step3Done && step5.completed === true && (step5Skip || subtitleUsable);

  const bgmExpectedSourcePath = subtitleUsable
    ? subtitlePath
    : smartEditUsable
      ? smartEditPath
      : metahumanPath;
  const bgmExpectedSourceGeneratedAt = subtitleUsable
    ? subtitleGeneratedAt
    : smartEditUsable
      ? smartEditGeneratedAt
      : metahumanGeneratedAt;
  const step6Skip = Boolean(step6.skip_bgm);
  const bgmPath = String(step6.project_video_path || step6.generated_video_url || '').trim();
  const bgmGeneratedAt = readGeneratedAt(step6);
  const bgmUsable = step3Done
    && !step6Skip
    && step6.completed === true
    && Boolean(bgmPath)
    && videoPathMatchesSource(String(step6.source_video_path || ''), bgmExpectedSourcePath)
    && sourceVersionMatches(step6, bgmExpectedSourceGeneratedAt);
  const step6Done = step3Done && step6.completed === true && (step6Skip || bgmUsable);

  const coverExpectedSourcePath = bgmUsable
    ? bgmPath
    : subtitleUsable
      ? subtitlePath
      : smartEditUsable
        ? smartEditPath
        : metahumanPath;
  const coverExpectedSourceGeneratedAt = bgmUsable
    ? bgmGeneratedAt
    : subtitleUsable
      ? subtitleGeneratedAt
      : smartEditUsable
        ? smartEditGeneratedAt
        : metahumanGeneratedAt;
  const coverEnabled = step7.cover_enabled !== false;
  const coverPath = String(step7.project_video_path || step7.generated_video_url || '').trim();
  const coverGeneratedAt = readGeneratedAt(step7);
  const coverUsable = step3Done
    && coverEnabled
    && step7.completed === true
    && Boolean(coverPath)
    && videoPathMatchesSource(String(step7.source_video_path || ''), coverExpectedSourcePath)
    && sourceVersionMatches(step7, coverExpectedSourceGeneratedAt)
    && (coverExpectedSourceGeneratedAt === null || coverGeneratedAt === null || coverGeneratedAt >= coverExpectedSourceGeneratedAt);
  const step7Done = step3Done && step7.completed === true && (!coverEnabled || coverUsable);

  const usingCustomPublishVideo = Boolean(step8.use_custom_video || step8.publish_use_custom_video);
  const workflowPublishPath = coverUsable
    ? coverPath
    : bgmUsable
      ? bgmPath
      : subtitleUsable
        ? subtitlePath
        : smartEditUsable
          ? smartEditPath
          : metahumanPath;
  const savedPublishPath = String(step8.publish_selected_video_path || step8.video_path || '').trim();
  const step8Done = step8.completed === true && (
    Boolean(step8.skip_publish)
    || usingCustomPublishVideo
    || (step3Done && Boolean(workflowPublishPath) && (!savedPublishPath || videoPathMatchesSource(savedPublishPath, workflowPublishPath)))
  );

  return [
    step1Done,
    step2Done,
    step3Done,
    step4Done,
    step5Done,
    step6Done,
    step7Done,
    step8Done,
  ];
}
