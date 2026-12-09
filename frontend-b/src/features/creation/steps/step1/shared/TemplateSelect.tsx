import { useEffect, useRef, useState } from 'react';
import { Check, ChevronDown, FileText, FolderTree, Loader2, Plus, Wand2 } from 'lucide-react';

type Props = {
  value: string;
  options: string[];
  placeholder?: string;
  onChange: (v: string) => void;
  disabled?: boolean;
  loading?: boolean;
  variant?: 'default' | 'toolbar';
  onManage?: () => void;
  menuPlacement?: 'bottom' | 'top';
  manageLabel?: string;
  createLabel?: string;
};

export default function TemplateSelect({
  value,
  options,
  placeholder,
  onChange,
  disabled,
  loading,
  variant = 'default',
  onManage,
  menuPlacement = 'bottom',
  manageLabel = '管理仿写模板',
  createLabel = '去新建仿写模板',
}: Props) {
  const [open, setOpen] = useState(false);
  const rootRef = useRef<HTMLDivElement>(null);
  const inactive = Boolean(disabled || loading);
  const hasTemplates = options.length > 0;
  const emptyLabel = placeholder && placeholder !== '不使用模板' ? placeholder : '空模板';
  const selectedLabel = loading ? '模板加载中…' : value || emptyLabel;
  const menuOptions = hasTemplates
    ? options.map(name => ({ value: name, label: name, empty: false }))
    : [{ value: '', label: emptyLabel, empty: true }];

  useEffect(() => {
    if (!open) return;
    const handlePointerDown = (event: PointerEvent) => {
      if (!rootRef.current?.contains(event.target as Node)) setOpen(false);
    };
    window.addEventListener('pointerdown', handlePointerDown);
    return () => window.removeEventListener('pointerdown', handlePointerDown);
  }, [open]);

  function choose(nextValue: string) {
    onChange(nextValue);
    setOpen(false);
  }

  const compact = variant === 'toolbar';
  const expanded = open;
  const showSideManage = Boolean(onManage && !compact);
  const menuManage = compact ? onManage : undefined;

  return (
    <div ref={rootRef} className={`${compact ? 'inline-flex h-9' : 'flex h-10 min-w-0'} items-center gap-2`}>
      <div className={`${compact ? 'relative h-9' : 'relative h-10'}`}>
        <button
          type="button"
          onClick={() => !inactive && setOpen(prev => !prev)}
          disabled={inactive}
          className={`inline-flex h-full w-full ${
            compact
              ? 'min-w-[150px] max-w-[220px] rounded-lg px-3'
              : expanded
                ? 'min-w-[220px] max-w-[260px] rounded-lg px-3.5'
                : 'min-w-[154px] max-w-[180px] rounded-lg px-3.5'
          } items-center gap-2 border bg-white text-slate-700 outline-none transition ${
            open || (!compact && value)
              ? 'border-violet-300 text-slate-700 shadow-sm shadow-violet-500/10'
              : 'border-slate-200 hover:border-violet-300'
          } focus:border-violet-400 focus:ring-2 focus:ring-violet-100 disabled:cursor-not-allowed disabled:bg-slate-50 disabled:text-slate-400 disabled:opacity-80`}
        >
          {loading ? (
            <Loader2 size={compact ? 12 : 16} className="shrink-0 animate-spin text-slate-300" />
          ) : value ? (
            <Wand2 size={compact ? 12 : 16} className="shrink-0 text-violet-500" />
          ) : (
            <FileText size={compact ? 12 : 16} className="shrink-0 text-violet-400" />
          )}
          <span className={`min-w-0 flex-1 truncate text-left font-bold ${compact ? 'text-[12px]' : 'text-[13px]'}`}>{selectedLabel}</span>
          <ChevronDown size={compact ? 12 : 13} className={`shrink-0 text-violet-500 transition ${open ? 'rotate-180' : ''}`} />
        </button>
        <TemplateMenu
          open={open}
          value={value}
          options={menuOptions}
          onChoose={choose}
          compact={compact}
          hasTemplates={hasTemplates}
          onManage={menuManage}
          placement={menuPlacement}
          manageLabel={manageLabel}
          createLabel={createLabel}
        />
      </div>
      {showSideManage && (
        <button
          type="button"
          onClick={onManage}
          className="flex h-10 shrink-0 items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 text-[13px] font-bold text-slate-600 transition hover:border-violet-200 hover:text-violet-600 focus:border-violet-300 focus:outline-none focus:ring-2 focus:ring-violet-100"
        >
          <FolderTree size={14} className="shrink-0 text-slate-500" />
          {manageLabel}
        </button>
      )}
    </div>
  );
}

function TemplateMenu({
  open,
  value,
  options,
  onChoose,
  onManage,
  hasTemplates,
  compact = false,
  placement,
  manageLabel,
  createLabel,
}: {
  open: boolean;
  value: string;
  options: Array<{ value: string; label: string; empty: boolean }>;
  onChoose: (value: string) => void;
  onManage?: () => void;
  hasTemplates: boolean;
  compact?: boolean;
  placement: 'bottom' | 'top';
  manageLabel: string;
  createLabel: string;
}) {
  if (!open) return null;

  return (
    <div
      className={`absolute left-0 right-0 z-50 max-h-56 overflow-y-auto rounded-xl border border-slate-200 bg-white p-1.5 shadow-[0_18px_45px_rgba(15,23,42,0.14)] ${
        placement === 'top' ? 'bottom-[calc(100%+6px)]' : 'top-[calc(100%+6px)]'
      }`}
    >
      <div className={compact ? 'p-0' : 'p-0'}>
        {options.map(option => {
          const active = option.value === value;
          const OptionIcon = option.empty ? FileText : Wand2;
          return (
            <button
              key={option.value || '__empty__'}
              type="button"
              onClick={() => onChoose(option.value)}
              className={`flex w-full items-center gap-2 rounded-lg px-3 text-left font-bold transition ${
                compact ? 'py-1.5 text-[12px]' : 'py-2 text-[13px]'
              } ${active ? 'bg-violet-50 text-violet-700' : 'text-slate-600 hover:bg-slate-50 hover:text-slate-900'}`}
            >
              {compact && <OptionIcon size={11} className={`shrink-0 ${active ? option.empty ? 'text-violet-400' : 'text-violet-500' : 'text-slate-300'}`} />}
              <span className="min-w-0 flex-1 truncate">{option.label}</span>
              {active && <Check size={12} className="shrink-0 text-violet-600" />}
            </button>
          );
        })}
      </div>
      {onManage && (
        <button
          type="button"
          onClick={() => {
            onManage();
          }}
          className="flex w-full items-center gap-2 border-t border-slate-100 px-3.5 py-2.5 text-left text-[12px] font-bold text-slate-500 transition hover:bg-violet-50 hover:text-violet-600"
        >
          {hasTemplates ? <FolderTree size={11} /> : <Plus size={11} />}
          {hasTemplates ? manageLabel : createLabel}
        </button>
      )}
    </div>
  );
}
