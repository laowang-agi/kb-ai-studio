import type { ReactNode } from 'react';

type StepPreviewFrameProps = {
  children: ReactNode;
  className?: string;
};

type StepPreviewEmptyStateProps = {
  icon?: ReactNode;
  title: string;
  detail?: string;
  actionLabel?: string;
  onAction?: () => void;
  className?: string;
};

export const PREVIEW_EMPTY_COPY = {
  title: '等待预览素材',
  detail: '完成前置步骤后，这里会显示预览。',
};

export const PREVIEW_SKIPPED_COPY = {
  title: '已跳过当前步骤',
  detail: '将沿用上一环节结果继续制作。',
};

export function StepPreviewFrame({ children, className = '' }: StepPreviewFrameProps) {
  return (
    <div className={`relative flex aspect-[9/16] h-full max-h-[420px] max-w-full items-center justify-center overflow-hidden rounded-2xl bg-gradient-to-b from-violet-300/15 to-zinc-800 shadow-2xl ring-1 ring-white/10 ${className}`}>
      {children}
    </div>
  );
}

export default function StepPreviewEmptyState({ icon, title, detail, actionLabel, onAction, className = '' }: StepPreviewEmptyStateProps) {
  return (
    <div className={`flex max-w-[240px] flex-col items-center justify-center px-5 text-center ${className}`}>
      {icon ? <div className="mb-2 text-white/35">{icon}</div> : null}
      <div className="text-[13px] font-black text-white/80">{title}</div>
      {detail ? <div className="mt-1 text-[11px] leading-5 text-white/45">{detail}</div> : null}
      {actionLabel && onAction ? (
        <button
          type="button"
          onClick={onAction}
          className="mt-3 inline-flex h-8 items-center gap-1.5 rounded-xl border border-violet-400/35 bg-violet-500/20 px-3.5 text-[11px] font-bold text-violet-100 transition hover:border-violet-300/60 hover:bg-violet-500/35"
        >
          {actionLabel}
        </button>
      ) : null}
    </div>
  );
}
