import type { FontInfo, SubtitleTemplateStyle } from '../../api/subtitleTemplate'
import { WORKFLOW_SUBTITLE_STYLE_DEFAULTS } from '../../config/workflowStepDefaults'

const CANONICAL_SUBTITLE_STYLE = WORKFLOW_SUBTITLE_STYLE_DEFAULTS as SubtitleTemplateStyle

export const DEFAULT_SUBTITLE_FONT_FAMILY = CANONICAL_SUBTITLE_STYLE.font_name

export const DEFAULT_SUBTITLE_STYLE: SubtitleTemplateStyle = {
  ...CANONICAL_SUBTITLE_STYLE,
  keywords: [...CANONICAL_SUBTITLE_STYLE.keywords],
}

export const FALLBACK_SUBTITLE_FONTS: FontInfo[] = [
  {
    display_name: DEFAULT_SUBTITLE_FONT_FAMILY,
    file_name: DEFAULT_SUBTITLE_FONT_FAMILY,
    family: DEFAULT_SUBTITLE_FONT_FAMILY,
    source: 'project',
    supports_cjk: true,
    files: [],
  },
  {
    display_name: 'Arial',
    file_name: 'Arial',
    family: 'Arial',
    source: 'project',
    supports_cjk: false,
    files: [],
  },
  {
    display_name: 'Microsoft YaHei',
    file_name: 'Microsoft YaHei',
    family: 'Microsoft YaHei',
    source: 'project',
    supports_cjk: true,
    files: [],
  },
]

export const mergeSubtitleStyle = (style?: Partial<SubtitleTemplateStyle> | null): SubtitleTemplateStyle => ({
  ...DEFAULT_SUBTITLE_STYLE,
  ...(style || {}),
  keywords: Array.isArray(style?.keywords) ? [...style.keywords] : [...DEFAULT_SUBTITLE_STYLE.keywords],
})
