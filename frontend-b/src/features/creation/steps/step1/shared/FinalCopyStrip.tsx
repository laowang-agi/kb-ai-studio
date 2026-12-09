import { FileText, ShieldCheck, Languages, Loader2, CheckCircle2 } from 'lucide-react';
import { useCreation, enumerateFinalSources, resolveFinalText, type FinalCopySource } from '../../../CreationContext';

const CHEVRON_SVG = 'url("data:image/svg+xml;charset=UTF-8,%3csvg xmlns=\'http://www.w3.org/2000/svg\' fill=\'none\' viewBox=\'0 0 24 24\' stroke=\'%237c3aed\' stroke-width=\'2\'%3e%3cpath stroke-linecap=\'round\' stroke-linejoin=\'round\' d=\'M19 9l-7 7-7-7\'/%3e%3c/svg%3e")';

type Props = {
  /** 违禁词检查 */
  forbiddenStatus?: 'idle' | 'processing' | 'success' | 'error';
  forbiddenChecked?: boolean;
  onForbiddenCheck?: () => void;
  /** 翻译 */
  translationStatus?: 'idle' | 'processing' | 'success' | 'error';
  onTranslate?: () => void;
};

export default function FinalCopyStrip({
  forbiddenStatus = 'idle',
  forbiddenChecked = false,
  onForbiddenCheck,
  translationStatus = 'idle',
  onTranslate,
}: Props) {
  const { step1, updateStep1 } = useCreation();
  const sources = enumerateFinalSources(step1);
  const resolved = resolveFinalText(step1);
  const finalText = resolved.text;
  const hasContent = finalText.trim().length > 0;

  // 只列出有内容的源（最少要让用户能看到当前选中的）
  const selectable = sources.filter(s => s.text.trim() || s.source === step1.finalCopySource);

  return (
    <div className="shrink-0 rounded-2xl border border-slate-100 bg-white p-4 space-y-2">
      <div className="flex items-start gap-3">
        <div className="shrink-0 w-9 h-9 rounded-lg bg-violet-50 flex items-center justify-center text-violet-600">
          <FileText size={16} />
        </div>
        <div className="flex-1 min-w-0">
          <div className="flex items-center gap-2 mb-1 flex-wrap">
            <span className="text-[12px] font-semibold text-slate-600">最终文案</span>
            {hasContent ? (
              <span className="text-[11px] font-medium text-slate-400">{finalText.length} 字</span>
            ) : (
              <span className="text-[11px] font-medium text-slate-400">尚未生成</span>
            )}
            <span className="flex-1" />
            <select
              value={step1.finalCopySource}
              onChange={e => updateStep1({ finalCopySource: e.target.value as FinalCopySource })}
              disabled={selectable.length <= 1}
              className="appearance-none cursor-pointer pr-7 bg-white border border-slate-200 rounded-lg pl-2.5 py-1 text-[11px] font-semibold text-slate-700 outline-none focus:border-violet-300 focus:ring-2 focus:ring-violet-100 transition disabled:opacity-60 disabled:cursor-not-allowed"
              style={{
                backgroundImage: CHEVRON_SVG,
                backgroundRepeat: 'no-repeat',
                backgroundPosition: 'right 8px center',
                backgroundSize: '10px',
              }}
            >
              {selectable.map(s => (
                <option key={s.source} value={s.source}>{s.label}</option>
              ))}
            </select>
          </div>
          <p className={`text-sm leading-relaxed line-clamp-2 ${hasContent ? 'text-slate-700' : 'text-slate-400 italic'}`}>
            {hasContent ? finalText : '请先在上方面板完成提取/编辑，并把要使用的版本设为最终文案'}
          </p>
        </div>
      </div>

      <div className="flex items-center justify-end gap-2 pt-1 border-t border-slate-200/70">
        <button
          type="button"
          onClick={onForbiddenCheck}
          disabled={!hasContent || forbiddenStatus === 'processing'}
          title={!hasContent ? '请先准备最终文案' : forbiddenChecked ? '已通过检查' : '对当前最终文案做违禁词检查'}
        className={`flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-[11px] font-semibold transition disabled:cursor-not-allowed disabled:opacity-50 ${
            forbiddenChecked
              ? 'bg-emerald-50 border border-emerald-200 text-emerald-700 hover:bg-emerald-100'
              : 'bg-white border border-slate-200 text-slate-600 hover:border-violet-300 hover:text-violet-700'
          }`}
        >
          {forbiddenStatus === 'processing'
            ? <><Loader2 size={11} className="animate-spin" /> 检查中</>
            : forbiddenChecked
              ? <><CheckCircle2 size={11} /> 已通过检查</>
              : <><ShieldCheck size={11} /> 违禁词检查</>}
        </button>
        <button
          type="button"
          onClick={onTranslate}
          disabled={!hasContent || translationStatus === 'processing'}
          title={!hasContent ? '请先准备最终文案' : '翻译为目标语言'}
          className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-[11px] font-semibold bg-white border border-slate-200 text-slate-600 hover:border-violet-300 hover:text-violet-700 transition disabled:cursor-not-allowed disabled:opacity-50"
        >
          {translationStatus === 'processing'
            ? <><Loader2 size={11} className="animate-spin" /> 翻译中</>
            : <><Languages size={11} /> 翻译</>}
        </button>
      </div>
    </div>
  );
}
