/**
 * Shared subtitle style editor components.
 *
 * Shared by the global config editor and the workflow step-5 panel so both
 * surfaces reuse identical controls and layout.
 */
import React, { memo, useCallback, useEffect, useMemo, useRef, useState } from 'react'
import type { FontInfo, SubtitleTemplateStyle } from '../../api/subtitleTemplate'
import { MAIN_SUBTITLE_ANIMATION_OPTIONS } from './subtitleAnimationOptions'
import { DEFAULT_SUBTITLE_FONT_FAMILY, DEFAULT_SUBTITLE_STYLE, FALLBACK_SUBTITLE_FONTS } from './subtitleShared'

const SELECT_ARROW_STYLE = {
  backgroundImage:
    'url("data:image/svg+xml,%3Csvg xmlns=\'http://www.w3.org/2000/svg\' width=\'12\' height=\'12\' viewBox=\'0 0 12 12\'%3E%3Cpath fill=\'%236b7280\' d=\'M3 5l3 3 3-3\'/%3E%3C/svg%3E")',
  backgroundRepeat: 'no-repeat',
  backgroundPosition: 'right 10px center',
} as const

/* ------------------------------------------------------------------ */
/*  ColorRow                                                           */
/* ------------------------------------------------------------------ */

export const ColorRow = memo(({
  label,
  colorValue,
  onChange,
  labelWidth = 'w-16',
  disabled = false,
}: {
  label: string
  colorValue: string
  onChange: (val: string) => void
  labelWidth?: string
  disabled?: boolean
}) => {
  const [localColor, setLocalColor] = useState(colorValue || '#000000')
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const onChangeRef = useRef(onChange)
  onChangeRef.current = onChange

  useEffect(() => {
    setLocalColor(colorValue || '#000000')
  }, [colorValue])

  const handleChange = useCallback((val: string) => {
    setLocalColor(val)
    if (timerRef.current) clearTimeout(timerRef.current)
    timerRef.current = setTimeout(() => onChangeRef.current(val), 60)
  }, [])

  useEffect(() => () => {
    if (timerRef.current) clearTimeout(timerRef.current)
  }, [])

  return (
    <div className="flex items-center gap-3">
      <span className={`text-[11px] font-bold ${disabled ? 'text-slate-300' : 'text-slate-500'} ${labelWidth} shrink-0`}>
        {label}
      </span>
      <div
        className={`relative h-[30px] w-[30px] shrink-0 overflow-hidden rounded-lg shadow-[0_0_0_1px_#e2e8f0,inset_0_0_0_2px_#fff] ${
          disabled ? 'bg-slate-100 opacity-60' : 'bg-white'
        }`}
      >
        <input
          type="color"
          value={localColor}
          disabled={disabled}
          onChange={(event) => handleChange(event.target.value)}
          className={`absolute -left-2 -top-2 h-12 w-12 ${
            disabled ? 'cursor-not-allowed opacity-60' : 'cursor-pointer'
          }`}
        />
      </div>
      <input
        type="text"
        value={localColor.toUpperCase()}
        disabled={disabled}
        onChange={(event) => handleChange(event.target.value)}
        className={`h-9 w-24 rounded-lg border px-3 text-[12px] font-bold uppercase focus:outline-none ${
          disabled
            ? 'cursor-not-allowed border-slate-200 bg-slate-50 text-slate-300'
            : 'border-slate-200 bg-white text-slate-500 focus:border-violet-500 focus:ring-2 focus:ring-violet-500/20'
        }`}
      />
    </div>
  )
})

/* ------------------------------------------------------------------ */
/*  SliderRow                                                          */
/* ------------------------------------------------------------------ */

export const SliderRow = memo(({
  label,
  sliderValue,
  onChange,
  sliderMax,
  sliderMin = 0,
  step = 1,
  labelWidth = 'w-16',
  disabled = false,
}: {
  label: string
  sliderValue: number
  onChange: (val: number) => void
  sliderMax: number
  sliderMin?: number
  step?: number
  labelWidth?: string
  disabled?: boolean
}) => {
  const [localVal, setLocalVal] = useState(sliderValue || 0)
  const onChangeRef = useRef(onChange)
  const isSlidingRef = useRef(false)
  onChangeRef.current = onChange

  useEffect(() => {
    if (!isSlidingRef.current) setLocalVal(sliderValue || 0)
  }, [sliderValue])

  const handleChange = useCallback((val: number) => {
    setLocalVal(val)
    onChangeRef.current(val)
  }, [])

  const handlePointerDown = useCallback(() => {
    isSlidingRef.current = true
  }, [])

  const handlePointerUp = useCallback(() => {
    isSlidingRef.current = false
  }, [])

  return (
    <div className="flex items-center gap-3">
      <span className={`text-[11px] font-bold ${disabled ? 'text-slate-300' : 'text-slate-500'} ${labelWidth} shrink-0`}>
        {label}
      </span>
      <div className="flex flex-1 items-center gap-3">
        <input
          type="range"
          min={sliderMin}
          max={sliderMax}
          step={step}
          value={localVal}
          disabled={disabled}
          onChange={(event) => handleChange(Number(event.target.value))}
          onMouseDown={handlePointerDown}
          onMouseUp={handlePointerUp}
          onTouchStart={handlePointerDown}
          onTouchEnd={handlePointerUp}
          onBlur={handlePointerUp}
          className={`h-1.5 flex-1 rounded-full accent-violet-500 ${
            disabled ? 'cursor-not-allowed bg-slate-100 opacity-60' : 'cursor-pointer bg-slate-200'
          }`}
        />
        <span className={`w-8 text-right text-[11px] font-bold ${disabled ? 'text-slate-300' : 'text-violet-600'}`}>
          {Math.round(localVal * 10) / 10}
        </span>
      </div>
    </div>
  )
})

/* ------------------------------------------------------------------ */
/*  StyleEditorGroup                                                   */
/* ------------------------------------------------------------------ */

export interface StyleEditorGroupProps {
  /** Field name prefix: '' for basic, 'title_' for title, 'keyword_' for highlight */
  prefix: string
  /** The full style object */
  style: SubtitleTemplateStyle
  /** Update a single field: (fullFieldName, value) */
  updateDraftStyleInfo: (field: string, value: any) => void
  /** Apply multiple field updates atomically */
  applyDraftStyleUpdates: (updates: Partial<SubtitleTemplateStyle>) => void
  /** Hide position / layout controls */
  hideLayout?: boolean
  /** Hide animation controls */
  hideAnimation?: boolean
  /** Hide shadow controls */
  hideShadow?: boolean
  /** Disable shadow controls but keep them visible */
  disableShadow?: boolean
  /** Hide background controls */
  hideBackground?: boolean
  /** Disable background controls but keep them visible */
  disableBackground?: boolean
  /** Hide controls that only the multi-word caption renderer supports. */
  hideCaptionOnlyControls?: boolean
  /** Available font list */
  fontList: FontInfo[]
  /** Optional defaults for reused style editors such as cover text */
  defaultStyle?: Partial<SubtitleTemplateStyle>
}

function SectionHeader({
  icon,
  title,
  disabled = false,
  action,
}: {
  icon: string
  title: string
  disabled?: boolean
  action?: React.ReactNode
}) {
  return (
    <div className="mb-4 flex items-center justify-between gap-3">
      <h4 className="flex items-center gap-2 text-[13px] font-black text-slate-800">
        <i className={`${icon} text-violet-400 text-xs`}></i> {title}
      </h4>
      {disabled ? <span className="text-[11px] font-bold text-slate-400">未激活</span> : null}
    </div>
  )
}

function SectionHeaderWithAction({
  icon,
  title,
  action,
}: {
  icon: string
  title: string
  action?: React.ReactNode
}) {
  return (
    <div className="mb-4 flex items-center justify-between gap-3">
      <h4 className="flex items-center gap-2 text-[13px] font-black text-slate-800">
        <i className={`${icon} text-violet-400 text-xs`}></i> {title}
      </h4>
      {action}
    </div>
  )
}

export type FontDropdownOption = {
  value: string
  label: string
  group?: string
  aliases?: string[]
}

function normalizeFontOptionValue(value: unknown) {
  return String(value || '').trim().toLocaleLowerCase()
}

function uniqueFontOptionValues(values: Array<string | null | undefined>) {
  const seen = new Set<string>()
  return values.filter((value): value is string => {
    const normalized = normalizeFontOptionValue(value)
    if (!normalized || seen.has(normalized)) return false
    seen.add(normalized)
    return true
  })
}

export function buildFontDropdownOptions(fonts: FontInfo[], bold = false): FontDropdownOption[] {
  const defaultFamily = normalizeFontOptionValue(DEFAULT_SUBTITLE_FONT_FAMILY)
  const isRecommended = (font: FontInfo) => font.source !== 'system'
    && [font.family, font.file_name, font.display_name].some((name) => normalizeFontOptionValue(name) === defaultFamily)
  const orderedFonts = [...fonts].sort((left, right) => Number(isRecommended(right)) - Number(isRecommended(left)))
  return orderedFonts.flatMap((font) => {
    const group = font.source !== 'system' ? 'project' : 'system'
    const files = (font.files || []).filter((file) => String(file.id || '').trim())
    if (!files.length) {
      const value = font.family || font.file_name || font.display_name
      return value ? [{ value, label: font.display_name || value, group }] : []
    }

    const targetWeight = bold ? 700 : 400
    const representative = [...files].sort((left, right) => {
      const leftWeight = Number(left.weight || 400)
      const rightWeight = Number(right.weight || 400)
      return Math.abs(leftWeight - targetWeight) - Math.abs(rightWeight - targetWeight)
        || Number(left.style !== 'normal') - Number(right.style !== 'normal')
        || String(left.id).localeCompare(String(right.id))
    })[0]

    return files.map((file) => ({
      value: file.id,
      label: file.display_name || file.id,
      group,
      aliases: uniqueFontOptionValues([
        file.display_name,
        ...(file.id === representative?.id
          ? [font.family, font.file_name, font.display_name]
          : []),
      ]).filter((alias) => normalizeFontOptionValue(alias) !== normalizeFontOptionValue(file.id)),
    }))
  })
}

export function resolveFontDropdownOption(options: FontDropdownOption[], value: string) {
  const normalized = normalizeFontOptionValue(value)
  return options.find((option) => normalizeFontOptionValue(option.value) === normalized)
    || options.find((option) => (option.aliases || []).some((alias) => normalizeFontOptionValue(alias) === normalized))
    || options[0]
}

function FontSelect({
  value,
  options,
  onChange,
}: {
  value: string
  options: FontDropdownOption[]
  onChange: (value: string) => void
}) {
  const [open, setOpen] = useState(false)
  const rootRef = useRef<HTMLDivElement | null>(null)
  const selected = resolveFontDropdownOption(options, value)
  const selectedValue = selected?.value
  const projectOptions = options.filter((option) => option.group === 'project')
  const systemOptions = options.filter((option) => option.group !== 'project')

  useEffect(() => {
    if (!open) return
    const handlePointerDown = (event: MouseEvent) => {
      if (!rootRef.current?.contains(event.target as Node)) setOpen(false)
    }
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setOpen(false)
    }
    document.addEventListener('mousedown', handlePointerDown)
    document.addEventListener('keydown', handleKeyDown)
    return () => {
      document.removeEventListener('mousedown', handlePointerDown)
      document.removeEventListener('keydown', handleKeyDown)
    }
  }, [open])

  const renderOption = (option: FontDropdownOption) => (
    <button
      key={option.value}
      type="button"
      role="option"
      title={option.label}
      aria-selected={option.value === selectedValue}
      onClick={() => {
        onChange(option.value)
        setOpen(false)
      }}
      className={`flex h-8 w-full items-center justify-between rounded-lg px-2.5 text-left text-[12px] font-bold transition ${
        option.value === selectedValue
          ? 'bg-violet-50 text-violet-700'
          : 'text-slate-600 hover:bg-slate-50 hover:text-slate-900'
      }`}
    >
      <span className="min-w-0 truncate">{option.label}</span>
      {option.value === selectedValue ? <i className="fa-solid fa-check shrink-0 text-[10px] text-violet-500"></i> : null}
    </button>
  )

  return (
    <div ref={rootRef} className="relative min-w-0 flex-1">
      <button
        type="button"
        title={selected?.label ?? value}
        onClick={() => setOpen((current) => !current)}
        aria-haspopup="listbox"
        aria-expanded={open}
        className={`flex h-9 w-full items-center justify-between rounded-lg border bg-white px-3 text-left text-[12px] font-bold text-slate-700 transition focus:border-violet-500 focus:outline-none focus:ring-2 focus:ring-violet-500/20 ${
          open
            ? 'border-violet-300 shadow-[0_0_0_3px_rgba(124,58,237,0.10)]'
            : 'border-slate-200 hover:border-violet-200'
        }`}
      >
        <span className="min-w-0 truncate">{selected?.label ?? value}</span>
        <i className={`fa-solid fa-chevron-down ml-2 shrink-0 text-[9px] text-slate-300 transition ${open ? 'rotate-180 text-violet-500' : ''}`}></i>
      </button>

      {open ? (
        <div
          role="listbox"
          className="absolute left-0 right-0 top-[calc(100%+6px)] z-50 max-h-56 overflow-y-auto rounded-xl border border-violet-100 bg-white p-1 shadow-[0_16px_36px_rgba(15,23,42,0.16)]"
        >
          {projectOptions.length > 0 ? (
            <>
              <div className="px-2.5 py-1.5 text-[10px] font-black text-slate-400">项目字体</div>
              {projectOptions.map(renderOption)}
              {systemOptions.length > 0 ? <div className="my-1 h-px bg-slate-100" /> : null}
            </>
          ) : null}
          {systemOptions.length > 0 ? (
            <>
              {projectOptions.length > 0 ? <div className="px-2.5 py-1.5 text-[10px] font-black text-slate-400">系统字体</div> : null}
              {systemOptions.map(renderOption)}
            </>
          ) : null}
        </div>
      ) : null}
    </div>
  )
}

export const StyleEditorGroup = ({
  prefix,
  style,
  updateDraftStyleInfo,
  applyDraftStyleUpdates,
  hideLayout,
  hideAnimation,
  hideShadow,
  disableShadow,
  hideBackground,
  disableBackground,
  hideCaptionOnlyControls,
  fontList,
  defaultStyle,
}: StyleEditorGroupProps) => {
  const p = (key: string) => (prefix ? `${prefix}${key}` : key)
  const v = (key: string, fallback: any = undefined) => {
    const val = (style as any)[p(key)]
    return val !== undefined && val !== null ? val : fallback
  }
  const n = (key: string, fallback = 0) => {
    const val = v(key, fallback)
    if (val === '' || val === undefined || val === null) return fallback
    const numeric = Number(val)
    return Number.isFinite(numeric) ? numeric : fallback
  }
  const getDefaultValue = useCallback((key: keyof SubtitleTemplateStyle) => {
    const prefixedKey = `${prefix}${String(key)}` as keyof SubtitleTemplateStyle
    if (defaultStyle && (defaultStyle as any)[prefixedKey] !== undefined) {
      return (defaultStyle as any)[prefixedKey]
    }
    if (!prefix && defaultStyle && (defaultStyle as any)[key] !== undefined) {
      return (defaultStyle as any)[key]
    }
    return prefix && (DEFAULT_SUBTITLE_STYLE as any)[prefixedKey] !== undefined
      ? (DEFAULT_SUBTITLE_STYLE as any)[prefixedKey]
      : (DEFAULT_SUBTITLE_STYLE as any)[key]
  }, [defaultStyle, prefix])
  const resetFontSection = useCallback(() => {
    const updates: Record<string, any> = {
      [p('font_name')]: getDefaultValue('font_name'),
      [p('font_size')]: getDefaultValue('font_size'),
      [p('font_color')]: getDefaultValue('font_color'),
      [p('bold')]: getDefaultValue('bold'),
      [p('italic')]: getDefaultValue('italic'),
    }

    if (!prefix && !hideCaptionOnlyControls) updates.underline = getDefaultValue('underline')
    if (prefix === 'keyword_') updates.highlight_scale = getDefaultValue('highlight_scale')

    if (!hideLayout) {
      updates[p('letter_spacing')] = getDefaultValue('letter_spacing')
      updates[p('is_vertical')] = getDefaultValue('is_vertical')
      if (!prefix && !hideCaptionOnlyControls) updates.smart_wrap = getDefaultValue('smart_wrap')
    }

    applyDraftStyleUpdates(updates as Partial<SubtitleTemplateStyle>)
  }, [applyDraftStyleUpdates, getDefaultValue, hideCaptionOnlyControls, hideLayout, p, prefix])
  const resetLayoutSection = useCallback(() => {
    applyDraftStyleUpdates({
      [p('position_x')]: getDefaultValue('position_x'),
      [p('position_y')]: getDefaultValue('position_y'),
      [p('angle')]: getDefaultValue('angle'),
      [p('align')]: getDefaultValue('align'),
    } as Partial<SubtitleTemplateStyle>)
    if (!prefix) {
      applyDraftStyleUpdates({
        margin_lr: getDefaultValue('margin_lr'),
        ...(!hideCaptionOnlyControls ? { line_spacing: getDefaultValue('line_spacing') } : {}),
      })
    }
  }, [applyDraftStyleUpdates, getDefaultValue, hideCaptionOnlyControls, p, prefix])
  const resetStrokeSection = useCallback(() => {
    applyDraftStyleUpdates({
      [p('stroke_color')]: getDefaultValue('stroke_color'),
      [p('stroke_width')]: getDefaultValue('stroke_width'),
    } as Partial<SubtitleTemplateStyle>)
  }, [applyDraftStyleUpdates, getDefaultValue, p])
  const resetShadowSection = useCallback(() => {
    applyDraftStyleUpdates({
      [p('shadow_color')]: getDefaultValue('shadow_color'),
      [p('shadow_alpha')]: getDefaultValue('shadow_alpha'),
      [p('shadow_blur')]: getDefaultValue('shadow_blur'),
      [p('shadow_depth')]: getDefaultValue('shadow_depth'),
      [p('shadow_angle')]: getDefaultValue('shadow_angle'),
    } as Partial<SubtitleTemplateStyle>)
  }, [applyDraftStyleUpdates, getDefaultValue, p])
  const resetBackgroundSection = useCallback(() => {
    applyDraftStyleUpdates({
      [p('bg_color')]: getDefaultValue('bg_color'),
      [p('bg_opacity')]: getDefaultValue('bg_opacity'),
      [p('bg_width_offset')]: getDefaultValue('bg_width_offset'),
      [p('bg_height_offset')]: getDefaultValue('bg_height_offset'),
      [p('bg_radius')]: getDefaultValue('bg_radius'),
    } as Partial<SubtitleTemplateStyle>)
  }, [applyDraftStyleUpdates, getDefaultValue, p])
  const resetAnimationSection = useCallback(() => {
    applyDraftStyleUpdates({
      [p('animation')]: getDefaultValue('animation'),
    } as Partial<SubtitleTemplateStyle>)
  }, [applyDraftStyleUpdates, getDefaultValue, p])
  const renderResetButton = (onClick: () => void, disabled = false) => (
    <button
      type="button"
      onClick={onClick}
      disabled={disabled}
      title="重置"
      aria-label="重置"
      className={`inline-flex h-7 w-7 items-center justify-center rounded-lg border text-[11px] font-bold transition ${
        disabled
          ? 'cursor-not-allowed border-slate-200 bg-slate-50 text-slate-300'
          : 'border-slate-200 bg-white text-slate-500 hover:border-violet-200 hover:bg-violet-50 hover:text-violet-700'
      }`}
    >
      <i className="fa-solid fa-rotate-left text-[10px]"></i>
    </button>
  )
  const defaultAlign = getDefaultValue('align') || DEFAULT_SUBTITLE_STYLE.align
  const rawAlign = String(v('align', defaultAlign) || defaultAlign)
  const normalizedAlign =
    rawAlign === 'center'
      ? 'middle-center'
      : rawAlign === 'middle'
        ? 'middle-center'
        : rawAlign === 'top'
          ? 'top-center'
          : rawAlign === 'bottom'
            ? 'bottom-center'
            : rawAlign === 'left'
              ? 'middle-left'
              : rawAlign === 'right'
                ? 'middle-right'
                : rawAlign
  const [alignVertical = 'middle', alignHorizontal = 'center'] = normalizedAlign.split('-')
  const currentFontBold = Boolean(v('bold', false))
  const fontOptions = useMemo<FontDropdownOption[]>(() => {
    const fonts = Array.isArray(fontList) && fontList.length > 0 ? fontList : FALLBACK_SUBTITLE_FONTS
    return buildFontDropdownOptions(fonts, currentFontBold)
  }, [currentFontBold, fontList])

  return (
    <div className="animate-fade-in space-y-5">
      <div className="relative">
        <h4 className="mb-3 flex items-center gap-2 pr-20 text-[13px] font-black text-slate-800">
          <i className="fa-solid fa-t text-violet-400 text-xs"></i> 字体设置
        </h4>
        <button
          type="button"
          onClick={resetFontSection}
          title="重置"
          aria-label="重置"
          className="absolute right-0 top-0 inline-flex h-7 w-7 items-center justify-center rounded-lg border border-slate-200 bg-white text-[11px] font-bold text-slate-500 transition hover:border-violet-200 hover:bg-violet-50 hover:text-violet-700"
        >
          <i className="fa-solid fa-rotate-left text-[10px]"></i>
        </button>
        <div className="ml-1 space-y-3.5">
          <div className="flex min-w-0 items-center gap-3">
            <span className="w-16 shrink-0 text-[11px] font-bold text-slate-500">字体</span>
            <FontSelect
              value={String(v('font_name', DEFAULT_SUBTITLE_STYLE.font_name) || DEFAULT_SUBTITLE_STYLE.font_name)}
              options={fontOptions}
              onChange={(fontName) => updateDraftStyleInfo(p('font_name'), fontName)}
            />
          </div>

          <div className="space-y-3.5">
            <div className="flex items-center gap-3">
              <span className="w-16 shrink-0 text-[11px] font-bold text-slate-500">字号</span>
              <input
                type="number"
                value={n('font_size', 60)}
                onChange={(event) => updateDraftStyleInfo(p('font_size'), Number(event.target.value))}
                className="h-9 w-20 rounded-lg border border-slate-200 bg-white px-2 text-[12px] font-bold text-slate-700 focus:border-violet-500 focus:outline-none focus:ring-2 focus:ring-violet-500/20"
              />
              <span className="shrink-0 text-[12px] font-bold text-slate-400">px</span>
            </div>
            {!hideLayout && (
              <div className="flex items-center gap-3">
                <span className="w-16 shrink-0 text-[11px] font-bold text-slate-500">字间距</span>
                <input
                  type="number"
                  value={n('letter_spacing', 0)}
                  onChange={(event) => updateDraftStyleInfo(p('letter_spacing'), Number(event.target.value))}
                  className="h-9 w-20 rounded-lg border border-slate-200 bg-white px-2 text-[12px] font-bold text-slate-700 focus:border-violet-500 focus:outline-none focus:ring-2 focus:ring-violet-500/20"
                />
                <span className="shrink-0 text-[12px] font-bold text-slate-400">px</span>
              </div>
            )}
          </div>

          <ColorRow
            label="颜色"
            colorValue={v('font_color', '#FFFFFF')}
            onChange={(val) => updateDraftStyleInfo(p('font_color'), val)}
          />

          <div className="flex items-center gap-3">
            <span className="w-16 shrink-0 text-[11px] font-bold text-slate-500">样式</span>
            <div className="flex gap-2">
              <button
                onClick={() => updateDraftStyleInfo(p('bold'), !v('bold', false))}
                className={`flex h-9 w-11 items-center justify-center rounded-lg border text-sm font-black transition-colors ${
                  v('bold') ? 'border-violet-200 bg-violet-50 text-violet-700' : 'border-slate-200 bg-white text-slate-500 hover:border-violet-200'
                }`}
              >
                <i className="fa-solid fa-bold text-sm"></i>
              </button>
              <button
                onClick={() => updateDraftStyleInfo(p('italic'), !v('italic', false))}
                className={`flex h-9 w-11 items-center justify-center rounded-lg border text-sm italic transition-colors ${
                  v('italic') ? 'border-violet-200 bg-violet-50 text-violet-700' : 'border-slate-200 bg-white text-slate-500 hover:border-violet-200'
                }`}
              >
                <i className="fa-solid fa-italic text-sm"></i>
              </button>
            </div>
          </div>

          {!hideLayout && (
            <>
              <div className="flex items-center gap-3">
                <span className="w-16 shrink-0 text-[11px] font-bold text-slate-500">排版</span>
                <div className="flex gap-2">
                  <button
                    onClick={() => updateDraftStyleInfo(p('is_vertical'), false)}
                    className={`flex h-9 items-center justify-center rounded-lg border px-4 text-[12px] font-bold transition-colors ${
                      !v('is_vertical') ? 'border-violet-200 bg-violet-50 text-violet-700' : 'border-slate-200 bg-white text-slate-500 hover:border-violet-200'
                    }`}
                  >
                    <i className="fa-solid fa-text-width mr-2 text-xs"></i> 横向
                  </button>
                  <button
                    onClick={() => updateDraftStyleInfo(p('is_vertical'), true)}
                    className={`flex h-9 items-center justify-center rounded-lg border px-4 text-[12px] font-bold transition-colors ${
                      v('is_vertical') ? 'border-violet-200 bg-violet-50 text-violet-700' : 'border-slate-200 bg-white text-slate-500 hover:border-violet-200'
                    }`}
                  >
                    <i className="fa-solid fa-text-height mr-2 text-xs"></i> 竖向
                  </button>
                </div>
              </div>
            </>
          )}
        </div>
      </div>

      {!hideLayout && (
        <div className="relative border-t border-slate-100 pt-4">
          <h4 className="mb-3 flex items-center gap-2 pr-20 text-[13px] font-black text-slate-800">
            <i className="fa-solid fa-arrows-up-down-left-right text-violet-400 text-xs"></i> 位置设置
          </h4>
          <div className="absolute right-0 top-4">
            {renderResetButton(resetLayoutSection)}
          </div>
          <div className="ml-1 space-y-3.5">
            <div className="flex items-center gap-3">
              <span className="w-16 text-[11px] font-bold text-slate-500">位置 X</span>
              <input
                type="number"
                value={n('position_x', 0)}
                onChange={(event) => updateDraftStyleInfo(p('position_x'), Number(event.target.value))}
                className="h-9 w-16 rounded-lg border border-slate-200 bg-white px-2 text-center text-[12px] font-bold text-slate-700 [appearance:textfield] focus:border-violet-500 focus:outline-none focus:ring-2 focus:ring-violet-500/20 [&::-webkit-inner-spin-button]:appearance-none [&::-webkit-outer-spin-button]:appearance-none"
              />
              <input
                type="range"
                min="-1000"
                max="1000"
                value={n('position_x', 0)}
                onChange={(event) => updateDraftStyleInfo(p('position_x'), Number(event.target.value))}
                className="h-1.5 flex-1 appearance-none rounded-full bg-slate-200 accent-violet-500"
              />
            </div>
            <div className="flex items-center gap-3">
              <span className="w-16 text-[11px] font-bold text-slate-500">位置 Y</span>
              <input
                type="number"
                value={n('position_y', 0)}
                onChange={(event) => updateDraftStyleInfo(p('position_y'), Number(event.target.value))}
                className="h-9 w-16 rounded-lg border border-slate-200 bg-white px-2 text-center text-[12px] font-bold text-slate-700 [appearance:textfield] focus:border-violet-500 focus:outline-none focus:ring-2 focus:ring-violet-500/20 [&::-webkit-inner-spin-button]:appearance-none [&::-webkit-outer-spin-button]:appearance-none"
              />
              <input
                type="range"
                min="-1000"
                max="1000"
                value={n('position_y', 0)}
                onChange={(event) => updateDraftStyleInfo(p('position_y'), Number(event.target.value))}
                className="h-1.5 flex-1 appearance-none rounded-full bg-slate-200 accent-violet-500"
              />
            </div>
            <div className="flex items-center gap-3">
              <span className="w-16 text-[11px] font-bold text-slate-500">平面旋转</span>
              <input
                type="number"
                value={n('angle', 0)}
                onChange={(event) => updateDraftStyleInfo(p('angle'), Number(event.target.value))}
                className="h-9 w-16 rounded-lg border border-slate-200 bg-white px-2 text-center text-[12px] font-bold text-slate-700 [appearance:textfield] focus:border-violet-500 focus:outline-none focus:ring-2 focus:ring-violet-500/20 [&::-webkit-inner-spin-button]:appearance-none [&::-webkit-outer-spin-button]:appearance-none"
              />
              <input
                type="range"
                min="-180"
                max="180"
                value={n('angle', 0)}
                onChange={(event) => updateDraftStyleInfo(p('angle'), Number(event.target.value))}
                className="h-1.5 flex-1 appearance-none rounded-full bg-slate-200 accent-violet-500"
              />
            </div>
            <div className="mt-2 flex items-center gap-3">
              <span className="w-16 shrink-0 text-[11px] font-bold text-slate-500">对齐方式</span>
              <div className="flex gap-3">
                <div className="flex overflow-hidden rounded-lg border border-slate-200 bg-white shadow-sm">
                  <button
                    onClick={() =>
                      applyDraftStyleUpdates({
                        [p('align')]: `${alignVertical}-left`,
                        [p('position_x')]: 0,
                        [p('position_y')]: v('position_y', 0),
                      })
                    }
                    className={`flex h-9 w-9 items-center justify-center border-r border-slate-200 transition-colors ${
                      normalizedAlign.includes('left')
                        ? 'bg-violet-50 text-violet-700'
                        : 'text-slate-500 hover:bg-slate-50'
                    }`}
                  >
                    <i className="fa-solid fa-align-left text-xs"></i>
                  </button>
                  <button
                    onClick={() =>
                      applyDraftStyleUpdates({
                        [p('align')]: `${alignVertical}-center`,
                        [p('position_x')]: 0,
                        [p('position_y')]: v('position_y', 0),
                      })
                    }
                    className={`flex h-9 w-9 items-center justify-center border-r border-slate-200 transition-colors ${
                      normalizedAlign.includes('center')
                        ? 'bg-violet-50 text-violet-700'
                        : 'text-slate-500 hover:bg-slate-50'
                    }`}
                  >
                    <i className="fa-solid fa-align-center text-xs"></i>
                  </button>
                  <button
                    onClick={() =>
                      applyDraftStyleUpdates({
                        [p('align')]: `${alignVertical}-right`,
                        [p('position_x')]: 0,
                        [p('position_y')]: v('position_y', 0),
                      })
                    }
                    className={`flex h-9 w-9 items-center justify-center transition-colors ${
                      normalizedAlign.includes('right')
                        ? 'bg-violet-50 text-violet-700'
                        : 'text-slate-500 hover:bg-slate-50'
                    }`}
                  >
                    <i className="fa-solid fa-align-right text-xs"></i>
                  </button>
                </div>
                <div className="flex overflow-hidden rounded-lg border border-slate-200 bg-white shadow-sm">
                  <button
                    onClick={() =>
                      applyDraftStyleUpdates({
                        [p('align')]: `top-${alignHorizontal}`,
                        [p('position_y')]: -860,
                        [p('position_x')]: v('position_x', 0),
                      })
                    }
                    className={`flex h-9 w-9 items-center justify-center border-r border-slate-200 transition-colors ${
                      normalizedAlign.includes('top')
                        ? 'bg-violet-50 font-bold text-violet-700'
                        : 'text-slate-500 hover:bg-slate-50'
                    }`}
                  >
                    <span className="text-[11px]">上</span>
                  </button>
                  <button
                    onClick={() =>
                      applyDraftStyleUpdates({
                        [p('align')]: `middle-${alignHorizontal}`,
                        [p('position_y')]: 0,
                        [p('position_x')]: v('position_x', 0),
                      })
                    }
                    className={`flex h-9 w-9 items-center justify-center border-r border-slate-200 transition-colors ${
                      normalizedAlign.includes('middle')
                        ? 'bg-violet-50 font-bold text-violet-700'
                        : 'text-slate-500 hover:bg-slate-50'
                    }`}
                  >
                    <span className="text-[11px]">中</span>
                  </button>
                  <button
                    onClick={() =>
                      applyDraftStyleUpdates({
                        [p('align')]: `bottom-${alignHorizontal}`,
                        [p('position_y')]: 860,
                        [p('position_x')]: v('position_x', 0),
                      })
                    }
                    className={`flex h-9 w-9 items-center justify-center transition-colors ${
                      normalizedAlign.includes('bottom')
                        ? 'bg-violet-50 font-bold text-violet-700'
                        : 'text-slate-500 hover:bg-slate-50'
                    }`}
                  >
                    <span className="text-[11px]">下</span>
                  </button>
                </div>
              </div>
            </div>
          </div>
        </div>
      )}

      <div className="relative">
        <h4 className="mb-3 flex items-center gap-2 pr-20 text-[13px] font-black text-slate-800">
          <i className="fa-solid fa-pen-nib text-violet-400 text-xs"></i> 描边
        </h4>
        <div className="absolute right-0 top-0">
          {renderResetButton(resetStrokeSection)}
        </div>
        <div className="ml-1 space-y-4">
          <ColorRow
            label="颜色"
            colorValue={v('stroke_color', '#000000')}
            onChange={(val) => updateDraftStyleInfo(p('stroke_color'), val)}
          />
          <SliderRow
            label="粗细"
            sliderValue={v('stroke_width', 3)}
            onChange={(val) => updateDraftStyleInfo(p('stroke_width'), val)}
            sliderMax={15}
            step={0.1}
          />
        </div>
      </div>

      {!hideShadow && (
        <div
          className={`relative border-t border-slate-100 pt-4 ${disableShadow ? 'opacity-55' : ''}`}
          aria-disabled={disableShadow}
        >
          <div className="absolute right-0 top-4">
            {renderResetButton(resetShadowSection, Boolean(disableShadow))}
          </div>
          <SectionHeader icon="fa-solid fa-layer-group" title="阴影" disabled={disableShadow} />
          <div className="ml-1 space-y-4">
            <ColorRow
              label="颜色"
              colorValue={v('shadow_color', '#000000')}
              onChange={(val) => updateDraftStyleInfo(p('shadow_color'), val)}
              disabled={disableShadow}
            />
            <SliderRow
              label="不透明度"
              sliderValue={v('shadow_alpha', 100)}
              onChange={(val) => updateDraftStyleInfo(p('shadow_alpha'), val)}
              sliderMax={100}
              step={1}
              disabled={disableShadow}
            />
            <SliderRow
              label="模糊度"
              sliderValue={v('shadow_blur', 0)}
              onChange={(val) => updateDraftStyleInfo(p('shadow_blur'), val)}
              sliderMax={20}
              step={0.1}
              disabled={disableShadow}
            />
            <SliderRow
              label="距离"
              sliderValue={v('shadow_depth', 0)}
              onChange={(val) => updateDraftStyleInfo(p('shadow_depth'), val)}
              sliderMax={20}
              step={0.1}
              disabled={disableShadow}
            />
            <SliderRow
              label="角度"
              sliderValue={v('shadow_angle', 315)}
              onChange={(val) => updateDraftStyleInfo(p('shadow_angle'), val)}
              sliderMax={360}
              step={1}
              disabled={disableShadow}
            />
          </div>
        </div>
      )}

      {!hideBackground && (
        <div
          className={`relative border-t border-slate-100 pt-4 ${disableBackground ? 'opacity-55' : ''}`}
          aria-disabled={disableBackground}
        >
          <div className="absolute right-0 top-4">
            {renderResetButton(resetBackgroundSection, Boolean(disableBackground))}
          </div>
          <SectionHeader icon="fa-solid fa-square" title="背景" disabled={disableBackground} />
          <div className="ml-1 space-y-4">
            <ColorRow
              label="颜色"
              colorValue={v('bg_color', '#000000')}
              onChange={(val) => updateDraftStyleInfo(p('bg_color'), val)}
              disabled={disableBackground}
            />
            <SliderRow
              label="不透明度"
              sliderValue={v('bg_opacity', 0)}
              onChange={(val) => updateDraftStyleInfo(p('bg_opacity'), val)}
              sliderMax={100}
              disabled={disableBackground}
            />
            <SliderRow
              label="宽度偏移"
              sliderValue={v('bg_width_offset', 0)}
              onChange={(val) => updateDraftStyleInfo(p('bg_width_offset'), val)}
              sliderMin={0}
              sliderMax={50}
              step={1}
              disabled={disableBackground}
            />
            <SliderRow
              label="高度偏移"
              sliderValue={v('bg_height_offset', 0)}
              onChange={(val) => updateDraftStyleInfo(p('bg_height_offset'), val)}
              sliderMin={0}
              sliderMax={50}
              step={1}
              disabled={disableBackground}
            />
            <SliderRow
              label="圆角"
              sliderValue={v('bg_radius', 12)}
              onChange={(val) => updateDraftStyleInfo(p('bg_radius'), val)}
              sliderMin={0}
              sliderMax={40}
              step={1}
              disabled={disableBackground}
            />
          </div>
        </div>
      )}

      {!hideAnimation && (
        <div className="relative border-t border-slate-100 pt-4">
          <h4 className="mb-3 flex items-center gap-2 pr-20 text-[13px] font-black text-slate-800">
            <i className="fa-solid fa-wand-magic-sparkles text-violet-400 text-xs"></i> 高级特效
          </h4>
          <div className="absolute right-0 top-4">
            {renderResetButton(resetAnimationSection)}
          </div>
          <div className="ml-1 space-y-3.5">
            <div className="flex items-center gap-3">
              <span className="w-16 text-[11px] font-bold text-slate-500">字幕动画</span>
              <select
                value={v('animation', 'none')}
                onChange={(event) => updateDraftStyleInfo(p('animation'), event.target.value)}
                className="h-9 flex-1 cursor-pointer appearance-none rounded-lg border border-slate-200 bg-white px-3 text-[12px] font-bold text-slate-700 focus:border-violet-500 focus:outline-none focus:ring-2 focus:ring-violet-500/20"
                style={SELECT_ARROW_STYLE}
              >
                {MAIN_SUBTITLE_ANIMATION_OPTIONS.map(option => (
                  <option key={option.value} value={option.value}>{option.label}</option>
                ))}
              </select>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
