import { ChevronRight } from 'lucide-react'

export type MobileTtsSourceSummaryProps = {
  characterCount: number
  expanded: boolean
  sourceText: string
  onToggle: () => void
}

export default function MobileTtsSourceSummary({
  characterCount,
  expanded,
  sourceText,
  onToggle,
}: MobileTtsSourceSummaryProps) {
  return (
    <button
      type="button"
      data-mobile-tts-source-summary="true"
      aria-expanded={expanded}
      onClick={onToggle}
      className={`mt-2 flex min-h-[62px] w-full items-center rounded-lg border border-slate-200 bg-white px-3 py-3 text-left ${
        expanded
          ? 'flex-[1_0_auto]'
          : 'flex-[1_0_62px] overflow-hidden'
      }`}
    >
      <span
        className={`min-w-0 flex-1 self-stretch ${
          expanded ? '' : 'flex min-h-0 flex-col overflow-hidden'
        }`}
      >
        <span className="block text-[12px] font-semibold leading-4 text-slate-700">
          配音文案 · {characterCount} 字
        </span>
        <span
          data-mobile-tts-source-text="true"
          className={`mt-1 block text-[14px] font-normal leading-5 text-slate-800 ${
            expanded
              ? 'whitespace-pre-wrap break-words'
              : 'min-h-0 flex-1 overflow-hidden whitespace-pre-wrap break-words [-webkit-mask-image:linear-gradient(to_bottom,black_calc(100%-14px),transparent)] [mask-image:linear-gradient(to_bottom,black_calc(100%-14px),transparent)]'
          }`}
        >
          {sourceText || '等待上一步确认最终文案'}
        </span>
      </span>
      <ChevronRight
        size={17}
        className={`shrink-0 text-slate-500 transition ${
          expanded ? 'rotate-90' : ''
        }`}
        aria-hidden="true"
      />
    </button>
  )
}
