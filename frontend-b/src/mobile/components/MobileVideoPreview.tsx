import {
  type ReactNode,
  forwardRef,
  useCallback,
  useEffect,
  useId,
  useImperativeHandle,
  useLayoutEffect,
  useRef,
  useState,
} from 'react'
import {
  AlertCircle,
  Maximize2,
  Play,
  Video,
  X,
} from 'lucide-react'

import ModalPortal from '../../features/feedback/ModalPortal'
import {
  formatMediaClock,
  mediaProgressPercent,
  mediaTimeFromPointer,
} from '../pages/mobileCreationMediaPresentation'

export type MobileVideoPreviewProps = {
  videoUrl: string
  mediaKey?: string
  posterUrl?: string
  fallbackLabel: string
  statusLabel?: string
  statusClassName?: string
  canPlay?: boolean
  failed?: boolean
  assetName?: string
  mediaLabel?: string
  fullscreenTitle?: string
  fullscreenDescription?: string
  muted?: boolean
  autoPlay?: boolean
  stageOverlay?: ReactNode
  durationHint?: number
  onDurationResolved?: (duration: number) => void
  onPlayingChange?: (playing: boolean) => void
  onPlayRejected?: (error: unknown) => void
  onFailed?: () => void
  onRetry?: () => void
}

export type MobileVideoPreviewHandle = {
  pause: () => void
  play: () => Promise<boolean>
}

type MobileVideoFullscreenDialogSurfaceProps = {
  videoUrl: string
  posterUrl?: string
  assetName?: string
  mediaLabel?: string
  title?: string
  description?: string
  muted?: boolean
  initialTime: number
  shouldAutoPlay: boolean
  onClose: (currentTime: number, shouldResumePlayback: boolean) => void
  onTimeUpdate: (currentTime: number) => void
  onDurationResolved?: (duration: number) => void
  onPlayingChange?: (playing: boolean) => void
  onFailed: () => void
}

function safeDuration(value: number | undefined) {
  return Number.isFinite(value) && Number(value) > 0 ? Number(value) : 0
}

export function getMobileVideoPlaybackPresentation(
  canPlay: boolean,
  failed: boolean,
  playing: boolean,
  mediaLabel = '视频',
) {
  const enabled = canPlay && !failed
  return {
    enabled,
    action: playing ? 'pause' : 'play',
    label: playing ? `暂停${mediaLabel}` : `播放${mediaLabel}`,
    showCenterGlyph: enabled && !playing,
  } as const
}

export const getMobileAvatarPlaybackPresentation = getMobileVideoPlaybackPresentation

function focusableElements(root: HTMLElement) {
  return Array.from(root.querySelectorAll<HTMLElement>(
    'button:not([disabled]), video[controls], [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])',
  )).filter((element) => !element.hasAttribute('hidden'))
}

export function MobileVideoFullscreenDialogSurface({
  videoUrl,
  posterUrl,
  assetName,
  mediaLabel = '视频',
  title = '视频预览',
  description = '完整画面 · 不裁切',
  muted = false,
  initialTime,
  shouldAutoPlay,
  onClose,
  onTimeUpdate,
  onDurationResolved,
  onPlayingChange,
  onFailed,
}: MobileVideoFullscreenDialogSurfaceProps) {
  const titleId = useId()
  const dialogRef = useRef<HTMLDivElement | null>(null)
  const closeButtonRef = useRef<HTMLButtonElement | null>(null)
  const videoRef = useRef<HTMLVideoElement | null>(null)
  const latestTimeRef = useRef(initialTime)
  const onCloseRef = useRef(onClose)
  const onTimeUpdateRef = useRef(onTimeUpdate)
  const onDurationResolvedRef = useRef(onDurationResolved)
  const onPlayingChangeRef = useRef(onPlayingChange)
  const onFailedRef = useRef(onFailed)
  const historyMarkerRef = useRef(`video-preview-${Math.random().toString(36).slice(2)}`)
  const historyCleanupTimerRef = useRef<number | null>(null)

  onCloseRef.current = onClose
  onTimeUpdateRef.current = onTimeUpdate
  onDurationResolvedRef.current = onDurationResolved
  onPlayingChangeRef.current = onPlayingChange
  onFailedRef.current = onFailed

  const requestClose = useCallback(() => {
    const video = videoRef.current
    const currentTime = video && Number.isFinite(video.currentTime)
      ? video.currentTime
      : latestTimeRef.current
    const shouldResumePlayback = Boolean(video && !video.paused && !video.ended)
    video?.pause()
    onCloseRef.current(currentTime, shouldResumePlayback)
  }, [])

  useEffect(() => {
    const previousFocus = document.activeElement instanceof HTMLElement
      ? document.activeElement
      : null
    const previousOverflow = document.body.style.overflow
    const dialog = dialogRef.current
    const inertTargets = dialog
      ? Array.from(document.body.children).filter(
        (element): element is HTMLElement => (
          element instanceof HTMLElement
          && element !== dialog
          && !element.contains(dialog)
        ),
      )
      : []
    const previousInert = inertTargets.map((element) => [element, element.inert] as const)

    document.body.style.overflow = 'hidden'
    inertTargets.forEach((element) => {
      element.inert = true
    })
    closeButtonRef.current?.focus()

    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.preventDefault()
        requestClose()
        return
      }
      if (event.key !== 'Tab' || !dialogRef.current) return
      const focusable = focusableElements(dialogRef.current)
      if (!focusable.length) {
        event.preventDefault()
        dialogRef.current.focus()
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
      window.removeEventListener('keydown', handleKeyDown)
      document.body.style.overflow = previousOverflow
      previousInert.forEach(([element, inert]) => {
        element.inert = inert
      })
      window.requestAnimationFrame(() => {
        if (previousFocus?.isConnected) previousFocus.focus()
      })
    }
  }, [requestClose])

  useEffect(() => {
    if (historyCleanupTimerRef.current != null) {
      window.clearTimeout(historyCleanupTimerRef.current)
      historyCleanupTimerRef.current = null
    }
    const marker = historyMarkerRef.current
    const markerKey = '__kbMobileVideoPreview'
    if (window.history.state?.[markerKey] !== marker) {
      window.history.pushState(
        { ...(window.history.state ?? {}), [markerKey]: marker },
        '',
        window.location.href,
      )
    }
    const handlePopState = () => requestClose()
    window.addEventListener('popstate', handlePopState)

    return () => {
      window.removeEventListener('popstate', handlePopState)
      historyCleanupTimerRef.current = window.setTimeout(() => {
        historyCleanupTimerRef.current = null
        if (window.history.state?.[markerKey] === marker) {
          window.history.back()
        }
      }, 0)
    }
  }, [requestClose])

  useEffect(() => {
    if (!shouldAutoPlay) return
    void videoRef.current?.play().catch(() => undefined)
  }, [shouldAutoPlay])

  return (
    <div
      ref={dialogRef}
      role="dialog"
      aria-modal="true"
      aria-labelledby={titleId}
      tabIndex={-1}
      className="fixed inset-0 z-[160] flex h-[100dvh] min-h-0 flex-col overscroll-none bg-black text-white outline-none"
    >
      <header className="flex min-h-[calc(56px+env(safe-area-inset-top))] shrink-0 items-end justify-between border-b border-white/10 px-3 pb-1 pt-[env(safe-area-inset-top)]">
        <span className="h-11 w-11" aria-hidden="true" />
        <h2 id={titleId} className="flex h-11 min-w-0 items-center truncate px-3 text-[17px] font-semibold">
          {title}
        </h2>
        <button
          ref={closeButtonRef}
          type="button"
          data-mobile-media-action="close-fullscreen"
          aria-label="退出全屏预览"
          onClick={requestClose}
          className="flex h-11 w-11 shrink-0 items-center justify-center rounded-full text-white active:bg-white/10"
        >
          <X size={23} aria-hidden="true" />
        </button>
      </header>

      <div className="flex min-h-0 flex-1 items-center justify-center overflow-hidden bg-black">
        <video
          ref={videoRef}
          data-mobile-media-foreground="true"
          src={videoUrl}
          poster={posterUrl || undefined}
          controls
          muted={muted}
          playsInline
          preload="metadata"
          aria-label={`全屏${mediaLabel}`}
          className="h-full w-full object-contain"
          onPlay={() => onPlayingChangeRef.current?.(true)}
          onPause={() => onPlayingChangeRef.current?.(false)}
          onLoadedMetadata={(event) => {
            const duration = safeDuration(event.currentTarget.duration)
            if (duration > 0) {
              const nextTime = Math.min(duration, Math.max(0, initialTime))
              event.currentTarget.currentTime = nextTime
              latestTimeRef.current = nextTime
              onDurationResolvedRef.current?.(duration)
            }
          }}
          onTimeUpdate={(event) => {
            const currentTime = Number.isFinite(event.currentTarget.currentTime)
              ? event.currentTarget.currentTime
              : 0
            latestTimeRef.current = currentTime
            onTimeUpdateRef.current(currentTime)
          }}
          onEnded={(event) => {
            const currentTime = Number.isFinite(event.currentTarget.duration)
              ? event.currentTarget.duration
              : latestTimeRef.current
            latestTimeRef.current = currentTime
            onTimeUpdateRef.current(currentTime)
            onPlayingChangeRef.current?.(false)
          }}
          onError={() => {
            onPlayingChangeRef.current?.(false)
            onFailedRef.current()
            requestClose()
          }}
        />
      </div>

      <footer className="shrink-0 border-t border-white/10 px-4 pb-[max(0.75rem,env(safe-area-inset-bottom))] pt-3">
        <div className="flex min-w-0 items-center justify-between gap-4 text-[12px]">
          <span className="truncate font-semibold text-white">{assetName || mediaLabel}</span>
          <span className="shrink-0 text-slate-400">{description}</span>
        </div>
      </footer>
    </div>
  )
}

export const MobileAvatarFullscreenDialogSurface = MobileVideoFullscreenDialogSurface

function MobileVideoFullscreenPreview(
  props: MobileVideoFullscreenDialogSurfaceProps,
) {
  return (
    <ModalPortal>
      <MobileVideoFullscreenDialogSurface {...props} />
    </ModalPortal>
  )
}

export const MobileVideoPreview = forwardRef<MobileVideoPreviewHandle, MobileVideoPreviewProps>(function MobileVideoPreview({
  videoUrl,
  mediaKey,
  posterUrl,
  fallbackLabel,
  statusLabel,
  statusClassName = 'bg-slate-800/85 text-white',
  canPlay,
  failed = false,
  assetName,
  mediaLabel = '视频',
  fullscreenTitle = '视频预览',
  fullscreenDescription = '完整画面 · 不裁切',
  muted = false,
  autoPlay = false,
  stageOverlay,
  durationHint,
  onDurationResolved,
  onPlayingChange,
  onPlayRejected,
  onFailed,
  onRetry,
}: MobileVideoPreviewProps, forwardedRef) {
  const videoRef = useRef<HTMLVideoElement | null>(null)
  const [playing, setPlaying] = useState(false)
  const [currentTime, setCurrentTime] = useState(0)
  const [duration, setDuration] = useState(() => safeDuration(durationHint))
  const [fullscreenOpen, setFullscreenOpen] = useState(false)
  const [fullscreenShouldPlay, setFullscreenShouldPlay] = useState(false)
  const [loadFailed, setLoadFailed] = useState(false)
  const [reloadVersion, setReloadVersion] = useState(0)
  const draggingPointerRef = useRef<number | null>(null)
  const retryButtonRef = useRef<HTMLButtonElement | null>(null)
  const onPlayingChangeRef = useRef(onPlayingChange)
  const onPlayRejectedRef = useRef(onPlayRejected)

  onPlayingChangeRef.current = onPlayingChange
  onPlayRejectedRef.current = onPlayRejected

  const resolvedMediaKey = mediaKey || videoUrl
  const resolvedMediaKeyRef = useRef(resolvedMediaKey)
  resolvedMediaKeyRef.current = resolvedMediaKey

  useLayoutEffect(() => {
    videoRef.current?.pause()
    setPlaying(false)
    setCurrentTime(0)
    setDuration(safeDuration(durationHint))
    setFullscreenOpen(false)
    setFullscreenShouldPlay(false)
    setLoadFailed(false)
    setReloadVersion(0)
  }, [resolvedMediaKey]) // reset before cached media can emit metadata

  useEffect(() => {
    const hintedDuration = safeDuration(durationHint)
    if (hintedDuration > 0) {
      setDuration((current) => current || hintedDuration)
    }
  }, [durationHint])

  const effectiveFailed = failed || loadFailed
  const playbackEnabled = (canPlay ?? Boolean(videoUrl)) && Boolean(videoUrl)

  useEffect(() => {
    if (playbackEnabled) return
    videoRef.current?.pause()
    setPlaying(false)
  }, [playbackEnabled])

  useEffect(() => {
    onPlayingChangeRef.current?.(playing)
  }, [playing])

  useEffect(() => {
    if (!autoPlay || !playbackEnabled || effectiveFailed) return
    const frame = window.requestAnimationFrame(() => {
      void videoRef.current?.play().catch((error) => {
        setPlaying(false)
        onPlayRejectedRef.current?.(error)
      })
    })
    return () => window.cancelAnimationFrame(frame)
  }, [
    autoPlay,
    effectiveFailed,
    playbackEnabled,
    reloadVersion,
    resolvedMediaKey,
  ])

  useEffect(() => {
    if (!effectiveFailed) return
    window.requestAnimationFrame(() => retryButtonRef.current?.focus())
  }, [effectiveFailed])

  const effectiveDuration = duration || safeDuration(durationHint)
  const progress = mediaProgressPercent(currentTime, effectiveDuration)
  const playbackPresentation = getMobileVideoPlaybackPresentation(
    playbackEnabled,
    effectiveFailed,
    playing,
    mediaLabel,
  )

  const resolveDuration = useCallback((nextDuration: number) => {
    const normalized = safeDuration(nextDuration)
    if (!normalized) return
    setDuration(normalized)
    onDurationResolved?.(normalized)
  }, [onDurationResolved])

  useEffect(() => {
    const video = videoRef.current
    if (!video) return
    const syncDuration = () => resolveDuration(video.duration)
    video.addEventListener('loadedmetadata', syncDuration)
    video.addEventListener('durationchange', syncDuration)
    const frame = window.requestAnimationFrame(syncDuration)
    return () => {
      window.cancelAnimationFrame(frame)
      video.removeEventListener('loadedmetadata', syncDuration)
      video.removeEventListener('durationchange', syncDuration)
    }
  }, [reloadVersion, resolvedMediaKey, resolveDuration])

  const pausePlayback = useCallback(() => {
    videoRef.current?.pause()
    setPlaying(false)
  }, [])

  const playPlayback = useCallback(async () => {
    const video = videoRef.current
    if (!video || !playbackEnabled || effectiveFailed) return false
    if (!video.paused) return true
    if (video.ended || (video.duration > 0 && video.currentTime >= video.duration)) {
      video.currentTime = 0
    }
    try {
      await video.play()
      return true
    } catch (error) {
      setPlaying(false)
      onPlayRejectedRef.current?.(error)
      return false
    }
  }, [effectiveFailed, playbackEnabled])

  const togglePlayback = async () => {
    if (!videoRef.current?.paused) {
      pausePlayback()
      return
    }
    await playPlayback()
  }

  useImperativeHandle(forwardedRef, () => ({
    pause: pausePlayback,
    play: playPlayback,
  }), [pausePlayback, playPlayback])

  const seekVideo = (nextTime: number) => {
    const video = videoRef.current
    if (!video || effectiveDuration <= 0) return
    const bounded = Math.min(effectiveDuration, Math.max(0, nextTime))
    video.currentTime = bounded
    setCurrentTime(bounded)
  }

  const seekFromPointer = (clientX: number, target: HTMLElement) => {
    const rect = target.getBoundingClientRect()
    seekVideo(mediaTimeFromPointer(clientX, rect.left, rect.width, effectiveDuration))
  }

  const openFullscreenPreview = () => {
    const video = videoRef.current
    const shouldContinuePlaying = Boolean(video && !video.paused && !video.ended)
    if (video && Number.isFinite(video.currentTime)) {
      setCurrentTime(video.currentTime)
      video.pause()
    }
    setPlaying(false)
    setFullscreenShouldPlay(shouldContinuePlaying)
    setFullscreenOpen(true)
  }

  const handleMediaFailed = () => {
    setPlaying(false)
    setLoadFailed(true)
    onFailed?.()
  }

  const retryMedia = () => {
    setLoadFailed(false)
    setReloadVersion((value) => value + 1)
    onRetry?.()
  }

  const closeFullscreenPreview = (nextTime: number, shouldResumePlayback: boolean) => {
    const bounded = effectiveDuration > 0
      ? Math.min(effectiveDuration, Math.max(0, nextTime))
      : Math.max(0, nextTime)
    if (videoRef.current && Number.isFinite(bounded)) {
      videoRef.current.currentTime = bounded
    }
    setCurrentTime(bounded)
    setPlaying(false)
    setFullscreenOpen(false)
    setFullscreenShouldPlay(false)
    if (shouldResumePlayback) {
      const video = videoRef.current
      const mediaKeyAtClose = resolvedMediaKey
      window.requestAnimationFrame(() => {
        if (
          !video
          || videoRef.current !== video
          || resolvedMediaKeyRef.current !== mediaKeyAtClose
        ) return
        void video.play().catch(() => setPlaying(false))
      })
    }
  }

  return (
    <>
      <div data-mobile-video-preview="true">
        <section
          data-mobile-media-stage="true"
          className="relative mt-2 h-[clamp(340px,48dvh,420px)] overflow-hidden rounded-xl bg-slate-950 shadow-sm"
        >
          {posterUrl ? (
            <>
              <img
                src={posterUrl}
                alt=""
                aria-hidden="true"
                className="pointer-events-none absolute inset-0 h-full w-full scale-110 object-cover opacity-35 blur-2xl"
              />
              <span className="pointer-events-none absolute inset-0 bg-slate-950/55" aria-hidden="true" />
            </>
          ) : null}

          {videoUrl ? (
            <video
              key={`${resolvedMediaKey}:${reloadVersion}`}
              ref={videoRef}
              data-mobile-media-foreground="true"
              src={videoUrl}
              poster={posterUrl || undefined}
              muted={muted}
              className="relative z-10 h-full w-full object-contain"
              playsInline
              preload="metadata"
              aria-label={`${mediaLabel}预览`}
              onPlay={() => setPlaying(true)}
              onPause={() => setPlaying(false)}
              onEnded={(event) => {
                setPlaying(false)
                setCurrentTime(event.currentTarget.duration || effectiveDuration)
              }}
              onTimeUpdate={(event) => setCurrentTime(event.currentTarget.currentTime)}
              onLoadedMetadata={(event) => resolveDuration(event.currentTarget.duration)}
              onDurationChange={(event) => resolveDuration(event.currentTarget.duration)}
              onError={handleMediaFailed}
            />
          ) : posterUrl ? (
            <img
              data-mobile-media-foreground="true"
              src={posterUrl}
              alt={`${mediaLabel}预览`}
              className="relative z-10 h-full w-full object-contain"
            />
          ) : (
            <div className="relative z-10 flex h-full w-full items-center justify-center text-slate-500">
              <Video size={36} aria-hidden="true" />
            </div>
          )}

          {statusLabel ? (
            <span className={`pointer-events-none absolute right-2 top-2 z-30 rounded-full px-2 py-1 text-[10px] font-semibold ${statusClassName}`}>
              {statusLabel}
            </span>
          ) : null}

          {playbackPresentation.enabled ? (
            <button
              type="button"
              data-mobile-media-action={playbackPresentation.action}
              onClick={() => void togglePlayback()}
              className="group absolute inset-0 z-20 flex items-center justify-center bg-transparent text-violet-700 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-violet-400/80"
              aria-label={playbackPresentation.label}
            >
              {playbackPresentation.showCenterGlyph ? (
                <span className="flex h-12 w-12 items-center justify-center rounded-full bg-white/95 shadow-lg transition-transform group-active:scale-95">
                  <Play size={20} fill="currentColor" aria-hidden="true" />
                </span>
              ) : null}
            </button>
          ) : null}

          {stageOverlay ? (
            <div className="pointer-events-none absolute inset-0 z-[25]">
              {stageOverlay}
            </div>
          ) : null}

          {effectiveFailed ? (
            <div className="absolute inset-0 z-40 flex flex-col items-center justify-center bg-slate-950/80 text-white">
              <AlertCircle size={25} className="text-amber-300" aria-hidden="true" />
              <p className="mt-2 text-[12px] font-semibold">视频暂时无法加载</p>
              <button
                ref={retryButtonRef}
                type="button"
                data-mobile-media-action="retry"
                onClick={retryMedia}
                className="mt-2 h-11 rounded-lg border border-white/25 px-4 text-[12px] font-semibold active:bg-white/10"
              >
                重新加载
              </button>
            </div>
          ) : null}
        </section>

        <div
          data-mobile-media-controls="true"
          className="mt-2 flex min-h-14 items-center gap-2 rounded-lg border border-slate-200 bg-white px-3 py-1.5"
        >
          {videoUrl ? (
            <>
              <div className="min-w-0 flex-1">
                <div className="flex items-center justify-between gap-3 text-[11px] font-semibold">
                  <span className="truncate text-slate-700">{assetName || mediaLabel}</span>
                  <span className="shrink-0 tabular-nums text-slate-500">
                    {formatMediaClock(currentTime)} / {formatMediaClock(effectiveDuration)}
                  </span>
                </div>
                {effectiveDuration > 0 ? (
                  <div
                    role="slider"
                    tabIndex={0}
                    aria-label={`${mediaLabel}播放进度`}
                    aria-valuemin={0}
                    aria-valuemax={Math.round(effectiveDuration)}
                    aria-valuenow={Math.round(currentTime)}
                    aria-valuetext={`${formatMediaClock(currentTime)} / ${formatMediaClock(effectiveDuration)}`}
                    onPointerDown={(event) => {
                      draggingPointerRef.current = event.pointerId
                      event.currentTarget.setPointerCapture(event.pointerId)
                      seekFromPointer(event.clientX, event.currentTarget)
                    }}
                    onPointerMove={(event) => {
                      if (draggingPointerRef.current !== event.pointerId) return
                      seekFromPointer(event.clientX, event.currentTarget)
                    }}
                    onPointerUp={(event) => {
                      if (draggingPointerRef.current !== event.pointerId) return
                      seekFromPointer(event.clientX, event.currentTarget)
                      draggingPointerRef.current = null
                      if (event.currentTarget.hasPointerCapture(event.pointerId)) {
                        event.currentTarget.releasePointerCapture(event.pointerId)
                      }
                    }}
                    onPointerCancel={(event) => {
                      if (draggingPointerRef.current === event.pointerId) {
                        draggingPointerRef.current = null
                      }
                      if (event.currentTarget.hasPointerCapture(event.pointerId)) {
                        event.currentTarget.releasePointerCapture(event.pointerId)
                      }
                    }}
                    onKeyDown={(event) => {
                      if (event.key === 'ArrowRight' || event.key === 'ArrowLeft') {
                        event.preventDefault()
                        seekVideo(currentTime + (event.key === 'ArrowRight' ? 5 : -5))
                      } else if (event.key === 'Home' || event.key === 'End') {
                        event.preventDefault()
                        seekVideo(event.key === 'Home' ? 0 : effectiveDuration)
                      }
                    }}
                    className="group relative -my-1 flex h-11 touch-none cursor-pointer items-center focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-violet-500/30"
                  >
                    <span className="block h-1.5 w-full overflow-hidden rounded-full bg-slate-200">
                      <span
                        className="block h-full rounded-full bg-violet-500"
                        style={{ width: `${progress}%` }}
                      />
                    </span>
                  </div>
                ) : null}
              </div>
              {playbackEnabled && !effectiveFailed ? (
                <button
                  type="button"
                  data-mobile-media-action="fullscreen"
                  aria-label={`全屏预览${mediaLabel}`}
                  onClick={openFullscreenPreview}
                  className="flex h-11 min-w-[72px] shrink-0 items-center justify-center gap-1.5 rounded-lg bg-slate-100 px-3 text-[12px] font-semibold text-slate-700 active:bg-slate-200"
                >
                  <Maximize2 size={16} aria-hidden="true" />
                  全屏
                </button>
              ) : null}
            </>
          ) : (
            <span className="text-[12px] font-semibold text-slate-500">{fallbackLabel}</span>
          )}
        </div>
      </div>

      {fullscreenOpen && videoUrl ? (
        <MobileVideoFullscreenPreview
          videoUrl={videoUrl}
          posterUrl={posterUrl}
          assetName={assetName}
          mediaLabel={mediaLabel}
          title={fullscreenTitle}
          description={fullscreenDescription}
          muted={muted}
          initialTime={currentTime}
          shouldAutoPlay={fullscreenShouldPlay}
          onClose={closeFullscreenPreview}
          onTimeUpdate={setCurrentTime}
          onDurationResolved={resolveDuration}
          onPlayingChange={(nextPlaying) => onPlayingChangeRef.current?.(nextPlaying)}
          onFailed={handleMediaFailed}
        />
      ) : null}
    </>
  )
})

export default MobileVideoPreview
