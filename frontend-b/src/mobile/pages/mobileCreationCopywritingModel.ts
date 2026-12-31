import type { ProjectStepState } from '../../api/project'
import type {
  ExtractMode,
  FinalCopySource,
} from '../../features/creation/CreationContext'
import { COPY_TEXT_LIMIT } from '../../features/creation/steps/step1/shared/copyLimits'
import { readPersistedMobileTopicTask } from './mobileCreationTopicModel'
import {
  classifyCopywritingUploadFile,
  type AudioUploadFileDescriptor,
} from '../../api/audioUploadFormats'

export { COPY_TEXT_LIMIT as MOBILE_COPY_TEXT_LIMIT }

export type MobileCopywritingDraft = {
  method: ExtractMode
  customText: string
  finalText: string
  finalSource: FinalCopySource
  title: string
  topics: string[]
  titleSourceText: string
}

export type MobileCopyTaskKind =
  | 'topic_ideas'
  | 'topic_copy'
  | 'link_extract'
  | 'video_extract'
  | 'audio_extract'
  | 'polish'
  | 'forbidden'

export type PersistedMobileCopyTask = {
  id: string
  kind: MobileCopyTaskKind
}

export function classifyMobileCopywritingUpload(
  file: AudioUploadFileDescriptor,
) {
  return classifyCopywritingUploadFile(file)
}

const FINAL_SOURCES = new Set<FinalCopySource>([
  'link_original',
  'link_rewrite',
  'video_original',
  'video_rewrite',
  'audio_original',
  'audio_rewrite',
  'custom',
  'custom_rewrite',
  'topic',
])

const SOURCE_LABELS: Record<FinalCopySource, string> = {
  link_original: '链接原文',
  link_rewrite: '链接仿写',
  video_original: '视频转写',
  video_rewrite: '视频仿写',
  audio_original: '音频转写',
  audio_rewrite: '音频仿写',
  custom: '自定义原稿',
  custom_rewrite: '自定义最终稿',
  topic: 'AI 选题文案',
}

export function readMobileCopywritingDraft(
  step: ProjectStepState | Record<string, unknown> | null | undefined,
): MobileCopywritingDraft {
  const data = record(step) ?? {}
  const method = readMethod(data.method)
  const finalSource = readFinalSource(data.final_copy_source)
    ?? inferFinalSource(data, method)
  const sourceText = readSourceText(data, finalSource)
  const persistedFinalText = rawText(data.final_copy_text)

  return {
    method,
    customText: rawText(data.custom_text),
    finalText: persistedFinalText.trim() ? persistedFinalText : sourceText,
    finalSource,
    title: rawText(data.generated_title),
    topics: normalizeMobileTopics(data.generated_topics),
    titleSourceText: rawText(data.title_source_text),
  }
}

export function isMobileCopywritingDirty(
  draft: MobileCopywritingDraft,
  baseline: MobileCopywritingDraft,
): boolean {
  return JSON.stringify(draft) !== JSON.stringify(baseline)
}

export function normalizeMobileTopic(value: unknown): string {
  return rawText(value).trim().replace(/^#+\s*/, '')
}

export function normalizeMobileTopics(value: unknown): string[] {
  if (!Array.isArray(value)) return []
  const seen = new Set<string>()
  const topics: string[] = []
  value.forEach((item) => {
    const topic = normalizeMobileTopic(item)
    if (!topic || seen.has(topic)) return
    seen.add(topic)
    topics.push(topic)
  })
  return topics
}

export function appendMobileTopic(
  topics: readonly string[],
  value: unknown,
): string[] {
  const topic = normalizeMobileTopic(value)
  if (!topic) return [...topics]
  if (topics.some((item) => normalizeMobileTopic(item) === topic)) {
    return [...topics]
  }
  return [...topics, topic]
}

export function useCustomCopyAsFinal(
  draft: MobileCopywritingDraft,
): MobileCopywritingDraft {
  return {
    ...draft,
    method: 'custom',
    finalSource: 'custom',
    finalText: draft.customText,
  }
}

export function mobileFinalSourceLabel(source: FinalCopySource): string {
  return SOURCE_LABELS[source]
}

export function readPersistedMobileCopyTask(
  stepValue: unknown,
): PersistedMobileCopyTask | null {
  const step = record(stepValue) ?? {}
  const persisted = record(step.mobile_active_task) ?? {}
  const persistedId = rawText(persisted.task_id)
  const persistedKind = copyTaskKind(persisted.task_type)
  const topicTask = readPersistedMobileTopicTask(step)
  const forbiddenId = rawText(step.mobile_forbidden_task_id)
  const forbiddenTask: PersistedMobileCopyTask | null = forbiddenId
    ? { id: forbiddenId, kind: 'forbidden' }
    : null
  const polishId = rawText(step.custom_rewrite_task_id)
  const polishTask: PersistedMobileCopyTask | null = (
    polishId && step.custom_rewrite_status === 'processing'
  )
    ? { id: polishId, kind: 'polish' }
    : null
  const extractId = rawText(step.extract_task_id)
  let extractTask: PersistedMobileCopyTask | null = null
  if (extractId && step.extract_status === 'processing') {
    const method = rawText(step.method)
    if (method === 'link') extractTask = { id: extractId, kind: 'link_extract' }
    if (method === 'video') extractTask = { id: extractId, kind: 'video_extract' }
    if (method === 'audio') extractTask = { id: extractId, kind: 'audio_extract' }
  }
  const candidates = [
    topicTask,
    forbiddenTask,
    polishTask,
    extractTask,
  ].filter((task): task is PersistedMobileCopyTask => Boolean(task))
  const explicitMatch = candidates.find(
    (task) => task.id === persistedId && task.kind === persistedKind,
  )
  return explicitMatch || candidates[0] || null
}

export function buildMobileCopywritingUpdates(
  draft: MobileCopywritingDraft,
  baseline: MobileCopywritingDraft,
): Record<string, unknown> {
  const topics = normalizeMobileTopics(draft.topics)
  const finalChanged = draft.finalText !== baseline.finalText
  let method = draft.method
  let finalSource = draft.finalSource

  // Editing an extracted/generated final copy on mobile must not overwrite the
  // original link, video, audio or topic payload. Store the edit in the
  // existing custom rewrite slot so desktop restoration remains lossless.
  if (finalChanged && !isCustomSource(finalSource)) {
    method = 'custom'
    finalSource = draft.finalText === draft.customText
      ? 'custom'
      : 'custom_rewrite'
  }

  // The desktop state resolves `custom` directly from custom_text. If the two
  // fields differ, keep the original custom draft and store the final variant
  // in custom_rewrite_text instead of creating inconsistent persisted state.
  if (finalSource === 'custom' && draft.finalText !== draft.customText) {
    finalSource = 'custom_rewrite'
  }
  if (isCustomSource(finalSource)) method = 'custom'

  const hasFinal = Boolean(draft.finalText.trim())
  const hasDraftContent = Boolean(
    draft.customText.trim()
    || draft.title.trim()
    || topics.length,
  )
  const updates: Record<string, unknown> = {
    method,
    custom_text: draft.customText,
    final_copy_source: finalSource,
    final_copy_text: draft.finalText,
    generated_title: draft.title,
    generated_topics: topics,
    completed: hasFinal,
    status: hasFinal ? 'completed' : hasDraftContent ? 'draft' : 'pending',
  }

  if (method === 'custom') {
    updates.original_text = draft.customText
    updates.rewrite_text = ''
    updates.platform = ''
    updates.extract_status = 'skipped'
    updates.rewrite_status = 'skipped'
  }

  if (finalSource === 'custom') {
    updates.custom_text = draft.finalText
    updates.original_text = draft.finalText
  } else if (finalSource === 'custom_rewrite') {
    updates.custom_rewrite_text = draft.finalText
    updates.custom_rewrite_status = hasFinal ? 'success' : 'idle'
    updates.custom_rewrite_error = ''
    updates.custom_rewrite_task_id = null
  }

  if (
    draft.title !== baseline.title
    || JSON.stringify(topics) !== JSON.stringify(normalizeMobileTopics(baseline.topics))
  ) {
    updates.title_source_text = draft.finalText
  }

  return updates
}

function inferFinalSource(
  step: Record<string, unknown>,
  method: ExtractMode,
): FinalCopySource {
  if (method === 'custom') {
    return rawText(step.custom_rewrite_text).trim()
      ? 'custom_rewrite'
      : 'custom'
  }
  if (method === 'topic') return 'topic'
  const rewriteSource = `${method}_rewrite` as FinalCopySource
  return readSourceText(step, rewriteSource).trim()
    ? rewriteSource
    : `${method}_original` as FinalCopySource
}

function readSourceText(
  step: Record<string, unknown>,
  source: FinalCopySource,
): string {
  if (source === 'custom') return rawText(step.custom_text)
  if (source === 'custom_rewrite') return rawText(step.custom_rewrite_text)
  if (source === 'topic') {
    const topic = record(step.topic)
    return rawText(step.topic_generated_copy)
      || rawText(topic?.generatedCopy)
      || rawText(topic?.generated_copy)
  }

  const [mode, variant] = source.split('_') as [
    'link' | 'video' | 'audio',
    'original' | 'rewrite',
  ]
  const modeDrafts = record(step.mode_drafts)
  const draft = record(modeDrafts?.[mode])
  const camelKey = variant === 'original' ? 'originalText' : 'rewriteText'
  const snakeKey = variant === 'original' ? 'original_text' : 'rewrite_text'
  const nested = rawText(draft?.[camelKey]) || rawText(draft?.[snakeKey])
  if (nested) return nested
  if (readMethod(step.method) === mode) return rawText(step[snakeKey])
  return ''
}

function readMethod(value: unknown): ExtractMode {
  return value === 'link'
    || value === 'video'
    || value === 'audio'
    || value === 'custom'
    || value === 'topic'
    ? value
    : 'custom'
}

function readFinalSource(value: unknown): FinalCopySource | null {
  return typeof value === 'string' && FINAL_SOURCES.has(value as FinalCopySource)
    ? value as FinalCopySource
    : null
}

function isCustomSource(source: FinalCopySource): boolean {
  return source === 'custom' || source === 'custom_rewrite'
}

function copyTaskKind(value: unknown): MobileCopyTaskKind | null {
  return value === 'topic_ideas'
    || value === 'topic_copy'
    || value === 'link_extract'
    || value === 'video_extract'
    || value === 'audio_extract'
    || value === 'polish'
    || value === 'forbidden'
    ? value
    : null
}

function rawText(value: unknown): string {
  return typeof value === 'string' ? value : ''
}

function record(value: unknown): Record<string, unknown> | null {
  return value && typeof value === 'object' && !Array.isArray(value)
    ? value as Record<string, unknown>
    : null
}
