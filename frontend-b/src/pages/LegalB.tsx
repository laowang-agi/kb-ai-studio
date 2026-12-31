import { useEffect, useState } from 'react'
import { ChevronLeft, RefreshCw } from 'lucide-react'
import { Link, Navigate, useParams, useSearchParams } from 'react-router-dom'

import {
  BIOMETRIC_CONSENT_DOCUMENT_KEY,
  getLegalDocument,
  getSensitiveDocument,
  type LegalDocumentContent,
} from '../api/auth'
import { legalDocumentHref, sanitizeLegalReturnTo } from '../features/auth/legalReturnTo'

type LegalDocKey = 'terms' | 'privacy' | 'ai-compliance' | typeof BIOMETRIC_CONSENT_DOCUMENT_KEY

type LegalDocMeta = {
  key: LegalDocKey
  title: string
  subtitle: string
}

const DOCS: Record<LegalDocKey, LegalDocMeta> = {
  terms: {
    key: 'terms',
    title: '用户服务协议',
    subtitle: '使用 KB-口播系统前，请了解账号、素材、生成内容与平台服务边界。',
  },
  privacy: {
    key: 'privacy',
    title: '隐私政策',
    subtitle: '说明系统会如何处理账号信息、上传素材、任务日志和生成结果。',
  },
  'ai-compliance': {
    key: 'ai-compliance',
    title: 'AI内容与数字人合规承诺',
    subtitle: '使用数字人、声音克隆、自动剪辑、AI 文案和发布能力时必须遵守的承诺。',
  },
  [BIOMETRIC_CONSENT_DOCUMENT_KEY]: {
    key: BIOMETRIC_CONSENT_DOCUMENT_KEY,
    title: '声音与肖像信息单独同意书',
    subtitle: '说明声音、肖像等敏感个人信息的处理目的、范围和撤回方式。',
  },
}

export default function LegalB() {
  const { doc } = useParams()
  const [searchParams] = useSearchParams()
  const returnTo = sanitizeLegalReturnTo(searchParams.get('returnTo'))
  const docKey = isLegalDocKey(String(doc || '')) ? String(doc) as LegalDocKey : null
  const [canonicalDocument, setCanonicalDocument] = useState<LegalDocumentContent | null>(null)
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState('')
  const [reloadToken, setReloadToken] = useState(0)

  useEffect(() => {
    if (!docKey) return
    let active = true
    setCanonicalDocument(null)
    setLoading(true)
    setLoadError('')
    const documentRequest = docKey === BIOMETRIC_CONSENT_DOCUMENT_KEY
      ? getSensitiveDocument(docKey)
      : getLegalDocument(docKey)
    documentRequest
      .then((result) => {
        if (active) setCanonicalDocument(result)
      })
      .catch(() => {
        if (active) setLoadError('协议正文加载失败，请刷新后重试。')
      })
      .finally(() => {
        if (active) setLoading(false)
      })
    return () => {
      active = false
    }
  }, [docKey, reloadToken])

  useEffect(() => {
    const nextTitle = canonicalDocument?.title || (docKey ? DOCS[docKey].title : '')
    if (!nextTitle) return
    const previousTitle = document.title
    document.title = `${nextTitle} - KB-口播系统`
    return () => {
      document.title = previousTitle
    }
  }, [canonicalDocument?.title, docKey])

  useEffect(() => {
    if (loading || !canonicalDocument || !window.location.hash) return
    const targetId = decodeURIComponent(window.location.hash.slice(1))
    window.requestAnimationFrame(() => {
      document.getElementById(targetId)?.scrollIntoView({ block: 'start' })
    })
  }, [canonicalDocument, loading])

  if (!docKey) return <Navigate to={legalDocumentHref('terms', returnTo)} replace />

  const metadata = DOCS[docKey]
  const title = canonicalDocument?.title || metadata.title
  const subtitle = canonicalDocument?.subtitle || metadata.subtitle
  const sections = canonicalDocument?.content.sections || []
  const returnLabel = getReturnLabel(returnTo)

  return (
    <div className="legal-print-root -mx-4 -my-4 flex min-h-[100dvh] flex-col bg-white text-slate-900 min-[640px]:mx-auto min-[640px]:my-0 min-[640px]:min-h-0 min-[640px]:max-w-6xl min-[640px]:rounded-[28px] min-[640px]:border min-[640px]:border-white/80 min-[640px]:shadow-xl min-[640px]:shadow-slate-200/70 print:max-w-none print:border-0 print:shadow-none">
      <style>{`
        @media print {
          @page { margin: 16mm; }
          html, body, #root, main { height: auto !important; overflow: visible !important; background: #fff !important; }
          header, .legal-screen-only { display: none !important; }
          .legal-print-root { max-width: none !important; min-height: 0 !important; padding: 0 !important; }
        }
        html, body, #root, main, .legal-print-root,
        body:has(.legal-print-root) .overflow-y-auto { scrollbar-width: none; }
        html::-webkit-scrollbar,
        body::-webkit-scrollbar,
        #root::-webkit-scrollbar,
        main::-webkit-scrollbar,
        .legal-print-root::-webkit-scrollbar,
        body:has(.legal-print-root) .overflow-y-auto::-webkit-scrollbar { display: none; }
      `}</style>

      <header className="legal-screen-only sticky top-0 z-20 shrink-0 border-b border-slate-200 bg-white/98 px-4 backdrop-blur">
        <div className="relative mx-auto flex h-14 max-w-4xl items-center justify-between">
          <Link
            to={returnTo}
            aria-label="返回上一页"
            className="-ml-2 flex h-11 w-11 items-center justify-center rounded-full text-slate-900 transition active:bg-slate-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-violet-500"
          >
            <ChevronLeft size={23} strokeWidth={2.2} aria-hidden="true" />
          </Link>
          <h1 className="pointer-events-none absolute inset-x-14 truncate text-center text-[17px] font-semibold text-slate-950">
            {title}
          </h1>
          <Link
            to={returnTo}
            className="-mr-1 flex min-h-11 items-center rounded-lg px-2 text-sm font-semibold text-violet-600 transition active:bg-violet-50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-violet-500"
          >
            关闭
          </Link>
        </div>
      </header>

      <div className="flex-1 px-5 pb-24 pt-3 min-[640px]:px-10 min-[640px]:pb-12 min-[640px]:pt-8 print:px-0 print:py-0">
        <div className="mx-auto max-w-[76ch]">
          <div className="border-b border-slate-200 pb-3">
            {canonicalDocument?.version ? (
              <p className="text-xs font-medium text-slate-500">当前版本：{canonicalDocument.version}</p>
            ) : (
              <span className="block h-4 w-24 animate-pulse rounded bg-slate-100" aria-hidden="true" />
            )}
            <p className="mt-2 hidden text-sm font-medium leading-6 text-slate-500 min-[640px]:block">{subtitle}</p>
          </div>

          {loading ? (
            <div className="flex min-h-[55dvh] flex-col items-center justify-center text-center" role="status" aria-live="polite">
              <RefreshCw size={22} className="animate-spin text-violet-600 motion-reduce:animate-none" aria-hidden="true" />
              <p className="mt-3 text-sm font-medium text-slate-500">正在核验协议正文...</p>
            </div>
          ) : loadError || !sections.length ? (
            <div role="status" className="py-16 text-center">
              <p className="text-sm font-semibold leading-6 text-slate-600">
                {loadError || '服务器暂未返回协议正文，请刷新后重试。'}
              </p>
              <button
                type="button"
                onClick={() => setReloadToken((currentToken) => currentToken + 1)}
                className="mt-4 inline-flex min-h-11 items-center gap-2 rounded-xl border border-violet-200 bg-violet-50 px-4 text-sm font-semibold text-violet-700 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-violet-500"
              >
                <RefreshCw size={16} aria-hidden="true" />
                刷新重试
              </button>
            </div>
          ) : (
            <article className="pt-3">
              <p className="mb-4 text-[11.5px] font-medium leading-5 text-slate-700">
                请在使用服务前完整阅读本协议。
              </p>
              <div className="space-y-8 min-[640px]:space-y-10">
                {sections.map((section, sectionIndex) => (
                  <section
                    key={`${sectionIndex}-${section.title}`}
                    aria-labelledby={`sec-${sectionIndex + 1}`}
                    className={sectionIndex === 2 ? '!mt-6 min-[640px]:!mt-10' : undefined}
                  >
                    <h2
                      id={`sec-${sectionIndex + 1}`}
                      className="scroll-mt-20 text-[15px] font-semibold leading-6 text-slate-950 min-[640px]:text-2xl"
                    >
                      {toChineseSectionNumber(sectionIndex + 1)}、{section.title}
                    </h2>
                    <div className="mt-2.5 space-y-2 text-[11px] font-normal leading-[21px] text-slate-600 min-[640px]:text-base min-[640px]:leading-8">
                      {section.body.map((line, lineIndex) => (
                        <p key={lineIndex}>
                          <span className="mr-1 text-slate-500" aria-hidden="true">
                            {sectionIndex + 1}.{lineIndex + 1}
                          </span>
                          {line}
                        </p>
                      ))}
                    </div>
                  </section>
                ))}
              </div>
            </article>
          )}
        </div>
      </div>

      {!loading && !loadError && sections.length ? (
        <div className="legal-screen-only fixed inset-x-0 bottom-0 z-20 shrink-0 border-t border-slate-200 bg-white/96 px-5 pb-[max(15px,env(safe-area-inset-bottom))] pt-3 backdrop-blur min-[640px]:sticky min-[640px]:inset-auto min-[640px]:px-10">
          <span className="absolute left-4 top-0 h-0.5 w-16 rounded-full bg-violet-600" aria-hidden="true" />
          <Link
            to={returnTo}
            className="mx-auto flex h-11 w-full max-w-4xl items-center justify-center rounded-lg bg-gradient-to-r from-violet-600 to-indigo-600 text-sm font-semibold text-white shadow-sm transition active:opacity-90 focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-violet-300"
          >
            {returnLabel}
          </Link>
        </div>
      ) : null}
    </div>
  )
}

function getReturnLabel(returnTo: string) {
  if (returnTo.startsWith('/auth') && new URLSearchParams(returnTo.split('?')[1] || '').get('mode') === 'register') {
    return '已阅读，返回注册'
  }
  return '已阅读并返回'
}

function isLegalDocKey(value: string): value is LegalDocKey {
  return value === 'terms'
    || value === 'privacy'
    || value === 'ai-compliance'
    || value === BIOMETRIC_CONSENT_DOCUMENT_KEY
}

function toChineseSectionNumber(value: number) {
  const digits = ['', '一', '二', '三', '四', '五', '六', '七', '八', '九']
  if (value <= 0) return String(value)
  if (value < 10) return digits[value]
  if (value === 10) return '十'
  if (value < 20) return `十${digits[value % 10]}`
  if (value < 100) {
    const tens = digits[Math.floor(value / 10)]
    const ones = digits[value % 10]
    return `${tens}十${ones}`
  }
  return String(value)
}
