import {
  BookMarked,
  Check,
  ChevronDown,
  Keyboard,
  Loader2,
  RotateCw,
  WandSparkles,
} from 'lucide-react'
import { useId, useState, type ReactNode } from 'react'

import type { BenchmarkLibrary } from '../../api/benchmark'
import type { StyleTemplate } from '../../api/styleTemplate'
import { COPY_TEXT_LIMIT } from '../../features/creation/steps/step1/shared/copyLimits'
import {
  switchMobileTopicMethod,
  type MobileTopicDraft,
} from '../pages/mobileCreationTopicModel'

export type MobileTopicComposerProps = {
  topic: MobileTopicDraft
  libraries: BenchmarkLibrary[]
  styleTemplates: StyleTemplate[]
  catalogsLoading: boolean
  catalogError: string
  busy: boolean
  onChange: (topic: MobileTopicDraft) => void
  onGenerateIdeas: () => void
  onGenerateCopy: () => void
  onRetryCatalogs: () => void
  onManageBenchmark: () => void
  onManageStyle: () => void
}

export default function MobileTopicComposer({
  topic,
  libraries,
  styleTemplates,
  catalogsLoading,
  catalogError,
  busy,
  onChange,
  onGenerateIdeas,
  onGenerateCopy,
  onRetryCatalogs,
  onManageBenchmark,
  onManageStyle,
}: MobileTopicComposerProps) {
  const sourceStage = topic.ideas.length === 0
  const hasGeneratedCopy = Boolean(topic.generatedCopy.trim())
  const selectedLibrary = libraries.find((library) => library.id === topic.benchmarkLibraryId)
  const selectedStyle = styleTemplates.find((template) => template.id === topic.styleTemplateId)
  const selectedStyleReady = Boolean(selectedStyle?.prompt.trim())
  const canGenerateIdeas = topic.method === 'input'
    ? Boolean(topic.inputTheme.trim())
    : Boolean(selectedLibrary?.titles.length)
  const canGenerateCopy = Boolean(
    topic.selectedIdea.trim()
    && topic.ideas.includes(topic.selectedIdea.trim())
    && selectedStyleReady,
  )
  const stageError = sourceStage ? topic.ideasError : topic.copyError

  return (
    <div
      className="pb-1"
      data-topic-stage={hasGeneratedCopy ? 'result' : sourceStage ? 'source' : 'ideas'}
    >
      {catalogError ? (
        <div role="alert" className="mb-3 flex items-start gap-3 rounded-lg bg-amber-50 px-3 py-2.5 text-[12px] font-medium leading-5 text-amber-800">
          <span className="min-w-0 flex-1">{catalogError}</span>
          <button
            type="button"
            onClick={onRetryCatalogs}
            disabled={busy || catalogsLoading}
            className="flex min-h-11 shrink-0 items-center gap-1 font-semibold text-violet-700 disabled:opacity-50"
          >
            <RotateCw size={14} aria-hidden="true" />
            重试
          </button>
        </div>
      ) : null}
      {stageError && !busy ? (
        <p role="alert" className="mb-3 rounded-lg bg-rose-50 px-3 py-2.5 text-[12px] font-semibold leading-5 text-rose-700">
          {stageError}
        </p>
      ) : null}

      {hasGeneratedCopy ? (
        <section aria-label="已生成口播文案">
          <StageHeading
            number="✓"
            title="口播文案已生成"
            detail="当前结果已作为第一步的最终文案"
          />

          <div className="mt-3 rounded-lg border border-violet-200 bg-violet-50/60 px-3 py-3">
            <p className="text-[11px] font-semibold text-violet-600">当前选题</p>
            <p className="mt-1 text-[13px] font-semibold leading-5 text-slate-900">
              {topic.selectedIdea || '原选题信息缺失'}
            </p>
            <p className="mt-2 text-[11px] font-medium text-slate-500">
              文案风格：{selectedStyle?.name || '原模板已删除'}
            </p>
          </div>

          <textarea
            value={topic.generatedCopy}
            maxLength={COPY_TEXT_LIMIT}
            disabled={busy}
            onChange={(event) => onChange({
              ...topic,
              generatedCopy: event.target.value,
            })}
            aria-label="AI 生成的口播文案"
            className="mt-3 h-52 w-full resize-none rounded-lg border border-slate-200 bg-white px-3 py-3 text-[13px] font-medium leading-6 text-slate-800 outline-none focus:border-violet-500 focus:ring-2 focus:ring-violet-500/20 disabled:bg-slate-50"
          />

          <div className="mt-3 grid grid-cols-2 gap-3">
            <button
              type="button"
              disabled={busy}
              onClick={() => onChange({
                ...topic,
                generatedCopy: '',
                copyStatus: 'idle',
                copyError: '',
                copyTaskId: null,
                copyGenerationToken: '',
              })}
              className="min-h-11 rounded-lg border border-slate-300 bg-white text-[13px] font-semibold text-slate-700 disabled:opacity-50"
            >
              换选题
            </button>
            <button
              type="button"
              disabled={busy || !canGenerateCopy}
              onClick={onGenerateCopy}
              className="flex min-h-11 items-center justify-center gap-2 rounded-lg bg-violet-600 text-[13px] font-semibold text-white disabled:bg-slate-300"
            >
              <RotateCw size={15} aria-hidden="true" />
              重新生成
            </button>
          </div>
        </section>
      ) : sourceStage ? (
        <section aria-label="第一阶段：生成候选选题">
          <StageHeading
            number="1"
            title="生成候选选题"
            detail="先生成 5 条选题，确认后再生成口播文案"
          />

          <div className="mt-3 grid grid-cols-2 rounded-lg bg-slate-100 p-1">
            <SourceModeButton
              active={topic.method === 'input'}
              icon={<Keyboard size={15} aria-hidden="true" />}
              label="直接输入主题"
              disabled={busy}
              onClick={() => onChange(switchMobileTopicMethod(topic, 'input'))}
            />
            <SourceModeButton
              active={topic.method === 'library'}
              icon={<BookMarked size={15} aria-hidden="true" />}
              label="对标选题库"
              disabled={busy}
              onClick={() => onChange(switchMobileTopicMethod(topic, 'library'))}
            />
          </div>

          {topic.method === 'input' ? (
            <textarea
              data-autofocus
              value={topic.inputTheme}
              disabled={busy}
              onChange={(event) => onChange({ ...topic, inputTheme: event.target.value })}
              placeholder="例如：夏季敏感肌防晒的三个误区"
              className="mt-3 h-24 w-full resize-none rounded-lg border border-slate-200 bg-white px-3 py-2.5 text-[14px] font-medium leading-6 text-slate-800 outline-none placeholder:text-slate-300 focus:border-violet-500 focus:ring-2 focus:ring-violet-500/20 disabled:bg-slate-50"
            />
          ) : (
            <div className="mt-3">
              <InlineOptionPicker
                label="选择对标选题库"
                value={topic.benchmarkLibraryId}
                options={libraries.map((library) => ({
                  value: library.id,
                  label: library.name,
                  meta: `${library.titles.length} 条标题`,
                }))}
                placeholder={catalogsLoading ? '正在读取选题库' : '暂无对标选题库'}
                disabled={busy || catalogsLoading}
                onChange={(benchmarkLibraryId) => onChange({
                  ...topic,
                  benchmarkLibraryId,
                })}
                manageLabel="管理选题库"
                onManage={onManageBenchmark}
              />
              {!catalogsLoading && !catalogError && libraries.length === 0 ? (
                <EmptyCatalog
                  title="还没有对标选题库"
                  detail="可以先到全局设置创建，也可以切换为直接输入主题。"
                  action="去创建选题库"
                  onAction={onManageBenchmark}
                />
              ) : null}
            </div>
          )}

          <p className="mt-3 text-[11px] font-medium leading-5 text-slate-400">
            开始新一轮选题后，AI 生成的旧文案会清空；自己输入的文案会保留，生成新文案后再替换。
          </p>
          <PrimaryTopicButton
            disabled={busy || !canGenerateIdeas}
            loading={busy && topic.ideasStatus === 'processing'}
            label="生成选题"
            onClick={onGenerateIdeas}
          />
        </section>
      ) : (
        <section aria-label="第二阶段：选择选题并生成文案">
          <div className="flex items-start gap-3">
            <StageHeading
              number="1"
              title="选择一个选题"
              detail={`已生成 ${Math.min(topic.ideas.length, 5)} 条候选`}
            />
            <button
              type="button"
              disabled={busy}
              onClick={() => onChange({
                ...topic,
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
              })}
              className="ml-auto flex min-h-11 shrink-0 items-center text-[12px] font-semibold text-violet-700 disabled:opacity-50"
            >
              修改来源
            </button>
          </div>

          <div className="mt-3 divide-y divide-slate-100 overflow-hidden rounded-lg border border-slate-200 bg-white">
            {topic.ideas.slice(0, 5).map((idea, index) => {
              const active = topic.selectedIdea === idea
              return (
                <button
                  key={`${idea}-${index}`}
                  type="button"
                  aria-pressed={active}
                  disabled={busy}
                  onClick={() => onChange({ ...topic, selectedIdea: idea })}
                  className={`flex min-h-12 w-full items-start gap-3 px-3 py-3 text-left transition disabled:opacity-60 ${
                    active ? 'bg-violet-50 text-violet-800' : 'bg-white text-slate-700'
                  }`}
                >
                  <span className={`mt-0.5 flex h-5 w-5 shrink-0 items-center justify-center rounded-full text-[10px] font-bold ${
                    active ? 'bg-violet-600 text-white' : 'bg-slate-100 text-slate-500'
                  }`}>
                    {active ? <Check size={12} strokeWidth={3} aria-hidden="true" /> : index + 1}
                  </span>
                  <span className="min-w-0 flex-1 text-[13px] font-medium leading-5">{idea}</span>
                </button>
              )
            })}
          </div>

          <div className="mt-4">
            <StageHeading
              number="2"
              title="选择文案风格模板"
              detail="使用全局设置中的真实风格提示词"
            />
            <div className="mt-3">
              <InlineOptionPicker
                label="文案风格模板"
                value={topic.styleTemplateId}
                options={styleTemplates.map((template) => ({
                  value: template.id,
                  label: template.name,
                  meta: template.prompt.trim()
                    ? template.platform || undefined
                    : '缺少风格提示词',
                }))}
                placeholder={catalogsLoading ? '正在读取文案风格' : '请选择文案风格模板'}
                disabled={busy || catalogsLoading}
                onChange={(styleTemplateId) => onChange({
                  ...topic,
                  styleTemplateId,
                })}
                manageLabel="管理风格模板"
                onManage={onManageStyle}
              />
              {!catalogsLoading && !catalogError && styleTemplates.length === 0 ? (
                <EmptyCatalog
                  title="还没有文案风格模板"
                  detail="生成最终文案前，需要先创建一个真实的文案风格模板。"
                  action="去创建风格模板"
                  onAction={onManageStyle}
                />
              ) : null}
              {!catalogsLoading && selectedStyle && !selectedStyleReady ? (
                <div role="alert" className="mt-3 rounded-lg bg-amber-50 px-3 py-2.5 text-[12px] font-medium leading-5 text-amber-800">
                  这个模板还没有风格提示词，请先进入模板管理智能解析或手动补充。
                </div>
              ) : null}
            </div>
          </div>

          <PrimaryTopicButton
            disabled={busy || !canGenerateCopy}
            loading={busy && topic.copyStatus === 'processing'}
            label="生成口播文案"
            onClick={onGenerateCopy}
          />
        </section>
      )}
    </div>
  )
}

function StageHeading({
  number,
  title,
  detail,
}: {
  number: string
  title: string
  detail: string
}) {
  return (
    <div className="flex min-w-0 items-start gap-2.5">
      <span className="mt-0.5 flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-violet-600 text-[10px] font-bold text-white">
        {number}
      </span>
      <div className="min-w-0">
        <h4 className="text-[14px] font-semibold text-slate-900">{title}</h4>
        <p className="mt-0.5 text-[11px] font-medium leading-4 text-slate-500">{detail}</p>
      </div>
    </div>
  )
}

function SourceModeButton({
  active,
  icon,
  label,
  disabled,
  onClick,
}: {
  active: boolean
  icon: ReactNode
  label: string
  disabled: boolean
  onClick: () => void
}) {
  return (
    <button
      type="button"
      aria-pressed={active}
      disabled={disabled}
      onClick={onClick}
      className={`flex min-h-11 items-center justify-center gap-2 rounded-md text-[12px] font-semibold transition disabled:opacity-50 ${
        active
          ? 'bg-white text-violet-700 shadow-sm'
          : 'text-slate-500'
      }`}
    >
      {icon}
      {label}
    </button>
  )
}

function InlineOptionPicker({
  label,
  value,
  options,
  placeholder,
  disabled,
  onChange,
  manageLabel,
  onManage,
}: {
  label: string
  value: string
  options: Array<{ value: string; label: string; meta?: string }>
  placeholder: string
  disabled: boolean
  onChange: (value: string) => void
  manageLabel: string
  onManage: () => void
}) {
  const [open, setOpen] = useState(false)
  const listboxId = useId()
  const selected = options.find((option) => option.value === value)

  return (
    <div
      onKeyDown={(event) => {
        if (open && event.key === 'Escape') {
          event.preventDefault()
          event.stopPropagation()
          setOpen(false)
        }
      }}
    >
      <button
        type="button"
        aria-label={label}
        aria-expanded={open}
        aria-controls={open ? listboxId : undefined}
        aria-haspopup="listbox"
        disabled={disabled}
        onClick={() => setOpen((current) => !current)}
        className="flex min-h-11 w-full items-center rounded-lg border border-slate-200 bg-white px-3 text-left text-[13px] font-semibold text-slate-800 outline-none focus:border-violet-500 focus:ring-2 focus:ring-violet-500/20 disabled:bg-slate-50 disabled:text-slate-400"
      >
        <span className="min-w-0 flex-1 truncate">{selected?.label || placeholder}</span>
        {selected?.meta ? (
          <span className="ml-2 shrink-0 text-[11px] font-medium text-slate-400">{selected.meta}</span>
        ) : null}
        <ChevronDown
          size={16}
          className={`ml-2 shrink-0 text-slate-400 transition ${open ? 'rotate-180' : ''}`}
          aria-hidden="true"
        />
      </button>

      {open ? (
        <div className="mt-2 max-h-48 overflow-y-auto rounded-lg border border-slate-200 bg-white p-1 shadow-lg shadow-slate-200/60">
          <div id={listboxId} role="listbox" aria-label={label}>
            {options.map((option) => {
              const active = option.value === value
              return (
                <button
                  key={option.value}
                  type="button"
                  role="option"
                  aria-selected={active}
                  onClick={() => {
                    onChange(option.value)
                    setOpen(false)
                  }}
                  className={`flex min-h-11 w-full items-center rounded-md px-3 text-left text-[12px] font-semibold ${
                    active ? 'bg-violet-50 text-violet-700' : 'text-slate-700'
                  }`}
                >
                  <span className="min-w-0 flex-1 truncate">{option.label}</span>
                  {option.meta ? (
                    <span className="ml-2 shrink-0 text-[10px] font-medium text-slate-400">{option.meta}</span>
                  ) : null}
                  {active ? <Check size={15} className="ml-2 shrink-0" aria-hidden="true" /> : null}
                </button>
              )
            })}
          </div>
          <button
            type="button"
            onClick={onManage}
            className="mt-1 flex min-h-11 w-full items-center justify-center border-t border-slate-100 px-3 pt-1 text-[12px] font-semibold text-violet-700"
          >
            {manageLabel}
          </button>
        </div>
      ) : null}
    </div>
  )
}

function EmptyCatalog({
  title,
  detail,
  action,
  onAction,
}: {
  title: string
  detail: string
  action: string
  onAction: () => void
}) {
  return (
    <div className="mt-2 rounded-lg bg-slate-50 px-3 py-3">
      <p className="text-[12px] font-semibold text-slate-700">{title}</p>
      <p className="mt-1 text-[11px] font-medium leading-5 text-slate-500">{detail}</p>
      <button
        type="button"
        onClick={onAction}
        className="mt-1.5 flex min-h-11 items-center text-[12px] font-semibold text-violet-700"
      >
        {action}
      </button>
    </div>
  )
}

function PrimaryTopicButton({
  disabled,
  loading,
  label,
  onClick,
}: {
  disabled: boolean
  loading: boolean
  label: string
  onClick: () => void
}) {
  return (
    <button
      type="button"
      disabled={disabled}
      onClick={onClick}
      className="mt-4 flex h-11 w-full items-center justify-center gap-2 rounded-lg bg-violet-600 text-[14px] font-semibold text-white shadow-sm disabled:bg-slate-300"
    >
      {loading
        ? <Loader2 size={17} className="animate-spin" aria-hidden="true" />
        : <WandSparkles size={17} aria-hidden="true" />}
      {label}
    </button>
  )
}
