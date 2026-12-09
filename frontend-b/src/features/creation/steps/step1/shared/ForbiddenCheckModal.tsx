import { Loader2, ShieldAlert, ShieldCheck, X } from 'lucide-react';
import ModalPortal from '../../../../feedback/ModalPortal';
import type { ForbiddenWordCheckResult } from '../../../../../api/forbiddenWord';

type Props = {
  open: boolean;
  sourceText: string;
  loading: boolean;
  result: ForbiddenWordCheckResult | null;
  onAccept: () => void;
  onKeepOriginal: () => void;
  onClose: () => void;
};

const RISK_CLASS: Record<string, string> = {
  高: 'bg-rose-100 text-rose-700',
  中: 'bg-amber-100 text-amber-700',
  低: 'bg-slate-100 text-slate-600',
};

export default function ForbiddenCheckModal({ open, sourceText, loading, result, onAccept, onKeepOriginal, onClose }: Props) {
  if (!open) return null;
  const displayReplacements = (result?.replacements ?? []).filter(item =>
    replacementMatchesText(item, sourceText, result?.revised_text ?? '')
  );
  const clean = result ? displayReplacements.length === 0 : undefined;
  const canClose = !loading;

  return (
    <ModalPortal>
      <div
        className="fixed inset-0 z-[120] flex items-center justify-center bg-black/50 p-4 backdrop-blur-sm"
        onClick={() => {
          if (canClose) onClose();
        }}
      >
        <div
          className="flex max-h-[88vh] w-full max-w-[1280px] flex-col overflow-hidden rounded-2xl bg-white shadow-[0_30px_80px_rgba(15,23,42,0.25)]"
          onClick={e => e.stopPropagation()}
        >
          <div className="flex shrink-0 items-center justify-between border-b border-slate-100 px-8 py-5">
            <div className="flex items-center gap-2">
              {clean ? <ShieldCheck size={20} className="text-emerald-500" /> : <ShieldAlert size={20} className="text-amber-500" />}
              <h3 className="text-lg font-black text-slate-900">违禁词检查结果</h3>
              {result && (
                <span className={`ml-2 rounded-full border px-2.5 py-0.5 text-xs font-bold ${clean ? 'border-emerald-200 bg-emerald-50 text-emerald-700' : 'border-amber-200 bg-amber-50 text-amber-700'}`}>
                  {clean ? '无违规' : `${displayReplacements.length} 处替换`}
                </span>
              )}
            </div>
            <button
              type="button"
              onClick={onClose}
              disabled={!canClose}
              className="flex h-9 w-9 items-center justify-center rounded-full text-slate-400 transition hover:bg-slate-100 hover:text-slate-700 disabled:cursor-not-allowed disabled:opacity-40 disabled:hover:bg-transparent disabled:hover:text-slate-400"
            >
              <X size={16} />
            </button>
          </div>

          <div className="custom-scrollbar min-h-0 flex-1 space-y-4 overflow-y-auto px-8 py-6">
            <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
              <div>
                <div className="mb-2 text-xs font-bold text-slate-500">原文</div>
                <div className="custom-scrollbar h-[360px] overflow-y-auto whitespace-pre-wrap rounded-xl border border-slate-200 bg-slate-50 p-4 text-sm leading-relaxed text-slate-700">
                  <HighlightedText
                    text={sourceText}
                    words={displayReplacements.map(item => item.original)}
                    tone="source"
                  />
                </div>
              </div>
              <div>
                <div className="mb-2 text-xs font-bold text-slate-500">AI 替换后{clean ? '（无需修改）' : ''}</div>
                <div className={`custom-scrollbar h-[360px] overflow-y-auto whitespace-pre-wrap rounded-xl border p-4 text-sm leading-relaxed ${clean ? 'border-emerald-200 bg-emerald-50/40 text-emerald-900' : 'border-violet-200 bg-violet-50/40 text-slate-800'}`}>
                  {loading ? (
                    <span className="flex items-center gap-2 italic text-violet-500"><Loader2 size={14} className="animate-spin" />正在检查违禁词…</span>
                  ) : (
                    result?.revised_text
                      ? (
                        <HighlightedText
                          text={result.revised_text}
                          words={displayReplacements.map(item => item.replacement)}
                          tone="replacement"
                        />
                      )
                      : <span className="italic text-slate-400">结果将显示在这里</span>
                  )}
                </div>
              </div>
            </div>

            {result && displayReplacements.length > 0 && (
              <div>
                <div className="mb-2 text-xs font-bold text-slate-500">替换对照表</div>
                <div className="overflow-hidden rounded-xl border border-slate-200">
                  <table className="w-full text-sm">
                    <thead className="bg-slate-50 text-xs text-slate-500">
                      <tr>
                        <th className="w-12 px-3 py-2 text-center">#</th>
                        <th className="px-3 py-2 text-left">原词</th>
                        <th className="px-3 py-2 text-left">替换为</th>
                        <th className="w-32 px-3 py-2 text-left">违规类型</th>
                        <th className="w-20 px-3 py-2 text-center">风险</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-100">
                      {displayReplacements.map((r, idx) => (
                        <tr key={idx} className="transition hover:bg-slate-50/60">
                          <td className="px-3 py-2 text-center font-mono text-xs text-slate-400">{r.index || idx + 1}</td>
                          <td className="px-3 py-2 text-slate-700">{r.original}</td>
                          <td className="px-3 py-2 font-bold text-violet-700">{r.replacement}</td>
                          <td className="px-3 py-2 text-xs text-slate-500">{r.category}</td>
                          <td className="px-3 py-2 text-center">
                            <span className={`inline-block rounded-full px-2 py-0.5 text-[10px] font-bold ${RISK_CLASS[r.risk_level] || RISK_CLASS['低']}`}>
                              {r.risk_level || '低'}
                            </span>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            )}
          </div>

          <div className="flex shrink-0 items-center justify-end gap-2 border-t border-slate-100 px-8 py-5">
            <button
              type="button"
              onClick={onKeepOriginal}
              disabled={loading || !result}
              className="rounded-lg border border-slate-200 px-4 py-2 text-sm font-bold text-slate-600 transition hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-50 disabled:hover:bg-white"
            >
              保留原文
            </button>
            <button
              type="button"
              onClick={onAccept}
              disabled={loading || !result}
              className={`rounded-lg px-5 py-2 text-sm font-bold text-white shadow-[0_10px_24px_rgba(139,92,246,0.30)] transition hover:-translate-y-0.5 disabled:cursor-not-allowed disabled:opacity-50 ${clean ? 'bg-emerald-500 shadow-emerald-500/30 hover:bg-emerald-600' : 'bg-gradient-to-r from-violet-500 to-purple-500'}`}
            >
              {clean ? '确认通过' : '采用替换后文案'}
            </button>
          </div>
        </div>
      </div>
    </ModalPortal>
  );
}

function replacementMatchesText(
  item: { original: string; replacement: string },
  sourceText: string,
  revisedText: string,
) {
  const original = String(item.original || '').trim();
  const replacement = String(item.replacement || '').trim();
  return Boolean(
    (original && sourceText.includes(original))
    || (replacement && revisedText.includes(replacement))
  );
}

function HighlightedText({
  text,
  words,
  tone,
}: {
  text: string;
  words: string[];
  tone: 'source' | 'replacement';
}) {
  const cleanWords = Array.from(new Set(words.map(word => word.trim()).filter(Boolean)));
  if (!cleanWords.length) return <>{text}</>;

  const escaped = cleanWords
    .map(word => word.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'))
    .sort((a, b) => b.length - a.length);
  const matcher = new RegExp(`(${escaped.join('|')})`, 'g');
  const parts = text.split(matcher);
  const className = tone === 'source'
    ? 'rounded bg-rose-100 px-0.5 text-rose-700'
    : 'rounded bg-violet-100 px-0.5 font-bold text-violet-700';

  return (
    <>
      {parts.map((part, index) => {
        if (!part) return null;
        const highlighted = cleanWords.includes(part);
        return highlighted
          ? <mark key={`${part}-${index}`} className={className}>{part}</mark>
          : <span key={`${part}-${index}`}>{part}</span>;
      })}
    </>
  );
}
