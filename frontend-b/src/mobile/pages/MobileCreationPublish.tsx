import {
  AlertCircle,
  ChevronLeft,
  ChevronRight,
  CheckCircle2,
  Copy,
  Download,
  Laptop,
  Loader2,
  MoreHorizontal,
} from 'lucide-react'
import {
  useMemo,
  useState,
} from 'react'
import { Link, useNavigate } from 'react-router-dom'

import {
  resolveCoverVideoUrl,
  resolveProjectCoverPreviewUrl,
} from '../../api/cover'
import { resolveProjectPublishCustomVideoUrl } from '../../api/publish'
import {
  buildMobileDeferredPublishUpdates,
  resolveMobilePublishSummary,
} from './mobileCreationPublishModel'
import {
  updateProjectStep,
  type ProjectState,
} from '../../api/project'
import { useToast } from '../../features/feedback/ToastContext'
import MobileCreationMoreMenu from '../components/MobileCreationMoreMenu'
import MobileVideoPreview from '../components/MobileVideoPreview'

export type MobileCreationPublishProps = {
  project: ProjectState
  onProjectUpdated: (project: ProjectState) => void
  onExit?: () => void
}

function appendCacheBuster(url: string, value: string | number | null) {
  if (!url || value == null || value === '') return url
  return `${url}${url.includes('?') ? '&' : '?'}t=${encodeURIComponent(String(value))}`
}

export default function MobileCreationPublish(
  props: MobileCreationPublishProps,
) {
  const { project, onProjectUpdated, onExit } = props
  const navigate = useNavigate()
  const [moreMenuOpen, setMoreMenuOpen] = useState(false)
  const { showError, showInfo, showSuccess } = useToast()
  const [exiting, setExiting] = useState(false)
  const [savingPublishChoice, setSavingPublishChoice] = useState(false)

  const summary = useMemo(
    () => resolveMobilePublishSummary(project),
    [project],
  )
  const videoUrl = summary.asset.available
    ? summary.asset.isCustomVideo
      ? resolveProjectPublishCustomVideoUrl(
        project.project_name,
        project.last_updated,
      )
      : appendCacheBuster(
        resolveCoverVideoUrl(
          summary.asset.previewPath || summary.asset.videoPath,
          project.project_name,
        ),
        summary.asset.generatedAt,
      )
    : ''
  const coverUrl = summary.asset.hasCover
    ? resolveProjectCoverPreviewUrl(
      project.project_name,
      summary.asset.coverGeneratedAt,
    )
    : ''
  const assetAvailable = Boolean(summary.asset.available && videoUrl)
  const publishTitle = summary.title || project.project_name
  const publishCopyAvailable = Boolean(
    publishTitle.trim() || summary.tags.length,
  )
  const declarationEnabled = Boolean(summary.declarationType)

  const handleExit = () => {
    if (exiting) return
    setExiting(true)
    if (onExit) onExit()
    else navigate(-1)
    setExiting(false)
  }

  const copyPublishText = async () => {
    if (!publishCopyAvailable) {
      showError('当前还没有可复制的发布标题或话题')
      return
    }
    const text = [
      publishTitle,
      summary.tags.map((tag) => `#${tag.replace(/^#/, '')}`).join(' '),
    ].filter(Boolean).join('\n')
    try {
      await navigator.clipboard.writeText(text)
      showSuccess('发布文案已复制')
    } catch {
      showError('复制失败，请长按标题手动复制')
    }
  }

  const toggleDeferredPublish = async () => {
    if (savingPublishChoice) return
    if (summary.pendingTaskId || summary.resultCount > 0) {
      showInfo('当前项目已有发布任务或发布结果，请在电脑端管理。')
      return
    }
    const nextSkipPublish = !summary.skipPublish
    if (nextSkipPublish && !assetAvailable) {
      showError('请先准备好最终成片，再选择稍后发布。')
      return
    }

    setSavingPublishChoice(true)
    try {
      const updated = await updateProjectStep(project.project_name, {
        step_key: 'step8_publish',
        updates: buildMobileDeferredPublishUpdates(project, nextSkipPublish),
      })
      onProjectUpdated(updated)
      if (nextSkipPublish) {
        showSuccess('已保留成片，项目制作完成，可稍后在电脑端发布。')
      } else {
        showSuccess('已恢复发布步骤。')
      }
    } catch (error) {
      showError(error instanceof Error ? error.message : '保存发布选择失败，请重试。')
    } finally {
      setSavingPublishChoice(false)
    }
  }

  return (
      <div className="relative mx-auto min-h-[calc(100dvh-65px)] w-full max-w-[430px] bg-slate-50 pb-[146px] text-slate-950">
        <header className="relative flex h-12 items-center justify-between border-b border-slate-100 bg-white px-2">
          <button type="button" onClick={handleExit} className="flex h-11 w-11 translate-y-[6px] items-center justify-center text-slate-700" aria-label="返回全部步骤">
            <ChevronLeft size={24} strokeWidth={2.15} aria-hidden="true" />
          </button>
          <h2 className="absolute inset-x-14 text-center text-[17px] font-semibold tracking-tight">新建口播</h2>
          <button type="button" onClick={() => setMoreMenuOpen(true)} className="flex h-11 w-11 translate-y-[6px] items-center justify-center text-slate-700" aria-label="更多操作">
            <MoreHorizontal size={22} aria-hidden="true" />
          </button>
        </header>
        <MobileCreationMoreMenu
          open={moreMenuOpen}
          onClose={() => setMoreMenuOpen(false)}
          onShowAllSteps={handleExit}
          onOpenTasks={() => navigate('/tasks')}
        />

        <PublishPrototypeProgress onExit={handleExit} />

        <main className="px-4 pt-[11px]">
          <h1 className="text-[17.5px] font-[550] leading-7 tracking-tight">检查成片并发布</h1>

          <div className={`mt-0.5 flex h-[48px] items-center rounded-lg border px-3 ${
            summary.skipPublish
              ? 'border-violet-200 bg-violet-50'
              : 'border-slate-200 bg-white'
          }`}>
            <div className="min-w-0 flex-1">
              <p className="text-[12px] font-[550] leading-4 text-slate-900">跳过视频发布</p>
              <p className="mt-0.5 truncate text-[10.25px] font-normal leading-4 text-slate-500">
                开启后将保留成片，稍后再发布
              </p>
            </div>
            <span className={`mr-2 text-[11px] font-medium ${
              summary.skipPublish ? 'text-violet-700' : 'text-slate-500'
            }`}>
              {summary.skipPublish ? '已跳过' : '未跳过'}
            </span>
            <button
              type="button"
              role="switch"
              aria-checked={summary.skipPublish}
              aria-label={`跳过视频发布，${summary.skipPublish ? '已跳过' : '未跳过'}`}
              aria-busy={savingPublishChoice}
              onClick={() => void toggleDeferredPublish()}
              className="-my-2 -mr-1 flex h-11 w-11 shrink-0 items-center justify-end disabled:opacity-60"
              disabled={savingPublishChoice}
            >
              {savingPublishChoice ? (
                <Loader2 size={18} className="animate-spin text-violet-600" aria-hidden="true" />
              ) : (
                <span className={`relative h-[22px] w-9 rounded-full ${
                  summary.skipPublish ? 'bg-violet-600' : 'bg-slate-300'
                }`}>
                  <span className={`absolute top-[3px] h-4 w-4 rounded-full bg-white shadow ${
                    summary.skipPublish ? 'right-[3px]' : 'left-[3px]'
                  }`} />
                </span>
              )}
            </button>
          </div>

          <MobileVideoPreview
            videoUrl={assetAvailable ? videoUrl : ''}
            mediaKey={`${project.project_name}:step8:${summary.asset.generatedAt || videoUrl}`}
            posterUrl={coverUrl || undefined}
            fallbackLabel="还没有最终成片，请先完成口播视频生成"
            statusLabel={assetAvailable ? '成片已就绪' : undefined}
            statusClassName="bg-emerald-500 text-white"
            assetName={summary.asset.label || '最终成片'}
            mediaLabel="最终成片"
            fullscreenTitle="最终成片预览"
            canPlay={assetAvailable}
            onFailed={() => showError('成片预览暂时不可用，可重试或返回上一环节检查')}
            onPlayRejected={() => showError('浏览器阻止了自动播放，请再次点播放按钮')}
          />

          <div className="mt-2 overflow-hidden rounded-lg border border-slate-200 bg-white">
            <button
              type="button"
              onClick={() => showInfo('手机端用于核对发布文案，修改请在电脑端完成。')}
              className="flex h-[47px] w-full items-center border-b border-slate-100 px-3 text-left"
            >
              <PublishFieldIcon label="T" />
              <span className="ml-3 min-w-0 flex-1">
                <span className="block text-[11.25px] font-[550] leading-[14px] text-slate-900">发布标题</span>
                <span className={`mt-px block truncate text-[9.5px] font-normal leading-[12px] ${
                  summary.title ? 'text-slate-700' : 'text-slate-400'
                }`}>
                  {publishTitle || '尚未设置发布标题'}
                </span>
              </span>
              <ChevronRight size={14} className="ml-2 shrink-0 text-slate-400" aria-hidden="true" />
            </button>
            <button
              type="button"
              onClick={() => showInfo('手机端用于核对推荐话题，修改请在电脑端完成。')}
              className="flex h-[53px] w-full items-center border-b border-slate-100 px-3 text-left"
            >
              <PublishFieldIcon label="#" />
              <span className="ml-3 min-w-0 flex-1">
                <span className="block text-[11.25px] font-[550] leading-[14px] text-slate-900">推荐话题</span>
                {summary.tags.length ? (
                  <span className="mt-1 flex min-w-0 gap-1.5 overflow-hidden">
                    {summary.tags.slice(0, 4).map((tag) => (
                      <span key={tag} className="shrink-0 rounded-md border border-violet-200 bg-violet-50 px-2 py-0.5 text-[9px] font-[550] text-violet-700">
                        #{tag.replace(/^#/, '')}
                      </span>
                    ))}
                  </span>
                ) : (
                  <span className="mt-px block text-[9.5px] font-normal leading-[12px] text-slate-400">暂无推荐话题</span>
                )}
              </span>
              <ChevronRight size={14} className="ml-2 shrink-0 text-slate-400" aria-hidden="true" />
            </button>
            <div className="flex h-[46px] items-center px-3" aria-label={`AI 内容声明${declarationEnabled ? '已开启' : '未开启'}`}>
              <PublishFieldIcon label="AI" />
              <span className="ml-3 min-w-0 flex-1">
                <span className="block text-[11.25px] font-[550] leading-[14px] text-slate-900">AI 内容声明</span>
                <span className="mt-px block text-[9.5px] font-normal leading-[12px] text-slate-400">
                  {declarationEnabled ? '标注为 AI 合成内容' : '尚未标注为 AI 合成内容'}
                </span>
              </span>
              <button
                type="button"
                role="switch"
                aria-checked={declarationEnabled}
                aria-label={`AI 内容声明${declarationEnabled ? '已开启' : '未开启'}，点按查看手机端限制`}
                onClick={() => showInfo('AI 内容声明随发布草稿保存，修改请在电脑端完成。')}
                className="-my-2 -mr-1 flex h-11 w-11 shrink-0 items-center justify-end"
              >
                <span className={`relative h-[22px] w-9 rounded-full ${declarationEnabled ? 'bg-violet-600' : 'bg-slate-300'}`} aria-hidden="true">
                  <span className={`absolute top-[3px] h-4 w-4 rounded-full bg-white shadow ${declarationEnabled ? 'right-[3px]' : 'left-[3px]'}`} />
                </span>
              </button>
            </div>
          </div>

          <section className="mt-2 flex h-[46px] items-center gap-2.5 overflow-hidden rounded-lg border border-amber-200 bg-amber-50 px-3 py-1">
            <Laptop size={17} className="mt-0.5 shrink-0 text-amber-700" aria-hidden="true" />
            <div className="min-w-0 flex-1">
              <p className="text-[11px] font-[550] leading-[14px] text-amber-950">手机网页版暂不支持自动发布</p>
              <p className="mt-px truncate text-[9.25px] font-normal leading-[12px] text-amber-700">可下载成片后发布，或在桌面版选择账号自动发布</p>
            </div>
            <Link to="/download" className="relative flex h-9 shrink-0 items-center text-[9.5px] font-[550] text-amber-900 after:absolute after:inset-x-0 after:top-1/2 after:h-11 after:-translate-y-1/2 after:content-['']">
              在桌面端发布
              <ChevronRight size={13} />
            </Link>
          </section>

          <div className={`mt-1.5 flex h-[30px] items-center rounded-lg px-3 ${
            assetAvailable
              ? 'bg-emerald-50 text-emerald-800'
              : 'bg-amber-50 text-amber-800'
          }`}>
            {assetAvailable
              ? <CheckCircle2 size={15} aria-hidden="true" />
              : <AlertCircle size={15} aria-hidden="true" />}
            <span className="ml-2 truncate text-[11px] font-medium">
              {assetAvailable ? '成片已保存到作品' : '还没有可交付的最终成片'}
            </span>
          </div>
        </main>

        <div className="fixed inset-x-0 bottom-[65px] z-30 mx-auto max-w-[430px] border-t border-slate-200 bg-white px-4 py-1">
          <div className="grid grid-cols-2 gap-3">
            <button
              type="button"
              onClick={() => void copyPublishText()}
              disabled={!publishCopyAvailable}
              className="flex h-11 items-center justify-center gap-1.5 rounded-lg border border-violet-200 bg-white text-[14px] font-semibold text-violet-700 disabled:border-slate-200 disabled:text-slate-300"
            >
              <Copy size={16} aria-hidden="true" />
              复制发布文案
            </button>
            {summary.asset.available && videoUrl ? (
              <a
                href={videoUrl}
                download={`${project.project_name}.mp4`}
                className="flex h-11 items-center justify-center gap-1.5 rounded-lg bg-violet-600 text-[14px] font-semibold text-white"
              >
                <Download size={16} aria-hidden="true" />
                下载成片
              </a>
            ) : (
              <button type="button" disabled className="h-11 rounded-lg bg-violet-300 text-[14px] font-semibold text-white">下载成片</button>
            )}
          </div>
        </div>
      </div>
  )
}

function PublishPrototypeProgress({ onExit }: { onExit: () => void }) {
  return (
    <section className="mx-4 h-[64px] rounded-b-lg border-x border-b border-slate-200 bg-white px-3 pt-2.5">
      <div className="grid grid-cols-[1fr_auto_1fr] items-center text-[11px] font-medium">
        <span className="text-slate-500">第 8/8 步</span>
        <span className="text-[14px] font-semibold text-slate-900">视频发布</span>
        <span className="justify-self-end text-emerald-600">最后一步</span>
      </div>
      <div className="mt-2.5 flex items-center gap-3">
        <div className="h-1 flex-1 overflow-hidden rounded-full bg-slate-100"><div className="h-full w-full rounded-full bg-violet-600" /></div>
        <button
          type="button"
          onClick={onExit}
          className="relative flex items-center text-[12px] font-semibold text-violet-700 after:absolute after:inset-x-0 after:top-1/2 after:h-11 after:-translate-y-1/2 after:content-['']"
        >
          全部步骤
          <ChevronRight size={13} />
        </button>
      </div>
    </section>
  )
}

function PublishFieldIcon({ label }: { label: 'T' | '#' | 'AI' }) {
  return (
    <span className="flex h-7 w-7 shrink-0 items-center justify-center rounded-md bg-violet-100 text-[12px] font-semibold text-violet-700">
      <span className="flex h-[18px] min-w-[18px] items-center justify-center rounded-[3px] bg-violet-600 px-0.5 text-[10px] leading-none text-white">
        {label}
      </span>
    </span>
  )
}
