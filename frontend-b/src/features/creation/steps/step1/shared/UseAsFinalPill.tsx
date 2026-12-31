import { CheckCircle2, Circle } from 'lucide-react';

type Props = {
  selected: boolean;
  disabled?: boolean;
  onClick: () => void;
  label?: string;
};

export default function UseAsFinalPill({ selected, disabled, onClick, label }: Props) {
  return (
    <button
      type="button"
      onClick={onClick}
      disabled={disabled}
      title={selected ? '当前最终文案' : '设为最终文案'}
      className={`flex h-8 items-center gap-1.5 rounded-lg px-2.5 text-[11px] font-semibold transition disabled:cursor-not-allowed ${
        selected
          ? 'border border-violet-200 bg-violet-50 text-violet-700'
          : disabled
            ? 'text-slate-300 border border-slate-100'
            : 'text-slate-500 border border-slate-200 bg-white hover:border-violet-300 hover:text-violet-600'
      }`}
    >
      {selected ? <CheckCircle2 size={11} /> : <Circle size={11} />}
      {label ?? (selected ? '当前最终文案' : '设为最终文案')}
    </button>
  );
}
