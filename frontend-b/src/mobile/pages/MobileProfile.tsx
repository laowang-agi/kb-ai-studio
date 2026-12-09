import { useEffect, useMemo, useState, type ReactNode } from 'react'
import {
  Activity,
  ChevronRight,
  CircleUserRound,
  Music,
  Settings,
  ShieldCheck,
  SquareArrowDown,
  UserRound,
} from 'lucide-react'
import { Link } from 'react-router-dom'

import type { AuthUser } from '../../api/auth'
import { listBgmLibraryItems } from '../../api/bgmLibrary'
import { listDigitalHumans } from '../../api/digitalHuman'
import { listEmotionReferenceItems } from '../../api/emotionReference'
import { listMyTasks, type TaskResult } from '../../api/tasks'
import { listVideoGroups } from '../../api/videoGroup'
import { listVoiceLibraryItems } from '../../api/voiceLibrary'
import { useBackendHealth } from '../../features/backend/BackendHealthContext'
import ConfirmDialogB from '../../features/feedback/ConfirmDialogB'
import {
  BROWSER_UPLOAD_ACTIVITY_EVENT,
  hasActiveBrowserUpload,
} from '../../features/feedback/UploadProgress'

type ProfileSnapshot = {
  activeTasks: TaskResult<unknown>[]
  avatarCount: number | null
  soundCount: number | null
}

const emptySnapshot: ProfileSnapshot = {
  activeTasks: [],
  avatarCount: null,
  soundCount: null,
}

export default function MobileProfile({
  user,
  onLogout,
}: {
  user: AuthUser
  onLogout: () => Promise<void>
}) {
  const { backendReady } = useBackendHealth()
  const [snapshot, setSnapshot] = useState<ProfileSnapshot>(emptySnapshot)
  const [tasksLoaded, setTasksLoaded] = useState(false)
  const [logoutOpen, setLogoutOpen] = useState(false)
  const [browserUploadActive, setBrowserUploadActive] = useState(hasActiveBrowserUpload)

  useEffect(() => {
    let active = true

    listMyTasks({ limit: 50 })
      .then((response) => {
        if (!active) return
        setSnapshot((current) => ({
          ...current,
          activeTasks: response.tasks.filter((task) => ['pending', 'running'].includes(task.status)),
        }))
      })
      .catch(() => {
        if (active) setSnapshot((current) => ({ ...current, activeTasks: [] }))
      })
      .finally(() => {
        if (active) setTasksLoaded(true)
      })

    Promise.all([listDigitalHumans(), listVideoGroups()])
      .then(([single, multi]) => {
        if (active) setSnapshot((current) => ({ ...current, avatarCount: single.length + multi.length }))
      })
      .catch(() => {
        if (active) setSnapshot((current) => ({ ...current, avatarCount: null }))
      })

    Promise.all([listVoiceLibraryItems(), listEmotionReferenceItems(), listBgmLibraryItems()])
      .then(([voices, emotions, bgm]) => {
        if (active) {
          setSnapshot((current) => ({
            ...current,
            soundCount: voices.length + emotions.length + bgm.length,
          }))
        }
      })
      .catch(() => {
        if (active) setSnapshot((current) => ({ ...current, soundCount: null }))
      })

    return () => {
      active = false
    }
  }, [])

  useEffect(() => {
    const syncUploadActivity = () => setBrowserUploadActive(hasActiveBrowserUpload())
    window.addEventListener(BROWSER_UPLOAD_ACTIVITY_EVENT, syncUploadActivity)
    return () => window.removeEventListener(BROWSER_UPLOAD_ACTIVITY_EVENT, syncUploadActivity)
  }, [])

  const accountMeta = useMemo(() => {
    const status = accountStatusLabel(user.status)
    if (user.role === 'local') return `单机本地工作区${status ? ` · ${status}` : ''}`
    if (user.expires_at) {
      const date = formatAccountDate(user.expires_at)
      if (date) return `有效期至 ${date}${status ? ` · ${status}` : ''}`
    }
    return status || (user.role === 'admin' ? '管理员账号' : '普通用户')
  }, [user.expires_at, user.role, user.status])

  const initial = String(user.username || 'K').slice(0, 1).toUpperCase()
  const isLocalWorkspace = user.role === 'local'
  const activeTask = snapshot.activeTasks.find((task) => task.status === 'running') ?? snapshot.activeTasks[0] ?? null
  const progress = activeTask?.progress_visible && Number.isFinite(activeTask.progress)
    ? Math.min(100, Math.max(0, Math.round(activeTask.progress ?? 0)))
    : null

  return (
    <div className="px-4 pb-7 pt-4 min-[640px]:px-6">
      <section className="flex h-20 items-center gap-3 rounded-[10px] border border-slate-200/80 bg-white px-3 shadow-[0_8px_26px_rgba(15,23,42,0.03)]">
        <div className="flex h-14 w-14 shrink-0 items-center justify-center rounded-full bg-gradient-to-br from-violet-600 to-indigo-700 text-[22px] font-black text-white">
          {initial}
        </div>
        <div className="min-w-0 flex-1">
          <div className="flex min-w-0 flex-wrap items-center gap-2">
            <h2 className="max-w-full truncate text-[16px] font-semibold text-slate-950">{user.username}</h2>
            <span className="rounded-md bg-violet-50 px-1.5 py-1 text-[9.5px] font-semibold text-violet-600">
              {user.role === 'admin' ? '管理员' : isLocalWorkspace ? '本地模式' : '普通用户'}
            </span>
          </div>
          <p className="mt-1 text-xs font-normal text-slate-500">{accountMeta}</p>
        </div>
      </section>

      <ProfileSection title="运行状态">
        <ProfileRow
          icon={Activity}
          title={backendReady === null ? '正在连接服务' : backendReady ? '服务正常' : '服务暂时不可用'}
          detail={backendReady === null ? '正在检查数据与生成服务' : backendReady ? '数据与生成服务已连接' : '系统正在自动重连'}
          tone={backendReady === true ? 'success' : backendReady === false ? 'danger' : 'neutral'}
          variant="service"
        />
        <ProfileRow
          to="/tasks"
          icon={Activity}
          title={!tasksLoaded ? '正在读取任务' : `${snapshot.activeTasks.length} 个任务正在处理`}
          detail={activeTask ? taskDescription(activeTask) : '离开页面不会取消已提交任务'}
          tone={snapshot.activeTasks.length ? 'primary' : 'neutral'}
          value={progress === null ? undefined : `${progress}%`}
          spin={!tasksLoaded}
          variant="task"
        />
      </ProfileSection>

      <ProfileSection title="创作资源">
        <ProfileRow
          to="/avatars"
          icon={UserRound}
          title="数字分身中心"
          detail="单镜头与多镜头出镜素材"
          tone="primary"
          value={formatCount(snapshot.avatarCount)}
          variant="resource"
          iconSize={25}
          iconClassName="-translate-x-0.5 -translate-y-0.5"
        />
        <ProfileRow
          to="/voices"
          icon={Music}
          title="声音中心"
          detail="音色、情感参考与背景音乐"
          tone="primary"
          value={formatCount(snapshot.soundCount)}
          variant="resource"
          iconSize={26}
          iconClassName="-translate-x-0.5 -translate-y-0.5"
        />
      </ProfileSection>

      <ProfileSection title="设置与支持" compact>
        <ProfileRow
          to="/settings"
          icon={Settings}
          title="工作台设置"
          detail="模板、模型、素材与发布账号"
          variant="setting"
          iconSize={26}
          iconStrokeWidth={1.8}
          iconClassName="-translate-x-0.5 -translate-y-0.5"
        />
        <ProfileRow
          to="/settings/privacy"
          icon={ShieldCheck}
          title="协议与隐私"
          detail="用户协议、隐私政策与合规承诺"
          variant="setting"
          iconSize={26}
          iconStrokeWidth={1.8}
          iconClassName="-translate-x-0.5 -translate-y-0.5"
        />
        <ProfileRow
          to="/settings/privacy#sensitive-consent"
          icon={CircleUserRound}
          title="声音与肖像授权"
          detail="查看授权状态与撤回说明"
          variant="setting"
          iconSize={26}
          iconStrokeWidth={1.8}
          iconClassName="-translate-x-0.5 -translate-y-1"
        />
        <ProfileRow
          to="/download"
          icon={SquareArrowDown}
          title="版本与下载"
          detail="更新动态与 Windows / macOS 客户端"
          variant="setting"
          iconSize={26}
          iconStrokeWidth={1.8}
          iconClassName="-translate-x-0.5 -translate-y-1"
        />
      </ProfileSection>

      {!isLocalWorkspace ? (
        <button
          type="button"
          onClick={() => setLogoutOpen(true)}
          className="mt-2 flex h-12 w-full items-center justify-center rounded-[10px] border border-slate-200/80 bg-white pb-3 text-[13px] font-medium text-red-500 transition active:bg-red-50"
        >
          退出登录
        </button>
      ) : null}

      <ConfirmDialogB
        open={logoutOpen}
        title={browserUploadActive ? '中断上传并退出？' : '退出当前账号？'}
        description={browserUploadActive
          ? '当前浏览器仍在上传文件。现在退出会中断传输，之后需要从 0 重新上传；已经提交的后台任务不会被取消。'
          : '退出只会结束当前设备会话，已经提交的后台任务不会被取消。'}
        confirmLabel={browserUploadActive ? '中断上传并退出' : '确认退出'}
        busyLabel="正在退出..."
        cancelLabel="继续使用"
        tone="danger"
        onCancel={() => setLogoutOpen(false)}
        onConfirm={async () => {
          await onLogout()
          setLogoutOpen(false)
        }}
      />
    </div>
  )
}

function ProfileSection({
  title,
  children,
  compact = false,
}: {
  title: string
  children: ReactNode
  compact?: boolean
}) {
  return (
    <section className="mt-[22px]">
      <h3 className="px-[7px] text-xs font-semibold text-slate-800">{title}</h3>
      <div
        data-compact={compact ? 'true' : 'false'}
        className="mt-2 overflow-hidden rounded-[10px] border border-slate-200/80 bg-white px-3 shadow-[0_8px_26px_rgba(15,23,42,0.025)]"
      >
        {children}
      </div>
    </section>
  )
}

function ProfileRow({
  to,
  icon: Icon,
  title,
  detail,
  tone = 'neutral',
  value,
  spin = false,
  variant = 'setting',
  iconSize,
  iconStrokeWidth,
  iconClassName = '',
}: {
  to?: string
  icon: typeof Activity
  title: string
  detail: string
  tone?: 'neutral' | 'primary' | 'success' | 'danger'
  value?: string
  spin?: boolean
  variant?: 'service' | 'task' | 'resource' | 'setting'
  iconSize?: number
  iconStrokeWidth?: number
  iconClassName?: string
}) {
  const iconClass = variant === 'service'
    ? tone === 'danger' ? 'bg-red-500 text-red-500' : tone === 'neutral' ? 'bg-slate-300 text-slate-300' : 'bg-emerald-500 text-emerald-500'
    : variant === 'task' && tone === 'primary'
      ? 'bg-gradient-to-br from-violet-600 to-indigo-600 text-white'
      : tone === 'success'
    ? 'text-emerald-600'
    : tone === 'danger'
      ? 'text-red-600'
      : tone === 'primary' ? 'text-violet-600' : 'text-slate-500'
  const rowHeight = variant === 'setting' ? 'min-h-[52px]' : 'min-h-[58px]'
  const content = (
    <>
      <span className={`flex h-8 w-8 shrink-0 items-center justify-center rounded-full ${
        variant === 'service' ? '' : iconClass
      }`}>
        {variant === 'service' ? (
          <span className={`h-[17px] w-[17px] -translate-x-px -translate-y-px rounded-full ${iconClass}`} />
        ) : (
          <Icon
            size={iconSize ?? (variant === 'resource' || variant === 'setting' ? 26 : 16)}
            strokeWidth={iconStrokeWidth ?? (variant === 'resource' ? 2 : variant === 'setting' ? 1.8 : 2)}
            className={`${spin ? 'animate-spin ' : ''}${iconClassName}`}
            aria-hidden="true"
          />
        )}
      </span>
      <span className="min-w-0 flex-1">
        <span className="block text-[13px] font-semibold text-slate-900">{title}</span>
        <span className="mt-0.5 block truncate text-[10.25px] font-normal leading-[18px] text-slate-500">{detail}</span>
      </span>
      {value ? <span className={`shrink-0 text-[13px] font-medium tabular-nums ${
        tone === 'primary' ? 'text-violet-600' : 'text-slate-500'
      }`}>{value}</span> : null}
      {to ? <ChevronRight size={19} strokeWidth={1.8} className="shrink-0 text-slate-400" aria-hidden="true" /> : null}
    </>
  )

  return to ? (
    <Link to={to} className={`flex ${rowHeight} items-center gap-3 border-b border-slate-100 last:border-b-0`}>
      {content}
    </Link>
  ) : (
    <div className={`flex ${rowHeight} items-center gap-3 border-b border-slate-100 last:border-b-0`}>
      {content}
    </div>
  )
}

function taskDescription(task: TaskResult<unknown>) {
  const parts = [task.project_name, task.message || task.next_message].filter(Boolean)
  return parts.join(' · ') || '任务正在后台处理中'
}

function formatCount(value: number | null) {
  return value === null ? '—' : `${value} 个`
}

function formatAccountDate(value: string) {
  const date = new Date(value)
  if (!Number.isFinite(date.getTime())) return ''
  const year = date.getFullYear()
  const month = String(date.getMonth() + 1).padStart(2, '0')
  const day = String(date.getDate()).padStart(2, '0')
  return `${year}-${month}-${day}`
}

function accountStatusLabel(status: string) {
  const normalized = String(status || '').trim().toLowerCase()
  if (!normalized || normalized === 'active' || normalized === 'enabled') return ''
  if (normalized === 'disabled' || normalized === 'inactive') return '账号已停用'
  if (normalized === 'expired') return '账号已过期'
  return status
}
