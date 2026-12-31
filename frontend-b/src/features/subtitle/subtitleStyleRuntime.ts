import type { SubtitleTemplateStyle } from '../../api/subtitleTemplate'

export function applyMainSubtitleHighlightConstraints<T extends Partial<SubtitleTemplateStyle>>(style: T): T {
  if (!style || style.keyword_enable !== true) return style

  return {
    ...style,
    shadow_depth: 0,
    bg_opacity: 0,
  }
}
