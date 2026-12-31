type ProjectVideoDescriptor = {
  has_final_video: boolean
  final_video_duration_seconds: number | null
}

/**
 * A path on disk is not enough to call a render playable. Interrupted encoders can
 * leave a tiny MP4 behind, so the summary must also contain a positive probed
 * duration before any product UI offers playback.
 */
export function hasPlayableProjectVideo(item: ProjectVideoDescriptor): boolean {
  const duration = item.final_video_duration_seconds
  return Boolean(item.has_final_video && typeof duration === 'number' && Number.isFinite(duration) && duration > 0)
}
