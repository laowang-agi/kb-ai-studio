import { Link as LinkIcon, Video, Music, Edit3, Lightbulb } from 'lucide-react';
import type { ExtractMode } from '../../CreationContext';

type Mode = {
  key: ExtractMode;
  label: string;
  title: string;
  icon: typeof LinkIcon;
};

const MODES: Mode[] = [
  { key: 'link', label: '链接', title: '链接提取', icon: LinkIcon },
  { key: 'video', label: '视频', title: '视频提取', icon: Video },
  { key: 'audio', label: '音频', title: '音频提取', icon: Music },
  { key: 'custom', label: '自定义', title: '自定义文案', icon: Edit3 },
  { key: 'topic', label: 'AI 选题', title: 'AI 选题', icon: Lightbulb },
];

type Props = {
  value: ExtractMode;
  onChange: (mode: ExtractMode) => void;
  disabled?: boolean;
};

export default function ModeTabs({ value, onChange, disabled }: Props) {
  return (
    <div className="custom-scrollbar flex w-full max-w-full items-center gap-1 overflow-x-auto rounded-lg border border-slate-100 bg-slate-50/70 p-1 md:inline-flex md:w-auto md:overflow-visible">
      {MODES.map(mode => {
        const Icon = mode.icon;
        const active = value === mode.key;
        return (
          <button
            key={mode.key}
            type="button"
            onClick={() => onChange(mode.key)}
            disabled={disabled}
            title={mode.title}
            className={`flex h-8 shrink-0 items-center gap-1.5 whitespace-nowrap rounded-md px-3 text-[12px] transition disabled:cursor-not-allowed disabled:opacity-60 ${
              active
                ? 'bg-white font-bold text-slate-800 shadow-sm'
                : 'font-semibold text-slate-500 hover:bg-white/50 hover:text-slate-800'
            }`}
          >
            <Icon size={13} className={active ? 'text-violet-600' : 'text-slate-400'} />
            {mode.label}
          </button>
        );
      })}
    </div>
  );
}
