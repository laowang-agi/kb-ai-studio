import { useCallback, useEffect, useRef, useState } from 'react'
import {
  Download,
  Info,
  Loader2,
  RefreshCw,
} from 'lucide-react'

import { API_BASE_URL } from '../../api/client'
import { getCurrentRelease, type DesktopReleaseArtifact } from '../../api/releases'
import {
  resolveInstallerUrl,
  type DownloadPlatform,
} from '../../features/desktop/downloadPresentation'

type ArtifactState = {
  artifact: DesktopReleaseArtifact | null
  loading: boolean
  error: string
}

type ReleaseState = Record<DownloadPlatform, ArtifactState>

const initialReleaseState: ReleaseState = {
  windows: { artifact: null, loading: true, error: '' },
  macos: { artifact: null, loading: true, error: '' },
}

const platformCopy: Record<DownloadPlatform, {
  title: string
  architecture: 'x64' | 'arm64'
  requirement: string
  buttonLabel: string
  installCopy: string
}> = {
  windows: {
    title: 'Windows 客户端',
    architecture: 'x64',
    requirement: 'Windows 10 / 11 · 64 位',
    buttonLabel: '下载 Windows 版',
    installCopy: '下载完成后双击 EXE 文件安装。',
  },
  macos: {
    title: 'macOS 客户端',
    architecture: 'arm64',
    requirement: 'Apple Silicon · macOS 12 及以上',
    buttonLabel: '下载 macOS 版',
    installCopy: '当前为未签名 DMG，首次打开请在“隐私与安全性”中允许。',
  },
}

function releaseError(error: unknown) {
  return error instanceof Error && error.message.trim()
    ? error.message
    : '发行信息读取失败，请稍后重试。'
}

export default function MobileDownloads() {
  const [releases, setReleases] = useState<ReleaseState>(initialReleaseState)
  const requestIds = useRef<Record<DownloadPlatform, number>>({
    windows: 0,
    macos: 0,
  })

  const loadPlatform = useCallback(async (platform: DownloadPlatform) => {
    const requestId = requestIds.current[platform] + 1
    requestIds.current[platform] = requestId
    setReleases((current) => ({
      ...current,
      [platform]: {
        ...current[platform],
        loading: true,
        error: '',
      },
    }))

    const copy = platformCopy[platform]
    try {
      const response = await getCurrentRelease('stable', {
        platform,
        architecture: copy.architecture,
      })
      if (requestIds.current[platform] !== requestId) return

      const candidate = response.latest_desktop_release
      const artifact = candidate
        && candidate.platform === platform
        && candidate.architecture === copy.architecture
        && String(candidate.installer_url || '').trim()
        ? candidate
        : null
      setReleases((current) => ({
        ...current,
        [platform]: {
          artifact,
          loading: false,
          error: artifact ? '' : '当前平台暂未提供可下载的安装包。',
        },
      }))
    } catch (error) {
      if (requestIds.current[platform] !== requestId) return
      setReleases((current) => ({
        ...current,
        [platform]: {
          artifact: null,
          loading: false,
          error: releaseError(error),
        },
      }))
    }
  }, [])

  useEffect(() => {
    void loadPlatform('windows')
    void loadPlatform('macos')
  }, [loadPlatform])

  return (
    <div className="px-6 pb-6 pt-9">
      <div className="flex items-start gap-3 text-[13px] leading-5 text-slate-500">
        <Info size={18} className="mt-0.5 shrink-0 text-violet-600" aria-hidden="true" />
        <p>桌面版用于发布账号授权、平台访问和复杂配置</p>
      </div>

      <div className="mt-4 space-y-4">
        <DownloadCard
          platform="windows"
          state={releases.windows}
          onReload={() => void loadPlatform('windows')}
        />
        <DownloadCard
          platform="macos"
          state={releases.macos}
          onReload={() => void loadPlatform('macos')}
        />
      </div>

      <section className="mt-4 flex items-start gap-3 rounded-lg border border-slate-200 bg-white px-4 py-3.5">
        <Info size={19} className="mt-0.5 shrink-0 text-slate-500" aria-hidden="true" />
        <p className="text-xs leading-5 text-slate-500">
          项目与作品保存在服务端，同一账号可在手机和电脑间继续使用。
        </p>
      </section>
    </div>
  )
}

function DownloadCard({
  platform,
  state,
  onReload,
}: {
  platform: DownloadPlatform
  state: ArtifactState
  onReload: () => void
}) {
  const copy = platformCopy[platform]
  const downloadUrl = state.artifact
    ? resolveInstallerUrl(state.artifact.installer_url, API_BASE_URL)
    : ''
  const available = Boolean(state.artifact && downloadUrl)
  const buttonStyle = platform === 'windows'
    ? 'border-transparent bg-gradient-to-r from-violet-500 to-violet-700 text-white'
    : 'border-violet-500 bg-white text-violet-700'

  return (
    <section className="rounded-xl border border-slate-200 bg-white px-5 pb-7 pt-5">
      <div className="flex items-center gap-4">
        <PlatformMark platform={platform} />
        <div className="min-w-0 flex-1">
          <h2 className="text-base font-semibold leading-6 text-slate-950">{copy.title}</h2>
          <p className="mt-1 text-sm leading-5 text-slate-500">{copy.requirement}</p>
          <p className={`mt-2 flex items-center gap-2 text-xs ${
            available
              ? 'text-slate-500'
              : state.loading
                ? 'text-slate-400'
                : 'text-amber-600'
          }`}>
            {state.loading ? (
              <Loader2 size={12} className="animate-spin text-violet-500" aria-hidden="true" />
            ) : (
              <span
                className={`h-2 w-2 rounded-full ${available ? 'bg-emerald-500' : 'bg-amber-400'}`}
                aria-hidden="true"
              />
            )}
            {state.loading ? '正在读取版本' : available ? '最新稳定版' : '暂不可下载'}
          </p>
        </div>
      </div>

      {available ? (
        <a
          href={downloadUrl}
          download={state.artifact?.installer_filename || undefined}
          className={`mt-10 flex min-h-11 w-full items-center justify-center gap-2 rounded-lg border px-4 text-sm font-semibold transition active:scale-[0.99] ${buttonStyle}`}
        >
          <Download size={18} aria-hidden="true" />
          {copy.buttonLabel}
        </a>
      ) : (
        <button
          type="button"
          disabled={state.loading}
          onClick={onReload}
          className={`mt-10 flex min-h-11 w-full items-center justify-center gap-2 rounded-lg border px-4 text-sm font-semibold ${
            state.loading
              ? 'cursor-wait border-slate-200 bg-slate-100 text-slate-400'
              : 'border-violet-300 bg-white text-violet-700'
          }`}
        >
          {state.loading ? (
            <Loader2 size={17} className="animate-spin" aria-hidden="true" />
          ) : (
            <RefreshCw size={17} aria-hidden="true" />
          )}
          {state.loading ? '正在读取版本' : '重新读取'}
        </button>
      )}

      <p className="mt-3 text-xs leading-5 text-slate-500">{copy.installCopy}</p>
      {!state.loading && !available && state.error && (
        <p className="mt-2 text-xs leading-5 text-red-600" role="status">
          {state.error}
        </p>
      )}
    </section>
  )
}

function PlatformMark({ platform }: { platform: DownloadPlatform }) {
  if (platform === 'windows') {
    return (
      <span className="flex h-16 w-16 shrink-0 items-center justify-center rounded-full bg-slate-50">
        <span className="grid h-8 w-8 grid-cols-2 gap-0.5" aria-hidden="true">
          <span className="bg-sky-600" />
          <span className="bg-sky-600" />
          <span className="bg-sky-600" />
          <span className="bg-sky-600" />
        </span>
      </span>
    )
  }

  return (
    <span className="flex h-16 w-16 shrink-0 items-center justify-center rounded-full bg-slate-50">
      <svg
        viewBox="0 0 44 44"
        className="h-10 w-10"
        role="img"
        aria-label="macOS"
      >
        <defs>
          <linearGradient id="mobile-finder-blue" x1="0" x2="1" y1="0" y2="1">
            <stop offset="0" stopColor="#38bdf8" />
            <stop offset="1" stopColor="#0ea5e9" />
          </linearGradient>
        </defs>
        <rect x="4" y="3" width="36" height="38" rx="8" fill="url(#mobile-finder-blue)" />
        <path d="M22 3v38" stroke="#e0f2fe" strokeWidth="1.5" />
        <path d="M14 14.5c1.8 0 3 1.2 3 3M27 17.5c0-1.8 1.2-3 3-3" fill="none" stroke="#082f49" strokeLinecap="round" strokeWidth="1.8" />
        <path d="M12 27c4.5 4.8 14.2 5.6 20 0" fill="none" stroke="#082f49" strokeLinecap="round" strokeWidth="1.8" />
        <path d="M22 4c-1.2 6.5-2.6 12.2-6.2 18" fill="none" stroke="#f0f9ff" strokeLinecap="round" strokeWidth="1.8" />
      </svg>
    </span>
  )
}
