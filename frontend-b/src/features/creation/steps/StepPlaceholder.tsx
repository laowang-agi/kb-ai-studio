import { ArrowLeft, Hourglass } from 'lucide-react';
import { useCreation } from '../CreationContext';

export default function StepPlaceholder() {
  const { goToPrevStep } = useCreation();

  return (
    <div className="flex flex-col flex-1 min-h-0 animate-fade-in-up">
      <div className="flex flex-col items-center justify-center flex-1 p-14">
        <div className="w-20 h-20 rounded-full bg-violet-50 flex items-center justify-center mb-6 shadow-[0_10px_30px_rgba(124,58,237,0.18)] border border-violet-100">
          <Hourglass size={36} className="text-violet-500" />
        </div>
        <p className="text-slate-500 text-sm font-medium mb-8">这一步即将上线，敬请期待。</p>
        <button
          type="button"
          onClick={goToPrevStep}
          className="flex h-10 items-center gap-2 rounded-lg border border-slate-200 bg-white px-4 text-sm font-extrabold text-slate-700 transition hover:border-violet-200 hover:bg-violet-50 hover:text-violet-700"
        >
          <ArrowLeft size={16} /> 返回上一步
        </button>
      </div>
    </div>
  );
}
