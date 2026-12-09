import { useEffect, useMemo, useState } from 'react';
import { Loader2, RotateCcw, Save, ShieldAlert } from 'lucide-react';
import { listForbiddenWordDictionary, replaceForbiddenWordDictionary } from '../../../api/settings';
import { useBackendHealth } from '../../backend/BackendHealthContext';
import { useToast } from '../../feedback/ToastContext';

type Props = {
  onDirtyChange?: (dirty: boolean) => void;
};

function parseDictionaryWords(text: string): string[] {
  const seen = new Set<string>();
  const words: string[] = [];
  for (const raw of text.split(/\r?\n/)) {
    let cleaned = raw.trim();
    while (cleaned && '-*•·—'.includes(cleaned[0])) cleaned = cleaned.slice(1).trim();
    if (!cleaned || seen.has(cleaned)) continue;
    seen.add(cleaned);
    words.push(cleaned);
  }
  return words;
}

export default function ForbiddenDictionaryTabB({ onDirtyChange }: Props) {
  const { backendReady } = useBackendHealth();
  const { showError, showSuccess } = useToast();
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [text, setText] = useState('');
  const [savedWords, setSavedWords] = useState<string[]>([]);

  const parsedWords = useMemo(() => parseDictionaryWords(text), [text]);
  const dirty = useMemo(
    () => parsedWords.length !== savedWords.length || parsedWords.some((word, index) => word !== savedWords[index]),
    [parsedWords, savedWords],
  );

  useEffect(() => {
    onDirtyChange?.(backendReady === true && dirty);
  }, [backendReady, dirty, onDirtyChange]);

  useEffect(() => {
    if (backendReady !== true) {
      setLoading(false);
      return;
    }
    setLoading(true);
    void listForbiddenWordDictionary()
      .then((words) => {
        setSavedWords(words);
        setText(words.join('\n'));
      })
      .catch((error: unknown) => {
        showError(error instanceof Error ? error.message : '加载违禁词库失败');
      })
      .finally(() => setLoading(false));
  }, [backendReady, showError]);

  async function handleSave() {
    if (backendReady !== true) {
      showError('后端未启动，无法保存违禁词库');
      return;
    }
    setSaving(true);
    try {
      const saved = await replaceForbiddenWordDictionary(parsedWords);
      setSavedWords(saved);
      setText(saved.join('\n'));
      showSuccess('违禁词库已保存');
    } catch (error: unknown) {
      showError(error instanceof Error ? error.message : '保存违禁词库失败');
    } finally {
      setSaving(false);
    }
  }

  function resetFromSaved() {
    setText(savedWords.join('\n'));
  }

  if (loading) {
    return (
      <div className="flex flex-col items-center justify-center py-16 text-slate-400">
        <Loader2 size={28} className="mb-3 animate-spin text-violet-500" />
        <p className="text-sm">正在加载违禁词库...</p>
      </div>
    );
  }

  const canEdit = backendReady === true;

  return (
    <div className="flex min-h-0 flex-1 flex-col overflow-hidden rounded-xl border border-slate-200 bg-white shadow-sm">
      <div className="flex shrink-0 items-center justify-between border-b border-slate-100 px-6 py-4">
        <div className="flex min-w-0 items-center gap-3">
          <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-violet-50 text-violet-600">
            <ShieldAlert size={17} />
          </div>
          <div className="min-w-0">
            <h4 className="text-lg font-black text-slate-900">违禁词库</h4>
            <p className="mt-0.5 text-xs font-medium text-slate-500">一行一个词，保存时自动去重并清理前导符号。</p>
          </div>
          <span className="shrink-0 rounded-full border border-slate-200 bg-slate-50 px-2.5 py-1 text-xs font-bold text-slate-600">
            {parsedWords.length} 个词
          </span>
        </div>

        <div className="flex shrink-0 items-center gap-2">
          <button
            type="button"
            onClick={resetFromSaved}
            disabled={!dirty || saving}
            className="flex shrink-0 items-center gap-1.5 rounded-lg border border-transparent px-3 py-1.5 text-xs font-bold text-slate-500 transition hover:border-slate-200 hover:bg-slate-50 hover:text-slate-700 disabled:cursor-not-allowed disabled:opacity-50"
          >
            <RotateCcw size={13} />
            放弃修改
          </button>
          <button
            type="button"
            onClick={() => void handleSave()}
            disabled={!canEdit || !dirty || saving}
            className={`relative flex shrink-0 items-center gap-1.5 rounded-lg px-3.5 py-1.5 text-xs font-bold transition disabled:cursor-not-allowed ${
              dirty
                ? 'bg-violet-600 text-white shadow-sm hover:bg-violet-700 disabled:bg-violet-300'
                : 'border border-slate-200 bg-white text-slate-400 hover:border-slate-300 disabled:opacity-60'
            }`}
            title={dirty ? '保存修改' : '没有未保存的修改'}
          >
            {saving ? <Loader2 size={13} className="animate-spin" /> : <Save size={13} />}
            {saving ? '保存中' : '保存'}
            {dirty && (
              <span className="absolute -right-1 -top-1 h-2 w-2 rounded-full bg-rose-500 shadow-[0_0_0_3px_rgba(244,63,94,0.18)]" aria-hidden />
            )}
          </button>
        </div>
      </div>

      <div className="flex min-h-0 flex-1 flex-col p-6">
        <textarea
          value={text}
          onChange={(event) => setText(event.target.value)}
          disabled={!canEdit}
          placeholder={'每行一个违禁词，例如：\n稳赚不赔\n100%\n绝对'}
          className="min-h-[420px] flex-1 resize-none rounded-lg border border-slate-200 bg-slate-50 p-4 text-sm leading-7 text-slate-700 outline-none transition custom-scrollbar focus:border-violet-400 focus:bg-white focus:ring-2 focus:ring-violet-100 disabled:cursor-not-allowed disabled:bg-slate-100 disabled:text-slate-500"
        />
      </div>
    </div>
  );
}
