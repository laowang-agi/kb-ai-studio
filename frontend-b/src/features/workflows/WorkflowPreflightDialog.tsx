import { useEffect } from 'react'
import { AlertTriangle, ArrowRight, X } from 'lucide-react'
import type { WorkflowPreflightIssue } from '../../api/workflows'
import ModalPortal from '../feedback/ModalPortal'
import { resolvePreflightIssueStep } from './workflowPreflightPresentation'

export default function WorkflowPreflightDialog({
  issues,
  onClose,
  onJumpToStep,
}: {
  issues: WorkflowPreflightIssue[]
  onClose: () => void
  onJumpToStep?: (step: number) => void
}) {
  useEffect(() => {
    if (!issues.length) return undefined
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        onClose()
      }
    }
    window.addEventListener('keydown', handleKeyDown)
    return () => window.removeEventListener('keydown', handleKeyDown)
  }, [issues.length, onClose])

  if (!issues.length) return null

  return (
    <ModalPortal>
      <div className="fixed inset-0 z-[170] flex items-center justify-center bg-slate-950/45 px-4 backdrop-blur-sm" onMouseDown={onClose}>
        <div
          role="dialog"
          aria-modal="true"
          aria-labelledby="workflow-preflight-title"
          className="w-full max-w-xl overflow-hidden rounded-3xl border border-white/50 bg-white shadow-2xl"
          onMouseDown={(event) => event.stopPropagation()}
        >
          <header className="flex items-start gap-4 border-b border-slate-100 px-6 py-5">
            <span className="flex h-11 w-11 shrink-0 items-center justify-center rounded-2xl border border-amber-100 bg-amber-50 text-amber-600">
              <AlertTriangle size={20} />
            </span>
            <div className="min-w-0 flex-1">
              <h3 id="workflow-preflight-title" className="text-lg font-black text-slate-950">还不能添加任务</h3>
              <p className="mt-1 text-xs font-semibold leading-5 text-slate-500">请按下面提示补齐当前项目设置，点击右侧按钮可直接跳到对应步骤。</p>
            </div>
            <button type="button" onClick={onClose} aria-label="关闭" className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl border border-slate-200 text-slate-400 transition hover:bg-slate-50 hover:text-slate-700">
              <X size={16} />
            </button>
          </header>
          <div className="custom-scrollbar max-h-[50vh] overflow-y-auto px-6 py-5">
            <div className="divide-y divide-slate-100 overflow-hidden rounded-2xl border border-slate-200">
              {issues.map((issue, index) => {
                const { stepNumber, badgeLabel } = resolvePreflightIssueStep(issue)
                return (
                  <div key={`${issue.code || issue.field || 'issue'}:${index}`} className="flex items-center gap-3 px-4 py-3.5">
                    <span className="flex h-5 min-w-5 shrink-0 items-center justify-center rounded-md bg-rose-50 px-1 text-[10px] font-black text-rose-600">{index + 1}</span>
                    <div className="min-w-0 flex-1">
                      {badgeLabel ? (
                        <span className="mb-1 inline-flex items-center rounded-md border border-violet-200 bg-violet-50 px-2 py-0.5 text-[11px] font-black text-violet-700">
                          {badgeLabel}
                        </span>
                      ) : null}
                      <p className="text-sm font-bold leading-6 text-slate-700">{issue.message}</p>
                    </div>
                    {stepNumber && onJumpToStep ? (
                      <button
                        type="button"
                        onClick={() => onJumpToStep(stepNumber)}
                        className="inline-flex h-8 shrink-0 items-center gap-1 rounded-lg border border-violet-200 bg-violet-50 px-3 text-xs font-black text-violet-700 transition hover:border-violet-300 hover:bg-violet-100"
                      >
                        去设置
                        <ArrowRight size={13} />
                      </button>
                    ) : null}
                  </div>
                )
              })}
            </div>
          </div>
          <footer className="flex justify-end border-t border-slate-100 px-6 py-4">
            <button type="button" onClick={onClose} className="h-10 rounded-xl bg-violet-600 px-5 text-xs font-black text-white shadow-lg shadow-violet-100 transition hover:bg-violet-700">我知道了</button>
          </footer>
        </div>
      </div>
    </ModalPortal>
  )
}
