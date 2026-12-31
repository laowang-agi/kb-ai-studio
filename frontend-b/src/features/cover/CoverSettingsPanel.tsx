import type { FontInfo, SubtitleTemplateStyle } from '../../api/subtitleTemplate'
import type { CoverStyleDraft, CustomCoverMode } from '../../api/cover'
import { DEFAULT_COVER_STYLE } from '../../api/cover'
import { RangeSliderField } from '../controls/RangeSliderField'
import { StyleEditorGroup } from '../subtitle/SubtitleStyleEditor'
import { mapCoverStyleToSubtitleStyle } from './coverShared'

const DEFAULT_COVER_SUBTITLE_STYLE = mapCoverStyleToSubtitleStyle(DEFAULT_COVER_STYLE)

type CoverSettingsPanelProps = {
  variant?: 'full' | 'sourceOnly' | 'styleOnly'
  className?: string
  disabled?: boolean
  styleDisabled?: boolean
  styleTitle?: string
  hasTextLayer?: boolean
  styleContentScrollable?: boolean
  hasCustomCover: boolean
  customCoverMode: CustomCoverMode
  onCustomCoverModeChange: (mode: CustomCoverMode) => void
  onClearCustomCover: () => void
  customCoverName: string
  uploading: boolean
  fontList: FontInfo[]
  style: CoverStyleDraft
  imageBlurStrength?: number
  onStyleChange: <K extends keyof CoverStyleDraft>(key: K, value: CoverStyleDraft[K]) => void
  onImageBlurChange?: (value: number) => void
  onUploadRequested: () => void
}

export function CoverSettingsPanel({
  variant = 'full',
  className = '',
  disabled = false,
  styleDisabled = false,
  styleTitle = '',
  hasTextLayer = true,
  styleContentScrollable = true,
  hasCustomCover,
  customCoverMode,
  onCustomCoverModeChange,
  onClearCustomCover,
  customCoverName,
  uploading,
  fontList,
  style,
  imageBlurStrength,
  onStyleChange,
  onImageBlurChange,
  onUploadRequested,
}: CoverSettingsPanelProps) {
  const showSource = variant !== 'styleOnly'
  const showStyle = variant !== 'sourceOnly'
  const canEditText = !disabled && !styleDisabled && hasTextLayer && (!hasCustomCover || customCoverMode === 'overlay_text')
  const canAdjustImageBlur = !disabled && (!hasCustomCover || customCoverMode === 'overlay_text')
  const subtitleStyle = mapCoverStyleToSubtitleStyle(style)
  const pureImageMode = customCoverMode === 'image_only'

  const updateFromSubtitleField = (field: string, value: unknown) => {
    if (field === 'font_name') onStyleChange('font', String(value || DEFAULT_COVER_STYLE.font))
    if (field === 'font_size') onStyleChange('font_size', Number(value ?? DEFAULT_COVER_STYLE.font_size))
    if (field === 'align') onStyleChange('align', String(value || DEFAULT_COVER_STYLE.align))
    if (field === 'angle') onStyleChange('angle', Number(value ?? DEFAULT_COVER_STYLE.angle))
    if (field === 'letter_spacing') onStyleChange('letter_spacing', Number(value ?? DEFAULT_COVER_STYLE.letter_spacing))
    if (field === 'margin_lr') onStyleChange('left_margin', Number(value ?? DEFAULT_COVER_STYLE.left_margin))
    if (field === 'is_vertical') onStyleChange('is_vertical', Boolean(value))
    if (field === 'position_x') onStyleChange('position_x', Number(value ?? DEFAULT_COVER_STYLE.position_x))
    if (field === 'position_y') {
      const nextY = Number(value ?? DEFAULT_COVER_STYLE.position_y)
      onStyleChange('position_y', nextY)
      onStyleChange('bottom_margin', Math.max(0, Math.round(960 - nextY)))
    }
    if (field === 'font_color') onStyleChange('font_color', String(value || DEFAULT_COVER_STYLE.font_color))
    if (field === 'stroke_color') onStyleChange('stroke_color', String(value || DEFAULT_COVER_STYLE.stroke_color))
    if (field === 'stroke_width') onStyleChange('stroke_width', Number(value ?? DEFAULT_COVER_STYLE.stroke_width))
    if (field === 'shadow_color') onStyleChange('shadow_color', String(value || DEFAULT_COVER_STYLE.shadow_color))
    if (field === 'shadow_alpha') onStyleChange('shadow_alpha', Number(value ?? DEFAULT_COVER_STYLE.shadow_alpha))
    if (field === 'shadow_depth') onStyleChange('shadow_depth', Number(value ?? DEFAULT_COVER_STYLE.shadow_depth))
    if (field === 'shadow_blur') onStyleChange('shadow_blur', Number(value ?? DEFAULT_COVER_STYLE.shadow_blur))
    if (field === 'shadow_angle') onStyleChange('shadow_angle', Number(value ?? DEFAULT_COVER_STYLE.shadow_angle))
    if (field === 'bg_color') onStyleChange('bg_color', String(value || DEFAULT_COVER_STYLE.bg_color))
    if (field === 'bg_opacity') onStyleChange('bg_opacity', Number(value ?? DEFAULT_COVER_STYLE.bg_opacity))
    if (field === 'bg_width_offset') onStyleChange('bg_width_offset', Number(value ?? DEFAULT_COVER_STYLE.bg_width_offset))
    if (field === 'bg_height_offset') onStyleChange('bg_height_offset', Number(value ?? DEFAULT_COVER_STYLE.bg_height_offset))
    if (field === 'bg_radius') onStyleChange('bg_radius', Number(value ?? DEFAULT_COVER_STYLE.bg_radius))
    if (field === 'bold') onStyleChange('bold', Boolean(value))
    if (field === 'italic') onStyleChange('italic', Boolean(value))
  }

  const applySubtitleUpdates = (updates: Partial<SubtitleTemplateStyle>) => {
    Object.entries(updates).forEach(([field, value]) => {
      updateFromSubtitleField(field, value)
    })
  }

  const rootSurfaceClass = variant === 'styleOnly'
    ? 'rounded-xl border border-gray-200 bg-white'
    : variant === 'sourceOnly'
      ? ''
      : ''

  return (
    <div
      className={`${rootSurfaceClass} flex min-h-0 flex-col ${styleContentScrollable ? 'overflow-hidden' : 'overflow-visible'} ${variant === 'sourceOnly' || !styleContentScrollable ? '' : 'h-full'} ${
        disabled ? 'opacity-60' : ''
      } ${className}`.trim()}
    >
      {showSource ? (
        <div
          className={`shrink-0 px-3 py-3 ${showStyle ? 'border-b border-gray-100 md:px-4' : ''} ${
            disabled ? 'pointer-events-none' : ''
          }`}
        >
          <div className="flex items-center justify-between gap-3">
            <div className="min-w-0">
              <div className="flex items-center gap-2 text-[13px] font-black text-gray-900">
                <i className="fa-regular fa-image text-[12px] text-violet-500"></i>
                封面来源
              </div>
              <p className="mt-0.5 text-[11px] leading-4 text-gray-400">
                默认取视频第一帧，也支持上传自定义封面。
              </p>
            </div>
          </div>

          <div className="mt-3 rounded-xl border border-gray-200 bg-white p-2.5 shadow-[0_8px_20px_rgba(15,23,42,0.03)]">
            <div className="flex items-center justify-between gap-3">
              <div className="flex min-w-0 items-center gap-2.5">
                <span className={`flex h-9 w-9 shrink-0 items-center justify-center rounded-xl ${hasCustomCover ? 'bg-violet-50 text-violet-600' : 'bg-slate-100 text-slate-500'}`}>
                  <i className={`fa-solid ${hasCustomCover ? 'fa-image' : 'fa-film'} text-[13px]`}></i>
                </span>
                <div className="min-w-0">
                  <div className="flex min-w-0 items-center gap-1.5">
                    <span className="truncate text-[12px] font-black text-gray-800">
                      {hasCustomCover ? '自定义封面' : '视频第一帧'}
                    </span>
                    <span className={`rounded-md px-1.5 py-0.5 text-[10px] font-black ${hasCustomCover ? 'bg-violet-50 text-violet-600' : 'bg-emerald-50 text-emerald-600'}`}>
                      当前
                    </span>
                  </div>
                  <p className="mt-0.5 truncate text-[10px] font-medium text-gray-400">
                    {hasCustomCover ? customCoverName || '已上传自定义图片' : '自动使用上一环节视频画面'}
                  </p>
                </div>
              </div>
              <button
                type="button"
                disabled={disabled || uploading}
                onClick={onUploadRequested}
                className="inline-flex h-8 shrink-0 items-center gap-1.5 rounded-lg border border-gray-200 bg-white px-2.5 text-[11px] font-black text-gray-600 transition hover:border-purple-300 hover:bg-purple-50 hover:text-purple-700 disabled:cursor-not-allowed disabled:opacity-60"
              >
                <i className={`fa-solid ${uploading ? 'fa-spinner fa-spin' : 'fa-upload'} text-[10px]`}></i>
                {uploading ? '上传中' : hasCustomCover ? '替换' : '上传'}
              </button>
            </div>

            {hasCustomCover ? (
              <div className="mt-2 flex items-center justify-between gap-3 rounded-lg bg-slate-50 px-2 py-1.5 text-[11px]">
                <button
                  type="button"
                  disabled={disabled}
                  onClick={onClearCustomCover}
                  className="inline-flex items-center gap-1.5 font-bold text-gray-500 transition hover:text-purple-700 disabled:cursor-not-allowed disabled:opacity-60"
                >
                  <i className="fa-solid fa-rotate-left text-[10px]"></i>
                  恢复视频第一帧
                </button>
                <label className="inline-flex shrink-0 cursor-pointer items-center gap-2 font-bold text-gray-600">
                  <span>{pureImageMode ? '仅用图片' : '叠加标题'}</span>
                  <span className="relative inline-flex h-6 w-11 items-center p-0.5">
                    <input
                      type="checkbox"
                      checked={pureImageMode}
                      disabled={disabled}
                      onChange={(event) => onCustomCoverModeChange(event.target.checked ? 'image_only' : 'overlay_text')}
                      className="peer sr-only"
                    />
                    <span className="absolute inset-0 rounded-full bg-gray-200 transition peer-checked:bg-purple-500"></span>
                    <span className="relative h-5 w-5 rounded-full border border-gray-300 bg-white shadow-sm transition peer-checked:translate-x-5 peer-checked:border-white"></span>
                  </span>
                </label>
              </div>
            ) : null}
          </div>

          <div className={`mt-3 ${canAdjustImageBlur ? '' : 'opacity-50'}`}>
            <RangeSliderField
              label="底图模糊"
              value={imageBlurStrength ?? style.image_blur_strength}
              min={0}
              max={100}
              step={1}
              defaultValue={DEFAULT_COVER_STYLE.image_blur_strength}
              onChange={(value) => onImageBlurChange ? onImageBlurChange(value) : onStyleChange('image_blur_strength', value)}
              disabled={!canAdjustImageBlur}
            />
          </div>
        </div>
      ) : null}

      {showStyle ? (
        <>
          <div className="shrink-0 border-b border-gray-100 px-3 py-3">
            <div className="flex items-center gap-2 text-[13px] font-black text-gray-900">
              <i className="fa-solid fa-font text-[12px] text-violet-500"></i>
              {styleTitle ? `文字样式 · ${styleTitle}` : '封面文字设置'}
            </div>
            <p className="mt-0.5 truncate text-[11px] text-gray-400">字体、描边、阴影和位置会实时同步到左侧预览。</p>
          </div>
          <div
            className={`${styleContentScrollable ? 'min-h-0 flex-1 overflow-y-auto overflow-x-hidden pr-2 custom-scrollbar' : 'overflow-visible'} px-4 py-3 ${
              canEditText ? '' : 'pointer-events-none opacity-50'
            }`}
          >
            {hasTextLayer ? (
              <div className="min-w-0 pr-2">
                <StyleEditorGroup
                  prefix=""
                  style={subtitleStyle}
                  updateDraftStyleInfo={updateFromSubtitleField}
                  applyDraftStyleUpdates={applySubtitleUpdates}
                  hideAnimation
                  hideCaptionOnlyControls
                  fontList={fontList}
                  defaultStyle={DEFAULT_COVER_SUBTITLE_STYLE}
                />
              </div>
            ) : (
              <div className="rounded-xl border border-dashed border-slate-200 bg-slate-50 px-3 py-6 text-center text-[11px] font-bold text-slate-400">
                请先添加或选择一个文字图层
              </div>
            )}
          </div>
        </>
      ) : null}
    </div>
  )
}
