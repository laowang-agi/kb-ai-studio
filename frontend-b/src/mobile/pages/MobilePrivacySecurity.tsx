import { useCallback, useEffect, useMemo, useState } from 'react'
import {
  ChevronRight,
  Download,
  FileText,
  Loader2,
  RefreshCw,
  ShieldCheck,
} from 'lucide-react'
import { Link } from 'react-router-dom'

import {
  getLegalStatus,
  getSensitiveStatus,
  revokeSensitiveConsents,
  type LegalDocumentStatus,
  type LegalStatusResponse,
} from '../../api/auth'
import ConfirmDialogB from '../../features/feedback/ConfirmDialogB'
import { useToast } from '../../features/feedback/ToastContext'
import { legalDocumentHref } from '../../features/auth/legalReturnTo'

export default function MobilePrivacySecurity({
  authenticatedAccount,
}: {
  authenticatedAccount: boolean
}) {
  const [legal, setLegal] = useState<LegalStatusResponse | null>(null)
  const [sensitive, setSensitive] = useState<LegalStatusResponse | null>(null)
  const [loading, setLoading] = useState(authenticatedAccount)
  const [error, setError] = useState('')
  const [revokeOpen, setRevokeOpen] = useState(false)
  const toast = useToast()

  const load = useCallback(async () => {
    if (!authenticatedAccount) {
      setLegal(null)
      setSensitive(null)
      setError('')
      setRevokeOpen(false)
      setLoading(false)
      return
    }

    setLoading(true)
    setError('')
    try {
      const [legalStatus, sensitiveStatus] = await Promise.all([
        getLegalStatus(),
        getSensitiveStatus(),
      ])
      setLegal(legalStatus)
      setSensitive(sensitiveStatus)
    } catch (loadError) {
      setError(loadError instanceof Error ? loadError.message : '协议与授权状态加载失败')
    } finally {
      setLoading(false)
    }
  }, [authenticatedAccount])

  useEffect(() => {
    void load()
  }, [load])

  const acceptedSensitiveDocuments = useMemo(
    () => sensitive?.documents.filter((document) => document.accepted) ?? [],
    [sensitive],
  )
  const sensitiveDocument = acceptedSensitiveDocuments[0] ?? sensitive?.documents[0] ?? null

  const downloadConsentRecord = () => {
    const record = {
      exported_at: new Date().toISOString(),
      legal_documents: (legal?.documents ?? []).map((document) => ({
        title: document.title,
        version: document.version,
        accepted: document.accepted,
        accepted_at: document.accepted_at || null,
      })),
      sensitive_documents: (sensitive?.documents ?? []).map((document) => ({
        title: document.title,
        version: document.version,
        accepted: document.accepted,
        accepted_at: document.accepted_at || null,
      })),
    }
    const url = URL.createObjectURL(new Blob(
      [JSON.stringify(record, null, 2)],
      { type: 'application/json;charset=utf-8' },
    ))
    const anchor = document.createElement('a')
    anchor.href = url
    anchor.download = `kb-consent-record-${new Date().toISOString().slice(0, 10)}.json`
    anchor.click()
    URL.revokeObjectURL(url)
  }

  return (
    <div className="px-[18px] pb-8 pt-[17px] min-[640px]:px-6">

      {!authenticatedAccount ? (
        <section
          className="mt-4 flex min-h-[340px] flex-col items-center justify-center rounded-2xl border border-slate-200 bg-white px-6 py-10 text-center"
          aria-labelledby="mobile-privacy-account-required"
        >
          <span className="flex h-14 w-14 items-center justify-center rounded-2xl bg-violet-50 text-violet-600">
            <ShieldCheck size={28} strokeWidth={1.8} aria-hidden="true" />
          </span>
          <h2
            id="mobile-privacy-account-required"
            className="mt-5 text-lg font-semibold text-slate-950"
          >
            登录后查看协议与授权
          </h2>
          <p className="mt-2 max-w-[280px] text-sm font-normal leading-6 text-slate-500">
            当前是未登录的本地工作区。登录线上账号后，才能查看个人协议版本、声音与肖像授权及下载授权记录。
          </p>
          <p className="mt-5 rounded-xl bg-slate-50 px-4 py-3 text-xs font-medium leading-5 text-slate-500">
            未登录状态下不会显示或推测任何授权结果
          </p>
        </section>
      ) : loading ? (
        <div className="flex min-h-64 items-center justify-center gap-2 text-sm font-medium text-slate-400" role="status">
          <Loader2 size={18} className="animate-spin text-violet-600" aria-hidden="true" />
          正在核验授权状态...
        </div>
      ) : error ? (
        <div className="mt-8 rounded-2xl border border-red-200 bg-red-50 px-5 py-6 text-center">
          <p className="text-sm font-normal leading-6 text-red-700">{error}</p>
          <button
            type="button"
            onClick={() => void load()}
            className="mx-auto mt-4 inline-flex h-11 items-center gap-2 rounded-xl bg-white px-4 text-sm font-semibold text-red-700 ring-1 ring-red-200"
          >
            <RefreshCw size={16} aria-hidden="true" />
            重新加载
          </button>
        </div>
      ) : (
        <>
          <section>
            <h2 className="text-[14px] font-semibold text-slate-950">当前协议</h2>
            <p className="mt-1 text-[11px] font-medium text-slate-500">正文与版本由服务器提供</p>
            <div className="mt-2.5 overflow-hidden rounded-[9px] border border-slate-200 bg-white px-2.5">
              {(legal?.documents ?? []).map((document) => (
                <LegalDocumentRow key={document.document_id} document={document} />
              ))}
            </div>
          </section>

          <section className="mt-[21px]">
            <h2 className="text-[14px] font-semibold text-slate-950">声音与肖像授权</h2>
            <div className="mt-2 overflow-hidden rounded-[9px] border border-slate-200 bg-white px-[11px]">
              <div className="flex h-[47px] items-center justify-between border-b border-slate-200 text-[13px]">
                <span className="font-medium text-slate-800">单独同意状态</span>
                <span className={`font-medium ${
                  acceptedSensitiveDocuments.length ? 'text-emerald-600' : 'text-amber-600'
                }`}>
                  {acceptedSensitiveDocuments.length ? '已同意' : '未同意'}
                </span>
              </div>
              <div className="flex h-[45px] items-center border-b border-slate-200 text-[12px]">
                <span className="mr-3 font-medium text-slate-700">确认时间：</span>
                <span className="font-medium tabular-nums text-slate-500">
                  {sensitiveDocument?.accepted_at
                    ? formatDateTime(sensitiveDocument.accepted_at)
                    : '--'}
                </span>
              </div>
              {sensitiveDocument ? (
                <Link
                  to={legalDocumentHref(sensitiveDocument.document_key, '/settings/privacy')}
                  className="flex h-[48px] items-center border-b border-slate-200 text-[12px] font-medium text-violet-600"
                >
                  <span className="flex-1">查看授权详情</span>
                  <ChevronRight size={18} className="text-slate-400" aria-hidden="true" />
                </Link>
              ) : null}
              <p className="py-3 text-[11px] font-medium leading-5 text-slate-500">
                撤回后，已保存的声音和肖像样本将一并删除。
              </p>
              {acceptedSensitiveDocuments.length > 0 ? (
                <button
                  type="button"
                  onClick={() => setRevokeOpen(true)}
                  className="mb-3 flex h-11 w-full items-center justify-center text-[13px] font-medium text-rose-500"
                >
                  <span className="flex h-10 w-full items-center justify-center rounded-md border border-rose-400 bg-white">
                    撤回授权并删除样本
                  </span>
                </button>
              ) : null}
            </div>
          </section>

          <button
            type="button"
            onClick={downloadConsentRecord}
            className="mt-2.5 flex h-12 w-full items-center gap-3 px-3 text-left text-[12px] font-medium text-violet-600"
          >
            <Download size={20} strokeWidth={1.8} aria-hidden="true" />
            <span className="min-w-0 flex-1">下载我的授权记录</span>
            <ChevronRight size={18} className="text-slate-400" aria-hidden="true" />
          </button>
        </>
      )}

      <ConfirmDialogB
        open={revokeOpen}
        title="撤回声音与肖像授权？"
        description="撤回后，已保存的声音和肖像样本将一并删除，且无法恢复。"
        confirmLabel="确认撤回"
        busyLabel="正在撤回..."
        cancelLabel="取消"
        tone="danger"
        onCancel={() => setRevokeOpen(false)}
        onConfirm={async () => {
          if (!acceptedSensitiveDocuments.length) return
          try {
            const result = await revokeSensitiveConsents(
              acceptedSensitiveDocuments.map((document) => ({
                document_id: document.document_id,
                document_key: document.document_key,
                version: document.version,
                content_sha256: document.content_sha256,
              })),
            )
            setRevokeOpen(false)
            await load()
            if (result.deletion_errors.length || result.deletion_status !== 'completed') {
              toast.showError(
                `授权已撤回，但有 ${result.deletion_errors.length || 1} 项样本未能完整删除，请联系管理员核查。`,
              )
            } else {
              toast.showSuccess(
                `授权已撤回，已删除 ${result.deleted_record_count} 条记录和 ${result.deleted_file_count} 个文件。`,
              )
            }
          } catch (revokeError) {
            toast.showError(revokeError instanceof Error ? revokeError.message : '撤回授权失败')
          }
        }}
      />
    </div>
  )
}

function LegalDocumentRow({ document }: { document: LegalDocumentStatus }) {
  const normalizedKey = document.document_key.toLowerCase()
  const aiDocument = normalizedKey.includes('content') || normalizedKey.includes('ai')
  const Icon = normalizedKey.includes('privacy')
    ? ShieldCheck
    : FileText
  const normalizedVersion = document.version.trim()
  const version = normalizedVersion.startsWith('v')
    || !/^\d/.test(normalizedVersion)
    ? normalizedVersion
    : `v${normalizedVersion}`

  return (
    <Link
      to={legalDocumentHref(document.document_key, '/settings/privacy')}
      className="flex h-[67px] items-center gap-3 border-b border-slate-200 px-1 last:border-b-0"
    >
      <span className="flex h-8 w-8 shrink-0 items-center justify-center text-violet-600">
        {aiDocument ? (
          <AiComplianceIcon />
        ) : (
          <Icon size={25} strokeWidth={1.8} aria-hidden="true" />
        )}
      </span>
      <span className="min-w-0 flex-1">
        <span className="block truncate text-[14px] font-semibold text-slate-900">{document.title}</span>
        <span className="mt-1 block text-[11px] font-medium text-slate-500">
          {version} · {document.accepted ? '已确认' : '需要确认'}
        </span>
      </span>
      <ChevronRight size={18} className="shrink-0 text-slate-400" aria-hidden="true" />
    </Link>
  )
}

function AiComplianceIcon() {
  return (
    <span className="relative flex h-[27px] w-[27px] items-center justify-center" aria-hidden="true">
      <svg
        viewBox="0 0 27 27"
        className="h-full w-full fill-none stroke-current"
        strokeWidth="1.8"
        strokeLinejoin="round"
      >
        <path d="m13.5 1.8 10.2 5.9v11.6l-10.2 5.9-10.2-5.9V7.7z" />
      </svg>
      <span className="absolute text-[9px] font-bold leading-none tracking-[-0.05em]">AI</span>
    </span>
  )
}

function formatDateTime(value: string) {
  const date = new Date(value)
  if (!Number.isFinite(date.getTime())) return '--'
  const parts = new Intl.DateTimeFormat('zh-CN', {
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  }).formatToParts(date)
  const values = Object.fromEntries(parts.map((part) => [part.type, part.value]))
  return `${values.year}-${values.month}-${values.day} ${values.hour}:${values.minute}`
}
