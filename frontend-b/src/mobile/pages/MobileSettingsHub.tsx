import {
  ChevronRight,
  Image,
  PictureInPicture2,
  Settings,
  UsersRound,
} from 'lucide-react'
import { Link } from 'react-router-dom'

type Capability = '手机可管理' | '简化管理' | '电脑端管理'
type SettingIcon = 'ai' | 'pip' | 'subtitles' | 'covers' | 'accounts' | 'models'

const mobileEntries = [
  {
    to: '/settings/templates',
    title: 'AI 模板管理',
    icon: 'ai',
    capability: '手机可管理',
  },
  {
    to: '/settings/materials',
    title: '画中画素材库',
    icon: 'pip',
    capability: '手机可管理',
  },
  {
    to: '/settings/subtitles',
    title: '全局字幕模板',
    icon: 'subtitles',
    capability: '简化管理',
  },
  {
    to: '/settings/covers',
    title: '全局封面模板',
    icon: 'covers',
    capability: '简化管理',
  },
] satisfies MobileSettingEntry[]

const desktopEntries = [
  {
    to: '/settings/accounts',
    title: '发布账号管理',
    icon: 'accounts',
    capability: '电脑端管理',
  },
  {
    to: '/settings/models',
    title: '核心模型设置',
    icon: 'models',
    capability: '电脑端管理',
  },
] satisfies MobileSettingEntry[]

type MobileSettingEntry = {
  to: string
  title: string
  icon: SettingIcon
  capability: Capability
}

export default function MobileSettingsHub() {
  return (
    <div className="min-h-full bg-[#f8fafc] pb-5">
      <p className="px-5 pb-[15px] pt-[18px] text-[13px] font-normal leading-5 text-slate-500 min-[640px]:px-6">
        日常管理可在手机完成，复杂配置请使用电脑端
      </p>

      <SettingsGroup entries={mobileEntries} />
      <div className="h-3 border-y border-slate-100 bg-slate-50/80" aria-hidden="true" />
      <SettingsGroup entries={desktopEntries} />
    </div>
  )
}

function SettingsGroup({ entries }: { entries: MobileSettingEntry[] }) {
  return (
    <section className="bg-white px-5 min-[640px]:px-6">
      {entries.map((entry) => {
        return (
          <Link
            key={entry.to}
            to={entry.to}
            className="flex min-h-[74px] items-center gap-4 border-b border-slate-200/80 py-3 last:border-b-0"
          >
            <span className={`flex h-9 w-9 shrink-0 items-center justify-center ${
              entry.capability === '电脑端管理' ? 'text-slate-500' : 'text-violet-600'
            }`}>
              <SettingGlyph icon={entry.icon} />
            </span>
            <span className="min-w-0 flex-1 text-[16px] font-semibold tracking-[-0.01em] text-slate-900">
              {entry.title}
            </span>
            <CapabilityBadge value={entry.capability} />
            <ChevronRight
              size={19}
              strokeWidth={2}
              className="shrink-0 text-slate-500"
              aria-hidden="true"
            />
          </Link>
        )
      })}
    </section>
  )
}

function SettingGlyph({ icon }: { icon: SettingIcon }) {
  if (icon === 'ai') {
    return (
      <span className="relative flex h-[29px] w-[29px] items-center justify-center" aria-hidden="true">
        <svg viewBox="0 0 29 29" className="h-full w-full fill-none stroke-current" strokeWidth="2">
          <path d="M7.5 2.75h9.25l5 5v18.5H7.5z" strokeLinejoin="round" />
          <path d="M16.75 2.75v5h5" strokeLinejoin="round" />
        </svg>
        <span className="absolute bottom-[4px] left-[6px] text-[9px] font-bold leading-none tracking-[-0.04em]">
          AI
        </span>
      </span>
    )
  }
  if (icon === 'pip') {
    return <PictureInPicture2 size={29} strokeWidth={2} aria-hidden="true" />
  }
  if (icon === 'subtitles') {
    return (
      <span
        className="flex h-[28px] w-[28px] items-center justify-center rounded-[5px] border-2 border-current text-[10px] font-bold leading-none tracking-[-0.06em]"
        aria-hidden="true"
      >
        CC
      </span>
    )
  }
  if (icon === 'covers') {
    return <Image size={28} strokeWidth={2} aria-hidden="true" />
  }
  if (icon === 'accounts') {
    return <UsersRound size={28} strokeWidth={1.9} aria-hidden="true" />
  }
  return <Settings size={29} strokeWidth={1.9} aria-hidden="true" />
}

function CapabilityBadge({ value }: { value: Capability }) {
  const className = value === '电脑端管理'
    ? 'bg-slate-100 text-slate-500'
    : 'bg-violet-50 text-violet-600'
  return (
    <span className={`inline-flex h-[19px] shrink-0 items-center rounded-[4px] px-[7px] text-[10px] font-medium leading-[15px] ${className}`}>
      {value}
    </span>
  )
}
