import { useEffect, useMemo, useState, type ReactNode } from 'react'
import {
  AlertCircle,
  BadgeCheck,
  CheckCircle2,
  Download,
  FileDown,
  FolderInput,
  HardDriveDownload,
  Laptop,
  LoaderCircle,
  LockKeyhole,
  RefreshCw,
} from 'lucide-react'

import { API_BASE_URL } from '../api/client'
import { getCurrentRelease, type DesktopReleaseArtifact } from '../api/releases'
import SidebarEngineStatus from '../features/backend/SidebarEngineStatus'
import { useBranding } from '../features/branding/BrandingContext'
import {
  detectPreferredDownloadPlatform,
  formatInstallerSize,
  formatReleaseDate,
  resolveInstallerUrl,
  type DownloadPlatform,
} from '../features/desktop/downloadPresentation'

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
  name: string
  shortName: string
  description: string
  requirement: string
  packageFormat: string
  architecture: 'x64' | 'arm64'
  iconClass: string
  steps: Array<{ title: string; detail: string; icon: typeof FileDown }>
}> = {
  windows: {
    name: 'Windows 客户端',
    shortName: 'Windows',
    description: '适用于 Windows 10 / 11 的 64 位电脑',
    requirement: 'Windows 10 / 11 · 64 位',
    packageFormat: 'EXE 安装程序',
    architecture: 'x64',
    iconClass: 'fa-brands fa-windows',
    steps: [
      { title: '下载安装程序', detail: '下载完成后双击 EXE 文件。', icon: FileDown },
      { title: '按提示完成安装', detail: '保留默认选项即可完成桌面端安装。', icon: HardDriveDownload },
      { title: '登录继续创作', detail: '使用现有账号登录，项目与账号数据会继续保留。', icon: CheckCircle2 },
    ],
  },
  macos: {
    name: 'macOS 客户端',
    shortName: 'macOS',
    description: '适用于 Apple Silicon（M 系列）Mac',
    requirement: 'Apple Silicon · M1 / M2 / M3 / M4',
    packageFormat: 'DMG 手动安装',
    architecture: 'arm64',
    iconClass: 'fa-brands fa-apple',
    steps: [
      { title: '下载 DMG 文件', detail: '当前版本仅支持 Apple Silicon 芯片。', icon: FileDown },
      { title: '拖入应用程序', detail: '打开 DMG，将应用拖入“应用程序”文件夹。', icon: FolderInput },
      { title: '允许首次打开', detail: '若被系统拦截，请在“隐私与安全性”中允许打开。', icon: LockKeyhole },
    ],
  },
}

function getPlatformHint() {
  const navigatorWithUserAgentData = navigator as Navigator & {
    userAgentData?: { platform?: string }
  }
  return [
    navigatorWithUserAgentData.userAgentData?.platform,
    navigator.platform,
    navigator.userAgent,
  ].filter(Boolean).join(' ')
}

export default function DesktopDownloads() {
  const { productBrand } = useBranding()
  const preferredPlatform = useMemo(
    () => detectPreferredDownloadPlatform(getPlatformHint()),
    [],
  )
  const [activePlatform, setActivePlatform] = useState<DownloadPlatform>(
    () => preferredPlatform || 'windows',
  )
  const [releases, setReleases] = useState<ReleaseState>(initialReleaseState)
  const [reloadKey, setReloadKey] = useState(0)

  useEffect(() => {
    let cancelled = false
    setReleases((current) => ({
      windows: { ...current.windows, loading: true, error: '' },
      macos: { ...current.macos, loading: true, error: '' },
    }))

    const loadPlatform = async (
      platform: DownloadPlatform,
      architecture: 'x64' | 'arm64',
    ) => {
      try {
        const response = await getCurrentRelease('stable', { platform, architecture })
        if (cancelled) return
        const candidate = response.latest_desktop_release
        const artifact = candidate
          && candidate.platform === platform
          && candidate.architecture === architecture
          && String(candidate.installer_url || '').trim()
          ? candidate
          : null
        setReleases((current) => ({
          ...current,
          [platform]: {
            artifact,
            loading: false,
            error: artifact ? '' : '当前平台暂未提供安装包',
          },
        }))
      } catch (error) {
        if (cancelled) return
        setReleases((current) => ({
          ...current,
          [platform]: {
            artifact: null,
            loading: false,
            error: error instanceof Error ? error.message : '发行信息读取失败',
          },
        }))
      }
    }

    void Promise.all([
      loadPlatform('windows', 'x64'),
      loadPlatform('macos', 'arm64'),
    ])

    return () => {
      cancelled = true
    }
  }, [reloadKey])

  return (
    <div className="relative z-10 mx-auto w-full max-w-[1400px] pb-12">
      <div className="relative flex min-h-[650px] flex-col overflow-hidden rounded-3xl border border-slate-200 bg-white shadow-[0_8px_40px_rgba(31,38,135,0.06)] md:h-[calc(100vh-15rem)] md:max-h-[760px] md:flex-row">
        <aside className="flex w-full shrink-0 flex-col border-b border-slate-200 bg-slate-50/60 p-3 md:w-64 md:border-b-0 md:border-r md:p-4">
          <div className="mb-2 hidden px-3 pt-2 md:block">
            <div className="text-xs font-black tracking-wide text-slate-400">选择系统</div>
            <p className="mt-2 text-xs font-medium leading-5 text-slate-500">
              {preferredPlatform
                ? `已根据当前电脑优先推荐 ${platformCopy[preferredPlatform].shortName}`
                : '请选择与你电脑匹配的安装版本'}
            </p>
          </div>

          <nav className="grid grid-cols-2 gap-2 md:mt-3 md:block md:flex-1" aria-label="桌面客户端平台">
            {(['windows', 'macos'] as const).map((platform) => (
              <PlatformNavItem
                key={platform}
                platform={platform}
                state={releases[platform]}
                active={activePlatform === platform}
                recommended={preferredPlatform === platform}
                onSelect={() => setActivePlatform(platform)}
              />
            ))}
          </nav>

          <div className="mt-3 hidden md:block">
            <div className="border-t border-slate-200/70 px-2 pt-3">
              <SidebarEngineStatus />
            </div>
          </div>
        </aside>

        <div className="min-w-0 flex-1 overflow-y-auto custom-scrollbar">
          <PlatformPanel
            key={activePlatform}
            platform={activePlatform}
            state={releases[activePlatform]}
            productBrand={productBrand}
            recommended={preferredPlatform === activePlatform}
            onRetry={() => setReloadKey((current) => current + 1)}
          />
        </div>
      </div>
    </div>
  )
}

function PlatformNavItem({
  platform,
  state,
  active,
  recommended,
  onSelect,
}: {
  platform: DownloadPlatform
  state: ArtifactState
  active: boolean
  recommended: boolean
  onSelect: () => void
}) {
  const copy = platformCopy[platform]
  return (
    <button
      type="button"
      onClick={onSelect}
      aria-current={active ? 'page' : undefined}
      className={`group relative flex min-w-0 items-center rounded-xl border px-3 py-3 text-left transition-all duration-200 md:mb-1 md:w-full md:px-4 ${
        active
          ? 'border-slate-200 bg-white text-violet-700 shadow-[0_2px_10px_rgba(0,0,0,0.04)]'
          : 'border-transparent text-slate-500 hover:bg-white/70 hover:text-slate-800'
      }`}
    >
      {active ? <span className="absolute left-0 top-1/2 h-6 w-1 -translate-y-1/2 rounded-r-full bg-violet-500" /> : null}
      <span className={`mr-3 flex h-9 w-9 shrink-0 items-center justify-center rounded-xl ${active ? 'bg-violet-50 text-violet-600' : 'bg-slate-100 text-slate-400'}`}>
        <i className={`${copy.iconClass} text-lg`} aria-hidden="true" />
      </span>
      <span className="min-w-0 flex-1">
        <span className="flex items-center gap-1.5 text-sm font-black">
          {copy.shortName}
          {recommended ? <BadgeCheck size={13} className="shrink-0 text-violet-500" aria-label="推荐" /> : null}
        </span>
        <span className="mt-0.5 block truncate text-[11px] font-bold text-slate-400">
          {state.loading
            ? '正在读取版本'
            : state.artifact
              ? `v${state.artifact.desktop_version}`
              : '暂不可用'}
        </span>
      </span>
    </button>
  )
}

function PlatformPanel({
  platform,
  state,
  productBrand,
  recommended,
  onRetry,
}: {
  platform: DownloadPlatform
  state: ArtifactState
  productBrand: string
  recommended: boolean
  onRetry: () => void
}) {
  const copy = platformCopy[platform]

  if (state.loading) {
    return (
      <div className="flex min-h-full items-center justify-center p-8" role="status">
        <div className="text-center">
          <span className="mx-auto flex h-12 w-12 items-center justify-center rounded-2xl bg-violet-50 text-violet-600">
            <LoaderCircle size={22} className="animate-spin" />
          </span>
          <h2 className="mt-5 text-lg font-black text-slate-900">正在读取最新版本</h2>
          <p className="mt-2 text-sm font-medium text-slate-500">正在连接正式发行服务，请稍候。</p>
        </div>
      </div>
    )
  }

  if (state.error || !state.artifact) {
    return (
      <div className="flex min-h-full items-center justify-center p-8">
        <div className="max-w-md text-center">
          <span className="mx-auto flex h-12 w-12 items-center justify-center rounded-2xl bg-rose-50 text-rose-600">
            <AlertCircle size={22} />
          </span>
          <h2 className="mt-5 text-lg font-black text-slate-900">{copy.name}暂时无法下载</h2>
          <p className="mt-2 text-sm font-medium leading-6 text-slate-500">{state.error || '当前平台暂未提供安装包'}</p>
          <button
            type="button"
            onClick={onRetry}
            className="mt-6 inline-flex h-10 items-center gap-2 rounded-xl bg-violet-600 px-4 text-sm font-bold text-white shadow-sm transition hover:bg-violet-700 focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-violet-200"
          >
            <RefreshCw size={15} />
            重新读取
          </button>
        </div>
      </div>
    )
  }

  const artifact = state.artifact
  const downloadUrl = resolveInstallerUrl(artifact.installer_url, API_BASE_URL)
  const details = [
    { label: '当前版本', value: `v${artifact.desktop_version}` },
    { label: '安装包大小', value: formatInstallerSize(artifact.installer_size) },
    { label: '适用系统', value: copy.requirement },
    { label: '安装方式', value: copy.packageFormat },
    { label: '发布日期', value: formatReleaseDate(artifact.published_at || artifact.created_at || '') },
    { label: '文件名称', value: artifact.installer_filename || '桌面客户端安装包' },
  ]

  return (
    <div className="animate-fade-in p-5 sm:p-7 md:p-8">
      <header className="flex flex-col gap-5 border-b border-slate-200 pb-7 sm:flex-row sm:items-center sm:justify-between">
        <div className="flex min-w-0 items-center">
          <span className="mr-4 flex h-14 w-14 shrink-0 items-center justify-center rounded-2xl bg-violet-600 text-2xl text-white shadow-lg shadow-violet-200">
            <i className={copy.iconClass} aria-hidden="true" />
          </span>
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <h2 className="text-xl font-black text-slate-900 sm:text-2xl">{copy.name}</h2>
              {recommended ? (
                <span className="inline-flex items-center gap-1 rounded-full bg-violet-50 px-2.5 py-1 text-[11px] font-black text-violet-700">
                  <BadgeCheck size={12} />
                  当前电脑推荐
                </span>
              ) : null}
            </div>
            <p className="mt-1.5 text-sm font-medium text-slate-500">{copy.description}</p>
          </div>
        </div>

        <a
          href={downloadUrl || undefined}
          download={artifact.installer_filename || undefined}
          aria-disabled={!downloadUrl}
          className={`inline-flex h-11 shrink-0 items-center justify-center gap-2 rounded-xl px-5 text-sm font-black transition focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-violet-200 ${
            downloadUrl
              ? 'bg-violet-600 text-white shadow-sm shadow-violet-200 hover:-translate-y-0.5 hover:bg-violet-700'
              : 'cursor-not-allowed bg-slate-100 text-slate-400'
          }`}
        >
          <Download size={17} />
          立即下载
        </a>
      </header>

      <section className="py-7">
        <div className="mb-4 flex items-center justify-between">
          <div>
            <h3 className="text-base font-black text-slate-900">版本信息</h3>
            <p className="mt-1 text-xs font-medium text-slate-500">当前正式发布的最新稳定版本</p>
          </div>
          <span className="inline-flex items-center gap-1.5 text-xs font-bold text-emerald-600">
            <CheckCircle2 size={14} />
            可正常下载
          </span>
        </div>

        <dl className="grid overflow-hidden rounded-2xl border border-slate-200 bg-slate-50/50 sm:grid-cols-2">
          {details.map((item, index) => (
            <div
              key={item.label}
              className={`min-w-0 px-4 py-3.5 sm:px-5 ${
                index < details.length - 1 ? 'border-b border-slate-200' : ''
              } ${
                index >= details.length - 2 ? 'sm:border-b-0' : ''
              } ${index % 2 === 0 ? 'sm:border-r' : ''}`}
            >
              <dt className="text-[11px] font-black tracking-wide text-slate-400">{item.label}</dt>
              <dd className="mt-1.5 truncate text-sm font-bold text-slate-700" title={item.value}>{item.value}</dd>
            </div>
          ))}
        </dl>
      </section>

      <section className="border-t border-slate-200 pt-7">
        <div>
          <h3 className="text-base font-black text-slate-900">安装说明</h3>
          <p className="mt-1 text-xs font-medium text-slate-500">下载后按以下步骤即可开始使用 {productBrand}</p>
        </div>

        <ol className="mt-5 grid gap-3 lg:grid-cols-3">
          {copy.steps.map((step, index) => (
            <InstallStep
              key={step.title}
              number={index + 1}
              icon={<step.icon size={17} />}
              title={step.title}
              detail={step.detail}
            />
          ))}
        </ol>

        <div className="mt-5 flex items-start gap-3 rounded-2xl border border-violet-100 bg-violet-50/70 px-4 py-3.5 text-xs font-medium leading-6 text-violet-800">
          <Laptop size={17} className="mt-0.5 shrink-0 text-violet-600" />
          <span>
            桌面版通过本机网络完成扫码授权、安全验证和作品查看；Web 服务端不会代替你的电脑访问平台账号。
          </span>
        </div>
      </section>
    </div>
  )
}

function InstallStep({
  number,
  icon,
  title,
  detail,
}: {
  number: number
  icon: ReactNode
  title: string
  detail: string
}) {
  return (
    <li className="flex items-start gap-3 rounded-2xl border border-slate-200 bg-white p-4">
      <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-violet-50 text-violet-600">{icon}</span>
      <div>
        <div className="text-[10px] font-black tracking-wider text-slate-400">STEP {number}</div>
        <h4 className="mt-1 text-sm font-black text-slate-800">{title}</h4>
        <p className="mt-1 text-xs font-medium leading-5 text-slate-500">{detail}</p>
      </div>
    </li>
  )
}
