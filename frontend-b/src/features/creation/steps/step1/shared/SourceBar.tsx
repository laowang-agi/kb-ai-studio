import type { ReactNode } from 'react';

type Props = {
  icon: ReactNode;
  label: string;
  detail?: string;
  meta?: string;
  actions?: ReactNode;
  className?: string;
};

/** 提取/输入收起后的"来源细条"，展示当前来源摘要 + 右侧操作（如重新提取） */
export default function SourceBar({ icon, label, detail, meta, actions, className = '' }: Props) {
  return (
    <div className={`flex shrink-0 items-center gap-2.5 rounded-xl border border-slate-200 bg-slate-50/60 px-4 py-2.5 ${className}`}>
      <span className="shrink-0 text-violet-500">
        {icon}
      </span>
      <span className="shrink-0 text-[13px] font-bold text-slate-700">{label}</span>
      {detail && <span className="min-w-0 truncate text-[12px] text-slate-400">{detail}</span>}
      {meta && (
        <>
          <span className="text-slate-300">·</span>
          <span className="shrink-0 text-[12px] text-slate-400">{meta}</span>
        </>
      )}
      <div className="flex-1" />
      {actions}
    </div>
  );
}
