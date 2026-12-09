import { CheckCircle, FileText, Image as ImageIcon, Loader2, Mic2, Music, Scissors, Send, Type as TypeIcon, Video } from 'lucide-react';
import { useEffect, useRef, useState } from 'react';
import { useCreation } from './CreationContext';
import { useToast } from '../feedback/ToastContext';

const ICONS = [FileText, Mic2, Video, Scissors, TypeIcon, Music, ImageIcon, Send];

type Props = {
  busy?: boolean;
  completedSteps?: boolean[];
};

export default function IslandProgress({ busy = false, completedSteps = [] }: Props) {
  const { steps, currentStep, setCurrentStep, flushActiveDraft } = useCreation();
  const { showError } = useToast();
  const [switchingStep, setSwitchingStep] = useState<number | null>(null);
  const activeStepRef = useRef<HTMLButtonElement | null>(null);

  useEffect(() => {
    if (!window.matchMedia('(max-width: 767px)').matches) return;
    activeStepRef.current?.scrollIntoView({
      behavior: window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth',
      block: 'nearest',
      inline: 'center',
    });
  }, [currentStep]);

  const handleStepChange = async (stepNumber: number) => {
    if (stepNumber === currentStep || busy || switchingStep !== null) return;
    setSwitchingStep(stepNumber);
    try {
      await flushActiveDraft();
      setCurrentStep(stepNumber);
    } catch (error) {
      showError(error instanceof Error ? error.message : '当前步骤保存失败，请稍后重试');
    } finally {
      setSwitchingStep(null);
    }
  };

  return (
    <div className="custom-scrollbar flex min-h-0 shrink-0 flex-row gap-1 overflow-x-auto overflow-y-hidden pb-1 md:flex-1 md:flex-col md:overflow-x-hidden md:overflow-y-auto md:pb-0 md:pr-1">
      {steps.map((step, index) => {
        const stepNumber = index + 1;
        const isActive = currentStep === stepNumber;
        const isCompleted = completedSteps[index] === true;
        const Icon = ICONS[index] ?? FileText;

        return (
          <button
            key={step.id}
            ref={isActive ? activeStepRef : undefined}
            type="button"
            onClick={() => void handleStepChange(stepNumber)}
            disabled={busy || switchingStep !== null}
            className={`group relative flex w-auto min-w-[118px] shrink-0 items-center gap-2 rounded-lg border px-3 py-2 text-left transition-all duration-200 md:w-full md:min-w-0 md:gap-3 md:px-3.5 md:py-3 ${isActive
                ? 'border-violet-200 bg-white text-slate-900 shadow-[0_2px_10px_rgba(15,23,42,0.045)]'
                : isCompleted
                  ? 'border-slate-200 bg-white text-slate-600 hover:border-violet-200 hover:bg-violet-50/60 hover:text-violet-700'
                  : 'border-transparent text-slate-500 hover:border-slate-200 hover:bg-white/70 hover:text-slate-800'
              } disabled:cursor-not-allowed disabled:opacity-70`}
          >
            {isActive ? (
              <span className="absolute left-0 top-1/2 hidden h-5 w-1 -translate-y-1/2 rounded-r-full bg-violet-500 md:block" />
            ) : null}
            <span
              className={`flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border text-xs font-black ${isActive
                  ? 'border-violet-100 bg-violet-50 text-violet-600'
                  : isCompleted
                    ? 'border-emerald-100 bg-emerald-100/80 text-emerald-600 group-hover:border-emerald-200 group-hover:bg-white group-hover:text-emerald-600'
                    : 'border-slate-200 bg-white text-slate-400'
                }`}
            >
              {(busy && isActive) || switchingStep === stepNumber ? (
                <Loader2 size={14} className="animate-spin" />
              ) : isCompleted ? (
                <CheckCircle size={14} />
              ) : (
                <Icon size={14} />
              )}
            </span>
            <span className="min-w-0 flex-1">
              <span className="block truncate text-sm font-extrabold tracking-wide">{step.name}</span>
              <span className={`mt-0.5 block text-[10px] font-bold ${isActive ? 'text-violet-500' : 'text-slate-400'}`}>
                STEP {stepNumber}
              </span>
            </span>
          </button>
        );
      })}
    </div>
  );
}
