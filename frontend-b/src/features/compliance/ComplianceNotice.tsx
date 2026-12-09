import { useEffect, useId, useMemo, useRef, useState } from 'react'
import { Link, useLocation } from 'react-router-dom'

import { legalDocumentHref } from '../auth/legalReturnTo'
import ModalPortal from '../feedback/ModalPortal'
import { useMobileLayout } from '../../mobile/useMobileLayout'

export type ComplianceNoticeConfig = {
  featureKey: string
  title: string
  description: string
}

const NOTICE_VERSION = 'v1'
const NOTICE_ACKNOWLEDGEMENT_KIND = 'compliance_notice_acknowledged'
export const COMPLIANCE_NOTICE_ACKNOWLEDGED_EVENT = 'kb-ai-compliance-notice-acknowledged'

type NoticeAcknowledgement = {
  kind: typeof NOTICE_ACKNOWLEDGEMENT_KIND
  version: string
  userId: string
  featureKey: string
  acknowledgedAt: string
}

export type ComplianceNoticePresentation = {
  overlayClassName: string
  dialogClassName: string
  dragHandleClassName: string
  bodyClassName: string
  iconClassName: string
  iconMarkClassName: string
  textClassName: string
  titleClassName: string
  descriptionClassName: string
  helperClassName: string
  navClassName: string
  legalLinkClassNames: [string, string, string]
  legalLinkTarget?: '_blank'
  legalLinkRel?: 'noreferrer'
  footerClassName: string
  buttonClassName: string
}

const MOBILE_LEGAL_LINK_BASE = "relative flex min-h-9 items-center justify-center whitespace-nowrap rounded-lg px-0.5 text-[10px] font-medium leading-4 tracking-[0.015em] text-violet-600 after:absolute after:inset-x-0 after:top-1/2 after:h-11 after:-translate-y-1/2 after:content-[''] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-violet-500"
const DESKTOP_LEGAL_LINK = 'relative flex min-h-11 items-center justify-center whitespace-nowrap rounded-lg px-2 text-[12px] font-semibold leading-5 text-violet-600 transition hover:bg-violet-50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-violet-500'

export function getComplianceNoticePresentation(
  isMobileLayout: boolean,
): ComplianceNoticePresentation {
  if (isMobileLayout) {
    return {
      overlayClassName: 'fixed inset-0 z-[9997] flex items-end justify-center overflow-y-auto bg-slate-950/50 pt-[max(1rem,env(safe-area-inset-top))]',
      dialogClassName: 'mobile-feedback-enter min-h-[305px] w-full max-w-[560px] overflow-hidden rounded-t-[24px] bg-white text-slate-900 shadow-[0_-18px_60px_rgba(15,23,42,0.22)]',
      dragHandleClassName: 'mx-auto mt-2 h-1 w-8 rounded-full bg-slate-300',
      bodyClassName: 'px-5 pb-[9px] pt-3 text-center',
      iconClassName: 'mx-auto flex h-10 w-10 items-center justify-center',
      iconMarkClassName: 'h-10 w-10 -translate-x-px translate-y-0.5',
      textClassName: 'min-w-0',
      titleClassName: 'mt-[5px] -translate-x-[1.5px] text-[15px] font-semibold leading-[22px] tracking-[0.035em] text-slate-950',
      descriptionClassName: 'mx-auto mt-2 max-w-[296px] -translate-x-[3px] text-[11px] font-normal leading-[19px] tracking-[0.015em] text-slate-700',
      helperClassName: 'mt-[9px] -translate-x-px text-[10px] font-medium leading-4 tracking-[0.01em] text-slate-400',
      navClassName: 'mx-6 grid grid-cols-[118px_54px_minmax(0,1fr)] border-t border-slate-200 pb-0.5 pt-[3px] text-center',
      legalLinkClassNames: [
        `${MOBILE_LEGAL_LINK_BASE} -translate-x-[3px]`,
        `${MOBILE_LEGAL_LINK_BASE} -translate-x-[2.5px]`,
        `${MOBILE_LEGAL_LINK_BASE} -translate-x-[2.5px]`,
      ],
      footerClassName: 'pb-[max(20px,env(safe-area-inset-bottom))] pl-6 pr-[26px] pt-[7px]',
      buttonClassName: 'inline-flex h-[45px] w-full items-center justify-center rounded-lg bg-gradient-to-r from-violet-600 to-indigo-600 px-5 text-sm font-semibold text-white shadow-sm transition active:opacity-90 focus-visible:outline-none',
    }
  }

  return {
    overlayClassName: 'fixed inset-0 z-[9997] flex items-center justify-center overflow-y-auto bg-slate-950/45 px-4 py-6 backdrop-blur-sm',
    dialogClassName: 'mobile-feedback-enter w-full max-w-[520px] overflow-hidden rounded-[24px] border border-white/80 bg-white text-slate-900 shadow-[0_24px_80px_rgba(15,23,42,0.24)]',
    dragHandleClassName: 'hidden',
    bodyClassName: 'flex items-start gap-4 px-7 pb-5 pt-7 text-left',
    iconClassName: 'flex h-12 w-12 shrink-0 items-center justify-center',
    iconMarkClassName: 'h-12 w-12',
    textClassName: 'min-w-0 flex-1',
    titleClassName: 'text-[19px] font-semibold leading-7 text-slate-950',
    descriptionClassName: 'mt-2 text-sm font-normal leading-6 text-slate-600',
    helperClassName: 'mt-3 text-xs font-medium leading-5 text-slate-400',
    navClassName: 'mx-7 grid grid-cols-3 gap-2 border-t border-slate-200 py-2 text-center',
    legalLinkClassNames: [DESKTOP_LEGAL_LINK, DESKTOP_LEGAL_LINK, DESKTOP_LEGAL_LINK],
    legalLinkTarget: '_blank',
    legalLinkRel: 'noreferrer',
    footerClassName: 'flex justify-end border-t border-slate-100 bg-slate-50 px-7 py-4',
    buttonClassName: 'inline-flex h-11 min-w-[160px] items-center justify-center rounded-xl bg-gradient-to-r from-violet-600 to-indigo-600 px-6 text-sm font-semibold text-white shadow-sm transition hover:opacity-95 focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-violet-200',
  }
}

function isNoticeAcknowledged(
  rawValue: string | null,
  expected: Pick<NoticeAcknowledgement, 'userId' | 'featureKey'>,
) {
  if (!rawValue) return false
  try {
    const value = JSON.parse(rawValue) as Partial<NoticeAcknowledgement>
    return (
      value.kind === NOTICE_ACKNOWLEDGEMENT_KIND
      && value.version === NOTICE_VERSION
      && value.userId === expected.userId
      && value.featureKey === expected.featureKey
    )
  } catch {
    return false
  }
}

function noticeStorageKey(userId: string, featureKey: string) {
  return `kb-compliance-notice:${NOTICE_VERSION}:${userId || 'anonymous'}:${featureKey}`
}

export function isComplianceNoticeAcknowledged(userId: string, featureKey: string) {
  if (!featureKey) return false
  const normalizedUserId = userId || 'anonymous'
  try {
    return isNoticeAcknowledged(
      localStorage.getItem(noticeStorageKey(normalizedUserId, featureKey)),
      {
        userId: normalizedUserId,
        featureKey,
      },
    )
  } catch {
    return false
  }
}

export function getComplianceNoticeForPath(pathname: string): ComplianceNoticeConfig | null {
  if (pathname.startsWith('/avatars') || pathname.startsWith('/digital-human')) {
    return {
      featureKey: 'digital-human',
      title: '数字分身合规提示',
      description: '上传真人视频、照片或驱动音频前，请确认你已获得肖像、声音和素材使用授权，生成内容不得用于冒充、侵权、虚假宣传或违规发布。',
    }
  }
  if (pathname.startsWith('/voices') || pathname.startsWith('/voice-clone')) {
    return {
      featureKey: 'voice-clone',
      title: '声音克隆合规提示',
      description: '上传音色样本、情感参考或背景音乐前，请确认你拥有合法授权，不得克隆未授权声音、使用侵权音乐或生成误导性语音内容。',
    }
  }
  if (pathname.startsWith('/creation') || pathname.startsWith('/create')) {
    return {
      featureKey: 'creation',
      title: '口播制作合规提示',
      description: '口播文案、素材、画中画、字幕、封面和剪辑结果需要由你完成最终审核，禁止上传或生成侵权、色情低俗、虚假欺诈和其他违法违规内容。',
    }
  }
  if (pathname.startsWith('/works')) {
    return {
      featureKey: 'works',
      title: '作品管理与发布合规提示',
      description: '下载、导出或发布作品前，请确认内容、素材、标题、话题、账号授权和平台规则均已核对，服务端版本不支持自动发布。',
    }
  }
  return null
}

export default function ComplianceNotice({
  userId,
  config,
}: {
  userId: string
  config: ComplianceNoticeConfig | null
}) {
  const [visible, setVisible] = useState(false)
  const dialogRef = useRef<HTMLDivElement | null>(null)
  const initialFocusRef = useRef<HTMLButtonElement | null>(null)
  const titleId = useId()
  const descriptionId = useId()
  const location = useLocation()
  const isMobileLayout = useMobileLayout()
  const presentation = getComplianceNoticePresentation(isMobileLayout)
  const storageKey = useMemo(() => {
    if (!config) return ''
    return noticeStorageKey(userId || 'anonymous', config.featureKey)
  }, [config, userId])

  useEffect(() => {
    if (!config || !storageKey) {
      setVisible(false)
      return
    }
    setVisible(!isComplianceNoticeAcknowledged(userId || 'anonymous', config.featureKey))
  }, [config, storageKey, userId])

  const accept = () => {
    const acknowledgedUserId = userId || 'anonymous'
    const acknowledgedFeatureKey = config?.featureKey || ''
    try {
      const acknowledgement: NoticeAcknowledgement = {
        kind: NOTICE_ACKNOWLEDGEMENT_KIND,
        version: NOTICE_VERSION,
        userId: acknowledgedUserId,
        featureKey: acknowledgedFeatureKey,
        acknowledgedAt: new Date().toISOString(),
      }
      // This record only suppresses a repeatedly viewed notice. Sensitive
      // consent and legal acceptance remain server-authoritative.
      localStorage.setItem(storageKey, JSON.stringify(acknowledgement))
    } catch {
      // Local storage may be unavailable in locked-down browsers; the notice can still close for this session.
    }
    setVisible(false)
    window.dispatchEvent(new CustomEvent(COMPLIANCE_NOTICE_ACKNOWLEDGED_EVENT, {
      detail: {
        userId: acknowledgedUserId,
        featureKey: acknowledgedFeatureKey,
      },
    }))
  }

  useEffect(() => {
    if (!visible) return
    const previousFocus = document.activeElement instanceof HTMLElement
      ? document.activeElement
      : null
    const previousOverflow = document.body.style.overflow
    document.body.style.overflow = 'hidden'
    const frameId = window.requestAnimationFrame(() => initialFocusRef.current?.focus())
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key !== 'Tab') return
      const dialog = dialogRef.current
      if (!dialog) return
      const focusable = getFocusableElements(dialog)
      if (!focusable.length) {
        event.preventDefault()
        dialog.focus()
        return
      }
      const first = focusable[0]
      const last = focusable[focusable.length - 1]
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault()
        last.focus()
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault()
        first.focus()
      }
    }
    window.addEventListener('keydown', handleKeyDown)
    return () => {
      window.cancelAnimationFrame(frameId)
      window.removeEventListener('keydown', handleKeyDown)
      document.body.style.overflow = previousOverflow
      window.requestAnimationFrame(() => {
        if (previousFocus?.isConnected) previousFocus.focus()
      })
    }
  }, [visible])

  if (!config || !visible) return null

  const returnTo = `${location.pathname}${location.search}${location.hash}`
  const legalLink = (documentKey: string) => legalDocumentHref(documentKey, returnTo)

  return (
    <ModalPortal>
      <div className={presentation.overlayClassName}>
        <div
          ref={dialogRef}
          role="dialog"
          aria-modal="true"
          aria-labelledby={titleId}
          aria-describedby={descriptionId}
          tabIndex={-1}
          className={presentation.dialogClassName}
        >
          <div className={presentation.dragHandleClassName} aria-hidden="true" />

          <div className={presentation.bodyClassName}>
            <div className={presentation.iconClassName} aria-hidden="true">
              <ComplianceShieldMark className={presentation.iconMarkClassName} />
            </div>
            <div className={presentation.textClassName}>
              <h2 id={titleId} className={presentation.titleClassName}>
                {config.title}
              </h2>
              <p id={descriptionId} className={presentation.descriptionClassName}>
                {config.description}
              </p>
              <p className={presentation.helperClassName}>
                继续即表示你已了解本提示，并愿意遵守相关规则。
              </p>
            </div>
          </div>

          <nav className={presentation.navClassName} aria-label="相关协议">
            <Link
              className={presentation.legalLinkClassNames[0]}
              to={legalLink('terms')}
              target={presentation.legalLinkTarget}
              rel={presentation.legalLinkRel}
            >
              用户服务协议
            </Link>
            <Link
              className={presentation.legalLinkClassNames[1]}
              to={legalLink('privacy')}
              target={presentation.legalLinkTarget}
              rel={presentation.legalLinkRel}
            >
              隐私政策
            </Link>
            <Link
              className={presentation.legalLinkClassNames[2]}
              to={legalLink('ai-compliance')}
              target={presentation.legalLinkTarget}
              rel={presentation.legalLinkRel}
            >
              AI内容与数字人合规承诺
            </Link>
          </nav>

          <div className={presentation.footerClassName}>
            <button
              ref={initialFocusRef}
              type="button"
              onClick={accept}
              className={presentation.buttonClassName}
            >
              我已了解并继续
            </button>
          </div>
        </div>
      </div>
    </ModalPortal>
  )
}

function ComplianceShieldMark({ className }: { className: string }) {
  return (
    <svg
      viewBox="0 0 40 40"
      className={className}
      fill="none"
      xmlns="http://www.w3.org/2000/svg"
    >
      <circle cx="20" cy="20" r="19" fill="#F5F3FF" />
      <path
        d="M20 3.75 34 9.2v10.35c0 9.05-5.6 15.15-14 17.95-8.4-2.8-14-8.9-14-17.95V9.2L20 3.75Z"
        fill="#C4B5FD"
        stroke="#A78BFA"
        strokeWidth="1.8"
        strokeLinejoin="round"
      />
      <path
        d="m13.8 20.05 4.1 4.05 8.3-8.55"
        stroke="#FFFFFF"
        strokeWidth="2.35"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  )
}

function getFocusableElements(container: HTMLElement) {
  return Array.from(
    container.querySelectorAll<HTMLElement>(
      'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])',
    ),
  ).filter((element) => element.getAttribute('aria-hidden') !== 'true' && element.getClientRects().length > 0)
}
