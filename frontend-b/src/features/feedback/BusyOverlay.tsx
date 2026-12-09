import { useEffect, useId, useRef, type ReactNode } from 'react'
import ModalPortal from './ModalPortal'

type BusyOverlayProps = {
  title?: string
  detail?: string
  message?: string
  nextMessage?: string
  progress?: number | null
  progressVisible?: boolean
  action?: ReactNode
  className?: string
  variant?: 'card' | 'bar'
}

type BusyTaskKind = 'audio' | 'video' | 'generic'

function includesAny(value: string, patterns: string[]) {
  return patterns.some((pattern) => value.includes(pattern))
}

function inferBusyTaskKind(title: string, detail: string, message?: string, nextMessage?: string): BusyTaskKind {
  const joined = [title, detail, message, nextMessage].filter(Boolean).join(' ')
  if (includesAny(joined, ['口播', '数字人', '视频', '口型', '背景替换', '驱动'])) {
    return 'video'
  }
  if (includesAny(joined, ['配音', 'TTS', '音色', '声音', '音频', '语音', '声学', 'speech', 'diffusion', 'BigVGAN'])) {
    return 'audio'
  }
  return 'generic'
}

function simplifyBusyTitle(title: string, detail: string, message: string | undefined, nextMessage: string | undefined, taskKind: BusyTaskKind) {
  const joined = [detail, message, nextMessage].filter(Boolean).join(' ')
  if (
    taskKind === 'audio' &&
    (title === '处理中' || title === '生成中') &&
    includesAny(joined, ['生成配音', '准备生成配音'])
  ) {
    return '正在生成配音'
  }
  if (
    taskKind === 'video' &&
    (title === '处理中' || title === '生成中' || title === '正在生成口播') &&
    includesAny(joined, ['生成口播', '口播', '数字人', '口型'])
  ) {
    return '正在生成口播视频'
  }
  return title
}

function simplifyCurrentMessage(value: string, taskKind: BusyTaskKind) {
  const text = value.trim()
  if (!text) return text

  if (taskKind === 'audio') {
    if (includesAny(text, ['任务已提交', '等待后端开始处理', '准备生成配音'])) return '正在准备配音任务...'
    if (includesAny(text, ['加载音色', '情感参考', '音色参考', '准备声学', '文本处理', '语音特征', '开始模型', '模型推理', '等待推理进度'])) return '正在分析音色与文本...'
    if (includesAny(text, ['声学扩散', '音频解码', '音频生成', '生成音频', 'speech synthesis', 'diffusion']) || /^进度\s*\d+%$/.test(text)) return '正在为您合成高质量音频...'
    if (includesAny(text, ['同步配音', '保存音频', '保存配音'])) return '即将完成，正在为您保存...'
    if (includesAny(text, ['配音结果已保存', '任务已完成'])) return '生成已完成'
  }

  if (taskKind === 'video') {
    if (includesAny(text, ['任务已提交', '等待后端开始处理', '准备生成口播'])) return '正在准备视频生成任务...'
    if (includesAny(text, ['准备项目音频', '准备上传音频'])) return '正在处理声音资料...'
    if (includesAny(text, ['准备数字人素材', '获取驱动视频信息', '驱动视频信息完成'])) return '正在准备视觉素材...'
    if (includesAny(text, ['开始口型', '等待推理', '提取音频特征', '正式推理', '推理结果输出']) || /^进度\s*\d+%$/.test(text)) return '正在为您生成画面...'
    if (includesAny(text, ['背景替换'])) return '正在进行最终视频合成...'
    if (includesAny(text, ['保存口播', '推理完成'])) return '即将完成，正在为您保存...'
    if (includesAny(text, ['任务已完成'])) return '生成已完成'
  }

  return text
}

function simplifyMobileCurrentDetail(value: string) {
  return value
    .replace(/[，,；;]\s*离开(?:本)?页面不会(?:取消任务|中断任务|中断)[。.]?/g, '')
    .trim()
}

export default function BusyOverlay({
  title = '处理中',
  detail = '正在处理，请稍候...',
  message,
  nextMessage,
  progress,
  progressVisible = false,
  action,
  className = 'absolute inset-0 z-20',
  variant = 'card',
}: BusyOverlayProps) {
  const dialogRef = useRef<HTMLDivElement | null>(null)
  const titleId = useId()
  const descriptionId = useId()

  useEffect(() => {
    if (variant !== 'bar') return
    const previousFocus = document.activeElement instanceof HTMLElement
      ? document.activeElement
      : null
    const previousOverflow = document.body.style.overflow
    document.body.style.overflow = 'hidden'
    const frameId = window.requestAnimationFrame(() => dialogRef.current?.focus())
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key !== 'Tab') return
      const dialog = dialogRef.current
      if (!dialog) return
      const focusable = getFocusableElements(dialog)
      if (!focusable.length) {
        event.preventDefault()
        dialog.focus()
        return
      }
      const first = focusable[0]
      const last = focusable[focusable.length - 1]
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault()
        last.focus()
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault()
        first.focus()
      }
    }
    window.addEventListener('keydown', handleKeyDown)
    return () => {
      window.cancelAnimationFrame(frameId)
      window.removeEventListener('keydown', handleKeyDown)
      document.body.style.overflow = previousOverflow
      window.requestAnimationFrame(() => {
        if (previousFocus?.isConnected) previousFocus.focus()
      })
    }
  }, [variant])

  const taskKind = inferBusyTaskKind(title, detail, message, nextMessage)
  const displayTitle = simplifyBusyTitle(title, detail, message, nextMessage, taskKind)
  const displayMessage = message ? simplifyCurrentMessage(message, taskKind) : ''
  const displayDetail = displayMessage ? `当前：${displayMessage}` : detail
  const mobileCurrentDetail = simplifyMobileCurrentDetail(displayMessage || detail)
  const hasVisibleProgress = progressVisible && typeof progress === 'number' && Number.isFinite(progress)
  const progressPercent = hasVisibleProgress
    ? Math.round(Math.min(1, Math.max(0, progress)) * 100)
    : null

  if (variant === 'bar') {
    const content = (
      <div className={`${className} flex items-center justify-center bg-slate-950/65 px-3 backdrop-blur-[1px] max-[1023px]:fixed max-[1023px]:inset-0 max-[1023px]:z-[150] lg:bg-black/40 lg:px-4 lg:backdrop-blur-sm`}>
        <div
          ref={dialogRef}
          role="alertdialog"
          aria-modal="true"
          aria-labelledby={titleId}
          aria-describedby={descriptionId}
          aria-busy="true"
          tabIndex={-1}
          className="mobile-feedback-enter relative top-[30px] w-full max-w-[364px] overflow-hidden rounded-[10px] bg-white px-4 pb-px pt-4 text-slate-900 shadow-[0_18px_50px_rgba(15,23,42,0.22)] outline-none lg:top-0 lg:max-w-md lg:rounded-2xl lg:border lg:border-white/10 lg:px-6 lg:py-5 lg:shadow-[0_24px_80px_rgba(0,0,0,0.35)]"
        >
          <span id={descriptionId} className="sr-only">
            {displayDetail}{nextMessage ? `；下一步：${nextMessage}` : ''}
          </span>
          <div className="flex items-center gap-2.5 lg:gap-3">
            <div className="flex h-5 w-5 shrink-0 animate-spin items-center justify-center rounded-full border-2 border-violet-200 border-t-violet-600 text-violet-600 lg:h-11 lg:w-11 lg:animate-none lg:border lg:border-violet-100 lg:border-t-violet-100 lg:bg-violet-50">
              <i className="fa-solid fa-spinner fa-spin hidden text-[9px] lg:inline lg:text-sm"></i>
            </div>
            <div className="min-w-0 flex-1">
              <div className="flex items-baseline justify-between gap-3">
                <div id={titleId} className="truncate text-[12px] font-bold leading-5 text-slate-900 lg:text-lg lg:font-black lg:leading-snug">{displayTitle}</div>
                {progressPercent !== null ? (
                  <span className="shrink-0 text-[12px] font-bold tabular-nums text-slate-800 lg:text-sm lg:font-black lg:text-violet-600">
                    {progressPercent}%
                  </span>
                ) : null}
              </div>
              <p className="mt-1 hidden text-xs leading-5 text-slate-500 lg:block">{displayDetail}</p>
            </div>
          </div>
          {progressPercent !== null ? (
            <div
              className="mt-3 h-1.5 w-full overflow-hidden rounded-full bg-violet-100 lg:mt-4 lg:h-2"
              role="progressbar"
              aria-label={displayTitle}
              aria-valuemin={0}
              aria-valuemax={100}
              aria-valuenow={progressPercent}
              aria-valuetext={`${progressPercent}%`}
            >
              <div
                className="h-full rounded-full bg-gradient-to-r from-violet-500 to-violet-700 transition-[width] duration-500 ease-out lg:to-purple-600"
                style={{ width: `${progressPercent}%` }}
              />
            </div>
          ) : (
            <div className="mt-3 h-1.5 w-full overflow-hidden rounded-full bg-violet-100 lg:hidden">
              <div className="mobile-session-progress h-full w-2/5 rounded-full bg-gradient-to-r from-violet-500 to-violet-700" />
            </div>
          )}

          <div className="mt-4 space-y-2 text-[11px] leading-[16px] lg:hidden">
            <p className="flex items-start gap-2 text-slate-700">
              <span className="mt-1 h-2 w-2 shrink-0 rounded-full bg-violet-600 ring-4 ring-violet-100" />
              <span><span className="text-slate-500">当前：</span>{mobileCurrentDetail}</span>
            </p>
            {nextMessage ? (
              <p className="flex items-start gap-2 text-slate-700">
                <span className="mt-1 h-2 w-2 shrink-0 rounded-full border border-slate-400 bg-white" />
                <span><span className="text-slate-500">下一步：</span>{nextMessage}</span>
              </p>
            ) : null}
          </div>
          <p className="mt-1.5 text-[11px] font-medium leading-[16px] text-slate-400 lg:hidden">
            任务已在后台运行，离开本页不会中断。
          </p>
          {action ? <div className="mt-1 flex w-full [&>*]:w-full lg:mt-4 lg:justify-end lg:[&>*]:w-auto">{action}</div> : null}
        </div>
      </div>
    )
    return typeof document === 'undefined' ? content : <ModalPortal>{content}</ModalPortal>
  }

  return (
    <div className={`${className} flex items-center justify-center bg-white/72 backdrop-blur-[2px]`}>
      <div className="w-full max-w-xs rounded-2xl border border-purple-100 bg-white px-8 py-6 text-center shadow-[0_18px_40px_rgba(17,24,39,0.12)]">
        <div className="mx-auto flex h-14 w-14 items-center justify-center rounded-full bg-purple-50 text-purple-600">
          <i className="fa-solid fa-spinner fa-spin text-xl"></i>
        </div>
        <div className="mt-4 flex items-baseline justify-center gap-2 text-lg font-black text-gray-900">
          <span>{displayTitle}</span>
          {progressPercent !== null ? (
            <span className="shrink-0 text-base tabular-nums text-purple-600">{progressPercent}%</span>
          ) : null}
        </div>
        <p className="mt-2 text-sm font-medium text-gray-500">{displayDetail}</p>
        {progressPercent !== null ? (
          <div
            className="mt-4 h-2 w-full overflow-hidden rounded-full bg-purple-100"
            role="progressbar"
            aria-label={displayTitle}
            aria-valuemin={0}
            aria-valuemax={100}
            aria-valuenow={progressPercent}
            aria-valuetext={`${progressPercent}%`}
          >
            <div
              className="h-full rounded-full bg-gradient-to-r from-purple-500 to-violet-600 transition-[width] duration-500 ease-out"
              style={{ width: `${progressPercent}%` }}
            />
          </div>
        ) : null}
        {action ? <div className="mt-5 flex justify-center">{action}</div> : null}
      </div>
    </div>
  )
}

function getFocusableElements(container: HTMLElement) {
  return Array.from(
    container.querySelectorAll<HTMLElement>(
      'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])',
    ),
  ).filter((element) => element.getAttribute('aria-hidden') !== 'true' && element.getClientRects().length > 0)
}
