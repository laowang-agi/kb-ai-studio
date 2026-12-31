import { useState } from 'react';
import { Languages, Loader2, Search, X } from 'lucide-react';
import ModalPortal from '../../../../feedback/ModalPortal';
import type { StepStatus } from '../../../CreationContext';
import type { TargetLanguage, TranslationResult } from '../../../../../api/translation';
import { getOmniVoiceLanguageDisplay, normalizeLanguageKey } from '../../../../voice/OmniVoiceLanguagePicker';

type Props = {
  open: boolean;
  sourceText: string;
  languages: TargetLanguage[];
  selectedCode: string;
  status: StepStatus;
  result: TranslationResult | null;
  onChangeCode: (code: string) => void;
  onAccept: () => void;
  onClose: () => void;
};

const COMMON_LANGUAGE_KEYS = new Set(['zh', 'en', 'ja', 'ko', 'de', 'es', 'fr', 'it', 'ru']);

function languageMatchesCode(lang: TargetLanguage, code: string) {
  const normalized = normalizeLanguageKey(code);
  if (!normalized) return false;
  return [lang.code, lang.id, lang.name, lang.english_name]
    .some(value => normalizeLanguageKey(value || '') === normalized);
}

function isCommonLanguageTarget(lang: TargetLanguage) {
  if (lang.common) return true;
  return [lang.code, lang.id, lang.name, lang.english_name]
    .some(value => COMMON_LANGUAGE_KEYS.has(normalizeLanguageKey(value || '')));
}

export default function TranslationModal({
  open,
  sourceText,
  languages,
  selectedCode,
  status,
  result,
  onChangeCode,
  onAccept,
  onClose,
}: Props) {
  const [moreOpen, setMoreOpen] = useState(false);
  const [languageQuery, setLanguageQuery] = useState('');

  if (!open) return null;
  const processing = status === 'processing';
  const languageTargets = languages;
  const visibleLanguageTargets = languageTargets.filter(isCommonLanguageTarget);
  const selectedTarget = languages.find(lang => languageMatchesCode(lang, selectedCode));
  const moreSelected = Boolean(selectedTarget && !visibleLanguageTargets.some(lang => languageMatchesCode(lang, selectedCode)));
  const targetSummary = `支持全球 ${languageTargets.length || 9} 个语种`;
  const normalizedQuery = languageQuery.trim().toLowerCase();
  const filteredMoreTargets = normalizedQuery
    ? languageTargets.filter(lang => getOmniVoiceLanguageDisplay(lang).searchText.toLowerCase().includes(normalizedQuery))
    : languageTargets;

  function selectMoreLanguage(code: string) {
    onChangeCode(code);
    setMoreOpen(false);
    setLanguageQuery('');
  }

  const renderTargetButton = (lang: TargetLanguage) => {
    const active = languageMatchesCode(lang, selectedCode);
    return (
      <button
        key={`${lang.code}-${lang.id || ''}`}
        type="button"
        onClick={() => onChangeCode(lang.code)}
        disabled={processing}
        className={`rounded-full px-3 py-1.5 text-xs font-bold transition disabled:cursor-not-allowed disabled:opacity-50 ${
          active
            ? 'bg-violet-600 text-white shadow-sm shadow-violet-500/30'
            : 'bg-slate-100 text-slate-600 hover:bg-violet-50 hover:text-violet-700'
        }`}
      >
        {lang.name}
      </button>
    );
  };
  const selectedMoreLabel = selectedTarget ? getOmniVoiceLanguageDisplay(selectedTarget).primary : '';

  return (
    <ModalPortal>
      <div className="fixed inset-0 z-[120] flex items-center justify-center bg-black/50 p-4 backdrop-blur-sm" onClick={() => { if (!processing) onClose(); }}>
        <div
          className="flex max-h-[88vh] w-full max-w-[1040px] flex-col overflow-hidden rounded-2xl bg-white shadow-[0_30px_80px_rgba(15,23,42,0.25)]"
          onClick={e => e.stopPropagation()}
        >
          <div className="flex shrink-0 items-center justify-between border-b border-slate-100 px-6 py-4">
            <div className="flex items-center gap-2">
              <Languages size={20} className="text-violet-500" />
              <h3 className="text-lg font-black text-slate-900">翻译文案</h3>
              <span className="ml-2 text-xs text-slate-400">{targetSummary}</span>
            </div>
            <button
              type="button"
              onClick={onClose}
              disabled={processing}
              className="flex h-9 w-9 items-center justify-center rounded-full text-slate-400 transition hover:bg-slate-100 hover:text-slate-700 disabled:cursor-not-allowed disabled:opacity-40"
            >
              <X size={16} />
            </button>
          </div>

          <div className="shrink-0 border-b border-slate-100 px-6 py-3">
            <div className="space-y-3">
              {languages.length === 0 && <span className="text-xs italic text-slate-400">加载中...</span>}
              {languageTargets.length > 0 && (
                <div className="flex flex-wrap items-center gap-2">
                  <span className="mr-1 text-xs font-bold text-slate-500">目标语言：</span>
                  {visibleLanguageTargets.map(renderTargetButton)}
                  <button
                    type="button"
                    onClick={() => setMoreOpen(true)}
                    disabled={processing}
                    className={`rounded-full px-3 py-1.5 text-xs font-bold transition disabled:cursor-not-allowed disabled:opacity-50 ${
                      moreSelected
                        ? 'bg-violet-600 text-white shadow-sm shadow-violet-500/30'
                        : 'bg-slate-100 text-slate-600 hover:bg-violet-50 hover:text-violet-700'
                    }`}
                  >
                    {moreSelected ? `更多：${selectedMoreLabel}` : '更多'}
                  </button>
                </div>
              )}
            </div>
          </div>

          <div className="min-h-0 overflow-y-auto px-6 py-5">
            <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
              <div>
                <div className="mb-2 text-xs font-bold text-slate-500">原文</div>
                <div className="custom-scrollbar h-[clamp(180px,42vh,360px)] overflow-y-auto whitespace-pre-wrap rounded-xl border border-slate-200 bg-slate-50 p-4 text-sm leading-relaxed text-slate-700">
                  {sourceText}
                </div>
              </div>
              <div>
                <div className="mb-2 text-xs font-bold text-slate-500">
                  译文{result?.target_name ? ` · ${result.target_name}` : ''}
                </div>
                <div className="custom-scrollbar h-[clamp(180px,42vh,360px)] overflow-y-auto whitespace-pre-wrap rounded-xl border border-violet-200 bg-violet-50/30 p-4 text-sm leading-relaxed text-slate-800">
                  {processing ? (
                    <span className="flex items-center gap-2 italic text-violet-500"><Loader2 size={14} className="animate-spin" />翻译中，请稍候...</span>
                  ) : status === 'error' ? (
                    <span className="italic text-rose-500">翻译失败，请重试</span>
                  ) : (
                    result?.translated_text || <span className="italic text-slate-400">译文将显示在这里</span>
                  )}
                </div>
              </div>
            </div>
          </div>

          <div className="flex shrink-0 items-center justify-end gap-2 border-t border-slate-100 px-6 py-4">
            <button type="button" onClick={onClose} disabled={processing} className="rounded-lg border border-slate-200 px-4 py-2 text-sm font-bold text-slate-600 transition hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-50">
              取消
            </button>
            <button
              type="button"
              onClick={onAccept}
              disabled={status !== 'success' || !result?.translated_text}
              className="rounded-lg bg-gradient-to-r from-violet-500 to-purple-500 px-5 py-2 text-sm font-bold text-white shadow-[0_10px_24px_rgba(139,92,246,0.30)] transition hover:-translate-y-0.5 disabled:cursor-not-allowed disabled:opacity-50"
            >
              采用译文
            </button>
          </div>
        </div>
      </div>

      {moreOpen ? (
        <div className="fixed inset-0 z-[130] flex items-center justify-center bg-slate-900/35 px-4 py-6 backdrop-blur-sm" onClick={() => { if (!processing) setMoreOpen(false); }}>
          <div
            className="flex max-h-[82vh] w-full max-w-2xl flex-col overflow-hidden rounded-2xl bg-white shadow-2xl"
            onClick={event => event.stopPropagation()}
          >
            <div className="flex items-center justify-between border-b border-slate-100 px-5 py-4">
              <div>
                <div className="text-sm font-extrabold text-slate-800">选择目标语种</div>
                <div className="mt-0.5 text-xs text-slate-400">这里是官方全量语种列表，共 {languageTargets.length} 个。</div>
              </div>
              <button
                type="button"
                onClick={() => setMoreOpen(false)}
                disabled={processing}
                className="rounded-lg p-2 text-slate-400 transition hover:bg-slate-100 hover:text-slate-600 disabled:cursor-not-allowed disabled:opacity-40"
                aria-label="关闭目标语种选择"
              >
                <X size={16} />
              </button>
            </div>
            <div className="border-b border-slate-100 px-5 py-3">
              <div className="relative">
                <Search size={14} className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-slate-300" />
                <input
                  value={languageQuery}
                  onChange={event => setLanguageQuery(event.target.value)}
                  placeholder="搜索中文名、语种或代码"
                  disabled={processing}
                  className="h-10 w-full rounded-xl border border-slate-200 bg-slate-50 pl-9 pr-3 text-sm text-slate-700 outline-none transition focus:border-violet-400 focus:ring-2 focus:ring-violet-500/20 disabled:cursor-not-allowed disabled:opacity-60"
                />
              </div>
            </div>
            <div className="custom-scrollbar min-h-0 flex-1 overflow-y-auto px-5 py-4">
              <div className="grid grid-cols-2 gap-2 sm:grid-cols-3">
                {filteredMoreTargets.map(lang => {
                  const display = getOmniVoiceLanguageDisplay(lang);
                  const active = languageMatchesCode(lang, selectedCode);
                  return (
                    <button
                      key={`${lang.code}-${lang.id || ''}`}
                      type="button"
                      onClick={() => selectMoreLanguage(lang.code)}
                      disabled={processing}
                      className={`min-h-[58px] rounded-xl border px-3 py-2 text-left transition disabled:cursor-not-allowed disabled:opacity-50 ${
                        active
                          ? 'border-violet-300 bg-violet-50 text-violet-700'
                          : 'border-slate-200 bg-white text-slate-600 hover:border-violet-200 hover:bg-violet-50/40'
                      }`}
                    >
                      <div className="text-sm font-bold leading-5">{display.primary}</div>
                      <div className="mt-0.5 truncate text-[10px] font-medium leading-4 text-slate-400">{display.secondary}</div>
                    </button>
                  );
                })}
              </div>
              {filteredMoreTargets.length === 0 ? (
                <div className="py-10 text-center text-sm text-slate-400">没有匹配的语种</div>
              ) : null}
            </div>
            <div className="flex justify-end border-t border-slate-100 px-5 py-3">
              <button
                type="button"
                onClick={() => setMoreOpen(false)}
                disabled={processing}
                className="rounded-xl bg-violet-500 px-5 py-2 text-sm font-bold text-white transition hover:bg-violet-600 disabled:cursor-not-allowed disabled:opacity-50"
              >
                完成
              </button>
            </div>
          </div>
        </div>
      ) : null}
    </ModalPortal>
  );
}
