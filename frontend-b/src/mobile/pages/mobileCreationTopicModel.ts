export type MobileTopicMethod = 'input' | 'library'
export type MobileTopicStatus = 'idle' | 'processing' | 'success' | 'error'
export type MobileTopicTaskKind = 'topic_ideas' | 'topic_copy'
export type MobileTopicRestoreSource = 'topic'

export type MobileTopicDraft = {
  method: MobileTopicMethod
  inputTheme: string
  benchmarkLibraryId: string
  styleTemplateId: string
  ideas: string[]
  selectedIdea: string
  generatedCopy: string
  ideasStatus: MobileTopicStatus
  copyStatus: MobileTopicStatus
  ideasError: string
  copyError: string
  ideasTaskId: string | null
  copyTaskId: string | null
  ideasGenerationToken: string
  copyGenerationToken: string
}

export type PersistedMobileTopicTask = {
  id: string
  kind: MobileTopicTaskKind
}

const STATUS_VALUES = new Set<MobileTopicStatus>([
  'idle',
  'processing',
  'success',
  'error',
])

export function buildMobileTopicTemplateReturnTo(projectName: string) {
  const params = new URLSearchParams({
    project: projectName,
    step: '1',
    edit: '1',
    source: 'topic',
  })
  return `/creation?${params.toString()}`
}

export function readMobileTopicReturnSource(
  search: string,
): MobileTopicRestoreSource | null {
  return new URLSearchParams(search).get('source') === 'topic' ? 'topic' : null
}

export function consumeMobileTopicReturnSource(search: string) {
  const params = new URLSearchParams(search)
  params.delete('source')
  const query = params.toString()
  return query ? `?${query}` : ''
}

export function readMobileTopicDraft(stepValue: unknown): MobileTopicDraft {
  const step = record(stepValue)
  const topic = record(step.topic)
  const ideas = normalizeMobileTopicIdeas(
    arrayField(topic, 'ideas', step.topic_ideas),
  )
  const storedSelectedIdea = stringField(
    topic,
    'selectedIdea',
    stringField(topic, 'selected_idea', text(step.selected_topic_idea)),
  ).trim()
  const generatedCopy = stringField(
    topic,
    'generatedCopy',
    stringField(topic, 'generated_copy', text(step.topic_generated_copy)),
  )
  // A completed copy belongs to the exact topic that generated it. Preserve
  // that provenance even when an old project no longer contains the original
  // candidate instead of silently relabelling the copy as the first item.
  const selectedIdea = ideas.includes(storedSelectedIdea)
    ? storedSelectedIdea
    : generatedCopy.trim()
      ? storedSelectedIdea
      : ideas[0] || ''

  return {
    method: topic.method === 'library' ? 'library' : 'input',
    inputTheme: stringField(topic, 'inputTheme', stringField(topic, 'input_theme', '')),
    benchmarkLibraryId: stringField(
      topic,
      'benchmarkLibraryId',
      stringField(topic, 'benchmark_library_id', text(step.topic_benchmark_library_id)),
    ),
    styleTemplateId: stringField(
      topic,
      'styleTemplateId',
      stringField(topic, 'style_template_id', text(step.topic_style_template_id)),
    ),
    ideas,
    selectedIdea,
    generatedCopy,
    ideasStatus: statusField(
      topic,
      'ideasStatus',
      text(step.topic_ideas_task_id) ? 'processing' : ideas.length ? 'success' : 'idle',
    ),
    copyStatus: statusField(
      topic,
      'copyStatus',
      text(step.topic_copy_task_id) ? 'processing' : generatedCopy.trim() ? 'success' : 'idle',
    ),
    ideasError: stringField(topic, 'ideasError', stringField(topic, 'ideas_error', '')),
    copyError: stringField(topic, 'copyError', stringField(topic, 'copy_error', '')),
    ideasTaskId: nullableText(firstNonEmptyText(
      topic.ideasTaskId,
      topic.ideas_task_id,
      step.topic_ideas_task_id,
    )),
    copyTaskId: nullableText(firstNonEmptyText(
      topic.copyTaskId,
      topic.copy_task_id,
      step.topic_copy_task_id,
    )),
    ideasGenerationToken: firstNonEmptyText(
      topic.ideasGenerationToken,
      topic.ideas_generation_token,
      step.topic_ideas_generation_token,
    ),
    copyGenerationToken: firstNonEmptyText(
      topic.copyGenerationToken,
      topic.copy_generation_token,
      step.topic_copy_generation_token,
    ),
  }
}

export function normalizeMobileTopicIdeas(value: unknown): string[] {
  if (!Array.isArray(value)) return []
  const seen = new Set<string>()
  const ideas: string[] = []
  value.forEach((item) => {
    if (typeof item !== 'string') return
    const idea = item.trim()
    if (!idea || seen.has(idea) || ideas.length >= 5) return
    seen.add(idea)
    ideas.push(idea)
  })
  return ideas
}

export function applyMobileTopicCatalogDefaults(
  draft: MobileTopicDraft,
  defaults: {
    benchmarkLibraryId?: string
    styleTemplateId?: string
  },
): MobileTopicDraft {
  const preserveGeneratedCopyProvenance = Boolean(
    draft.generatedCopy.trim()
    || draft.copyTaskId
    || draft.copyStatus === 'processing',
  )
  return {
    ...draft,
    benchmarkLibraryId: draft.benchmarkLibraryId
      || defaults.benchmarkLibraryId
      || '',
    styleTemplateId: draft.styleTemplateId
      || (preserveGeneratedCopyProvenance ? '' : defaults.styleTemplateId || ''),
  }
}

export function switchMobileTopicMethod(
  draft: MobileTopicDraft,
  method: MobileTopicMethod,
): MobileTopicDraft {
  if (draft.method === method) return draft
  return {
    ...draft,
    method,
    ideas: [],
    selectedIdea: '',
    generatedCopy: '',
    ideasStatus: 'idle',
    copyStatus: 'idle',
    ideasError: '',
    copyError: '',
    ideasTaskId: null,
    copyTaskId: null,
    ideasGenerationToken: '',
    copyGenerationToken: '',
  }
}

export function buildTopicDraftSnapshotUpdates(
  stepValue: unknown,
  draft: MobileTopicDraft,
): Record<string, unknown> {
  const step = record(stepValue)
  const topic = record(step.topic)
  const persistedGeneratedCopy = stringField(
    topic,
    'generatedCopy',
    stringField(topic, 'generated_copy', text(step.topic_generated_copy)),
  )
  const synchronizeSelectedTopicFinal = (
    step.final_copy_source === 'topic'
    && persistedGeneratedCopy !== draft.generatedCopy
  )
  return {
    topic: {
      ...topic,
      method: draft.method,
      inputTheme: draft.inputTheme,
      benchmarkLibraryId: draft.benchmarkLibraryId,
      styleTemplateId: draft.styleTemplateId,
      ideas: [...draft.ideas],
      selectedIdea: draft.selectedIdea,
      generatedCopy: draft.generatedCopy,
      ideasStatus: draft.ideasStatus,
      copyStatus: draft.copyStatus,
      ideasError: draft.ideasError,
      copyError: draft.copyError,
      ideasTaskId: draft.ideasTaskId,
      copyTaskId: draft.copyTaskId,
      ideasGenerationToken: draft.ideasGenerationToken,
      copyGenerationToken: draft.copyGenerationToken,
    },
    topic_benchmark_library_id: draft.benchmarkLibraryId,
    topic_style_template_id: draft.styleTemplateId,
    topic_ideas: [...draft.ideas],
    selected_topic_idea: draft.selectedIdea,
    topic_generated_copy: draft.generatedCopy,
    topic_ideas_task_id: draft.ideasTaskId,
    topic_copy_task_id: draft.copyTaskId,
    topic_ideas_generation_token: draft.ideasGenerationToken,
    topic_copy_generation_token: draft.copyGenerationToken,
    ...(synchronizeSelectedTopicFinal
      ? {
          method: 'topic',
          final_copy_source: 'topic',
          final_copy_text: draft.generatedCopy,
          original_text: draft.generatedCopy,
          rewrite_text: '',
          platform: '',
          extract_status: 'skipped',
          rewrite_status: 'skipped',
          status: draft.generatedCopy.trim() ? 'completed' : 'pending',
          completed: Boolean(draft.generatedCopy.trim()),
        }
      : {}),
  }
}

export function buildTopicIdeasSubmittedUpdates(
  stepValue: unknown,
  draft: MobileTopicDraft,
  taskId: string,
  generationToken: string,
): Record<string, unknown> {
  const step = record(stepValue)
  const topic = record(step.topic)
  const shouldClearFinal = step.final_copy_source === 'topic'
  return {
    method: 'topic',
    topic: {
      ...topic,
      method: draft.method,
      inputTheme: draft.inputTheme,
      benchmarkLibraryId: draft.benchmarkLibraryId,
      styleTemplateId: draft.styleTemplateId,
      ideas: [],
      selectedIdea: '',
      generatedCopy: '',
      ideasStatus: 'processing',
      copyStatus: 'idle',
      ideasError: '',
      copyError: '',
      ideasTaskId: taskId,
      copyTaskId: null,
      ideasGenerationToken: generationToken,
      copyGenerationToken: '',
    },
    topic_benchmark_library_id: draft.benchmarkLibraryId,
    topic_style_template_id: draft.styleTemplateId,
    topic_ideas: [],
    selected_topic_idea: '',
    topic_generated_copy: '',
    topic_ideas_task_id: taskId,
    topic_copy_task_id: null,
    topic_ideas_generation_token: generationToken,
    topic_copy_generation_token: '',
    ...(shouldClearFinal
      ? {
          final_copy_source: 'topic',
          final_copy_text: '',
        }
      : {}),
    original_text: '',
    rewrite_text: '',
    platform: '',
    extract_status: 'skipped',
    rewrite_status: 'skipped',
    status: 'pending',
    completed: false,
    mobile_task_error: '',
  }
}

export function buildTopicIdeasSuccessUpdates(
  stepValue: unknown,
  ideasValue: readonly string[],
): Record<string, unknown> {
  const step = record(stepValue)
  const topic = record(step.topic)
  const ideas = ideasValue
    .map((idea) => idea.trim())
    .filter(Boolean)
    .slice(0, 5)
  if (!ideas.length) throw new Error('未解析到选题，请重试')
  return {
    topic: {
      ...topic,
      ideas,
      selectedIdea: ideas[0],
      generatedCopy: '',
      ideasStatus: 'success',
      copyStatus: 'idle',
      ideasError: '',
      copyError: '',
      ideasTaskId: null,
      copyTaskId: null,
      ideasGenerationToken: '',
      copyGenerationToken: '',
    },
    topic_ideas: ideas,
    selected_topic_idea: ideas[0],
    topic_generated_copy: '',
    topic_ideas_task_id: null,
    topic_copy_task_id: null,
    topic_ideas_generation_token: '',
    topic_copy_generation_token: '',
    mobile_active_task: null,
    mobile_task_error: '',
  }
}

export function buildTopicCopySubmittedUpdates(
  stepValue: unknown,
  draft: MobileTopicDraft,
  taskId: string,
  generationToken: string,
): Record<string, unknown> {
  const step = record(stepValue)
  const topic = record(step.topic)
  const shouldClearFinal = step.final_copy_source === 'topic'
  return {
    method: 'topic',
    topic: {
      ...topic,
      method: draft.method,
      inputTheme: draft.inputTheme,
      benchmarkLibraryId: draft.benchmarkLibraryId,
      styleTemplateId: draft.styleTemplateId,
      ideas: [...draft.ideas],
      selectedIdea: draft.selectedIdea,
      generatedCopy: '',
      ideasStatus: 'success',
      copyStatus: 'processing',
      ideasError: '',
      copyError: '',
      ideasTaskId: null,
      copyTaskId: taskId,
      ideasGenerationToken: '',
      copyGenerationToken: generationToken,
    },
    topic_benchmark_library_id: draft.benchmarkLibraryId,
    topic_style_template_id: draft.styleTemplateId,
    topic_ideas: [...draft.ideas],
    selected_topic_idea: draft.selectedIdea,
    topic_generated_copy: '',
    topic_ideas_task_id: null,
    topic_copy_task_id: taskId,
    topic_ideas_generation_token: '',
    topic_copy_generation_token: generationToken,
    ...(shouldClearFinal
      ? {
          final_copy_source: 'topic',
          final_copy_text: '',
        }
      : {}),
    original_text: '',
    rewrite_text: '',
    platform: '',
    extract_status: 'skipped',
    rewrite_status: 'skipped',
    status: 'pending',
    completed: false,
    mobile_task_error: '',
  }
}

export function buildTopicCopySuccessUpdates(
  stepValue: unknown,
  textValue: string,
): Record<string, unknown> {
  const step = record(stepValue)
  const topic = record(step.topic)
  const generatedCopy = textValue.trim()
  if (!generatedCopy) throw new Error('AI 文案结果为空')
  return {
    method: 'topic',
    topic: {
      ...topic,
      generatedCopy,
      copyStatus: 'success',
      copyError: '',
      copyTaskId: null,
      copyGenerationToken: '',
    },
    topic_generated_copy: generatedCopy,
    topic_copy_task_id: null,
    topic_copy_generation_token: '',
    final_copy_source: 'topic',
    final_copy_text: generatedCopy,
    original_text: generatedCopy,
    rewrite_text: '',
    platform: '',
    extract_status: 'skipped',
    rewrite_status: 'skipped',
    mobile_active_task: null,
    mobile_task_error: '',
    status: 'completed',
    completed: true,
  }
}

export function buildTopicTaskFailureUpdates(
  stepValue: unknown,
  kind: MobileTopicTaskKind,
  message: string,
): Record<string, unknown> {
  const step = record(stepValue)
  const topic = record(step.topic)
  if (kind === 'topic_ideas') {
    return {
      mobile_active_task: null,
      mobile_task_error: message,
      topic: {
        ...topic,
        ideasStatus: 'error',
        ideasError: message,
        ideasTaskId: null,
        ideasGenerationToken: '',
      },
      topic_ideas_task_id: null,
      topic_ideas_generation_token: '',
    }
  }
  return {
    mobile_active_task: null,
    mobile_task_error: message,
    topic: {
      ...topic,
      copyStatus: 'error',
      copyError: message,
      copyTaskId: null,
      copyGenerationToken: '',
    },
    topic_copy_task_id: null,
    topic_copy_generation_token: '',
  }
}

export function readPersistedMobileTopicTask(
  stepValue: unknown,
): PersistedMobileTopicTask | null {
  const step = record(stepValue)
  const topic = readMobileTopicDraft(step)
  // `mobile_active_task` is a mobile-only recovery hint. Desktop saves do not
  // maintain it, so it can become stale after the same project is edited on
  // PC. The nested/flat topic state is the domain authority; copy has
  // precedence if legacy data contains both task ids.
  if (topic.copyTaskId && topic.copyStatus === 'processing') {
    return { id: topic.copyTaskId, kind: 'topic_copy' }
  }
  if (topic.ideasTaskId && topic.ideasStatus === 'processing') {
    return { id: topic.ideasTaskId, kind: 'topic_ideas' }
  }
  return null
}

export function isPersistedMobileTopicTaskUnresolved(
  stepValue: unknown,
  kind: MobileTopicTaskKind,
  taskId: string,
): boolean {
  const topic = readMobileTopicDraft(stepValue)
  return kind === 'topic_ideas'
    ? topic.ideasTaskId === taskId && topic.ideasStatus === 'processing'
    : topic.copyTaskId === taskId && topic.copyStatus === 'processing'
}

function statusField(
  value: Record<string, unknown>,
  key: string,
  fallback: MobileTopicStatus,
): MobileTopicStatus {
  const candidate = value[key]
  return typeof candidate === 'string' && STATUS_VALUES.has(candidate as MobileTopicStatus)
    ? candidate as MobileTopicStatus
    : fallback
}

function arrayField(
  value: Record<string, unknown>,
  key: string,
  fallback: unknown,
): string[] {
  const candidate = Object.prototype.hasOwnProperty.call(value, key)
    ? value[key]
    : fallback
  return Array.isArray(candidate)
    ? candidate.filter((item): item is string => typeof item === 'string')
    : []
}

function stringField(
  value: Record<string, unknown>,
  key: string,
  fallback: string,
): string {
  return Object.prototype.hasOwnProperty.call(value, key)
    ? text(value[key])
    : fallback
}

function nullableText(value: unknown): string | null {
  const result = text(value)
  return result || null
}

function firstNonEmptyText(...values: unknown[]): string {
  for (const value of values) {
    const candidate = text(value).trim()
    if (candidate) return candidate
  }
  return ''
}

function text(value: unknown): string {
  return typeof value === 'string' ? value : ''
}

function record(value: unknown): Record<string, unknown> {
  return value && typeof value === 'object' && !Array.isArray(value)
    ? value as Record<string, unknown>
    : {}
}
