import { useEffect, useState, type ReactNode } from 'react';
import { AlertCircle, ArrowLeft, BookMarked, Check, ChevronDown, CircleCheck, Feather, FolderTree, Keyboard, Lightbulb, Loader2, PenLine, RotateCw, Wand2 } from 'lucide-react';
import { useToast } from '../../../../feedback/ToastContext';
import { useBackendHealth } from '../../../../backend/BackendHealthContext';
import { listBenchmarkLibraries, type BenchmarkLibrary } from '../../../../../api/benchmark';
import { listStyleTemplates, type StyleTemplate } from '../../../../../api/styleTemplate';
import { useCreation, type TopicMethod } from '../../../CreationContext';
import { useCreationManagementNav } from '../hooks/useCreationManagementNav';
import { useTopicGen } from '../hooks/useTopicGen';
import { COPY_TEXT_LIMIT } from '../shared/copyLimits';
import SourceBar from '../shared/SourceBar';
import TemplateSelect from '../shared/TemplateSelect';
import {
  buildTopicCopyRequest,
  buildTopicIdeasRequest,
} from '../topicGeneration';

export default function TopicPanel() {
  const { showError, showInfo } = useToast();
  const { backendReady } = useBackendHealth();
  const { step1, updateTopic } = useCreation();
  const { navigateToManagement } = useCreationManagementNav();
  const topic = step1.topic;

  const [libraries, setLibraries] = useState<BenchmarkLibrary[]>([]);
  const [styleTemplates, setStyleTemplates] = useState<StyleTemplate[]>([]);

  useEffect(() => {
    if (backendReady !== true) return;
    let cancelled = false;
    void (async () => {
      try {
        const [libs, styles] = await Promise.all([
          listBenchmarkLibraries().catch(() => [] as BenchmarkLibrary[]),
          listStyleTemplates().catch(() => [] as StyleTemplate[]),
        ]);
        if (cancelled) return;
        setLibraries(libs);
        setStyleTemplates(styles);
        if (!topic.benchmarkLibraryId && libs.length) updateTopic({ benchmarkLibraryId: libs[0].id });
        if (!topic.styleTemplateId && styles.length) updateTopic({ styleTemplateId: styles[0].id });
      } catch { /* 静默 */ }
    })();
    return () => { cancelled = true; };
  }, [backendReady]); // eslint-disable-line react-hooks/exhaustive-deps

  const { generateIdeas, generateCopy } = useTopicGen({ showError, showSuccess: showInfo });

  const ideasLoading = topic.ideasStatus === 'processing';
  const copyLoading = topic.copyStatus === 'processing';
  const topicBusy = ideasLoading || copyLoading;
  const hasCopy = topic.generatedCopy.trim().length > 0;
  const visibleIdeas = topic.ideas.slice(0, 5);
  const hasIdeas = visibleIdeas.length > 0;
  const selectedStyleTemplate = styleTemplates.find(s => s.id === topic.styleTemplateId);
  const selectedStyleTemplateName = selectedStyleTemplate?.name ?? '';
  const styleTemplateNames = styleTemplates.map(s => s.name);
  const canGenerateTopicCopy = Boolean(topic.selectedIdea.trim() && selectedStyleTemplate);
  // 直接输入主题且尚未生成选题：把输入做成居中 hero
  const inputHero = topic.method === 'input' && !hasIdeas && !ideasLoading && topic.ideasStatus !== 'error';
  const inputSummary = topic.method === 'input' && hasIdeas && !ideasLoading;
  const showCopyComposer = topic.method === 'library' || hasIdeas || topic.selectedIdea.trim().length > 0;

  function handleGenerateIdeas() {
    if (topicBusy) return;
    if (topic.method === 'library') {
      const lib = libraries.find(l => l.id === topic.benchmarkLibraryId);
      if (!lib) { showError('请先选择对标选题库'); return; }
      if (!lib.titles.length) { showError('当前对标库没有可用标题'); return; }
      const request = buildTopicIdeasRequest({ method: 'library', inputTheme: '', library: lib });
      void generateIdeas(request.text, request.template);
    } else {
      if (!topic.inputTheme.trim()) { showError('请先输入主题 / 方向'); return; }
      const request = buildTopicIdeasRequest({ method: 'input', inputTheme: topic.inputTheme });
      void generateIdeas(request.text, request.template);
    }
  }

  function handleGenerateCopy() {
    if (topicBusy) return;
    if (!topic.selectedIdea.trim()) { showError('请先选择一个选题'); return; }
    if (!selectedStyleTemplate) { showError('请先选择一个文案风格模板'); return; }
    const request = buildTopicCopyRequest({
      selectedIdea: topic.selectedIdea,
      stylePrompt: selectedStyleTemplate.prompt,
    });
    void generateCopy(request.text, request.template);
  }

  function switchTopicMethod(method: TopicMethod) {
    if (topicBusy) return;
    if (method === topic.method) return;
    updateTopic({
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
    });
  }

  // ===== 阶段 B：已生成文案 =====
  if (hasCopy) {
    const styleName = styleTemplates.find(s => s.id === topic.styleTemplateId)?.name;
    return (
      <div className="flex flex-1 min-h-0 flex-col overflow-hidden">
        <SourceBar
          className="mx-7 mt-4"
          icon={<Lightbulb size={13} />}
          label="选题"
          detail={topic.selectedIdea}
          meta={styleName ? `风格：${styleName}` : undefined}
          actions={
            <>
              <button
                type="button"
                onClick={() => updateTopic({ generatedCopy: '', copyStatus: 'idle' })}
                className="flex h-8 shrink-0 items-center gap-1.5 rounded-lg px-3 text-[12px] font-bold text-slate-500 transition hover:bg-white hover:text-violet-600"
              >
                <ArrowLeft size={12} /> 换选题
              </button>
              <button
                type="button"
                onClick={handleGenerateCopy}
                disabled={copyLoading}
                className="flex h-8 shrink-0 items-center gap-1.5 rounded-lg px-3 text-[12px] font-bold text-slate-500 transition hover:bg-white hover:text-violet-600 disabled:opacity-40"
              >
                <RotateCw size={12} /> 重新生成
              </button>
            </>
          }
        />
        <div className="flex flex-1 min-h-0 px-7 py-4">
          <div className="flex h-full min-h-0 flex-1 flex-col overflow-hidden rounded-2xl border border-violet-200 bg-white ring-1 ring-violet-100">
            <div className="flex shrink-0 items-center justify-between gap-3 border-b border-slate-100 px-4 py-2.5">
              <span className="flex items-center gap-2 text-[13px] font-bold text-slate-700"><Feather size={14} className="text-violet-500" />生成文案</span>
              <div className="flex items-center gap-2">
                <span className="rounded-lg border border-slate-200 bg-white px-2 py-1 text-[11px] font-bold text-slate-500">{topic.generatedCopy.length} / {COPY_TEXT_LIMIT}</span>
                <span className="flex items-center gap-1.5 rounded-lg bg-violet-100 px-3 py-1.5 text-[11px] font-bold text-violet-700"><CircleCheck size={13} /> 当前最终文案</span>
              </div>
            </div>
            <textarea
              value={topic.generatedCopy}
              maxLength={COPY_TEXT_LIMIT}
              onChange={e => updateTopic({ generatedCopy: e.target.value })}
              className="custom-scrollbar min-h-0 flex-1 resize-none bg-transparent p-5 text-[14px] leading-relaxed text-slate-700 outline-none"
            />
          </div>
        </div>
      </div>
    );
  }

  // ===== 阶段 A：配置 + 选题列表 =====
  return (
    <div className="flex flex-1 min-h-0 flex-col gap-3 px-7 py-4">
      {/* 方式切换 */}
      <div className="flex shrink-0 items-center gap-2.5">
        <span className="text-[12px] font-bold text-slate-400">生成选题方式</span>
        <div className="inline-flex items-center gap-0.5 rounded-lg bg-slate-100 p-0.5">
          {([['input', '直接输入主题', Keyboard], ['library', '对标选题库', BookMarked]] as [TopicMethod, string, typeof Keyboard][]).map(([key, label, Icon]) => (
            <button
              key={key}
              type="button"
              disabled={topicBusy}
              onClick={() => switchTopicMethod(key)}
              className={`flex items-center gap-1.5 rounded-md px-3 py-1.5 text-[12px] font-bold transition disabled:cursor-not-allowed disabled:opacity-50 ${topic.method === key ? 'bg-white text-violet-700 shadow-sm' : 'text-slate-500 hover:text-slate-700'}`}
            >
              <Icon size={11} /> {label}
            </button>
          ))}
        </div>
      </div>

      {inputSummary && (
        <SourceBar
          className="mx-0 mt-0"
          icon={
            <span className="flex h-9 w-9 items-center justify-center rounded-md bg-violet-100 text-violet-600">
              <Keyboard size={13} />
            </span>
          }
          label="主题"
          detail={topic.inputTheme}
          actions={
            <>
              <button
                type="button"
                disabled={topicBusy}
                onClick={() => updateTopic({ ideas: [], selectedIdea: '', generatedCopy: '', ideasStatus: 'idle', copyStatus: 'idle' })}
                className="flex h-8 shrink-0 items-center gap-1.5 rounded-lg px-3 text-[12px] font-bold text-slate-500 transition hover:bg-white hover:text-violet-600 disabled:cursor-not-allowed disabled:opacity-40"
              >
                <PenLine size={12} /> 改主题
              </button>
              <button
                type="button"
                onClick={handleGenerateIdeas}
                disabled={ideasLoading}
                className="flex h-8 shrink-0 items-center gap-1.5 rounded-lg px-3 text-[12px] font-bold text-slate-500 transition hover:bg-white hover:text-violet-600 disabled:opacity-40"
              >
                <RotateCw size={12} /> 重新生成
              </button>
            </>
          }
        />
      )}

      {/* ① 生成选题 */}
      {!inputHero && !inputSummary && (
      <div className="shrink-0">
        <div className="mb-2 flex items-center gap-2">
          <span className="flex h-5 w-5 items-center justify-center rounded-full bg-violet-600 text-[10px] font-black text-white">1</span>
          <span className="text-[13px] font-bold text-slate-700">{topic.method === 'input' ? '输入主题 / 方向，AI 生成选题' : '从「对标选题库」生成新选题'}</span>
        </div>
        {topic.method === 'input' ? (
          <div className="space-y-2">
            <textarea
              value={topic.inputTheme}
              disabled={topicBusy}
              onChange={e => updateTopic({ inputTheme: e.target.value })}
              rows={2}
              placeholder='例如：面向想减肥但总反弹的上班族，做几个"踩坑 / 避坑"角度的选题，语气接地气一点……'
              className="w-full resize-none rounded-xl border border-slate-200 bg-white px-4 py-3 text-[13px] leading-relaxed text-slate-700 outline-none transition placeholder:text-slate-300 focus:border-violet-300"
            />
            <div className="flex justify-end">
              <button
                type="button"
                onClick={handleGenerateIdeas}
                disabled={ideasLoading}
                className="flex h-10 items-center gap-2 rounded-xl bg-gradient-to-r from-violet-500 to-purple-500 px-5 text-[13px] font-bold text-white shadow-lg shadow-violet-500/30 transition hover:-translate-y-0.5 disabled:opacity-60"
              >
                {ideasLoading ? <Loader2 size={14} className="animate-spin" /> : <Wand2 size={14} />} 生成选题
              </button>
            </div>
          </div>
        ) : (
          <div className="flex items-center gap-2">
            <WorkflowSelect
              value={topic.benchmarkLibraryId}
              placeholder="暂无对标选题库"
              options={libraries.map(lib => ({ value: lib.id, label: `${lib.name}（${lib.titles.length} 条）` }))}
              onChange={value => updateTopic({ benchmarkLibraryId: value })}
              icon={<BookMarked size={13} className={topic.benchmarkLibraryId ? 'text-violet-500' : 'text-slate-300'} />}
              disabled={topicBusy}
            />
            <button type="button" onClick={() => void navigateToManagement('/settings?section=templates&tab=benchmark')} className="flex h-10 items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 text-[13px] font-bold text-slate-600 transition hover:border-violet-200 hover:text-violet-600 focus:border-violet-300 focus:outline-none focus:ring-2 focus:ring-violet-100">
              <FolderTree size={14} className="shrink-0 text-slate-500" /> 选题库管理
            </button>
            <div className="flex-1" />
            <button
              type="button"
              onClick={handleGenerateIdeas}
              disabled={ideasLoading || !topic.benchmarkLibraryId}
              title={!topic.benchmarkLibraryId ? '请先新建或选择一个对标选题库' : undefined}
              className="flex h-10 items-center gap-2 rounded-xl bg-gradient-to-r from-violet-500 to-purple-500 px-5 text-[13px] font-bold text-white shadow-lg shadow-violet-500/30 transition hover:-translate-y-0.5 disabled:opacity-60"
            >
              {ideasLoading ? <Loader2 size={14} className="animate-spin" /> : (topic.ideas.length ? <RotateCw size={14} /> : <Wand2 size={14} />)} {topic.ideas.length ? '刷新选题' : '生成选题'}
            </button>
          </div>
        )}
      </div>
      )}

      {/* 选题列表 / 直接输入 hero */}
      <div className="min-h-0 flex-1 overflow-y-auto custom-scrollbar">
        {inputHero ? (
          <div className="flex h-full flex-col items-center justify-center px-8">
            <div className="w-full max-w-[660px]">
              <div className="mb-5 text-center">
                <div className="mx-auto mb-3 flex h-16 w-16 items-center justify-center rounded-2xl border border-violet-100 bg-violet-50 text-violet-500"><Lightbulb size={26} /></div>
                <h3 className="text-lg font-black text-slate-800">输入主题，AI 帮你出选题</h3>
                <p className="mt-1.5 text-[13px] text-slate-400">描述你想做的方向，AI 列出一批候选选题，选一条再生成文案</p>
              </div>
              <textarea
                value={topic.inputTheme}
                disabled={topicBusy}
                onChange={e => updateTopic({ inputTheme: e.target.value })}
                rows={3}
                placeholder='例如：面向想减肥但总反弹的上班族，做几个"踩坑 / 避坑"角度的选题，语气接地气一点……'
                className="w-full resize-none rounded-xl border border-slate-200 bg-white px-4 py-3 text-[13px] leading-relaxed text-slate-700 shadow-sm outline-none transition placeholder:text-slate-300 focus:border-violet-300"
              />
              <div className="mt-3 flex justify-end">
                <button
                  type="button"
                  onClick={handleGenerateIdeas}
                  disabled={ideasLoading}
                  className="flex h-11 items-center gap-2 rounded-xl bg-gradient-to-r from-violet-500 to-purple-500 px-7 text-[14px] font-bold text-white shadow-lg shadow-violet-500/30 transition hover:-translate-y-0.5 disabled:opacity-60"
                >
                  {ideasLoading ? <Loader2 size={14} className="animate-spin" /> : <Wand2 size={14} />} 生成选题
                </button>
              </div>
              <p className="mt-4 text-center text-[11px] text-slate-300">点「生成选题」后，候选选题会列出来供你挑选，再选风格模板生成文案</p>
            </div>
          </div>
        ) : ideasLoading ? (
          <div className="flex h-full flex-col items-center justify-center text-center">
            <Loader2 size={22} className="mb-2 animate-spin text-violet-500" />
            <div className="text-[13px] font-bold text-slate-600">正在生成选题…</div>
          </div>
        ) : topic.ideasStatus === 'error' ? (
          <div className="flex h-full flex-col items-center justify-center px-6 text-center">
            <AlertCircle size={22} className="mb-2 text-rose-500" />
            <div className="text-[13px] font-bold text-slate-700">生成选题失败</div>
            <div className="mt-1 text-[12px] text-slate-500">{topic.ideasError}</div>
          </div>
        ) : visibleIdeas.length ? (
          <div className="space-y-2">
            {visibleIdeas.map((idea, index) => {
              const active = topic.selectedIdea === idea;
              return (
                <button
                  key={`${idea}-${index}`}
                  type="button"
                  disabled={topicBusy}
                  onClick={() => updateTopic({ selectedIdea: idea })}
                  className={`flex w-full items-center gap-3 rounded-xl border px-4 py-3 text-left transition disabled:cursor-not-allowed disabled:opacity-60 ${active ? 'border-violet-500 bg-violet-50 shadow-[0_6px_18px_rgba(168,85,247,0.10)]' : 'border-slate-200 bg-white hover:border-violet-300 hover:bg-violet-50'}`}
                >
                  <span className={`inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-full text-xs font-black ${active ? 'bg-violet-100 text-violet-700' : 'bg-black/5 text-slate-500'}`}>{index + 1}</span>
                  <span className={`truncate text-[13px] ${active ? 'font-semibold text-violet-700' : 'text-slate-700'}`}>{idea}</span>
                </button>
              );
            })}
          </div>
        ) : (
          <div className="flex h-full flex-col items-center justify-center text-center">
            <div className="mb-3 flex h-14 w-14 items-center justify-center rounded-2xl border border-slate-200 bg-slate-50 text-xl text-slate-300"><Lightbulb size={24} /></div>
            <div className="text-[13px] font-bold text-slate-500">{topic.method === 'input' ? '写下主题，点「生成选题」' : '选好对标选题库，点「生成选题」'}</div>
            <div className="mt-1 text-[12px] text-slate-400">AI 会列出候选选题，选一条再生成文案</div>
          </div>
        )}
      </div>

      {/* ② 生成文案 */}
      {showCopyComposer && (
      <div className="shrink-0 -mx-7 -mb-4 border-t border-slate-200/70 bg-slate-50/40 px-7 py-3">
        <div className="mb-2 flex items-center gap-2">
          <span className={`flex h-5 w-5 items-center justify-center rounded-full text-[10px] font-black text-white ${topic.selectedIdea ? 'bg-violet-600' : 'bg-slate-300'}`}>2</span>
          <span className={`text-[13px] font-bold ${topic.selectedIdea ? 'text-slate-700' : 'text-slate-400'}`}>选「文案风格模板」，基于选中的选题生成文案</span>
          {topic.selectedIdea && <span className="text-[11px] font-bold text-violet-500">已选：第 {Math.max(visibleIdeas.indexOf(topic.selectedIdea), 0) + 1} 条</span>}
        </div>
        <div className="flex items-center gap-2">
          <TemplateSelect
            value={selectedStyleTemplateName}
            options={styleTemplateNames}
            placeholder="暂无文案风格模板"
            onChange={name => updateTopic({ styleTemplateId: styleTemplates.find(s => s.name === name)?.id ?? '' })}
            onManage={() => void navigateToManagement('/settings?section=templates&tab=style')}
            disabled={topicBusy}
            menuPlacement="top"
            manageLabel="模板库管理"
            createLabel="去新建文案风格模板"
          />
          <div className="flex-1" />
          <button
            type="button"
            onClick={handleGenerateCopy}
            disabled={!canGenerateTopicCopy || copyLoading}
            title={!topic.selectedIdea ? '请先生成并选择一个选题' : !selectedStyleTemplate ? '请先选择一个文案风格模板' : undefined}
            className={`flex h-10 items-center gap-2 rounded-xl px-5 text-[13px] font-bold transition ${canGenerateTopicCopy && !copyLoading ? 'bg-gradient-to-r from-violet-500 to-purple-500 text-white shadow-lg shadow-violet-500/30 hover:-translate-y-0.5' : 'cursor-not-allowed bg-slate-100 text-slate-400'}`}
          >
            {copyLoading ? <Loader2 size={14} className="animate-spin" /> : <Wand2 size={14} />} 生成文案
          </button>
        </div>
      </div>
      )}
    </div>
  );
}

type SelectOption = {
  value: string;
  label: string;
};

function WorkflowSelect({
  value,
  placeholder,
  options,
  onChange,
  icon,
  disabled = false,
}: {
  value: string;
  placeholder: string;
  options: SelectOption[];
  onChange: (value: string) => void;
  icon?: ReactNode;
  disabled?: boolean;
}) {
  const [open, setOpen] = useState(false);
  const selected = options.find(option => option.value === value);
  const controlDisabled = disabled || options.length === 0;

  return (
    <div className={`relative h-10 ${open ? 'min-w-[220px] max-w-[260px]' : 'min-w-[154px] max-w-[180px]'}`}>
      <button
        type="button"
        disabled={controlDisabled}
        onClick={() => setOpen(current => !current)}
        className={`flex h-10 w-full items-center gap-2 rounded-lg border bg-white px-3 text-left text-[13px] font-bold text-slate-700 outline-none transition hover:border-violet-300 focus:border-violet-400 focus:ring-2 focus:ring-violet-100 disabled:cursor-not-allowed disabled:bg-slate-50 disabled:text-slate-400 ${
          open || selected ? 'border-violet-300 shadow-sm shadow-violet-500/10' : 'border-slate-200'
        }`}
      >
        {icon}
        <span className="min-w-0 flex-1 truncate">{selected?.label ?? placeholder}</span>
        <ChevronDown size={13} className={`shrink-0 text-violet-500 transition ${open ? 'rotate-180' : ''}`} />
      </button>
      {open && !controlDisabled && (
        <div className="absolute left-0 right-0 top-[calc(100%+6px)] z-40 max-h-56 overflow-y-auto rounded-xl border border-slate-200 bg-white p-1.5 shadow-[0_18px_45px_rgba(15,23,42,0.14)]">
          {options.map(option => {
            const active = option.value === value;
            return (
              <button
                key={option.value}
                type="button"
                onClick={() => {
                  onChange(option.value);
                  setOpen(false);
                }}
                className={`flex w-full items-center gap-2 rounded-lg px-3 py-2 text-left text-[13px] font-bold transition ${
                  active ? 'bg-violet-50 text-violet-700' : 'text-slate-600 hover:bg-slate-50 hover:text-slate-900'
                }`}
              >
                <span className="min-w-0 flex-1 truncate">{option.label}</span>
                {active && <Check size={13} className="shrink-0 text-violet-600" />}
              </button>
            );
          })}
        </div>
      )}
    </div>
  );
}
