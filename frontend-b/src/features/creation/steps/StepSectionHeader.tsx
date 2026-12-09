import type { ReactNode } from 'react';
import { useCreation } from '../CreationContext';

type Props = {
  /** 副标题：本步在做什么 */
  subtitle?: string;
  /** 右上附加内容（可选） */
  rightSlot?: ReactNode;
};

export default function StepSectionHeader({ subtitle, rightSlot }: Props) {
  const { currentStep, steps } = useCreation();
  const step = steps[currentStep - 1];

  return (
    <div className="shrink-0 px-7 pt-6 pb-4 border-b border-slate-100 flex items-end justify-between gap-3">
      <div>
        <h2 className="text-lg font-extrabold text-slate-800 flex items-center gap-2.5 tracking-wide">
          <span className="inline-flex items-center justify-center text-[10px] font-black text-white bg-gradient-to-br from-violet-500 to-indigo-600 px-1.5 py-0.5 rounded-md shadow-[0_2px_6px_rgba(124,58,237,0.3)] tracking-wider">
            STEP {currentStep}
          </span>
          {step?.name ?? '工作流'}
        </h2>
        {subtitle && (
          <p className="text-xs text-slate-500 font-medium mt-1.5">{subtitle}</p>
        )}
      </div>
      {rightSlot && <div className="shrink-0">{rightSlot}</div>}
    </div>
  );
}
