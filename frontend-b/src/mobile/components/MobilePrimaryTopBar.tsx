import type { ReactNode } from 'react'

export const MOBILE_PRIMARY_TOP_BAR_CONTENT_HEIGHT = 56

export const mobilePrimaryTopBarActionClassName = [
  'relative flex h-11 w-11 shrink-0 items-center justify-center rounded-full',
  'text-slate-800 transition active:scale-95 active:bg-slate-100',
  'focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-violet-100',
].join(' ')

type MobilePrimaryTopBarProps = {
  page: 'home' | 'creation' | 'tasks' | 'works' | 'me'
  title: ReactNode
  actions?: ReactNode
  sticky?: boolean
  titleTone?: 'default' | 'brand'
  titleClassName?: string
  className?: string
}

export default function MobilePrimaryTopBar({
  page,
  title,
  actions,
  sticky = false,
  titleTone = 'default',
  titleClassName = '',
  className = '',
}: MobilePrimaryTopBarProps) {
  return (
    <header
      data-mobile-primary-header={page}
      data-mobile-top-bar="primary"
      data-mobile-top-bar-content-height={MOBILE_PRIMARY_TOP_BAR_CONTENT_HEIGHT}
      className={`z-10 border-b border-slate-200/70 bg-white pt-[env(safe-area-inset-top)] ${
        sticky ? 'sticky top-0' : 'relative shrink-0'
      } ${className}`}
    >
      <div className="mx-auto flex h-14 w-full max-w-3xl items-center gap-2 px-3 min-[360px]:px-4 min-[640px]:px-6">
        <h1 className={`flex min-w-0 flex-1 items-center truncate font-semibold leading-6 text-slate-950 ${
          titleTone === 'brand' ? 'text-[19px]' : 'text-[18px]'
        } ${titleClassName}`}>
          {title}
        </h1>
        {actions ? (
          <div
            data-mobile-primary-header-actions
            className="-mr-2 ml-auto flex shrink-0 items-center gap-0.5"
          >
            {actions}
          </div>
        ) : null}
      </div>
    </header>
  )
}
