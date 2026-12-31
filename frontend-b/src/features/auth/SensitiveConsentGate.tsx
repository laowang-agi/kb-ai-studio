import { FormEvent, useEffect, useRef, useState } from 'react'
import { Check, ChevronDown, Loader2, Mic, RefreshCw, UserRound } from 'lucide-react'

import {
  BIOMETRIC_CONSENT_DOCUMENT_KEY,
  acceptSensitiveConsents,
  getSensitiveDocument,
  getSensitiveStatus,
  type LegalDocumentContent,
  type LegalDocumentStatus,
} from '../../api/auth'
import { SENSITIVE_CONSENT_ACCEPTED_EVENT } from '../../api/client'
import { useToast } from '../feedback/ToastContext'

export default function SensitiveConsentGate({
  onAccepted,
  onDismiss,
}: {
  onAccepted: () => void
  onDismiss: () => void
}) {
  const [documentStatus, setDocumentStatus] = useState<LegalDocumentStatus | null>(null)
  const [documentContent, setDocumentContent] = useState<LegalDocumentContent | null>(null)
  const [expanded, setExpanded] = useState(false)
  const [checked, setChecked] = useState(false)
  const [loading, setLoading] = useState(true)
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState('')
  const requestRef = useRef(0)
  const toast = useToast()

  const loadDocument = async () => {
    const requestId = ++requestRef.current
    setLoading(true)
    setError('')
    try {
      const status = await getSensitiveStatus()
      if (requestId !== requestRef.current) return
      const current = status.documents.find((item) => item.document_key === BIOMETRIC_CONSENT_DOCUMENT_KEY)
      if (!current || current.accepted) {
        onAccepted()
        return
      }
      const content = await getSensitiveDocument(BIOMETRIC_CONSENT_DOCUMENT_KEY)
      if (requestId !== requestRef.current) return
      setDocumentStatus(current)
      setDocumentContent(content)
      setChecked(false)
    } catch (loadError) {
      if (requestId !== requestRef.current) return
      setError(getErrorMessage(loadError, '单独同意书加载失败，请检查网络后重试。'))
    } finally {
      if (requestId === requestRef.current) setLoading(false)
    }
  }

  useEffect(() => {
    void loadDocument()
    return () => {
      requestRef.current += 1
    }
    // The gate deliberately reloads only when mounted or when the user retries.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const submit = async (event: FormEvent) => {
    event.preventDefault()
    if (!documentStatus || submitting) return
    if (!checked) setChecked(true)
    setSubmitting(true)
    setError('')
    try {
      await acceptSensitiveConsents([toAgreementDescriptor(documentStatus)])
      window.dispatchEvent(new Event(SENSITIVE_CONSENT_ACCEPTED_EVENT))
      toast.showSuccess('单独同意已保存，请重新执行刚才的操作；文件上传会从 0 开始。')
      onAccepted()
    } catch (submitError) {
      setError(getErrorMessage(submitError, '单独同意提交失败，请稍后重试。'))
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <>
      <style>{`
        @media (max-width: 639px) {
          body:has(#sensitive-consent-title) .fixed.inset-0.z-\\[9998\\] {
            -webkit-backdrop-filter: none !important;
            backdrop-filter: none !important;
            background-color: rgb(15 23 42 / 0.56) !important;
          }
        }
      `}</style>
      <section
        data-mobile-dialog="true"
        className="fixed left-1/2 top-[calc(50%-176px)] max-h-[calc(100svh-32px)] w-[calc(100%-32px)] max-w-[308px] -translate-x-1/2 overflow-y-auto overscroll-contain rounded-2xl bg-white text-slate-900 shadow-[0_24px_70px_rgba(15,23,42,0.28)] [scrollbar-gutter:stable] sm:top-1/2 sm:max-w-[520px] sm:-translate-y-1/2 sm:rounded-[24px]"
      >
      <div className="px-5 pb-2.5 pt-5 text-center sm:px-7 sm:pb-4 sm:pt-6">
        <div className="mx-auto flex h-12 w-12 items-center justify-center rounded-2xl text-violet-600">
          <Mic size={23} strokeWidth={1.8} className="-translate-y-1" aria-hidden="true" />
          <UserRound size={27} strokeWidth={1.7} className="-ml-1 -translate-y-1" aria-hidden="true" />
        </div>
        <h2 id="sensitive-consent-title" className="mt-4 text-[16px] font-semibold text-slate-950 sm:mt-2.5 sm:text-xl">
          声音与肖像信息单独同意
        </h2>
        <p id="sensitive-consent-description" className="sr-only">
          仅在你主动使用声音克隆、数字分身或口型驱动前单独确认。
        </p>
      </div>

      <div className="px-5 pb-4 sm:px-7 sm:pb-6">
        {loading ? (
          <div className="flex min-h-48 flex-col items-center justify-center text-center" role="status" aria-live="polite">
            <RefreshCw size={22} className="animate-spin text-violet-600 motion-reduce:animate-none" aria-hidden="true" />
            <p className="mt-3 text-sm font-medium text-slate-600">正在加载单独同意书...</p>
          </div>
        ) : documentStatus && documentContent ? (
          <form onSubmit={submit} noValidate aria-busy={submitting}>
            <dl className="border-y border-slate-200 text-[11px] sm:text-xs">
              <div className="grid grid-cols-[56px_minmax(0,1fr)] gap-3 border-b border-slate-100 py-2.5 sm:grid-cols-[64px_minmax(0,1fr)] sm:py-3">
                <dt className="font-medium text-slate-500">处理范围</dt>
                <dd className="font-medium leading-5 text-slate-700">声音样本与肖像素材</dd>
              </div>
              <div className="grid grid-cols-[56px_minmax(0,1fr)] gap-3 py-2 sm:grid-cols-[64px_minmax(0,1fr)] sm:py-3">
                <dt className="font-medium text-slate-500">使用目的</dt>
                <dd className="whitespace-nowrap text-[10.5px] font-normal leading-4 text-slate-700 sm:whitespace-normal sm:text-xs sm:leading-5">完成你主动选择的克隆与数字分身功能</dd>
              </div>
            </dl>

            <div className="mt-2.5 rounded-xl border border-slate-200 bg-slate-50/70">
              <button
                type="button"
                onClick={() => setExpanded((prev) => !prev)}
                aria-expanded={expanded}
                className="flex w-full items-center justify-between gap-2 px-3 py-2 text-left text-xs font-semibold text-violet-700 transition hover:bg-slate-100/80 rounded-xl"
              >
                <span>{expanded ? '收起单独同意书全文' : `查看《${documentContent.title || '单独同意书'}》全文`}</span>
                <span className="flex items-center gap-1.5 text-[11px] font-medium text-slate-400">
                  <span>版本 {documentStatus.version}</span>
                  <span className="sr-only">，正文校验值 {documentStatus.content_sha256}</span>
                  <ChevronDown
                    size={14}
                    aria-hidden="true"
                    className={`text-slate-400 transition-transform ${expanded ? 'rotate-180' : ''}`}
                  />
                </span>
              </button>
              {expanded ? (
                <div className="max-h-48 space-y-3 overflow-y-auto border-t border-slate-200/80 bg-white px-3.5 py-3 text-left text-xs leading-5 text-slate-600">
                  {documentContent.content.sections.map((section) => (
                    <section key={section.title} className="space-y-1">
                      <h3 className="font-semibold text-slate-800">{section.title}</h3>
                      {section.body.map((paragraph, index) => (
                        <p key={`${section.title}-${index}`} className="text-[11.5px] leading-5 text-slate-600">
                          {paragraph}
                        </p>
                      ))}
                    </section>
                  ))}
                </div>
              ) : null}
            </div>

            <label className="mt-2.5 flex cursor-pointer items-start gap-2.5 rounded-lg border border-slate-200 bg-white px-3 py-2.5 focus-within:border-violet-300 focus-within:ring-2 focus-within:ring-violet-100 sm:mt-3">
              <input
                type="checkbox"
                checked={checked}
                required
                data-dialog-initial-focus="true"
                onChange={(event) => {
                  setChecked(event.target.checked)
                  setError('')
                }}
                className="peer sr-only"
              />
              <span className={`mt-0.5 flex h-[18px] w-[18px] shrink-0 items-center justify-center rounded-[4px] border ${
                checked
                  ? 'border-violet-600 bg-violet-600 text-white'
                  : 'border-slate-300 bg-white text-transparent'
              } peer-focus-visible:ring-2 peer-focus-visible:ring-violet-500 peer-focus-visible:ring-offset-2`}>
                <Check size={13} strokeWidth={3} aria-hidden="true" />
              </span>
              <span className="text-[11px] font-normal leading-[18px] text-slate-600">
                我已阅读并单独同意平台为我主动选择的声音与肖像功能处理上述敏感个人信息。
              </span>
            </label>

            {error ? <FormError message={error} /> : null}

            <div className="mt-3.5 grid grid-cols-2 gap-3 sm:mt-3">
              <button
                type="button"
                disabled={submitting}
                onClick={onDismiss}
                className="h-11 rounded-lg border border-violet-400 bg-white text-xs font-semibold text-violet-600 transition active:bg-violet-50 focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-violet-200 disabled:opacity-50"
              >
                暂不同意
              </button>
              <button
                type="submit"
                disabled={submitting}
                className="inline-flex h-11 items-center justify-center rounded-lg bg-gradient-to-r from-violet-600 to-indigo-600 px-2 text-xs font-semibold text-white shadow-sm transition active:opacity-90 focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-violet-300 disabled:cursor-wait disabled:bg-slate-300"
              >
                {submitting ? <Loader2 size={15} className="mr-1.5 animate-spin" aria-hidden="true" /> : null}
                {submitting ? '正在保存...' : '单独同意并继续'}
              </button>
            </div>
          </form>
        ) : (
          <div className="py-3">
            {error ? <FormError message={error} /> : null}
            <button
              type="button"
              onClick={() => void loadDocument()}
              className="mt-3 inline-flex h-11 w-full items-center justify-center gap-2 rounded-lg border border-violet-200 bg-violet-50 text-sm font-semibold text-violet-700 focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-violet-200"
            >
              <RefreshCw size={17} aria-hidden="true" />
              重新加载
            </button>
            <button
              type="button"
              onClick={onDismiss}
              className="mt-2 h-11 w-full rounded-lg text-sm font-semibold text-slate-500 active:bg-slate-50"
            >
              暂不同意
            </button>
          </div>
        )}
      </div>
      </section>
    </>
  )
}

function FormError({ message }: { message: string }) {
  return (
    <div role="alert" aria-live="assertive" className="mt-3 rounded-lg border border-red-200 bg-red-50 px-3 py-2.5 text-xs font-semibold leading-5 text-red-700">
      {message}
    </div>
  )
}

function toAgreementDescriptor(document: LegalDocumentStatus) {
  return {
    document_id: document.document_id,
    document_key: document.document_key,
    version: document.version,
    content_sha256: document.content_sha256,
  }
}

function getErrorMessage(error: unknown, fallback: string) {
  if (!(error instanceof Error) || !error.message.trim()) return fallback
  if (error.message === 'Failed to fetch' || error.message.toLowerCase().includes('network')) return fallback
  return error.message
}
