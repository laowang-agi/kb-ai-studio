import { useState, type ReactNode } from 'react';
import { CircleCheck, Columns2, RefreshCw } from 'lucide-react';
import ExtractDualArea from './ExtractDualArea';
import { COPY_TEXT_LIMIT } from './copyLimits';
import type { ExtractModeDraft, FinalCopySource } from '../../../CreationContext';

type DualMode = 'link' | 'video' | 'audio';
type CopyView = 'original' | 'rewrite' | 'compare';

const MODE_LABELS: Record<DualMode, { original: string; sourceOriginal: FinalCopySource; sourceRewrite: FinalCopySource }> = {
  link: { original: '原文', sourceOriginal: 'link_original', sourceRewrite: 'link_rewrite' },
  video: { original: '原文（转写）', sourceOriginal: 'video_original', sourceRewrite: 'video_rewrite' },
  audio: { original: '原文（转写）', sourceOriginal: 'audio_original', sourceRewrite: 'audio_rewrite' },
};

type Props = {
  mode: DualMode;
  draft: ExtractModeDraft;
  platformChip?: string | null;
  finalSource: FinalCopySource;
  busy?: boolean;
  onChangeOriginal: (v: string) => void;
  onChangeRewrite: (v: string) => void;
  onSetFinal: (source: FinalCopySource) => void;
  onRegenerate?: () => void;
};

/** Step 1 文案 hero：原文 / AI 仿写 / 对比 切换 + 设为最终 + 字数 + 重新仿写 */
export default function CopyEditor({
  mode,
  draft,
  platformChip,
  finalSource,
  busy,
  onChangeOriginal,
  onChangeRewrite,
  onSetFinal,
  onRegenerate,
}: Props) {
  const labels = MODE_LABELS[mode];
  const [view, setView] = useState<CopyView>(draft.rewriteText.trim() ? 'rewrite' : 'original');

  const currentText = view === 'rewrite' ? draft.rewriteText : draft.originalText;
  const currentSource = view === 'rewrite' ? labels.sourceRewrite : labels.sourceOriginal;
  const isCurrentFinal = finalSource === currentSource;

  return (
    <div className="flex h-full min-h-0 flex-1 w-full flex-col overflow-hidden rounded-2xl border border-violet-200 bg-white ring-1 ring-violet-100">
      <div className="flex shrink-0 items-center justify-between gap-3 border-b border-slate-100 px-4 py-2.5">
        <div className="inline-flex items-center gap-0.5 rounded-lg bg-slate-100 p-0.5">
          <ViewTab label={labels.original} active={view === 'original'} onClick={() => setView('original')} />
          <ViewTab label="AI 仿写" active={view === 'rewrite'} onClick={() => setView('rewrite')} />
          <ViewTab
            label="对比"
            icon={<Columns2 size={12} />}
            active={view === 'compare'}
            onClick={() => setView('compare')}
          />
        </div>
        <div className="flex items-center gap-2">
          {view === 'compare' ? (
            <span className="text-[12px] font-medium text-slate-400">左右各自可编辑，点列头「设为最终文案」择一</span>
          ) : (
            <>
              {onRegenerate && (
                <button
                  type="button"
                  onClick={onRegenerate}
                  disabled={busy || !draft.originalText.trim()}
                  className="flex h-8 items-center gap-1.5 rounded-lg px-2.5 text-[12px] font-bold text-slate-500 transition hover:bg-violet-50 hover:text-violet-600 disabled:opacity-40 disabled:cursor-not-allowed"
                >
                  <RefreshCw size={12} className={busy ? 'animate-spin' : ''} /> 重新仿写
                </button>
              )}
              <span className="rounded-lg border border-slate-200 bg-white px-2 py-1 text-[11px] font-bold text-slate-500">
                {currentText.length} / {COPY_TEXT_LIMIT}
              </span>
              <button
                type="button"
                onClick={() => onSetFinal(currentSource)}
                className={`flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-[11px] font-bold transition ${
                  isCurrentFinal
                    ? 'bg-violet-100 text-violet-700'
                    : 'border border-slate-200 bg-white text-slate-500 hover:border-violet-200 hover:text-violet-600'
                }`}
              >
                <CircleCheck size={13} /> {isCurrentFinal ? '当前最终文案' : '设为最终文案'}
              </button>
            </>
          )}
        </div>
      </div>

      {view === 'compare' ? (
        <div className="min-h-0 flex-1">
          <ExtractDualArea
            currentFinalSource={finalSource}
            original={{
              title: labels.original,
              platformChip: platformChip ?? null,
              value: draft.originalText,
              placeholder: '提取完成后，原文会显示在这里。',
              source: labels.sourceOriginal,
              readOnly: busy,
              onChange: onChangeOriginal,
              onSelectAsFinal: () => onSetFinal(labels.sourceOriginal),
            }}
            rewrite={{
              title: 'AI 仿写',
              value: draft.rewriteText,
              placeholder: '仿写完成后，结果会显示在这里。',
              source: labels.sourceRewrite,
              readOnly: busy,
              onChange: onChangeRewrite,
              onSelectAsFinal: () => onSetFinal(labels.sourceRewrite),
            }}
          />
        </div>
      ) : (
        <textarea
          value={currentText}
          maxLength={COPY_TEXT_LIMIT}
          onChange={(e) => (view === 'rewrite' ? onChangeRewrite(e.target.value) : onChangeOriginal(e.target.value))}
          readOnly={busy}
          placeholder={view === 'rewrite' ? '仿写完成后，结果会显示在这里。' : '提取完成后，原文会显示在这里。'}
          className="custom-scrollbar block min-h-0 w-full flex-1 resize-none bg-transparent p-5 text-[14px] leading-relaxed text-slate-700 placeholder-slate-400 outline-none"
        />
      )}
    </div>
  );
}

function ViewTab({
  label,
  icon,
  active,
  onClick,
}: {
  label: string;
  icon?: ReactNode;
  active: boolean;
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      className={`flex items-center gap-1.5 rounded-md px-3 py-1.5 text-[12px] font-bold transition ${
        active ? 'bg-white text-violet-700 shadow-sm' : 'text-slate-500 hover:text-slate-700'
      }`}
    >
      {icon}
      {label}
    </button>
  );
}
