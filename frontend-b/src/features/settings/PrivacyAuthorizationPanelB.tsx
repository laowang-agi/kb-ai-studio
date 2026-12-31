import { useCallback, useEffect, useMemo, useState } from 'react'
import { AlertTriangle, RefreshCw, ShieldCheck, ShieldOff, Trash2 } from 'lucide-react'

import {
  BIOMETRIC_CONSENT_DOCUMENT_KEY,
  getSensitiveStatus,
  revokeSensitiveConsents,
  type LegalAgreementDescriptor,
  type LegalStatusResponse,
} from '../../api/auth'
import ModalPortal from '../feedback/ModalPortal'
import { useToast } from '../feedback/ToastContext'

export default function PrivacyAuthorizationPanelB() {
  const toast = useToast()
  const [status, setStatus] = useState<LegalStatusResponse | null>(null)
  const [loading, setLoading] = useState(true)
  const [revoking, setRevoking] = useState(false)
  const [confirmOpen, setConfirmOpen] = useState(false)

  const refresh = useCallback(async () => {
    setLoading(true)
    try {
      setStatus(await getSensitiveStatus())
    } catch (error) {
      toast.showError(error instanceof Error ? error.message : '敏感信息授权状态加载失败')
    } finally {
      setLoading(false)
    }
  }, [toast])

  useEffect(() => {
    void refresh()
  }, [refresh])

  const document = useMemo(
    () => status?.documents.find((item) => item.document_key === BIOMETRIC_CONSENT_DOCUMENT_KEY) ?? null,
    [status],
  )

  const confirmRevoke = async () => {
    if (!document || revoking) return
    setRevoking(true)
    try {
      const agreement: LegalAgreementDescriptor = {
        document_id: document.document_id,
        document_key: document.document_key,
        version: document.version,
        content_sha256: document.content_sha256,
      }
      const result = await revokeSensitiveConsents([agreement])
      setStatus(result)
      setConfirmOpen(false)
      if (result.deletion_status === 'completed') {
        toast.showSuccess('授权已撤回，已保存的声音与肖像样本已删除。')
      } else {
        toast.showError('授权已撤回，但部分样本删除未完成，请联系管理员核对删除审计。')
      }
    } catch (error) {
      toast.showError(error instanceof Error ? error.message : '撤回授权失败，请稍后重试')
    } finally {
      setRevoking(false)
    }
  }

  return (
    <div className="flex h-full min-h-0 flex-col">
      <header className="border-b border-slate-200 pb-5">
        <h2 className="text-xl font-extrabold tracking-tight text-slate-900">隐私与敏感信息授权</h2>
        <p className="mt-1.5 text-sm leading-6 text-slate-500">
          查看声音、肖像等敏感信息的授权状态，并可随时撤回授权和删除已保存样本。
        </p>
      </header>

      <div className="min-h-0 flex-1 overflow-y-auto py-6 pr-2">
        <section aria-labelledby="biometric-consent-title">
          <div className="flex flex-col gap-5 sm:flex-row sm:items-start sm:justify-between">
            <div className="flex min-w-0 items-start gap-4">
              <div
                className={`flex h-11 w-11 shrink-0 items-center justify-center rounded-2xl ${
                  document?.accepted ? 'bg-violet-50 text-violet-600' : 'bg-slate-100 text-slate-500'
                }`}
              >
                {document?.accepted ? <ShieldCheck size={21} /> : <ShieldOff size={21} />}
              </div>
              <div className="min-w-0">
                <h3 id="biometric-consent-title" className="text-base font-extrabold text-slate-900">
                  声音与肖像信息单独同意
                </h3>
                <p className="mt-1 text-sm leading-6 text-slate-500">
                  用于声音克隆、数字人素材和口型驱动功能。撤回后这些功能会在再次单独同意前保持不可用。
                </p>
              </div>
            </div>

            <div className="shrink-0 sm:text-right">
              {loading ? (
                <span className="inline-flex items-center gap-2 text-sm font-semibold text-slate-500">
                  <RefreshCw size={14} className="animate-spin" /> 正在核验
                </span>
              ) : document ? (
                <span
                  className={`inline-flex rounded-full px-3 py-1 text-xs font-bold ${
                    document.accepted ? 'bg-violet-50 text-violet-700' : 'bg-slate-100 text-slate-600'
                  }`}
                >
                  {document.accepted ? '已授权' : '未授权'}
                </span>
              ) : (
                <span className="inline-flex rounded-full bg-slate-100 px-3 py-1 text-xs font-bold text-slate-500">
                  当前版本未启用
                </span>
              )}
            </div>
          </div>

          <div className="mt-6 border-t border-slate-100 pt-5">
            <h4 className="text-sm font-bold text-slate-800">撤回时会处理</h4>
            <ul className="mt-3 space-y-2 text-sm leading-6 text-slate-600">
              <li>删除当前账号保存的声音参考样本与情绪参考音频。</li>
              <li>删除当前账号保存的数字人视频、缩略图及相关临时文件。</li>
              <li>追加撤回记录和删除审计；既有同意记录不会被修改或覆盖。</li>
            </ul>
          </div>

          <div className="mt-6 flex flex-wrap items-center gap-3 border-t border-slate-100 pt-5">
            <button
              type="button"
              disabled={!document?.accepted || loading || revoking}
              onClick={() => setConfirmOpen(true)}
              className="inline-flex h-10 items-center gap-2 rounded-xl bg-rose-600 px-4 text-sm font-bold text-white shadow-sm transition hover:bg-rose-700 focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-rose-200 disabled:cursor-not-allowed disabled:bg-slate-200 disabled:text-slate-500 disabled:shadow-none"
            >
              <Trash2 size={16} /> 撤回授权并删除样本
            </button>
            <button
              type="button"
              disabled={loading || revoking}
              onClick={() => void refresh()}
              className="inline-flex h-10 items-center gap-2 rounded-xl border border-slate-200 px-4 text-sm font-bold text-slate-600 transition hover:bg-slate-50 focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-slate-200 disabled:cursor-not-allowed disabled:opacity-50"
            >
              <RefreshCw size={15} className={loading ? 'animate-spin' : ''} /> 刷新状态
            </button>
          </div>
        </section>
      </div>

      {confirmOpen && document ? (
        <ModalPortal>
          <div className="fixed inset-0 z-[130] flex items-center justify-center bg-slate-950/35 px-4 backdrop-blur-sm">
            <div className="w-full max-w-md rounded-3xl border border-slate-200 bg-white p-6 shadow-[0_24px_80px_rgba(15,23,42,0.22)]">
              <div className="flex items-start gap-3">
                <div className="mt-0.5 flex h-10 w-10 shrink-0 items-center justify-center rounded-2xl bg-rose-50 text-rose-600">
                  <AlertTriangle size={20} />
                </div>
                <div>
                  <h3 className="text-lg font-extrabold text-slate-900">撤回授权并删除样本？</h3>
                  <p className="mt-2 text-sm leading-6 text-slate-600">
                    操作完成后，声音克隆和数字人相关功能将被锁定；再次使用时需要重新阅读并单独同意。
                  </p>
                </div>
              </div>
              <div className="mt-6 flex justify-end gap-2">
                <button
                  type="button"
                  disabled={revoking}
                  onClick={() => setConfirmOpen(false)}
                  className="rounded-xl border border-slate-200 px-4 py-2 text-sm font-bold text-slate-600 transition hover:bg-slate-50 disabled:opacity-50"
                >
                  取消
                </button>
                <button
                  type="button"
                  disabled={revoking}
                  onClick={() => void confirmRevoke()}
                  className="inline-flex items-center gap-2 rounded-xl bg-rose-600 px-4 py-2 text-sm font-bold text-white transition hover:bg-rose-700 disabled:cursor-wait disabled:opacity-70"
                >
                  {revoking ? <RefreshCw size={15} className="animate-spin" /> : <Trash2 size={15} />}
                  {revoking ? '正在撤回并删除…' : '确认撤回'}
                </button>
              </div>
            </div>
          </div>
        </ModalPortal>
      ) : null}
    </div>
  )
}
