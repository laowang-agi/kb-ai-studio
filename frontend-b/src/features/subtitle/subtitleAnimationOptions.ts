export type SubtitleAnimationOption = {
  value: string
  label: string
}

const BASIC_SUBTITLE_ANIMATION_OPTIONS: SubtitleAnimationOption[] = [
  { value: 'none', label: '无动画' },
  { value: 'fade', label: '淡入淡出' },
  { value: 'float', label: '底部上浮' },
  { value: 'scale', label: '缩放出现' },
  { value: 'blur', label: '模糊入场' },
  { value: 'bounce', label: '弹入' },
  { value: 'slide', label: '左滑入场' },
]

export const MAIN_SUBTITLE_ANIMATION_OPTIONS: SubtitleAnimationOption[] = [
  ...BASIC_SUBTITLE_ANIMATION_OPTIONS,
  { value: 'typewriter', label: '逐字出现' },
  { value: 'karaoke', label: '逐词高亮' },
]

export const TITLE_SUBTITLE_ANIMATION_OPTIONS = BASIC_SUBTITLE_ANIMATION_OPTIONS
