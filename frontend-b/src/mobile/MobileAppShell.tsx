import { useEffect, useState, type ReactNode } from 'react'
import {
  Bell,
  ChevronLeft,
  ClipboardList,
  Home,
  PencilLine,
  SquarePlay,
  UserRound,
  WandSparkles,
} from 'lucide-react'
import { NavLink, useLocation, useNavigate } from 'react-router-dom'

import type { AuthUser } from '../api/auth'
import {
  addWorkflowReturnTo,
  getWorkflowReturnTo,
} from '../features/navigation/workflowReturn'
import MobilePrimaryTopBar, {
  mobilePrimaryTopBarActionClassName,
} from './components/MobilePrimaryTopBar'
import { isMobileTaskActive } from './mobileTaskPresentation'

type MobileAppShellProps = {
  user: AuthUser | null
  children: ReactNode
}

type NavigationItem = {
  to: string
  label: string
  icon: typeof Home
  matches: (pathname: string) => boolean
}

const primaryNavigation: NavigationItem[] = [
  { to: '/home', label: '首页', icon: Home, matches: (path) => path === '/' || path === '/home' },
  { to: '/creation', label: '创作', icon: PencilLine, matches: (path) => path.startsWith('/creation') },
  { to: '/tasks', label: '任务', icon: ClipboardList, matches: (path) => path === '/tasks' },
  { to: '/works', label: '作品', icon: SquarePlay, matches: (path) => path === '/works' },
  {
    to: '/me',
    label: '我的',
    icon: UserRound,
    matches: (path) => path === '/me',
  },
]

const primaryPaths = new Set(['/home', '/creation', '/tasks', '/works', '/me'])

const routeTitles: Array<[RegExp, string]> = [
  [/^\/tasks\/[^/]+$/, '任务详情'],
  [/^\/works\/[^/]+$/, '作品详情'],
  [/^\/avatars\/new$/, '添加数字分身'],
  [/^\/avatars$/, '数字分身中心'],
  [/^\/voices\/new$/, '添加声音素材'],
  [/^\/voices$/, '声音中心'],
  [/^\/settings\/templates\//, '编辑 AI 模板'],
  [/^\/settings\/templates$/, 'AI 模板管理'],
  [/^\/settings\/materials\/[^/]+$/, '素材详情'],
  [/^\/settings\/materials$/, '画中画素材库'],
  [/^\/settings\/subtitles$/, '全局字幕模板'],
  [/^\/settings\/covers$/, '全局封面模板'],
  [/^\/settings\/privacy$/, '协议与隐私'],
  [/^\/settings\/accounts$/, '发布账号管理'],
  [/^\/settings\/models$/, '核心模型设置'],
  [/^\/settings$/, '工作台设置'],
  [/^\/me\/sessions$/, '登录设备'],
  [/^\/download$/, '版本与下载'],
]

function normalizeMobilePathname(pathname: string) {
  const normalized = pathname.replace(/\/+$/, '')
  return normalized || '/'
}

function isPrimaryRoute(pathname: string) {
  return primaryPaths.has(normalizeMobilePathname(pathname))
}

export function shouldShowMobileBottomNavigation(pathname: string, search = '') {
  // The five-tab bar represents only the app's primary destinations.
  // Secondary pages keep their own back navigation and contextual actions.
  void search
  return isPrimaryRoute(pathname)
}

export function isMobileCreationEditorRoute(pathname: string, search: string) {
  if (normalizeMobilePathname(pathname) !== '/creation') return false
  const params = new URLSearchParams(search)
  const editStep = params.get('edit') || ''
  return /^(?:[1-8])$/.test(editStep) && params.get('step') === editStep
}

export type MobilePrimaryHeaderOwner = 'shell' | 'page' | 'none'

export function getMobilePrimaryHeaderOwner(
  pathname: string,
  search = '',
): MobilePrimaryHeaderOwner {
  const normalized = normalizeMobilePathname(pathname)
  if (isMobileCreationEditorRoute(normalized, search)) return 'none'
  if (normalized === '/tasks' || normalized === '/works') return 'page'
  if (
    normalized === '/'
    || normalized === '/home'
    || normalized === '/creation'
    || normalized === '/me'
  ) {
    return 'shell'
  }
  return 'none'
}

export function canUseMobileHistoryBack(historyState: unknown) {
  if (!historyState || typeof historyState !== 'object') return false
  const index = (historyState as { idx?: unknown }).idx
  return typeof index === 'number' && Number.isInteger(index) && index > 0
}

export function shouldUseDeterministicMobileBack(pathname: string) {
  // Template editors can contain unsaved form state. A browser-history POP
  // updates the address bar before React Router's blocker dialog resolves,
  // which can leave the visible editor and URL out of sync when the user
  // chooses "继续编辑". Use a normal in-app navigation so the blocker owns
  // the transition from start to finish.
  return /^\/settings\/templates\/[^/]+(?:\/[^/]+)?\/?$/.test(pathname)
}

export function getMobileBackFallback(pathname: string, search = '') {
  if (/^\/tasks\/[^/]+$/.test(pathname)) return '/tasks'
  if (/^\/works\/[^/]+$/.test(pathname)) return '/works'
  if (pathname === '/avatars/new') return '/avatars'
  if (pathname === '/voices/new') return '/voices'
  if (pathname === '/avatars' || pathname === '/voices') return '/me'
  if (pathname === '/me/sessions') return '/me'

  const templateReturnTo = getWorkflowReturnTo(new URLSearchParams(search))
  const templateDetail = pathname.match(/^\/settings\/templates\/([^/]+)\/[^/]+$/)
  if (templateDetail) {
    const categoryPath = `/settings/templates/${templateDetail[1]}`
    return templateReturnTo
      ? addWorkflowReturnTo(categoryPath, templateReturnTo)
      : categoryPath
  }
  if (/^\/settings\/templates\/[^/]+$/.test(pathname)) {
    return templateReturnTo || '/settings/templates'
  }
  if (pathname === '/settings/templates') {
    return templateReturnTo || '/settings'
  }

  if (/^\/settings\/materials\/[^/]+$/.test(pathname)) {
    const library = new URLSearchParams(search).get('library')
    return library
      ? `/settings/materials?${new URLSearchParams({ library }).toString()}`
      : '/settings/materials'
  }
  if (pathname === '/settings/materials') return '/settings'
  if (pathname === '/settings') return '/me'
  if (pathname.startsWith('/settings/')) return '/settings'
  return '/home'
}

function getRouteTitle(pathname: string) {
  if (pathname === '/tasks') return '任务'
  if (pathname === '/works') return '作品'
  if (pathname === '/creation') return '创作'
  if (pathname === '/me') return '我的'
  return routeTitles.find(([pattern]) => pattern.test(pathname))?.[1] ?? 'KB 口播'
}

function getUserInitial(user: AuthUser | null) {
  const value = String(user?.username || '').trim()
  return value ? value.slice(0, 1).toUpperCase() : 'K'
}

export default function MobileAppShell({ user, children }: MobileAppShellProps) {
  const location = useLocation()
  const navigate = useNavigate()
  const [activeTaskCount, setActiveTaskCount] = useState(0)
  const pathname = normalizeMobilePathname(location.pathname)
  const primary = isPrimaryRoute(pathname)
  const home = pathname === '/' || pathname === '/home'
  const creationEditor = isMobileCreationEditorRoute(pathname, location.search)
  const profile = pathname === '/me'
  const showBottomNavigation = shouldShowMobileBottomNavigation(pathname, location.search)
  const primaryHeaderOwner = getMobilePrimaryHeaderOwner(pathname, location.search)
  const pageOwnsPrimaryHeader = primaryHeaderOwner === 'page'
  const showShellHeader = !creationEditor && !pageOwnsPrimaryHeader
  const usePrototypeSafeTop = (
    pathname.startsWith('/settings')
    || pathname === '/download'
    || pathname === '/me/sessions'
  )
  const prototypeHeaderOffset = pathname.startsWith('/settings/materials')
    ? '-translate-y-0.5'
    : pathname === '/settings/subtitles' || pathname === '/settings/covers'
      ? 'translate-y-1'
      : usePrototypeSafeTop
        ? 'translate-y-2'
        : ''

  useEffect(() => {
    if (!user) {
      setActiveTaskCount(0)
      return
    }
    let mounted = true
    const refresh = async () => {
      try {
        const { listMyTasks } = await import('../api/tasks')
        const response = await listMyTasks({ limit: 50 })
        if (mounted) {
          setActiveTaskCount(response.tasks.filter(isMobileTaskActive).length)
        }
      } catch {
        if (mounted) setActiveTaskCount(0)
      }
    }
    void refresh()
    const timer = window.setInterval(refresh, 30_000)
    return () => {
      mounted = false
      window.clearInterval(timer)
    }
  }, [user])

  return (
    <div
      data-mobile-shell="true"
      className="relative mx-auto flex h-[100dvh] min-h-[100svh] w-full max-w-[1023px] flex-col overflow-hidden bg-[#f8fafc] text-slate-900"
    >
      <a
        href="#mobile-main-content"
        className="sr-only z-50 min-h-11 items-center rounded-xl bg-white px-4 text-sm font-semibold text-violet-700 shadow-xl focus:not-sr-only focus:absolute focus:left-4 focus:top-[max(0.75rem,env(safe-area-inset-top))] focus:flex"
      >
        跳到主要内容
      </a>
      {showShellHeader && (home || primary) ? (
        <MobilePrimaryTopBar
          page={home ? 'home' : profile ? 'me' : 'creation'}
          title={home ? (
            <>
              <WandSparkles
                size={27}
                strokeWidth={1.85}
                className="shrink-0 text-violet-600"
                aria-hidden="true"
              />
              <span className="truncate">KB 口播</span>
              <a
                href="https://www.laowang.wang/?from=kb_local"
                target="_blank"
                rel="noopener noreferrer"
                className="shrink-0 rounded-full bg-violet-50 px-2 py-0.5 text-[10px] font-semibold text-violet-700"
              >
                老王讲AI · laowang.wang
              </a>
            </>
          ) : getRouteTitle(pathname)}
          titleTone={home ? 'brand' : 'default'}
          titleClassName={home ? 'gap-2.5' : ''}
          actions={home ? (
            <>
              <NavLink
                to="/tasks"
                aria-label="查看任务"
                className={mobilePrimaryTopBarActionClassName}
              >
                <Bell size={21} strokeWidth={2} aria-hidden="true" />
              </NavLink>
              <NavLink
                to="/me"
                aria-label="进入我的"
                className={mobilePrimaryTopBarActionClassName}
              >
                <span className="flex h-8 w-8 items-center justify-center rounded-full bg-gradient-to-br from-violet-600 to-violet-800 text-[13px] font-semibold text-white">
                  {getUserInitial(user)}
                </span>
              </NavLink>
            </>
          ) : profile ? (
            <NavLink
              to="/tasks"
              aria-label="查看任务"
              className={mobilePrimaryTopBarActionClassName}
            >
              <Bell size={20} strokeWidth={2} aria-hidden="true" />
              {activeTaskCount > 0 ? (
                <span className="absolute right-2.5 top-2.5 h-1.5 w-1.5 rounded-full bg-violet-600" />
              ) : null}
            </NavLink>
          ) : undefined}
        />
      ) : showShellHeader ? (
        <header className={`relative z-10 shrink-0 border-b border-slate-200/70 bg-white ${
          usePrototypeSafeTop
            ? 'pt-[max(20px,env(safe-area-inset-top))]'
            : 'pt-[env(safe-area-inset-top)]'
        }`}>
          <div className={`relative mx-auto flex h-14 w-full max-w-3xl items-center gap-2 px-4 min-[640px]:px-6 ${
            prototypeHeaderOffset
          }`}>
            <button
              type="button"
              aria-label="返回上一页"
              onClick={() => {
                if (
                  !shouldUseDeterministicMobileBack(pathname)
                  && canUseMobileHistoryBack(window.history.state)
                ) {
                  navigate(-1)
                } else {
                  navigate(
                    getMobileBackFallback(pathname, location.search),
                    { replace: true },
                  )
                }
              }}
              className="-ml-2 flex h-11 w-11 shrink-0 items-center justify-center rounded-full text-slate-800 transition active:scale-95 active:bg-slate-100"
            >
              <ChevronLeft size={24} strokeWidth={2.15} aria-hidden="true" />
            </button>
            <h1 className="pointer-events-none absolute inset-x-16 min-w-0 truncate text-center text-[17px] font-semibold text-slate-950">
              {getRouteTitle(pathname)}
            </h1>
          </div>
        </header>
      ) : null}

      <main
        id="mobile-main-content"
        className={`${pageOwnsPrimaryHeader ? '' : 'mobile-page-enter'} min-h-0 flex-1 overflow-y-auto overscroll-y-contain ${
          showBottomNavigation
            ? 'pb-[calc(66px+env(safe-area-inset-bottom))]'
            : 'pb-[env(safe-area-inset-bottom)]'
        }`}
      >
        <div className="mx-auto min-h-full w-full max-w-3xl">{children}</div>
      </main>

      {showBottomNavigation && (
        <nav
          aria-label="主要导航"
          className="fixed inset-x-0 bottom-0 z-20 mx-auto w-full max-w-[1023px] border-t border-slate-200/90 bg-white/95 pb-[env(safe-area-inset-bottom)] backdrop-blur-xl"
        >
          <div className="mx-auto grid h-[66px] w-full max-w-3xl grid-cols-5 px-3 min-[640px]:px-5">
            {primaryNavigation.map((item) => {
              const Icon = item.icon
              const active = item.matches(pathname)
              return (
                <NavLink
                  key={item.to}
                  to={item.to}
                  aria-current={active ? 'page' : undefined}
                  className={`group relative flex min-h-11 flex-col items-center justify-center gap-0 rounded-xl pb-3 text-[10px] transition active:scale-95 ${
                    active ? 'font-semibold text-violet-700' : 'font-medium text-slate-500'
                  }`}
                >
                  <span className="relative flex h-6 w-7 items-center justify-center">
                    {active ? (
                      <ActiveNavigationGlyph label={item.label} />
                    ) : (
                      <Icon
                        size={20}
                        strokeWidth={1.8}
                        fill="none"
                        className="transition"
                        aria-hidden="true"
                      />
                    )}
                    {item.label === '任务' && activeTaskCount > 0 && (
                      activeTaskCount === 1 ? (
                        <span className="absolute -right-px -top-px h-[9px] w-[9px] rounded-full border border-white bg-violet-600" />
                      ) : (
                        <span className="absolute -right-1.5 -top-1.5 flex h-4 min-w-4 items-center justify-center rounded-full border border-white bg-violet-600 px-1 text-[9px] font-semibold leading-none text-white">
                          {activeTaskCount > 99 ? '99+' : activeTaskCount}
                        </span>
                      )
                    )}
                  </span>
                  <span>{item.label}</span>
                </NavLink>
              )
            })}
          </div>
        </nav>
      )}
    </div>
  )
}

function ActiveNavigationGlyph({ label }: { label: string }) {
  if (label === '首页') {
    return (
      <svg viewBox="0 0 24 24" className="h-5 w-5" fill="currentColor" aria-hidden="true">
        <path d="M2.8 10.4 12 2.8l9.2 7.6v9.1a1.7 1.7 0 0 1-1.7 1.7h-5.1v-6.1H9.6v6.1H4.5a1.7 1.7 0 0 1-1.7-1.7v-9.1Z" />
      </svg>
    )
  }
  if (label === '创作') {
    return (
      <svg viewBox="0 0 24 24" className="h-5 w-5" fill="none" aria-hidden="true">
        <path d="m3.1 17.4 12.7-12.7a2 2 0 0 1 2.8 0l1.1 1.1a2 2 0 0 1 0 2.8L7 21.3l-4.8.7.9-4.6Z" fill="currentColor" />
        <path d="m14.5 6 3.5 3.5" stroke="#fff" strokeWidth="1.4" strokeLinecap="round" />
      </svg>
    )
  }
  if (label === '任务') {
    return (
      <svg viewBox="0 0 24 24" className="h-5 w-5" fill="none" aria-hidden="true">
        <rect x="4" y="3.5" width="16" height="18" rx="2.8" fill="currentColor" />
        <rect x="8" y="2" width="8" height="4" rx="1.6" fill="#fff" />
        <path d="M8 9.5h8M8 13.5h8M8 17.5h5.5" stroke="#fff" strokeWidth="1.55" strokeLinecap="round" />
      </svg>
    )
  }
  if (label === '作品') {
    return (
      <svg viewBox="0 0 24 24" className="h-5 w-5" fill="none" aria-hidden="true">
        <rect x="2.5" y="4" width="19" height="16" rx="2.7" fill="currentColor" />
        <path d="m10 8.5 6 3.5-6 3.5v-7Z" fill="#fff" />
      </svg>
    )
  }
  return (
    <svg viewBox="0 0 24 24" className="h-5 w-5" fill="currentColor" aria-hidden="true">
      <circle cx="12" cy="6.4" r="4.1" />
      <path d="M3.8 21.3c.5-5 3.3-7.6 8.2-7.6s7.7 2.6 8.2 7.6H3.8Z" />
    </svg>
  )
}
