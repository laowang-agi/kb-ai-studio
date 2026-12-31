import { FormEvent, useEffect, useRef, useState } from 'react'
import { Check, ChevronRight, FileCheck2, LogOut, RefreshCw } from 'lucide-react'
import { Link, useLocation } from 'react-router-dom'

import {
  acceptLegalAgreements,
  getLegalStatus,
  type LegalDocumentStatus,
  type LegalStatusResponse,
} from '../../api/auth'
import { useMobileLayout } from '../../mobile/useMobileLayout'
import { useToast } from '../feedback/ToastContext'
import { legalDocumentHref } from './legalReturnTo'

type LegalGateDraft = {
  checked: Record<string, boolean>
}

const legalGateDrafts = new Map<string, LegalGateDraft>()

export default function LegalAcceptanceGate({
  onAccepted,
  onLogout,
}: {
  onAccepted: () => Promise<void>
  onLogout: () => Promise<void>
}) {
  const [status, setStatus] = useState<LegalStatusResponse | null>(null)
  const [draftKey, setDraftKey] = useState('')
  const [checkedDocuments, setCheckedDocuments] = useState<Record<string, boolean>>({})
  const [loading, setLoading] = useState(true)
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState('')
  const requestRef = useRef(0)
  const toast = useToast()
  const location = useLocation()
  const isMobileLayout = useMobileLayout()
  const returnTo = `${location.pathname}${location.search}${location.hash}`

  const loadStatus = async () => {
    const requestId = ++requestRef.current
    setLoading(true)
    setError('')
    try {
      const result = await getLegalStatus()
      if (requestId !== requestRef.current) return
      if (!result.authenticated || !result.acceptance_required) {
        await onAccepted()
        return
      }
      if (!result.documents.length) {
        setError('暂时无法取得当前协议，请稍后重试。')
        return
      }
      const nextDraftKey = legalDraftKey(result)
      const savedDraft = legalGateDrafts.get(nextDraftKey)
      setStatus(result)
      setDraftKey(nextDraftKey)
      setCheckedDocuments({ ...(savedDraft?.checked ?? {}) })
    } catch (loadError) {
      if (requestId !== requestRef.current) return
      setError(getErrorMessage(loadError, '当前协议加载失败，请检查网络后重试。'))
    } finally {
      if (requestId === requestRef.current) setLoading(false)
    }
  }

  useEffect(() => {
    void loadStatus()
    return () => {
      requestRef.current += 1
    }
    // The gate deliberately reloads only when mounted or when the user retries.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const updateDraft = (nextChecked: Record<string, boolean>) => {
    if (!draftKey) return
    legalGateDrafts.set(draftKey, {
      checked: { ...nextChecked },
    })
  }

  const submit = async (event: FormEvent) => {
    event.preventDefault()
    if (!status || submitting) return
    const { checkedMap, payload } = buildAutoCheckedAgreements(status.documents)
    setCheckedDocuments(checkedMap)
    updateDraft(checkedMap)

    setSubmitting(true)
    setError('')
    try {
      await acceptLegalAgreements(payload)
      if (draftKey) legalGateDrafts.delete(draftKey)
      await onAccepted()
      toast.showSuccess('协议确认已保存，可以继续使用工作台。')
    } catch (submitError) {
      setError(getErrorMessage(submitError, '协议确认提交失败，请稍后重试。'))
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <>
      <style>{`
        @media (max-width: 639px) {
          body:has(#legal-acceptance-title) .fixed.inset-0.z-\\[9998\\] {
            -webkit-backdrop-filter: none !important;
            backdrop-filter: none !important;
            background-color: rgb(15 23 42 / 0.56) !important;
          }
        }
      `}</style>
      <section
        data-mobile-dialog="true"
        className="fixed left-1/2 top-[calc(50%+36px)] max-h-[calc(100svh-32px)] w-[calc(100%-32px)] max-w-[346px] -translate-x-1/2 -translate-y-1/2 overflow-y-auto overscroll-contain rounded-2xl bg-white text-slate-900 shadow-[0_24px_70px_rgba(15,23,42,0.28)] [scrollbar-gutter:stable] sm:top-1/2 sm:max-w-[560px] sm:rounded-[24px]"
      >
      <div className="px-4 pb-2 pt-4 text-center sm:px-7 sm:pb-4 sm:pt-6">
        <div className="mx-auto flex h-11 w-11 items-center justify-center text-violet-500 sm:h-12 sm:w-12 sm:rounded-2xl sm:bg-violet-100 sm:text-violet-600">
          <i className="fa-solid fa-file-circle-check text-[40px] sm:hidden" aria-hidden="true" />
          <FileCheck2 size={25} className="hidden sm:block" aria-hidden="true" />
        </div>
        <h2 id="legal-acceptance-title" className="mt-2 text-[17px] font-semibold text-slate-950 sm:mt-3 sm:text-2xl">
          请确认当前协议后继续
        </h2>
        <p id="legal-acceptance-description" className="mx-auto mt-1 max-w-md text-xs font-normal leading-[18px] text-slate-500 sm:mt-1.5 sm:text-sm sm:leading-6">
          可按需查看协议全文；点击下方「同意以上协议并继续」将自动勾选并完成确认。
        </p>
        {status?.current_version ? (
          <span className="mt-1.5 inline-flex rounded-md bg-violet-50 px-2 py-0.5 text-[11px] font-semibold text-violet-600 sm:mt-2 sm:py-1">
            当前版本：{status.current_version}
          </span>
        ) : null}
      </div>

      <div className="px-4 pb-2.5 sm:px-7 sm:pb-6">
        {loading ? (
          <div className="flex min-h-40 flex-col items-center justify-center text-center" role="status" aria-live="polite">
            <RefreshCw size={22} className="animate-spin text-violet-600 motion-reduce:animate-none" aria-hidden="true" />
            <p className="mt-3 text-sm font-medium text-slate-500">正在加载当前协议...</p>
          </div>
        ) : status ? (
          <form onSubmit={submit} noValidate aria-busy={submitting}>
            <fieldset disabled={submitting} className="border-y border-slate-200">
              {status.documents.map((document, index) => (
                <LegalDocumentCheckbox
                  key={document.document_id}
                  document={document}
                  checked={!!checkedDocuments[document.document_key]}
                  initialFocus={index === 0}
                  documentHref={legalDocumentHref(document.document_key, returnTo)}
                  openInNewTab={!isMobileLayout}
                  onChange={(checked) => {
                    const nextChecked = { ...checkedDocuments, [document.document_key]: checked }
                    setCheckedDocuments(nextChecked)
                    setError('')
                    updateDraft(nextChecked)
                  }}
                />
              ))}
            </fieldset>

            {error ? <FormError message={error} /> : null}

            <button
              type="submit"
              disabled={submitting}
              className="relative mt-2.5 inline-flex h-9 w-full items-center justify-center rounded-lg bg-gradient-to-r from-violet-600 to-indigo-600 px-4 text-sm font-semibold text-white shadow-sm transition after:absolute after:-inset-y-1 after:inset-x-0 after:content-[''] active:opacity-90 focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-violet-300 disabled:cursor-wait disabled:bg-slate-300 sm:mt-3 sm:h-11 sm:after:hidden"
            >
              {submitting ? '正在保存确认记录...' : '同意以上协议并继续'}
            </button>
          </form>
        ) : (
          <div className="py-3">
            {error ? <FormError message={error} /> : null}
            <button
              type="button"
              onClick={() => void loadStatus()}
              className="mt-3 inline-flex h-11 w-full items-center justify-center gap-2 rounded-lg border border-violet-200 bg-violet-50 text-sm font-semibold text-violet-700 focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-violet-200"
            >
              <RefreshCw size={17} aria-hidden="true" />
              重新加载协议
            </button>
          </div>
        )}

        <button
          type="button"
          disabled={submitting}
          onClick={async () => {
            if (draftKey) legalGateDrafts.delete(draftKey)
            await onLogout()
          }}
          className="relative mx-auto mt-1 flex min-h-8 items-center gap-1.5 rounded-lg px-3 text-xs font-semibold text-red-500 transition after:absolute after:-inset-y-1.5 after:inset-x-0 after:content-[''] active:bg-red-50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-violet-500 sm:mt-2 sm:min-h-11 sm:after:hidden"
        >
          <LogOut size={14} aria-hidden="true" />
          退出当前账号
        </button>
      </div>
      </section>
    </>
  )
}

export function LegalDocumentCheckbox({
  document,
  checked,
  initialFocus,
  documentHref,
  openInNewTab,
  onChange,
}: {
  document: LegalDocumentStatus
  checked: boolean
  initialFocus: boolean
  documentHref: string
  openInNewTab: boolean
  onChange: (checked: boolean) => void
}) {
  const id = `legal-accept-${document.document_key}`
  return (
    <div className="flex min-h-[52px] items-center gap-3 border-b border-slate-100 last:border-b-0">
      <label
        htmlFor={id}
        className="flex min-w-0 flex-1 cursor-pointer items-center gap-3 py-2"
        title={`确认${document.title}`}
      >
        <input
          id={id}
          type="checkbox"
          checked={checked}
          data-dialog-initial-focus={initialFocus ? 'true' : undefined}
          onChange={(event) => onChange(event.target.checked)}
          className="peer sr-only"
        />
        <span className={`flex h-[18px] w-[18px] shrink-0 items-center justify-center rounded-[4px] border ${
          checked
            ? 'border-violet-600 bg-violet-600 text-white'
            : 'border-slate-300 bg-white text-transparent'
        } peer-focus-visible:ring-2 peer-focus-visible:ring-violet-500 peer-focus-visible:ring-offset-2`}>
          <Check size={13} strokeWidth={3} aria-hidden="true" />
        </span>

        <span className="min-w-0 flex-1 truncate text-[13px] font-semibold text-slate-800 sm:text-sm">
          {document.title}
          <span className="sr-only">，版本 {document.version}，正文校验值 {document.content_sha256}</span>
        </span>
      </label>

      <Link
        id={`legal-read-${document.document_key}`}
        to={documentHref}
        target={openInNewTab ? '_blank' : undefined}
        rel={openInNewTab ? 'noreferrer' : undefined}
        className="flex min-h-11 shrink-0 items-center gap-1 rounded-lg px-1.5 text-xs font-semibold text-violet-600 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-violet-500"
      >
        查看
        <ChevronRight size={15} aria-hidden="true" />
      </Link>
    </div>
  )
}

function FormError({ message }: { message: string }) {
  return (
    <div role="alert" aria-live="assertive" className="mt-3 rounded-lg border border-red-200 bg-red-50 px-3 py-2.5 text-xs font-semibold leading-5 text-red-700">
      {message}
    </div>
  )
}

function legalDraftKey(status: LegalStatusResponse) {
  return JSON.stringify([
    status.current_version,
    status.documents.map((document) => [
      document.document_id,
      document.document_key,
      document.version,
      document.content_sha256,
    ]),
  ])
}

export function buildAutoCheckedAgreements(documents: LegalDocumentStatus[]) {
  return {
    checkedMap: Object.fromEntries(documents.map((document) => [document.document_key, true])),
    payload: documents.map(toAgreementDescriptor),
  }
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
