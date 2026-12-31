import { useMemo, useState } from 'react'
import { Search, X } from 'lucide-react'
import type { TTSLanguageOption } from '../../api/tts'
import ModalPortal from '../feedback/ModalPortal'

const COMMON_LANGUAGE_NAMES = ['English', 'Japanese', 'Korean', 'German', 'Spanish', 'French', 'Italian', 'Russian']
const COMMON_LANGUAGE_ORDER = ['Chinese', ...COMMON_LANGUAGE_NAMES]

const COMMON_LANGUAGE_RANKS: Record<string, number> = {
  zh: 0,
  chinese: 0,
  en: 1,
  english: 1,
  ja: 2,
  japanese: 2,
  ko: 3,
  korean: 3,
  de: 4,
  german: 4,
  es: 5,
  spanish: 5,
  fr: 6,
  french: 6,
  it: 7,
  italian: 7,
  ru: 8,
  russian: 8,
}

const COMMON_LABELS: Record<string, string> = {
  Chinese: '中文',
  English: '英文',
  Japanese: '日语',
  Korean: '韩语',
  German: '德语',
  Spanish: '西班牙语',
  French: '法语',
  Italian: '意大利语',
  Russian: '俄语',
}

const LANGUAGE_NAME_OVERRIDES: Record<string, string> = {
  zh: '中文',
  chinese: '中文',
  en: '英语',
  english: '英语',
  ja: '日语',
  japanese: '日语',
  ko: '韩语',
  korean: '韩语',
  de: '德语',
  german: '德语',
  es: '西班牙语',
  spanish: '西班牙语',
  fr: '法语',
  french: '法语',
  it: '意大利语',
  italian: '意大利语',
  ru: '俄语',
  russian: '俄语',
  ab: '阿布哈西亚语',
  abkhazian: '阿布哈西亚语',
  af: '南非荷兰语',
  afrikaans: '南非荷兰语',
  am: '阿姆哈拉语',
  amharic: '阿姆哈拉语',
  ar: '阿拉伯语',
  arabic: '阿拉伯语',
  hy: '亚美尼亚语',
  armenian: '亚美尼亚语',
  as: '阿萨姆语',
  assamese: '阿萨姆语',
  asturian: '阿斯图里亚斯语',
  az: '阿塞拜疆语',
  azerbaijani: '阿塞拜疆语',
  sq: '阿尔巴尼亚语',
  albanian: '阿尔巴尼亚语',
  pt: '葡萄牙语',
  portuguese: '葡萄牙语',
  tr: '土耳其语',
  turkish: '土耳其语',
  pl: '波兰语',
  polish: '波兰语',
  ca: '加泰罗尼亚语',
  catalan: '加泰罗尼亚语',
  nl: '荷兰语',
  dutch: '荷兰语',
  id: '印尼语',
  indonesian: '印尼语',
  sv: '瑞典语',
  swedish: '瑞典语',
  hi: '印地语',
  hindi: '印地语',
  fi: '芬兰语',
  finnish: '芬兰语',
  vi: '越南语',
  vietnamese: '越南语',
  he: '希伯来语',
  hebrew: '希伯来语',
  uk: '乌克兰语',
  ukrainian: '乌克兰语',
  el: '希腊语',
  greek: '希腊语',
  ms: '马来语',
  malay: '马来语',
  cs: '捷克语',
  czech: '捷克语',
  ro: '罗马尼亚语',
  romanian: '罗马尼亚语',
  da: '丹麦语',
  danish: '丹麦语',
  hu: '匈牙利语',
  hungarian: '匈牙利语',
  ta: '泰米尔语',
  tamil: '泰米尔语',
  no: '挪威语',
  norwegian: '挪威语',
  th: '泰语',
  thai: '泰语',
  ur: '乌尔都语',
  urdu: '乌尔都语',
  hr: '克罗地亚语',
  croatian: '克罗地亚语',
  bg: '保加利亚语',
  bulgarian: '保加利亚语',
  lt: '立陶宛语',
  lithuanian: '立陶宛语',
}

const FALLBACK_LANGUAGES: TTSLanguageOption[] = [
  { code: 'Chinese', id: 'zh', name: '中文', english_name: 'chinese' },
  { code: 'English', id: 'en', name: 'English', english_name: 'english', common: true },
  { code: 'Japanese', id: 'ja', name: 'Japanese', english_name: 'japanese', common: true },
  { code: 'Korean', id: 'ko', name: 'Korean', english_name: 'korean', common: true },
  { code: 'German', id: 'de', name: 'German', english_name: 'german', common: true },
  { code: 'Spanish', id: 'es', name: 'Spanish', english_name: 'spanish', common: true },
  { code: 'French', id: 'fr', name: 'French', english_name: 'french', common: true },
  { code: 'Italian', id: 'it', name: 'Italian', english_name: 'italian', common: true },
  { code: 'Russian', id: 'ru', name: 'Russian', english_name: 'russian', common: true },
]

type Props = {
  value: string
  languages: TTSLanguageOption[]
  disabled?: boolean
  accent?: 'violet' | 'pink'
  compact?: boolean
  onChange: (value: string) => void
}

export function normalizeLanguageKey(value: string) {
  return String(value || '').trim().toLowerCase()
}

type IntlDisplayNamesFactory = {
  new(locales: string | string[], options: { type: 'language' }): {
    of(code: string): string | undefined
  }
}

const LanguageDisplayNames = (Intl as unknown as { DisplayNames?: IntlDisplayNamesFactory }).DisplayNames
const zhLanguageNames = LanguageDisplayNames ? new LanguageDisplayNames(['zh-CN'], { type: 'language' }) : null

function hasChineseText(value: string) {
  return /[\u4e00-\u9fff]/.test(value)
}

function getIntlChineseLanguageName(key: string) {
  if (!zhLanguageNames || !/^[a-z]{2,3}(-[a-z0-9]+)*$/i.test(key)) return ''
  try {
    const display = zhLanguageNames.of(key)
    return display && display !== key && hasChineseText(display) ? display : ''
  } catch {
    return ''
  }
}

function getLanguageKeys(option: Pick<TTSLanguageOption, 'code' | 'id' | 'name' | 'english_name'>) {
  return [option.id, option.code, option.english_name, option.name]
    .map(value => normalizeLanguageKey(value || ''))
    .filter(Boolean)
}

function getKnownChineseLanguageName(option: Pick<TTSLanguageOption, 'code' | 'id' | 'name' | 'english_name'>) {
  const keys = [option.id, option.code, option.english_name, option.name]
    .map(value => normalizeLanguageKey(value || ''))
    .filter(Boolean)

  for (const key of keys) {
    const override = LANGUAGE_NAME_OVERRIDES[key]
    if (override) return override
  }

  for (const key of keys) {
    const display = getIntlChineseLanguageName(key)
    if (display) return display
  }

  if (hasChineseText(option.name)) return option.name
  return ''
}

function lookupChineseLanguageName(option: TTSLanguageOption) {
  const knownName = getKnownChineseLanguageName(option)
  if (knownName) return knownName
  return option.name.endsWith('语') ? option.name : `${option.name}语`
}

export function getOmniVoiceLanguageDisplay(option: Pick<TTSLanguageOption, 'code' | 'id' | 'name' | 'english_name'>) {
  const primary = lookupChineseLanguageName(option)
  const code = option.id || option.code
  const englishName = option.english_name && option.english_name !== option.name ? option.english_name : option.name
  const secondary = [englishName, code].filter(Boolean).join(' · ')
  return {
    primary,
    secondary,
    searchText: `${primary} ${secondary} ${option.code} ${option.id || ''}`,
  }
}

function normalizeLanguageOptions(languages: TTSLanguageOption[]) {
  const merged = [...languages, ...FALLBACK_LANGUAGES]
  const byCode = new Map<string, TTSLanguageOption>()

  for (const item of merged) {
    const code = String(item.code || item.name || '').trim()
    if (!code) continue
    const key = normalizeLanguageKey(code)
    if (!byCode.has(key)) {
      byCode.set(key, {
        code,
        id: item.id,
        name: item.name || code,
        english_name: item.english_name,
        common: COMMON_LANGUAGE_ORDER.some(name => normalizeLanguageKey(name) === key) || item.common,
      })
    }
  }

  return Array.from(byCode.values()).sort(compareLanguageOptions)
}

function getCommonLanguageRank(option: TTSLanguageOption) {
  for (const key of getLanguageKeys(option)) {
    const rank = COMMON_LANGUAGE_RANKS[key]
    if (rank !== undefined) return rank
  }
  return Number.POSITIVE_INFINITY
}

function compareLanguageOptions(a: TTSLanguageOption, b: TTSLanguageOption) {
  const commonRankA = getCommonLanguageRank(a)
  const commonRankB = getCommonLanguageRank(b)
  const commonDiff = commonRankA - commonRankB
  if (Number.isFinite(commonDiff) && commonDiff !== 0) return commonDiff
  if (Number.isFinite(commonRankA) !== Number.isFinite(commonRankB)) {
    return Number.isFinite(commonRankA) ? -1 : 1
  }

  const knownA = Boolean(getKnownChineseLanguageName(a))
  const knownB = Boolean(getKnownChineseLanguageName(b))
  if (knownA !== knownB) return knownA ? -1 : 1

  const displayA = getOmniVoiceLanguageDisplay(a)
  const displayB = getOmniVoiceLanguageDisplay(b)
  return displayA.primary.localeCompare(displayB.primary, 'zh-CN')
    || a.name.localeCompare(b.name)
}

function displayCommonLabel(option: TTSLanguageOption) {
  return COMMON_LABELS[option.code] || COMMON_LABELS[option.name] || getOmniVoiceLanguageDisplay(option).primary
}

export default function OmniVoiceLanguagePicker({
  value,
  languages,
  disabled = false,
  accent = 'violet',
  compact = false,
  onChange,
}: Props) {
  const [open, setOpen] = useState(false)
  const [query, setQuery] = useState('')
  const options = useMemo(() => normalizeLanguageOptions(languages), [languages])
  const activeCode = normalizeLanguageKey(value)
  const selected = options.find(item => normalizeLanguageKey(item.code) === activeCode || normalizeLanguageKey(item.id || '') === activeCode) ?? null
  const activeLanguageCode = normalizeLanguageKey(selected?.code || value)
  const commonOptions = COMMON_LANGUAGE_NAMES
    .map(name => options.find(item => normalizeLanguageKey(item.code) === normalizeLanguageKey(name)) ?? FALLBACK_LANGUAGES.find(item => item.code === name))
    .filter(Boolean) as TTSLanguageOption[]
  const moreSelected = Boolean(selected && !COMMON_LANGUAGE_NAMES.some(name => normalizeLanguageKey(name) === normalizeLanguageKey(selected.code)))
  const accentClasses = accent === 'pink'
    ? {
      active: 'border-pink-300 bg-pink-50 text-pink-700',
      idle: 'border-slate-200 bg-white text-slate-600 hover:border-pink-200 hover:bg-pink-50/40',
      text: 'text-pink-600',
      ring: 'focus:border-pink-400 focus:ring-pink-500/20',
      button: 'bg-pink-500 hover:bg-pink-600',
    }
    : {
      active: 'border-violet-300 bg-violet-50 text-violet-700',
      idle: 'border-slate-200 bg-white text-slate-600 hover:border-violet-200 hover:bg-violet-50/40',
      text: 'text-violet-600',
      ring: 'focus:border-violet-400 focus:ring-violet-500/20',
      button: 'bg-violet-500 hover:bg-violet-600',
    }

  const normalizedQuery = query.trim().toLowerCase()
  const filteredOptions = normalizedQuery
    ? options.filter(item => {
      const source = getOmniVoiceLanguageDisplay(item).searchText.toLowerCase()
      return source.includes(normalizedQuery)
    })
    : options

  function selectLanguage(code: string) {
    onChange(code)
    setOpen(false)
    setQuery('')
  }

  return (
    <div>
      <div className="mb-1.5 flex items-center justify-between gap-2">
        <div className="text-[11px] font-bold text-slate-500">朗读语种</div>
        {selected ? <div className={`text-[10px] font-bold ${accentClasses.text}`}>{getOmniVoiceLanguageDisplay(selected).primary}</div> : null}
      </div>
      <div className={`flex flex-wrap ${compact ? 'gap-1.5' : 'gap-2'}`}>
        <button
          type="button"
          disabled={disabled}
          onClick={() => onChange('')}
          className={`rounded-lg border px-2.5 py-1 text-[11px] font-bold transition disabled:cursor-not-allowed disabled:opacity-60 ${!activeCode ? accentClasses.active : accentClasses.idle}`}
        >
          自动
        </button>
        {commonOptions.map(option => (
          <button
            key={option.code}
            type="button"
            disabled={disabled}
            onClick={() => onChange(option.code)}
            className={`rounded-lg border px-2.5 py-1 text-[11px] font-bold transition disabled:cursor-not-allowed disabled:opacity-60 ${activeLanguageCode === normalizeLanguageKey(option.code) ? accentClasses.active : accentClasses.idle}`}
          >
            {displayCommonLabel(option)}
          </button>
        ))}
        <button
          type="button"
          disabled={disabled}
          onClick={() => setOpen(true)}
          className={`rounded-lg border px-2.5 py-1 text-[11px] font-bold transition disabled:cursor-not-allowed disabled:opacity-60 ${moreSelected ? accentClasses.active : accentClasses.idle}`}
        >
          {moreSelected && selected ? `更多：${getOmniVoiceLanguageDisplay(selected).primary}` : '更多'}
        </button>
      </div>
      <div className="mt-1.5 text-[10px] leading-4 text-slate-400">
        默认自动识别；指定语种时，请让文案内容与所选语种一致。
      </div>

      {open ? (
        <ModalPortal>
          <div className="fixed inset-0 z-[1000] flex items-center justify-center bg-slate-900/35 px-4 py-6 backdrop-blur-sm">
            <div className="flex max-h-[82vh] w-full max-w-2xl flex-col overflow-hidden rounded-2xl bg-white shadow-2xl">
              <div className="flex items-center justify-between border-b border-slate-100 px-5 py-4">
                <div>
                  <div className="text-sm font-extrabold text-slate-800">选择朗读语种</div>
                  <div className="mt-0.5 text-xs text-slate-400">这里是官方全量语种列表，共 {options.length} 个。</div>
                </div>
                <button
                  type="button"
                  onClick={() => setOpen(false)}
                  className="rounded-lg p-2 text-slate-400 transition hover:bg-slate-100 hover:text-slate-600"
                  aria-label="关闭语种选择"
                >
                  <X size={16} />
                </button>
              </div>
              <div className="border-b border-slate-100 px-5 py-3">
                <div className="relative">
                  <Search size={14} className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-slate-300" />
                  <input
                    value={query}
                    onChange={event => setQuery(event.target.value)}
                    placeholder="搜索中文名、语种或代码"
                    className={`h-10 w-full rounded-xl border border-slate-200 bg-slate-50 pl-9 pr-3 text-sm text-slate-700 outline-none transition focus:ring-2 ${accentClasses.ring}`}
                  />
                </div>
              </div>
              <div className="custom-scrollbar min-h-0 flex-1 overflow-y-auto px-5 py-4">
                <div className="grid grid-cols-2 gap-2 sm:grid-cols-3">
                  <button
                    type="button"
                    onClick={() => selectLanguage('')}
                    className={`min-h-[58px] rounded-xl border px-3 py-2 text-left transition ${!activeCode ? accentClasses.active : accentClasses.idle}`}
                  >
                    <div className="text-sm font-bold leading-5">自动</div>
                    <div className="mt-0.5 text-[10px] font-medium leading-4 text-slate-400">auto</div>
                  </button>
                  {filteredOptions.map(option => {
                    const display = getOmniVoiceLanguageDisplay(option)
                    return (
                      <button
                        key={option.code}
                        type="button"
                        onClick={() => selectLanguage(option.code)}
                        className={`min-h-[58px] rounded-xl border px-3 py-2 text-left transition ${activeLanguageCode === normalizeLanguageKey(option.code) ? accentClasses.active : accentClasses.idle}`}
                      >
                        <div className="text-sm font-bold leading-5">{display.primary}</div>
                        <div className="mt-0.5 truncate text-[10px] font-medium leading-4 text-slate-400">{display.secondary}</div>
                      </button>
                    )
                  })}
                </div>
                {filteredOptions.length === 0 ? (
                  <div className="py-10 text-center text-sm text-slate-400">没有匹配的语种</div>
                ) : null}
              </div>
              <div className="flex justify-end border-t border-slate-100 px-5 py-3">
                <button
                  type="button"
                  onClick={() => setOpen(false)}
                  className={`rounded-xl px-5 py-2 text-sm font-bold text-white transition ${accentClasses.button}`}
                >
                  完成
                </button>
              </div>
            </div>
          </div>
        </ModalPortal>
      ) : null}
    </div>
  )
}
