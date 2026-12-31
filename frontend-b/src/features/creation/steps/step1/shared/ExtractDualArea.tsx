import { Loader2 } from 'lucide-react';
import UseAsFinalPill from './UseAsFinalPill';
import { COPY_TEXT_LIMIT } from './copyLimits';
import type { FinalCopySource } from '../../../CreationContext';

type PanelProps = {
  title: string;
  platformChip?: string | null;
  value: string;
  placeholder: string;
  loading?: boolean;
  loadingText?: string;
  error?: string;
  readOnly?: boolean;
  source: FinalCopySource;
  currentFinalSource: FinalCopySource;
  onChange: (v: string) => void;
  onSelectAsFinal: () => void;
};

function TextPanel(p: PanelProps) {
  const selected = p.source === p.currentFinalSource;
  const hasContent = p.value.trim().length > 0;
  const disabledPill = !hasContent;
  return (
    <div className="flex h-full min-h-0 flex-col bg-white">
      <div className="flex shrink-0 items-center justify-between gap-2 border-b border-slate-50 px-4 py-2">
        <div className="flex items-center gap-2 min-w-0">
          <span className="truncate text-[13px] font-bold text-slate-700">{p.title}</span>
          {p.platformChip && (
            <span className="shrink-0 rounded-full border border-emerald-200 bg-emerald-50 px-2 py-0.5 text-[10px] font-bold text-emerald-700">
              平台 · {p.platformChip}
            </span>
          )}
          {p.loading && (
            <span className="shrink-0 flex items-center gap-1 text-[11px] font-medium text-violet-600">
              <Loader2 size={11} className="animate-spin" /> {p.loadingText ?? '处理中...'}
            </span>
          )}
        </div>
        <UseAsFinalPill selected={selected} disabled={disabledPill} onClick={p.onSelectAsFinal} />
      </div>
      <textarea
        value={p.value}
        maxLength={COPY_TEXT_LIMIT}
        onChange={e => p.onChange(e.target.value)}
        readOnly={p.readOnly}
        placeholder={p.placeholder}
        className={`custom-scrollbar min-h-0 flex-1 w-full resize-none bg-transparent p-4 text-[13px] leading-relaxed outline-none placeholder-slate-400 ${
          selected ? 'text-slate-700' : 'text-slate-500'
        }`}
      />
      {p.error && (
        <div className="shrink-0 px-3.5 py-2 border-t border-rose-100 bg-rose-50/60 text-[11px] font-bold text-rose-600">
          {p.error}
        </div>
      )}
    </div>
  );
}

type Props = {
  /** 原文 */
  original: Omit<PanelProps, 'currentFinalSource' | 'source'> & { source: FinalCopySource };
  /** 仿写 */
  rewrite: Omit<PanelProps, 'currentFinalSource' | 'source'> & { source: FinalCopySource };
  currentFinalSource: FinalCopySource;
};

export default function ExtractDualArea({ original, rewrite, currentFinalSource }: Props) {
  return (
    <div className="relative grid h-full min-h-0 flex-1 grid-cols-1 divide-y divide-slate-100 xl:grid-cols-2 xl:divide-y-0">
      <div aria-hidden className="pointer-events-none absolute inset-y-0 left-1/2 z-10 hidden w-px -translate-x-1/2 bg-slate-100 xl:block" />
      <div className="min-h-0 min-w-0">
        <TextPanel {...original} currentFinalSource={currentFinalSource} />
      </div>
      <div className="min-h-0 min-w-0">
        <TextPanel {...rewrite} currentFinalSource={currentFinalSource} />
      </div>
    </div>
  );
}
