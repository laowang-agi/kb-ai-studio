type VideoFrameMetadataLike = {
  mediaTime?: number
}

export type HyperframesVideoSyncSource = {
  currentTime: number
  paused: boolean
  ended: boolean
  addEventListener: (type: string, listener: EventListener) => void
  removeEventListener: (type: string, listener: EventListener) => void
  requestVideoFrameCallback?: (callback: (now: number, metadata: VideoFrameMetadataLike) => void) => number
  cancelVideoFrameCallback?: (handle: number) => void
}

type FrameScheduler = {
  requestAnimationFrame: (callback: FrameRequestCallback) => number
  cancelAnimationFrame: (handle: number) => void
}

function defaultFrameScheduler(): FrameScheduler {
  return {
    requestAnimationFrame: (callback) => window.requestAnimationFrame(callback),
    cancelAnimationFrame: (handle) => window.cancelAnimationFrame(handle),
  }
}

export function bindHyperframesVideoFrameSync(
  video: HyperframesVideoSyncSource,
  onFrame: (mediaTime: number) => void,
  scheduler: FrameScheduler = defaultFrameScheduler(),
) {
  let disposed = false
  let videoFrameHandle: number | null = null
  let animationFrameHandle: number | null = null

  const emit = (candidate?: number) => {
    const time = Number.isFinite(candidate) ? Number(candidate) : Number(video.currentTime)
    onFrame(Math.max(0, Number.isFinite(time) ? time : 0))
  }

  const cancelScheduledFrame = () => {
    if (videoFrameHandle !== null) {
      video.cancelVideoFrameCallback?.(videoFrameHandle)
      videoFrameHandle = null
    }
    if (animationFrameHandle !== null) {
      scheduler.cancelAnimationFrame(animationFrameHandle)
      animationFrameHandle = null
    }
  }

  const scheduleNextFrame = () => {
    if (disposed || video.paused || video.ended || videoFrameHandle !== null || animationFrameHandle !== null) return
    if (video.requestVideoFrameCallback) {
      videoFrameHandle = video.requestVideoFrameCallback((_now, metadata) => {
        videoFrameHandle = null
        if (disposed || video.paused || video.ended) return
        emit(metadata.mediaTime)
        scheduleNextFrame()
      })
      return
    }
    animationFrameHandle = scheduler.requestAnimationFrame(() => {
      animationFrameHandle = null
      if (disposed || video.paused || video.ended) return
      emit()
      scheduleNextFrame()
    })
  }

  const handlePlay = () => {
    emit()
    scheduleNextFrame()
  }
  const handlePause = () => cancelScheduledFrame()
  const handleSeeking = () => {
    cancelScheduledFrame()
    if (!video.paused && !video.ended) {
      emit()
      scheduleNextFrame()
    }
  }
  const handleSeeked = () => {
    if (!video.paused && !video.ended) {
      emit()
      scheduleNextFrame()
    }
  }

  video.addEventListener('play', handlePlay)
  video.addEventListener('playing', scheduleNextFrame)
  video.addEventListener('pause', handlePause)
  video.addEventListener('ended', handlePause)
  video.addEventListener('seeking', handleSeeking)
  video.addEventListener('seeked', handleSeeked)
  if (!video.paused && !video.ended) handlePlay()

  return () => {
    disposed = true
    cancelScheduledFrame()
    video.removeEventListener('play', handlePlay)
    video.removeEventListener('playing', scheduleNextFrame)
    video.removeEventListener('pause', handlePause)
    video.removeEventListener('ended', handlePause)
    video.removeEventListener('seeking', handleSeeking)
    video.removeEventListener('seeked', handleSeeked)
  }
}
