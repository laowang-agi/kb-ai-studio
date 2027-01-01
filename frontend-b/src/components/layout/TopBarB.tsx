import { useEffect, useRef, useState, type FormEvent } from 'react'
import { ArrowLeft, ExternalLink, FileText, KeyRound, LogOut, Menu, UserCircle, X } from 'lucide-react'
import { Link, useLocation, useNavigate, useSearchParams, type Location } from 'react-router-dom'

import { changePassword, type AuthUser } from '../../api/auth'
import kbLogo from '../../assets/kb-logo.png'
import BackendHealthIndicator from '../../features/backend/BackendHealthIndicator'
import { useBranding } from '../../features/branding/BrandingContext'
import ModalPortal from '../../features/feedback/ModalPortal'
import { useToast } from '../../features/feedback/ToastContext'
import { getWorkflowReturnTo } from '../../features/navigation/workflowReturn'

type TopBarProps = {
  authUser?: AuthUser | null
  onLogout?: () => void | Promise<void>
}

type NavTab = {
  id: string
  path: string
  label: string
  aliases: string[]
}

const BASE_TABS: NavTab[] = [
  { id: 'home', path: '/home', label: '大厅首页', aliases: ['/'] },
  { id: 'creation', path: '/creation', label: '口播创作', aliases: ['/create'] },
  { id: 'avatars', path: '/avatars', label: '数字分身', aliases: ['/digital-human'] },
  { id: 'voices', path: '/voices', label: '声音克隆', aliases: ['/voice-clone'] },
  { id: 'works', path: '/works', label: '作品管理', aliases: [] },
  { id: 'settings', path: '/settings', label: '全局设置', aliases: [] },
  { id: 'download', path: '/download', label: 'PC桌面版', aliases: [] },
  { id: 'updates', path: '/updates', label: '更新动态', aliases: [] },
]

export default function TopBar({ authUser, onLogout }: TopBarProps) {
  const navigate = useNavigate()
  const location = useLocation()
  const [searchParams] = useSearchParams()
  const { productBrand } = useBranding()
  const toast = useToast()
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false)
  const [pwdModalOpen, setPwdModalOpen] = useState(false)
  const [currentPassword, setCurrentPassword] = useState('')
  const [newPassword, setNewPassword] = useState('')
  const [confirmNewPassword, setConfirmNewPassword] = useState('')
  const [pwdSubmitting, setPwdSubmitting] = useState(false)
  const [pwdError, setPwdError] = useState('')
  const canChangePassword = Boolean(authUser && authUser.role !== 'local')
  const headerRef = useRef<HTMLElement | null>(null)
  const menuButtonRef = useRef<HTMLButtonElement | null>(null)
  const tabs = authUser?.role === 'admin'
    ? [...BASE_TABS, { id: 'admin', path: '/admin', label: '管理后台', aliases: [] }]
    : BASE_TABS
  const workflowReturnTo = location.pathname.startsWith('/settings')
    || location.pathname.startsWith('/voices')
    || location.pathname.startsWith('/voice-clone')
    || location.pathname.startsWith('/avatars')
    || location.pathname.startsWith('/digital-human')
    ? getWorkflowReturnTo(searchParams)
    : null

  useEffect(() => {
    setMobileMenuOpen(false)
  }, [location.pathname])

  useEffect(() => {
    if (!mobileMenuOpen) return
    const handlePointerDown = (event: PointerEvent) => {
      if (!headerRef.current?.contains(event.target as Node)) setMobileMenuOpen(false)
    }
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key !== 'Escape') return
      setMobileMenuOpen(false)
      menuButtonRef.current?.focus()
    }
    document.addEventListener('pointerdown', handlePointerDown)
    document.addEventListener('keydown', handleKeyDown)
    return () => {
      document.removeEventListener('pointerdown', handlePointerDown)
      document.removeEventListener('keydown', handleKeyDown)
    }
  }, [mobileMenuOpen])

  const handleReturnToWorkflow = () => {
    if (!workflowReturnTo) return
    const event = new Event('workflow-return-request', { cancelable: true })
    const shouldNavigate = window.dispatchEvent(event)
    if (shouldNavigate) navigate(workflowReturnTo)
  }

  const handleLogout = () => {
    setMobileMenuOpen(false)
    void onLogout?.()
  }

  const openPasswordModal = () => {
    setMobileMenuOpen(false)
    setCurrentPassword('')
    setNewPassword('')
    setConfirmNewPassword('')
    setPwdError('')
    setPwdModalOpen(true)
  }

  const handlePasswordSubmit = async (event: FormEvent) => {
    event.preventDefault()
    setPwdError('')
    if (!currentPassword) {
      setPwdError('请输入当前密码。')
      return
    }
    if (newPassword.length < 8 || !/[A-Za-z]/.test(newPassword) || !/\d/.test(newPassword)) {
      setPwdError('新密码至少 8 位，且需同时包含字母和数字。')
      return
    }
    if (newPassword !== confirmNewPassword) {
      setPwdError('两次输入的新密码不一致。')
      return
    }
    setPwdSubmitting(true)
    try {
      await changePassword({ current_password: currentPassword, new_password: newPassword })
      setPwdModalOpen(false)
      toast.showSuccess('登录密码已修改生效')
    } catch (err) {
      const msg = err instanceof Error && err.message ? err.message : '修改密码失败，请检查当前密码是否正确。'
      setPwdError(msg)
    } finally {
      setPwdSubmitting(false)
    }
  }

  return (
    <header
      ref={headerRef}
      className="sticky top-0 z-50 flex h-16 shrink-0 items-center justify-center border-b border-slate-200/60 bg-white/75 px-3 backdrop-blur-2xl transition-all duration-300 sm:h-[72px] sm:px-6 lg:px-8"
    >
      <div className="grid h-full w-full max-w-[1400px] grid-cols-[minmax(0,1fr)_auto] items-center gap-3 xl:grid-cols-[minmax(180px,1fr)_auto_minmax(180px,1fr)] xl:gap-5">
        <div className="flex min-w-0 items-center justify-self-start">
          <Link
            to="/home"
            aria-label={`${productBrand} 首页`}
            className="group shrink-0 rounded-xl focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-violet-200"
          >
            <img
              src={kbLogo}
              alt=""
              className="h-9 w-9 shrink-0 rounded-xl object-contain shadow-lg shadow-violet-500/20 transition-transform group-hover:scale-105"
            />
          </Link>
          <div className="ml-3 hidden min-w-0 sm:block">
            <Link
              to="/home"
              className="block truncate text-[17px] font-black leading-tight tracking-wide text-slate-800 transition hover:text-violet-700 focus-visible:outline-none"
            >
              {productBrand}
            </Link>
            <div className="mt-0.5 flex items-center gap-1 truncate text-[10.5px] font-bold tracking-wider text-violet-600/85">
              <Link to="/home" className="truncate hover:text-violet-700">老王讲AI · AI实战圈</Link>
              <span className="text-slate-300" aria-hidden="true">·</span>
              <a
                href="https://www.laowang.wang/?from=kb_local"
                target="_blank"
                rel="noopener noreferrer"
                title="访问老王讲AI官方网站 (https://www.laowang.wang)"
                className="inline-flex shrink-0 items-center gap-0.5 text-violet-600 underline decoration-violet-300/80 underline-offset-2 transition hover:text-violet-800"
              >
                <span>laowang.wang</span>
                <ExternalLink size={10} aria-hidden="true" />
              </a>
            </div>
          </div>
        </div>

        <NavTabs tabs={tabs} location={location} />

        <div className="relative z-30 flex items-center justify-end gap-2 justify-self-end sm:gap-3">
          {workflowReturnTo && (
            <button
              type="button"
              onClick={handleReturnToWorkflow}
              aria-label="返回口播制作"
              title="返回口播制作"
              className="inline-flex h-9 items-center justify-center gap-2 rounded-xl border border-violet-100 bg-white px-2.5 text-xs font-extrabold text-violet-700 shadow-sm transition hover:border-violet-200 hover:bg-violet-50 focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-violet-200 sm:px-3 xl:h-8 2xl:px-3.5"
            >
              <ArrowLeft size={15} aria-hidden="true" />
              <span className="hidden 2xl:inline">返回口播制作</span>
            </button>
          )}

          {authUser && (
            <div className="hidden items-center gap-1.5 rounded-xl border border-slate-100 bg-white px-2 py-1.5 text-xs font-extrabold text-slate-600 shadow-sm xl:flex">
              <UserCircle size={15} className="shrink-0 text-violet-600" aria-hidden="true" />
              <span className="max-w-20 truncate 2xl:max-w-24">{authUser.username}</span>
              <Link
                to="/legal/terms"
                className="ml-0.5 inline-flex h-6 items-center gap-1 rounded-lg px-1.5 text-[11px] text-slate-400 transition hover:bg-violet-50 hover:text-violet-700 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-violet-500"
                title="协议与隐私"
                aria-label="查看协议与隐私"
              >
                <FileText size={13} aria-hidden="true" />
                <span className="hidden 2xl:inline">协议</span>
              </Link>
              {canChangePassword && (
                <button
                  type="button"
                  onClick={openPasswordModal}
                  className="inline-flex h-6 items-center gap-1 rounded-lg px-1.5 text-[11px] text-slate-400 transition hover:bg-violet-50 hover:text-violet-700 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-violet-500"
                  title="修改登录密码"
                  aria-label="修改登录密码"
                >
                  <KeyRound size={13} aria-hidden="true" />
                  <span className="hidden 2xl:inline">改密</span>
                </button>
              )}
              {onLogout && (
                <button
                  type="button"
                  onClick={handleLogout}
                  className="inline-flex h-6 w-6 items-center justify-center rounded-lg text-slate-400 transition hover:bg-red-50 hover:text-red-500 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-red-400"
                  title="退出登录"
                  aria-label="退出登录"
                >
                  <LogOut size={14} aria-hidden="true" />
                </button>
              )}
            </div>
          )}

          <BackendHealthIndicator className="border border-slate-100 bg-white shadow-sm hover:border-violet-200 hover:bg-violet-50/70" />

          <button
            ref={menuButtonRef}
            type="button"
            onClick={() => setMobileMenuOpen((current) => !current)}
            aria-expanded={mobileMenuOpen}
            aria-controls="compact-primary-navigation"
            aria-label={mobileMenuOpen ? '关闭主菜单' : '打开主菜单'}
            className="inline-flex h-10 w-10 items-center justify-center rounded-xl border border-slate-200 bg-white text-slate-600 shadow-sm transition hover:border-violet-200 hover:bg-violet-50 hover:text-violet-700 focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-violet-200 xl:hidden"
          >
            {mobileMenuOpen ? <X size={20} aria-hidden="true" /> : <Menu size={20} aria-hidden="true" />}
          </button>
        </div>
      </div>

      {mobileMenuOpen && (
        <div className="absolute inset-x-0 top-full border-b border-slate-200 bg-white/[0.98] shadow-[0_20px_45px_rgba(15,23,42,0.14)] backdrop-blur-2xl xl:hidden">
          <div className="mx-auto max-h-[calc(100svh-64px)] w-full max-w-[1400px] overflow-y-auto px-3 py-3 sm:max-h-[calc(100svh-72px)] sm:px-6 sm:py-4">
            <nav id="compact-primary-navigation" aria-label="主导航" className="grid gap-1 sm:grid-cols-2">
              {tabs.map((tab) => (
                <NavLinkItem key={tab.id} tab={tab} location={location} onNavigate={() => setMobileMenuOpen(false)} />
              ))}
            </nav>

            {authUser && (
              <div className="mt-3 flex flex-wrap items-center gap-2 border-t border-slate-100 pt-3">
                <div className="mr-auto flex min-w-0 items-center gap-2 px-2 text-sm font-black text-slate-700">
                  <UserCircle size={17} className="shrink-0 text-violet-600" aria-hidden="true" />
                  <span className="max-w-40 truncate">{authUser.username}</span>
                </div>
                <a
                  href="https://www.laowang.wang/?from=kb_local"
                  target="_blank"
                  rel="noopener noreferrer"
                  onClick={() => setMobileMenuOpen(false)}
                  className="inline-flex h-10 items-center gap-1.5 rounded-xl px-3 text-sm font-bold text-violet-600 transition hover:bg-violet-50 hover:text-violet-700 focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-violet-200"
                >
                  <span>官网 laowang.wang</span>
                  <ExternalLink size={15} aria-hidden="true" />
                </a>
                <Link
                  to="/legal/terms"
                  onClick={() => setMobileMenuOpen(false)}
                  className="inline-flex h-10 items-center gap-2 rounded-xl px-3 text-sm font-bold text-slate-500 transition hover:bg-violet-50 hover:text-violet-700 focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-violet-200"
                >
                  <FileText size={16} aria-hidden="true" />
                  协议与隐私
                </Link>
                {canChangePassword && (
                  <button
                    type="button"
                    onClick={openPasswordModal}
                    className="inline-flex h-10 items-center gap-2 rounded-xl px-3 text-sm font-bold text-slate-500 transition hover:bg-violet-50 hover:text-violet-700 focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-violet-200"
                  >
                    <KeyRound size={16} aria-hidden="true" />
                    修改密码
                  </button>
                )}
                {onLogout && (
                  <button
                    type="button"
                    onClick={handleLogout}
                    className="inline-flex h-10 items-center gap-2 rounded-xl px-3 text-sm font-bold text-slate-500 transition hover:bg-red-50 hover:text-red-600 focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-red-100"
                  >
                    <LogOut size={16} aria-hidden="true" />
                    退出登录
                  </button>
                )}
              </div>
            )}
          </div>
        </div>
      )}

      {pwdModalOpen && (
        <ModalPortal>
          <div className="fixed inset-0 z-[120] flex items-center justify-center bg-slate-900/45 p-4 backdrop-blur-sm">
            <form
              onSubmit={handlePasswordSubmit}
              className="w-full max-w-md rounded-2xl border border-slate-200/80 bg-white p-6 shadow-2xl"
            >
              <div className="flex items-center justify-between">
                <h2 className="text-lg font-black text-slate-800">修改登录密码</h2>
                <button
                  type="button"
                  onClick={() => setPwdModalOpen(false)}
                  className="inline-flex h-8 w-8 items-center justify-center rounded-xl text-slate-400 transition hover:bg-slate-100 hover:text-slate-600"
                  aria-label="关闭弹窗"
                >
                  <X size={18} />
                </button>
              </div>
              <p className="mt-1 text-xs font-medium text-slate-500">
                当前账号：<span className="font-bold text-slate-700">{authUser?.username}</span>（新密码至少 8 位且需包含字母和数字）
              </p>

              <div className="mt-4 space-y-3">
                <div>
                  <label className="block text-xs font-extrabold text-slate-700">当前密码</label>
                  <input
                    type="password"
                    autoComplete="current-password"
                    value={currentPassword}
                    onChange={(e) => setCurrentPassword(e.target.value)}
                    placeholder="请输入当前密码（默认初始密码 admin123456）"
                    className="mt-1 h-10 w-full rounded-xl border border-slate-200 bg-slate-50/70 px-3 text-sm text-slate-800 outline-none transition focus:border-violet-400 focus:bg-white focus:ring-4 focus:ring-violet-100"
                  />
                </div>
                <div>
                  <label className="block text-xs font-extrabold text-slate-700">新密码</label>
                  <input
                    type="password"
                    autoComplete="new-password"
                    value={newPassword}
                    onChange={(e) => setNewPassword(e.target.value)}
                    placeholder="至少 8 位，包含字母和数字"
                    className="mt-1 h-10 w-full rounded-xl border border-slate-200 bg-slate-50/70 px-3 text-sm text-slate-800 outline-none transition focus:border-violet-400 focus:bg-white focus:ring-4 focus:ring-violet-100"
                  />
                </div>
                <div>
                  <label className="block text-xs font-extrabold text-slate-700">确认新密码</label>
                  <input
                    type="password"
                    autoComplete="new-password"
                    value={confirmNewPassword}
                    onChange={(e) => setConfirmNewPassword(e.target.value)}
                    placeholder="请再次输入新密码"
                    className="mt-1 h-10 w-full rounded-xl border border-slate-200 bg-slate-50/70 px-3 text-sm text-slate-800 outline-none transition focus:border-violet-400 focus:bg-white focus:ring-4 focus:ring-violet-100"
                  />
                </div>
                {pwdError && (
                  <p className="rounded-xl bg-red-50 px-3 py-2 text-xs font-bold text-red-600">{pwdError}</p>
                )}
              </div>

              <div className="mt-5 flex items-center justify-end gap-2.5">
                <button
                  type="button"
                  onClick={() => setPwdModalOpen(false)}
                  disabled={pwdSubmitting}
                  className="h-10 rounded-xl border border-slate-200 px-4 text-xs font-extrabold text-slate-600 transition hover:bg-slate-50"
                >
                  取消
                </button>
                <button
                  type="submit"
                  disabled={pwdSubmitting}
                  className="h-10 rounded-xl bg-violet-600 px-5 text-xs font-extrabold text-white shadow-md shadow-violet-200 transition hover:bg-violet-700 disabled:opacity-60"
                >
                  {pwdSubmitting ? '正在保存...' : '确认修改'}
                </button>
              </div>
            </form>
          </div>
        </ModalPortal>
      )}
    </header>
  )
}

function NavTabs({ tabs, location }: { tabs: NavTab[]; location: Location }) {
  return (
    <nav aria-label="主导航" className="relative z-10 hidden h-full items-center justify-center gap-4 xl:flex 2xl:gap-7">
      {tabs.map((tab) => {
        const active = isTabActive(tab, location)
        return (
          <Link
            key={tab.id}
            to={tab.path}
            aria-current={active ? 'page' : undefined}
            className={`group relative flex h-full items-center whitespace-nowrap rounded-md px-0.5 text-sm font-extrabold transition-colors duration-300 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-violet-500 focus-visible:ring-offset-2 ${active ? 'text-violet-700' : 'text-slate-500 hover:text-violet-600'}`}
          >
            {tab.label}
            <span
              aria-hidden="true"
              className={`absolute bottom-0 left-1/2 h-[3px] -translate-x-1/2 rounded-t-md transition-all duration-300 ${active ? 'w-[110%] bg-violet-600' : 'w-0 bg-transparent group-hover:w-1/2 group-hover:bg-slate-300'}`}
            />
          </Link>
        )
      })}
    </nav>
  )
}

function NavLinkItem({
  tab,
  location,
  onNavigate,
}: {
  tab: NavTab
  location: Location
  onNavigate: () => void
}) {
  const active = isTabActive(tab, location)
  return (
    <Link
      to={tab.path}
      onClick={onNavigate}
      aria-current={active ? 'page' : undefined}
      className={`flex h-11 items-center justify-between rounded-xl px-4 text-sm font-black transition focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-violet-200 ${active ? 'bg-violet-600 text-white shadow-md shadow-violet-100' : 'text-slate-600 hover:bg-violet-50 hover:text-violet-700'}`}
    >
      {tab.label}
      {active && <span className="text-[10px] font-black text-violet-100">当前</span>}
    </Link>
  )
}

function isTabActive(tab: NavTab, location: Location) {
  return location.pathname.startsWith(tab.path) || tab.aliases.some((alias) => location.pathname === alias)
}
