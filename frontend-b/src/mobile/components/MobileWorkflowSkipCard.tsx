type MobileWorkflowSkipCardProps = {
  title: string
  description: string
  checked: boolean
  disabled?: boolean
  onChange: (checked: boolean) => void
}

export default function MobileWorkflowSkipCard({
  title,
  description,
  checked,
  disabled = false,
  onChange,
}: MobileWorkflowSkipCardProps) {
  return (
    <div
      className={`flex items-start gap-4 rounded-2xl border px-4 py-4 transition max-[340px]:!gap-1 max-[340px]:!px-2 ${
        checked
          ? 'border-violet-200 bg-violet-50/80'
          : 'border-slate-200 bg-white'
      } ${disabled ? 'opacity-60' : ''}`}
    >
      <div className="min-w-0 flex-1">
        <h3 className="text-[12px] font-[550] leading-4 text-slate-900">{title}</h3>
        <p className="mt-1 text-[10.25px] font-normal leading-4 text-slate-500 max-[340px]:!text-[10px]">
          {description}
        </p>
      </div>
      <button
        type="button"
        role="switch"
        aria-checked={checked}
        aria-label={`${title}，${checked ? '已跳过' : '未跳过'}`}
        disabled={disabled}
        onClick={() => onChange(!checked)}
        className="relative flex h-11 w-[94px] shrink-0 items-center justify-end gap-2 rounded-full text-[11px] font-medium transition after:absolute after:inset-x-0 after:top-1/2 after:h-11 after:-translate-y-1/2 after:content-[''] active:scale-[0.98] disabled:cursor-not-allowed focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-violet-200 max-[340px]:!w-11 max-[340px]:!min-w-11 max-[340px]:flex-col max-[340px]:gap-0"
      >
        <span className={`max-[340px]:leading-none ${checked ? 'text-violet-700' : 'text-slate-500'}`}>
          {checked ? '已跳过' : '未跳过'}
        </span>
        <span
          aria-hidden="true"
          className={`relative h-[22px] w-9 shrink-0 rounded-full transition ${
            checked ? 'bg-violet-600' : 'bg-slate-300'
          }`}
        >
          <span
            className={`absolute left-[3px] top-[3px] h-4 w-4 rounded-full bg-white shadow-sm transition-transform ${
              checked ? 'translate-x-[14px]' : 'translate-x-0'
            }`}
          />
        </span>
      </button>
    </div>
  )
}
