import { useEffect } from 'react'
import { BookOpen, X } from 'lucide-react'
import ModalPortal from '../feedback/ModalPortal'

type PolyphoneHelpModalProps = {
  open: boolean
  onClose: () => void
}

const chineseExamples = [
  { label: '重新', text: '我想CHONG2新录一遍。' },
  { label: '银行', text: '这家银HANG2今天人很多。' },
  { label: '重要', text: '这个角色很ZHONG4要。' },
  { label: '折本', text: '这单生意有点SHE2本。' },
]

export default function PolyphoneHelpModal({ open, onClose }: PolyphoneHelpModalProps) {
  useEffect(() => {
    if (!open) return
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.stopPropagation()
        onClose()
      }
    }
    window.addEventListener('keydown', handleKeyDown)
    return () => window.removeEventListener('keydown', handleKeyDown)
  }, [open, onClose])

  if (!open) return null

  return (
    <ModalPortal>
      <div className="fixed inset-0 z-[1200] flex items-center justify-center bg-slate-900/35 px-4 py-6 backdrop-blur-sm">
        <div className="flex max-h-[86vh] w-full max-w-2xl flex-col overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-2xl">
          <div className="flex items-start justify-between gap-4 border-b border-slate-100 px-6 py-5">
            <div className="min-w-0">
              <div className="flex items-center gap-2 text-base font-extrabold text-slate-900">
                <span className="flex h-8 w-8 items-center justify-center rounded-xl bg-violet-50 text-violet-600">
                  <BookOpen size={16} />
                </span>
                多音字用法
              </div>
              <p className="mt-1.5 text-xs leading-5 text-slate-500">
                当模型把中文多音字读错时，可以在文案里用拼音和声调数字指定读音。
              </p>
            </div>
            <button
              type="button"
              onClick={onClose}
              className="rounded-lg p-2 text-slate-400 transition hover:bg-slate-100 hover:text-slate-600"
              aria-label="关闭多音字说明"
            >
              <X size={16} />
            </button>
          </div>

          <div className="custom-scrollbar min-h-0 flex-1 overflow-y-auto px-6 py-5">
            <section className="rounded-xl border border-violet-100 bg-violet-50/60 px-4 py-3">
              <div className="text-sm font-extrabold text-slate-800">怎么写</div>
              <div className="mt-2 space-y-2 text-xs leading-5 text-slate-600">
                <p>把容易读错的那个字，直接替换成对应的拼音加声调数字。</p>
                <p>
                  声调数字：<span className="font-bold text-violet-700">1</span> 一声，
                  <span className="font-bold text-violet-700">2</span> 二声，
                  <span className="font-bold text-violet-700">3</span> 三声，
                  <span className="font-bold text-violet-700">4</span> 四声，
                  <span className="font-bold text-violet-700">5</span> 轻声。
                </p>
              </div>
            </section>

            <section className="mt-4">
              <div className="mb-2 text-sm font-extrabold text-slate-800">常用例子</div>
              <div className="grid gap-2 sm:grid-cols-2">
                {chineseExamples.map(example => (
                  <div key={example.text} className="rounded-xl border border-slate-200 bg-white px-3 py-2">
                    <div className="text-[11px] font-bold text-slate-400">{example.label}</div>
                    <div className="mt-1 rounded-lg bg-slate-50 px-2.5 py-2 font-mono text-[12px] font-bold text-slate-700">
                      {example.text}
                    </div>
                  </div>
                ))}
              </div>
            </section>

            <section className="mt-4 rounded-xl border border-slate-200 bg-slate-50 px-4 py-3">
              <div className="text-sm font-extrabold text-slate-800">注意</div>
              <ul className="mt-2 space-y-1.5 text-xs leading-5 text-slate-600">
                <li>只在读错的地方使用，不需要整篇文案都改成拼音。</li>
                <li>拼音用大写字母加声调数字，不要加空格、括号或中文声调符号，直接写成 <span className="font-mono font-bold text-slate-800">XING2</span>、<span className="font-mono font-bold text-slate-800">HANG2</span>、<span className="font-mono font-bold text-slate-800">ZHONG4</span> 这种格式。</li>
                <li>如果是英文专有名词，也可以用大写音素写在方括号里，例如 <span className="font-mono font-bold text-slate-800">[IH1 T]</span>，这是进阶用法。</li>
              </ul>
            </section>
          </div>

          <div className="flex justify-end border-t border-slate-100 px-6 py-4">
            <button
              type="button"
              onClick={onClose}
              className="rounded-xl bg-violet-500 px-5 py-2 text-sm font-bold text-white transition hover:bg-violet-600"
            >
              知道了
            </button>
          </div>
        </div>
      </div>
    </ModalPortal>
  )
}
