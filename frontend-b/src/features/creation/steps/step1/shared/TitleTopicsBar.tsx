import { CircleCheck, Hash, RefreshCw, Type, Wand2, X } from 'lucide-react';
import { useCreation } from '../../../CreationContext';

type Props = {
  busy?: boolean;
  stale?: boolean;
  onRegenerate?: () => void;
};

export default function TitleTopicsBar({ busy, stale = false, onRegenerate }: Props) {
  const { step1, updateStep1 } = useCreation();
  const { generatedTitle, generatedTopics } = step1;
  const ready = Boolean(generatedTitle.trim() || generatedTopics.length);
  const visibleTopics = generatedTopics.slice(0, 5);
  const hiddenTopicCount = Math.max(0, generatedTopics.length - visibleTopics.length);
  const topicTitle = generatedTopics.map(topic => `#${topic.replace(/^#/, '')}`).join(' ');
  const removeTopic = (index: number) => {
    updateStep1({ generatedTopics: generatedTopics.filter((_, i) => i !== index) });
  };

  return (
    <div className="mx-7 mb-3 flex min-w-0 shrink-0 items-center gap-3 overflow-hidden rounded-xl border border-slate-200 bg-white px-4 py-2.5">
      <Type size={14} className="shrink-0 text-violet-500" />
      <div className="flex min-w-[220px] flex-1 items-center gap-2">
        <span className="shrink-0 text-[12px] font-bold text-slate-500">标题</span>
        <input
          type="text"
          value={generatedTitle}
          onChange={e => updateStep1({ generatedTitle: e.target.value })}
          placeholder="手动生成标题后，也可以在这里修改"
          className="min-w-0 flex-1 truncate rounded-lg border border-slate-200 bg-slate-50/70 px-3 py-1.5 text-[13px] font-bold text-slate-800 outline-none transition placeholder:text-slate-300 focus:border-violet-400 focus:ring-2 focus:ring-violet-100"
        />
      </div>
      <div className="flex min-w-0 max-w-[58%] flex-[0_1_auto] items-center gap-2">
        <span className="shrink-0 text-[12px] font-bold text-slate-500">话题</span>
        <div className="flex min-w-0 items-center gap-1.5 overflow-hidden" title={topicTitle}>
          {generatedTopics.length === 0 ? (
            <span className="truncate text-[11px] text-slate-400">暂无话题，请在最终文案准备好后手动生成</span>
          ) : (
            <>
              {visibleTopics.map((topic, i) => (
                <span
                  key={`${topic}-${i}`}
                  className="inline-flex max-w-[92px] shrink-0 items-center gap-1 rounded-full border border-violet-100 bg-violet-50 px-2 py-0.5 text-[11px] font-bold text-violet-700"
                >
                  <Hash size={10} className="shrink-0" />
                  <span className="min-w-0 truncate">{topic.replace(/^#/, '')}</span>
                  <button
                    type="button"
                    onClick={() => removeTopic(i)}
                    className="-mr-1 flex h-4 w-4 shrink-0 items-center justify-center rounded-full text-violet-300 transition hover:bg-rose-50 hover:text-rose-500"
                    title="删除话题"
                  >
                    <X size={9} />
                  </button>
                </span>
              ))}
              {hiddenTopicCount > 0 && (
                <span className="inline-flex shrink-0 rounded-full border border-slate-200 bg-slate-50 px-2.5 py-0.5 text-[11px] font-bold text-slate-500">
                  +{hiddenTopicCount}
                </span>
              )}
            </>
          )}
        </div>
      </div>
      <div className="ml-auto flex shrink-0 items-center gap-2">
        {ready ? (
          <>
            <CircleCheck size={13} className={stale ? 'text-amber-500' : 'text-emerald-500'} />
            <button
              type="button"
              onClick={onRegenerate}
              disabled={busy || !onRegenerate}
              title={stale ? '当前文案已变化，需要重新生成标题与话题' : '重新生成标题与话题'}
              className={`flex h-8 items-center gap-1.5 rounded-lg px-2.5 text-[12px] font-bold transition disabled:cursor-not-allowed disabled:opacity-40 ${
                stale
                  ? 'bg-amber-50 text-amber-700 hover:bg-amber-100'
                  : 'text-slate-500 hover:bg-violet-50 hover:text-violet-600'
              }`}
            >
              <RefreshCw size={11} className={busy ? 'animate-spin' : ''} />
              {busy ? '生成中' : stale ? '需重新生成' : '重新生成'}
            </button>
          </>
        ) : (
          <button
            type="button"
            onClick={onRegenerate}
            disabled={busy || !onRegenerate}
            title="生成标题与话题"
            className="flex h-9 items-center gap-2 rounded-lg bg-gradient-to-r from-violet-500 to-purple-500 px-4 text-[13px] font-bold text-white shadow-lg shadow-violet-500/30 transition hover:-translate-y-0.5 disabled:cursor-not-allowed disabled:opacity-40 disabled:hover:translate-y-0"
          >
            <Wand2 size={12} className={busy ? 'animate-spin' : ''} />
            {busy ? '生成中' : '生成标题 & 话题'}
          </button>
        )}
      </div>
    </div>
  );
}
