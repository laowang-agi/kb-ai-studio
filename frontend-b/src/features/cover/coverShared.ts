import type { SubtitleTemplateStyle } from '../../api/subtitleTemplate'
import { DEFAULT_COVER_STYLE, type CoverStyleDraft } from '../../api/cover'
import { mergeSubtitleStyle } from '../subtitle/subtitleShared'

export const PREVIEW_GRADIENT_OPTIONS = [
  { value: 'from-zinc-950 via-zinc-900 to-neutral-800', label: '深色质感' },
  { value: 'from-sky-500 via-cyan-500 to-emerald-400', label: '清爽渐变' },
  { value: 'from-red-500 via-rose-500 to-orange-400', label: '红橙强调' },
  { value: 'from-indigo-600 via-violet-500 to-fuchsia-500', label: '紫色杂志' },
  { value: 'from-amber-300 via-yellow-400 to-orange-400', label: '暖黄爆款' },
  { value: 'from-slate-800 via-slate-700 to-slate-500', label: '灰蓝沉稳' },
]

const TEMPLATE_PREVIEW_SCENES: Record<string, [string, string, string]> = {
  'from-zinc-950 via-zinc-900 to-neutral-800': ['#111827', '#334155', '#0f172a'],
  'from-sky-500 via-cyan-500 to-emerald-400': ['#0ea5e9', '#06b6d4', '#34d399'],
  'from-red-500 via-rose-500 to-orange-400': ['#ef4444', '#f43f5e', '#fb923c'],
  'from-indigo-600 via-violet-500 to-fuchsia-500': ['#4f46e5', '#8b5cf6', '#d946ef'],
  'from-amber-300 via-yellow-400 to-orange-400': ['#fcd34d', '#facc15', '#fb923c'],
  'from-slate-800 via-slate-700 to-slate-500': ['#1e293b', '#334155', '#64748b'],
}

function toSvgDataUrl(svg: string) {
  return `data:image/svg+xml;charset=utf-8,${encodeURIComponent(svg)}`
}

const HF_TEMPLATE_PREVIEW_SCENES: Record<string, string> = {
  'hf:launch-lockup': toSvgDataUrl(`
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1080 1920">
  <defs>
    <linearGradient id="bg" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0%" stop-color="#07111f"/>
      <stop offset="58%" stop-color="#15213a"/>
      <stop offset="100%" stop-color="#050814"/>
    </linearGradient>
    <pattern id="grid" width="72" height="72" patternUnits="userSpaceOnUse">
      <path d="M72 0H0V72" fill="none" stroke="#86efac" stroke-opacity=".16" stroke-width="2"/>
    </pattern>
  </defs>
  <rect width="1080" height="1920" fill="url(#bg)"/>
  <rect width="1080" height="1920" fill="url(#grid)"/>
  <circle cx="540" cy="720" r="250" fill="#22c55e" fill-opacity=".2"/>
  <rect x="132" y="430" width="816" height="520" rx="48" fill="#030712" fill-opacity=".52" stroke="#e5e7eb" stroke-opacity=".55" stroke-width="4"/>
  <path d="M540 500v380M350 690h380" stroke="#ffffff" stroke-width="18" stroke-linecap="round" opacity=".9"/>
  <rect x="190" y="1240" width="700" height="88" rx="44" fill="#ffffff" fill-opacity=".12" stroke="#ffffff" stroke-opacity=".18"/>
</svg>
`),
  'hf:aurora-end-card': toSvgDataUrl(`
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1080 1920">
  <defs>
    <radialGradient id="a" cx="30%" cy="28%" r="70%">
      <stop offset="0%" stop-color="#67e8f9" stop-opacity=".8"/>
      <stop offset="100%" stop-color="#020617" stop-opacity="0"/>
    </radialGradient>
    <radialGradient id="b" cx="80%" cy="38%" r="65%">
      <stop offset="0%" stop-color="#a78bfa" stop-opacity=".75"/>
      <stop offset="100%" stop-color="#020617" stop-opacity="0"/>
    </radialGradient>
  </defs>
  <rect width="1080" height="1920" fill="#020617"/>
  <rect width="1080" height="1920" fill="url(#a)"/>
  <rect width="1080" height="1920" fill="url(#b)"/>
  <path d="M90 610C240 460 370 560 520 430c170-145 300-90 470-250v650H90z" fill="#22c55e" fill-opacity=".23"/>
  <rect x="146" y="540" width="788" height="560" rx="56" fill="#020617" fill-opacity=".45" stroke="#e0f2fe" stroke-opacity=".32" stroke-width="4"/>
  <circle cx="255" cy="690" r="12" fill="#f8fafc"/>
  <circle cx="820" cy="790" r="18" fill="#a7f3d0"/>
  <circle cx="700" cy="520" r="10" fill="#f0abfc"/>
</svg>
`),
}

export function resolveTemplatePreviewCoverUrl(previewClassName: string) {
  if (HF_TEMPLATE_PREVIEW_SCENES[previewClassName]) return HF_TEMPLATE_PREVIEW_SCENES[previewClassName]
  const [a, b, c] = TEMPLATE_PREVIEW_SCENES[previewClassName] || TEMPLATE_PREVIEW_SCENES[PREVIEW_GRADIENT_OPTIONS[0].value]
  const svg = toSvgDataUrl(`
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1080 1920">
  <defs>
    <linearGradient id="bg" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0%" stop-color="${a}"/>
      <stop offset="52%" stop-color="${b}"/>
      <stop offset="100%" stop-color="${c}"/>
    </linearGradient>
    <radialGradient id="light" cx="28%" cy="18%" r="60%">
      <stop offset="0%" stop-color="#ffffff" stop-opacity="0.28"/>
      <stop offset="100%" stop-color="#ffffff" stop-opacity="0"/>
    </radialGradient>
  </defs>
  <rect width="1080" height="1920" fill="url(#bg)"/>
  <rect width="1080" height="1920" fill="url(#light)"/>
</svg>
`)
  return svg
}

export function createDefaultCoverStyle(): CoverStyleDraft {
  return { ...DEFAULT_COVER_STYLE }
}

export function mergeCoverStyle(style?: Partial<CoverStyleDraft> | null): CoverStyleDraft {
  const merged = {
    ...DEFAULT_COVER_STYLE,
    ...(style || {}),
  }
  const finite = (value: unknown, fallback: number) => {
    const parsed = Number(value)
    return Number.isFinite(parsed) ? Math.trunc(parsed) : fallback
  }
  const clamp = (value: unknown, fallback: number, minimum: number, maximum: number) => (
    Math.max(minimum, Math.min(maximum, finite(value, fallback)))
  )
  const color = (value: unknown, fallback: string) => {
    const candidate = String(value || '').trim()
    if (!/^#?[0-9a-fA-F]{6}$/.test(candidate)) return fallback
    return candidate.startsWith('#') ? candidate : `#${candidate}`
  }
  const validAlignments = new Set([
    'top-left', 'top-center', 'top-right',
    'middle-left', 'middle-center', 'middle-right',
    'bottom-left', 'bottom-center', 'bottom-right',
  ])
  const alignment = String(merged.align || '').trim().toLowerCase()
  return {
    ...merged,
    image_blur_strength: clamp(merged.image_blur_strength, DEFAULT_COVER_STYLE.image_blur_strength, 0, 100),
    font: String(merged.font || DEFAULT_COVER_STYLE.font).trim().slice(0, 200),
    font_size: clamp(merged.font_size, DEFAULT_COVER_STYLE.font_size, 12, 500),
    bottom_margin: clamp(merged.bottom_margin, DEFAULT_COVER_STYLE.bottom_margin, -1920, 3840),
    left_margin: clamp(merged.left_margin, DEFAULT_COVER_STYLE.left_margin, -1080, 1080),
    align: validAlignments.has(alignment) ? alignment : DEFAULT_COVER_STYLE.align,
    angle: clamp(merged.angle, DEFAULT_COVER_STYLE.angle, -180, 180),
    letter_spacing: clamp(merged.letter_spacing, DEFAULT_COVER_STYLE.letter_spacing, -100, 200),
    position_x: clamp(merged.position_x, DEFAULT_COVER_STYLE.position_x, -1000, 1000),
    position_y: clamp(merged.position_y, DEFAULT_COVER_STYLE.position_y, -1000, 1000),
    font_color: color(merged.font_color, DEFAULT_COVER_STYLE.font_color),
    stroke_color: color(merged.stroke_color, DEFAULT_COVER_STYLE.stroke_color),
    stroke_width: clamp(merged.stroke_width, DEFAULT_COVER_STYLE.stroke_width, 0, 15),
    shadow_color: color(merged.shadow_color, DEFAULT_COVER_STYLE.shadow_color),
    shadow_alpha: clamp(merged.shadow_alpha, DEFAULT_COVER_STYLE.shadow_alpha, 0, 100),
    shadow_depth: clamp(merged.shadow_depth, DEFAULT_COVER_STYLE.shadow_depth, 0, 20),
    shadow_blur: clamp(merged.shadow_blur, DEFAULT_COVER_STYLE.shadow_blur, 0, 20),
    shadow_angle: clamp(merged.shadow_angle, DEFAULT_COVER_STYLE.shadow_angle, 0, 360),
    bg_opacity: clamp(merged.bg_opacity, DEFAULT_COVER_STYLE.bg_opacity, 0, 100),
    bg_color: color(merged.bg_color, DEFAULT_COVER_STYLE.bg_color),
    bg_width_offset: clamp(merged.bg_width_offset, DEFAULT_COVER_STYLE.bg_width_offset, 0, 50),
    bg_height_offset: clamp(merged.bg_height_offset, DEFAULT_COVER_STYLE.bg_height_offset, 0, 50),
    bg_radius: clamp(merged.bg_radius, DEFAULT_COVER_STYLE.bg_radius, 0, 40),
    italic: Boolean(merged.italic),
    bold: Boolean(merged.bold),
  }
}

export function mapCoverStyleToSubtitleStyle(style: CoverStyleDraft): SubtitleTemplateStyle {
  const safeBottomMargin = Number(style.bottom_margin || 0)
  const safeLeftMargin = Number(style.left_margin || 0)
  return mergeSubtitleStyle({
    font_name: style.font || DEFAULT_COVER_STYLE.font,
    font_size: Number(style.font_size ?? DEFAULT_COVER_STYLE.font_size),
    margin_lr: safeLeftMargin,
    font_color: style.font_color || DEFAULT_COVER_STYLE.font_color,
    stroke_color: style.stroke_color || DEFAULT_COVER_STYLE.stroke_color,
    stroke_width: Number(style.stroke_width ?? DEFAULT_COVER_STYLE.stroke_width),
    italic: Boolean(style.italic),
    bold: Boolean(style.bold),
    keyword_enable: false,
    keywords: [],
    shadow_color: style.shadow_color || DEFAULT_COVER_STYLE.shadow_color,
    shadow_alpha: Number(style.shadow_alpha ?? DEFAULT_COVER_STYLE.shadow_alpha),
    shadow_depth: Number(style.shadow_depth ?? DEFAULT_COVER_STYLE.shadow_depth),
    shadow_blur: Number(style.shadow_blur ?? DEFAULT_COVER_STYLE.shadow_blur),
    shadow_angle: Number(style.shadow_angle ?? DEFAULT_COVER_STYLE.shadow_angle),
    bg_opacity: Number(style.bg_opacity ?? DEFAULT_COVER_STYLE.bg_opacity),
    bg_color: style.bg_color || DEFAULT_COVER_STYLE.bg_color,
    bg_width_offset: Number(style.bg_width_offset ?? DEFAULT_COVER_STYLE.bg_width_offset),
    bg_height_offset: Number(style.bg_height_offset ?? DEFAULT_COVER_STYLE.bg_height_offset),
    bg_radius: Number(style.bg_radius ?? DEFAULT_COVER_STYLE.bg_radius),
    align: style.align || DEFAULT_COVER_STYLE.align,
    position_x: Number(style.position_x ?? DEFAULT_COVER_STYLE.position_x),
    position_y: Number(style.position_y ?? (960 - safeBottomMargin)),
    angle: Number(style.angle ?? DEFAULT_COVER_STYLE.angle),
    letter_spacing: Number(style.letter_spacing ?? DEFAULT_COVER_STYLE.letter_spacing),
    is_vertical: Boolean(style.is_vertical),
    animation: 'none',
    title_enable: false,
  })
}
