import type { FontInfo, SubtitleTemplateStyle } from '../../api/subtitleTemplate'
import { StyleEditorGroup } from './SubtitleStyleEditor'
import { TITLE_SUBTITLE_ANIMATION_OPTIONS } from './subtitleAnimationOptions'
import { DEFAULT_SUBTITLE_STYLE } from './subtitleShared'

type SubtitleStyleSettingsTab = 'basic' | 'title' | 'highlight'

type SubtitleStyleSettingsPanelProps = {
  style: SubtitleTemplateStyle
  fontList: FontInfo[]
  activeTab: SubtitleStyleSettingsTab
  onTabChange: (tab: SubtitleStyleSettingsTab) => void
  selectedLayer?: 'main' | 'title' | null
  keywordsExtracting?: boolean
  updateDraftStyleInfo: (field: string, value: any) => void
  applyDraftStyleUpdates: (updates: Partial<SubtitleTemplateStyle>) => void
}

export default function SubtitleStyleSettingsPanel({
  style,
  fontList,
  activeTab,
  onTabChange,
  keywordsExtracting,
  updateDraftStyleInfo,
  applyDraftStyleUpdates,
}: SubtitleStyleSettingsPanelProps) {
  const numberValue = (value: unknown, fallback = 0) => {
    if (value === '' || value === undefined || value === null) return fallback
    const numeric = Number(value)
    return Number.isFinite(numeric) ? numeric : fallback
  }
  const titleEnabled = Boolean(style.title_enable)
  const highlightEnabled = Boolean(style.keyword_enable)
  const toggleTitleEnabled = () => {
    if (titleEnabled) {
      updateDraftStyleInfo('title_enable', false)
      return
    }
    applyDraftStyleUpdates({
      title_enable: true,
      title_align: DEFAULT_SUBTITLE_STYLE.title_align,
      title_position_x: DEFAULT_SUBTITLE_STYLE.title_position_x,
      title_position_y: DEFAULT_SUBTITLE_STYLE.title_position_y,
      title_angle: DEFAULT_SUBTITLE_STYLE.title_angle,
    })
  }
  const resetTitleDisplaySettings = () => {
    applyDraftStyleUpdates({
      title_start_time: DEFAULT_SUBTITLE_STYLE.title_start_time,
      title_duration: DEFAULT_SUBTITLE_STYLE.title_duration,
      title_animation: DEFAULT_SUBTITLE_STYLE.title_animation,
    })
  }

  return (
    <>
      <div className="mb-3 inline-flex w-full items-center gap-1 rounded-xl bg-slate-100 p-1 text-[12px] font-bold">
        {[
          { key: 'basic', label: '主字幕', icon: 'fa-closed-captioning' },
          { key: 'title', label: '标题', icon: 'fa-heading' },
          { key: 'highlight', label: '高亮', icon: 'fa-highlighter' },
        ].map((tab) => (
          <button
            key={tab.key}
            type="button"
            onClick={() => onTabChange(tab.key as SubtitleStyleSettingsTab)}
            className={`flex flex-1 items-center justify-center gap-1.5 rounded-lg px-2 py-1.5 transition ${
              activeTab === tab.key
                ? 'bg-white text-violet-700 shadow-sm'
                : 'text-slate-500 hover:text-slate-700'
            }`}
          >
            <i className={`fa-solid ${tab.icon} text-[11px]`}></i>
            {tab.label}
          </button>
        ))}
      </div>

      <div className="space-y-3.5">
        {activeTab === 'basic' ? (
          <StyleEditorGroup
            prefix=""
            style={style}
            updateDraftStyleInfo={updateDraftStyleInfo}
            applyDraftStyleUpdates={applyDraftStyleUpdates}
            disableShadow={highlightEnabled}
            disableBackground={highlightEnabled}
            fontList={fontList}
          />
        ) : null}

        {activeTab === 'title' ? (
          <>
            <div className="flex h-8 items-center justify-between rounded-lg border border-slate-200 bg-white px-2.5">
              <div className="flex items-center gap-1.5 text-[12px] font-bold text-slate-600">
                <i className="fa-solid fa-power-off text-violet-400 text-[10px]"></i> 启用标题字幕
              </div>
              <label className="relative inline-flex items-center cursor-pointer">
                <input
                  type="checkbox"
                  checked={titleEnabled}
                  onChange={toggleTitleEnabled}
                  className="sr-only peer"
                />
                <div className="h-5 w-9 rounded-full bg-slate-200 peer transition peer-checked:bg-violet-500 peer-focus:outline-none after:absolute after:left-[2px] after:top-[2px] after:h-4 after:w-4 after:rounded-full after:border after:border-slate-300 after:bg-white after:transition-all after:content-[''] peer-checked:after:translate-x-4 peer-checked:after:border-white"></div>
              </label>
            </div>
            {titleEnabled ? (
              <>
                <StyleEditorGroup
                  prefix="title_"
                  style={style}
                  updateDraftStyleInfo={updateDraftStyleInfo}
                  applyDraftStyleUpdates={applyDraftStyleUpdates}
                  hideAnimation
                  fontList={fontList}
                />
                <div className="relative border-t border-slate-100 pt-3">
                  <h4 className="mb-3 flex items-center gap-2 pr-20 text-[13px] font-black text-slate-800">
                    <i className="fa-solid fa-clock text-violet-400 text-xs"></i> 显示标题设置
                  </h4>
                  <button
                    type="button"
                    onClick={resetTitleDisplaySettings}
                    title="重置"
                    aria-label="重置"
                    className="absolute right-0 top-3 inline-flex h-7 w-7 items-center justify-center rounded-lg border border-slate-200 bg-white text-[11px] font-bold text-slate-500 transition hover:border-violet-200 hover:bg-violet-50 hover:text-violet-700"
                  >
                    <i className="fa-solid fa-rotate-left text-[10px]"></i>
                  </button>
                  <div className="ml-1 space-y-3.5">
                    <div className="flex items-center gap-4">
                      <span className="w-20 shrink-0 text-[11px] font-bold text-slate-500">开始时间</span>
                      <input
                        type="number"
                        min="0"
                        step="0.5"
                        value={numberValue(style.title_start_time, 0)}
                        onChange={(event) => updateDraftStyleInfo('title_start_time', Number(event.target.value))}
                        className="h-9 w-20 rounded-lg border border-slate-200 bg-white px-2 text-center text-[12px] font-bold text-slate-700 [appearance:textfield] focus:border-violet-500 focus:outline-none focus:ring-2 focus:ring-violet-500/20 [&::-webkit-inner-spin-button]:appearance-none [&::-webkit-outer-spin-button]:appearance-none"
                      />
                      <span className="text-[12px] font-bold text-slate-400">秒</span>
                    </div>
                    <div className="flex items-center gap-4">
                      <span className="w-20 shrink-0 text-[11px] font-bold text-slate-500">显示时长</span>
                      <input
                        type="number"
                        min="1"
                        step="0.5"
                        value={numberValue(style.title_duration, 5)}
                        onChange={(event) => updateDraftStyleInfo('title_duration', Number(event.target.value))}
                        className="h-9 w-20 rounded-lg border border-slate-200 bg-white px-2 text-center text-[12px] font-bold text-slate-700 [appearance:textfield] focus:border-violet-500 focus:outline-none focus:ring-2 focus:ring-violet-500/20 [&::-webkit-inner-spin-button]:appearance-none [&::-webkit-outer-spin-button]:appearance-none"
                      />
                      <span className="text-[12px] font-bold text-slate-400">秒</span>
                    </div>
                    <div className="flex items-center gap-4">
                      <span className="w-20 shrink-0 text-[11px] font-bold text-slate-500">入场动画</span>
                      <select
                        value={style.title_animation ?? 'none'}
                        onChange={(event) => updateDraftStyleInfo('title_animation', event.target.value)}
                        className="h-9 flex-1 cursor-pointer appearance-none rounded-lg border border-slate-200 bg-white px-3 text-[12px] font-bold text-slate-700 focus:border-violet-500 focus:outline-none focus:ring-2 focus:ring-violet-500/20"
                        style={{
                          backgroundImage:
                            'url("data:image/svg+xml,%3Csvg xmlns=\'http://www.w3.org/2000/svg\' width=\'12\' height=\'12\' viewBox=\'0 0 12 12\'%3E%3Cpath fill=\'%236b7280\' d=\'M3 5l3 3 3-3\'/%3E%3C/svg%3E")',
                          backgroundRepeat: 'no-repeat',
                          backgroundPosition: 'right 10px center',
                        }}
                      >
                        {TITLE_SUBTITLE_ANIMATION_OPTIONS.map(option => (
                          <option key={option.value} value={option.value}>{option.label}</option>
                        ))}
                      </select>
                    </div>
                  </div>
                </div>
              </>
            ) : (
              <div className="py-10 text-center text-sm text-slate-400">
                <i className="fa-solid fa-heading mb-4 block text-4xl text-slate-200"></i>
                标题字幕未启用
              </div>
            )}
          </>
        ) : null}

        {activeTab === 'highlight' ? (
          <>
            <div className="flex items-center justify-between rounded-xl border border-violet-100 bg-violet-50/50 px-3 py-2.5">
              <div className="flex items-center gap-2 text-[13px] font-bold text-slate-800">
                <i className="fa-solid fa-power-off text-violet-400 text-xs"></i> 启用重点高亮
              </div>
              <label className="relative inline-flex items-center cursor-pointer">
                <input
                  type="checkbox"
                  checked={highlightEnabled}
                  onChange={() => updateDraftStyleInfo('keyword_enable', !highlightEnabled)}
                  className="sr-only peer"
                />
                <div className="h-6 w-11 rounded-full bg-slate-200 peer peer-checked:bg-violet-500 peer-focus:outline-none after:absolute after:left-[2px] after:top-[2px] after:h-5 after:w-5 after:rounded-full after:border after:border-slate-300 after:bg-white after:transition-all after:content-[''] peer-checked:after:translate-x-full peer-checked:after:border-white"></div>
              </label>
            </div>
            {highlightEnabled ? (
              <>
                <div className="space-y-1.5 rounded-xl border border-violet-100 bg-violet-50/60 px-3.5 py-3">
                  <div className="flex items-center gap-1.5 text-xs font-bold text-violet-600">
                    <i className="fa-solid fa-wand-magic-sparkles" /> AI 自动提取关键词
                  </div>
                  {keywordsExtracting ? (
                    <div className="flex items-center gap-2 pt-1">
                      <i className="fa-solid fa-spinner fa-spin text-violet-500 text-xs" />
                      <span className="text-[11px] font-semibold text-violet-600">AI 正在分析字幕，提取关键词...</span>
                    </div>
                  ) : style.keywords && style.keywords.length > 0 ? (
                    <div className="flex flex-wrap gap-1.5 pt-1">
                      {style.keywords.map((kw, i) => (
                        <span key={i} className="inline-block rounded-md bg-violet-100 px-2 py-0.5 text-[11px] font-bold text-violet-700">{kw}</span>
                      ))}
                    </div>
                  ) : (
                    <p className="text-[11px] leading-relaxed text-slate-500">
                      开启后，AI 会自动从字幕文本中提取核心关键词并在预览和视频中高亮显示。
                    </p>
                  )}
                </div>
                <StyleEditorGroup
                  prefix="keyword_"
                  style={style}
                  updateDraftStyleInfo={updateDraftStyleInfo}
                  applyDraftStyleUpdates={applyDraftStyleUpdates}
                  hideLayout
                  hideAnimation
                  hideShadow
                  hideBackground
                  fontList={fontList}
                />
              </>
            ) : (
              <div className="py-10 text-center text-sm text-slate-400">
                <i className="fa-solid fa-highlighter mb-4 block text-4xl text-slate-200"></i>
                重点高亮未启用
              </div>
            )}
          </>
        ) : null}
      </div>
    </>
  )
}
