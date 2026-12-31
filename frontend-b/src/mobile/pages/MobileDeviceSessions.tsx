import { useCallback, useEffect, useMemo, useState } from 'react'
import {
  Globe2,
  Laptop,
  Loader2,
  PanelsTopLeft,
  RefreshCw,
  Smartphone,
} from 'lucide-react'

import {
  listAuthSessions,
  revokeAuthSession,
  type AuthSessionItem,
} from '../../api/auth'
import ConfirmDialogB from '../../features/feedback/ConfirmDialogB'
import { useToast } from '../../features/feedback/ToastContext'
import {
  formatMobileSessionActivity,
  mobileSessionDeviceLabel,
} from './mobileDesktopHandoffPresentation'

export default function MobileDeviceSessions({
  authenticatedAccount,
}: {
  authenticatedAccount: boolean
}) {
  const [sessions, setSessions] = useState<AuthSessionItem[]>([])
  const [loading, setLoading] = useState(authenticatedAccount)
  const [error, setError] = useState('')
  const [target, setTarget] = useState<AuthSessionItem | null>(null)
  const [confirmAll, setConfirmAll] = useState(false)
  const [revokingSessionId, setRevokingSessionId] = useState('')
  const [revokingAll, setRevokingAll] = useState(false)
  const toast = useToast()

  const loadSessions = useCallback(async () => {
    if (!authenticatedAccount) {
      setSessions([])
      setError('')
      setTarget(null)
      setConfirmAll(false)
      setLoading(false)
      return
    }

    setLoading(true)
    setError('')
    try {
      setSessions(await listAuthSessions())
    } catch (loadError) {
      setError(loadError instanceof Error ? loadError.message : '登录设备加载失败')
    } finally {
      setLoading(false)
    }
  }, [authenticatedAccount])

  useEffect(() => {
    void loadSessions()
  }, [loadSessions])

  const currentSessions = useMemo(
    () => sessions.filter((session) => session.is_current),
    [sessions],
  )
  const otherSessions = useMemo(
    () => sessions.filter((session) => !session.is_current),
    [sessions],
  )

  const revokeOne = async () => {
    if (!target || revokingSessionId || revokingAll) return
    setRevokingSessionId(target.session_id)
    try {
      await revokeAuthSession(target.session_id)
      setSessions((current) => current.filter((item) => item.session_id !== target.session_id))
      setTarget(null)
      toast.showSuccess('已退出所选设备')
    } catch (revokeError) {
      toast.showError(revokeError instanceof Error ? revokeError.message : '退出设备失败')
    } finally {
      setRevokingSessionId('')
    }
  }

  const revokeAllOthers = async () => {
    if (revokingSessionId || revokingAll) return
    const targets = sessions.filter((session) => !session.is_current)
    if (!targets.length) {
      setConfirmAll(false)
      return
    }

    setRevokingAll(true)
    try {
      const results = await Promise.allSettled(
        targets.map((session) => revokeAuthSession(session.session_id)),
      )
      const revokedIds = new Set(
        results.flatMap((result, index) => (
          result.status === 'fulfilled' ? [targets[index].session_id] : []
        )),
      )
      const failedCount = targets.length - revokedIds.size

      if (revokedIds.size) {
        setSessions((current) => current.filter((session) => !revokedIds.has(session.session_id)))
      }
      setConfirmAll(false)

      if (!failedCount) {
        toast.showSuccess('已退出其他全部设备')
      } else if (revokedIds.size) {
        toast.showError(`已退出 ${revokedIds.size} 台设备，另有 ${failedCount} 台退出失败`)
      } else {
        toast.showError('退出其他设备失败，请稍后重试')
      }
    } finally {
      setRevokingAll(false)
    }
  }

  return (
    <div className="px-[19px] pb-7 pt-2">
      {!authenticatedAccount ? (
        <section
          className="mt-4 flex min-h-[340px] flex-col items-center justify-center rounded-2xl border border-slate-200 bg-white px-6 py-10 text-center"
          aria-labelledby="mobile-sessions-account-required"
        >
          <span className="flex h-14 w-14 items-center justify-center rounded-2xl bg-violet-50 text-violet-600">
            <Laptop size={28} strokeWidth={1.8} aria-hidden="true" />
          </span>
          <h2
            id="mobile-sessions-account-required"
            className="mt-5 text-lg font-semibold text-slate-950"
          >
            登录后管理设备
          </h2>
          <p className="mt-2 max-w-[280px] text-sm font-normal leading-6 text-slate-500">
            当前是未登录的本地工作区。登录线上账号后，可查看当前设备并退出其他登录会话。
          </p>
          <p className="mt-5 rounded-xl bg-slate-50 px-4 py-3 text-xs font-medium leading-5 text-slate-500">
            本地工作区不会生成或显示虚构的设备会话
          </p>
        </section>
      ) : (
        <p className="text-[13px] leading-5 text-slate-500">
          同一账号可在手机、Windows、macOS 和网页端同时使用
        </p>
      )}

      {authenticatedAccount && loading ? (
        <div className="flex min-h-64 items-center justify-center gap-2 text-sm text-slate-400" role="status">
          <Loader2 size={18} className="animate-spin text-violet-600" aria-hidden="true" />
          正在加载设备...
        </div>
      ) : authenticatedAccount && error ? (
        <div className="mt-6 rounded-lg border border-red-100 bg-red-50/60 px-5 py-6 text-center">
          <p className="text-sm leading-6 text-red-700">{error}</p>
          <button
            type="button"
            onClick={() => void loadSessions()}
            className="mx-auto mt-3 inline-flex min-h-11 items-center gap-2 rounded-lg px-3 text-sm font-semibold text-red-700"
          >
            <RefreshCw size={16} aria-hidden="true" />
            重新加载
          </button>
        </div>
      ) : authenticatedAccount ? (
        <>
          <section className="mt-6" aria-labelledby="mobile-current-session">
            <h2 id="mobile-current-session" className="text-sm font-semibold text-slate-900">
              当前设备
            </h2>
            <div className="mt-2 overflow-hidden rounded-lg border border-slate-200 bg-white">
              {currentSessions.length ? (
                currentSessions.map((session) => (
                  <SessionRow key={session.session_id} session={session} />
                ))
              ) : (
                <div className="flex min-h-[68px] items-center px-4 text-sm text-slate-400">
                  暂未识别当前设备
                </div>
              )}
            </div>
          </section>

          <section className="mt-[26px]" aria-labelledby="mobile-other-sessions">
            <h2 id="mobile-other-sessions" className="text-sm font-semibold text-slate-900">
              其他设备
            </h2>
            <div className="mt-2 divide-y divide-slate-100 overflow-hidden rounded-lg border border-slate-200 bg-white">
              {otherSessions.length ? (
                otherSessions.map((session) => (
                  <SessionRow
                    key={session.session_id}
                    session={session}
                    onRevoke={() => setTarget(session)}
                    disabled={Boolean(revokingSessionId || revokingAll)}
                  />
                ))
              ) : (
                <div className="flex min-h-[68px] items-center px-4 text-sm text-slate-400">
                  暂无其他登录设备
                </div>
              )}
            </div>
          </section>

          <button
            type="button"
            disabled={!otherSessions.length || Boolean(revokingSessionId || revokingAll)}
            onClick={() => setConfirmAll(true)}
            className="mt-7 flex min-h-11 w-full items-center justify-center rounded-lg border border-red-400 bg-white px-4 text-sm font-medium text-red-500 transition active:bg-red-50 disabled:cursor-not-allowed disabled:border-slate-200 disabled:text-slate-300"
          >
            退出其他全部设备
          </button>
          <p className="mt-2.5 text-xs leading-5 text-slate-400">
            退出后，该设备需要重新登录；当前设备不受影响。
          </p>
        </>
      ) : null}

      <ConfirmDialogB
        open={!!target}
        title="退出这台设备？"
        description={target ? `${mobileSessionDeviceLabel(target)} 将需要重新登录。` : ''}
        confirmLabel="确认退出"
        busyLabel="正在退出..."
        busy={Boolean(revokingSessionId)}
        cancelLabel="取消"
        tone="danger"
        onCancel={() => {
          if (!revokingSessionId) setTarget(null)
        }}
        onConfirm={revokeOne}
      />

      <ConfirmDialogB
        open={confirmAll}
        title="退出其他全部设备？"
        description="退出后，这些设备需要重新登录；当前设备不受影响。"
        confirmLabel="全部退出"
        busyLabel="正在退出..."
        busy={revokingAll}
        cancelLabel="取消"
        tone="danger"
        onCancel={() => {
          if (!revokingAll) setConfirmAll(false)
        }}
        onConfirm={revokeAllOthers}
      />
    </div>
  )
}

function SessionRow({
  session,
  onRevoke,
  disabled = false,
}: {
  session: AuthSessionItem
  onRevoke?: () => void
  disabled?: boolean
}) {
  const Icon = getDeviceIcon(session.platform, session.device_label, session.browser)

  return (
    <div className="flex min-h-[69px] items-center gap-3 px-3">
      <span className="flex h-10 w-8 shrink-0 items-center justify-center text-violet-600">
        <Icon size={22} strokeWidth={1.9} aria-hidden="true" />
      </span>
      <span className="min-w-0 flex-1">
        <span className="block truncate text-[15px] font-medium leading-5 text-slate-950">
          {mobileSessionDeviceLabel(session)}
        </span>
        <span className="mt-1 block truncate text-xs leading-[18px] text-slate-500">
          {formatMobileSessionActivity(session.last_seen_at || session.created_at)}
        </span>
      </span>
      {session.is_current ? (
        <span className="shrink-0 text-xs font-medium text-emerald-500">当前设备</span>
      ) : (
        <button
          type="button"
          onClick={onRevoke}
          disabled={disabled}
          className="group flex h-11 w-[67px] shrink-0 items-center justify-center text-xs font-medium text-violet-600 disabled:text-slate-300"
        >
          <span className="flex h-7 w-full items-center justify-center rounded-[5px] border border-violet-400 bg-white transition group-active:bg-violet-50 group-disabled:border-slate-200">
            退出设备
          </span>
        </button>
      )}
    </div>
  )
}

function getDeviceIcon(platform: string, label: string, browser: string) {
  const value = `${platform} ${label} ${browser}`.toLowerCase()
  if (/android|ios|iphone|ipad|mobile|手机/.test(value)) return Smartphone
  if (/windows/.test(value)) return PanelsTopLeft
  if (/mac|linux|desktop|桌面/.test(value)) return Laptop
  if (/chrome|safari|edge|firefox|web|网页/.test(value)) return Globe2
  return Laptop
}
