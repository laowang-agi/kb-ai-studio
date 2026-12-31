import { renderToStaticMarkup } from 'react-dom/server'
import { StaticRouter } from 'react-router-dom'
import { describe, expect, it, vi } from 'vitest'

vi.mock('../../api/auth', () => ({
  acceptLegalAgreements: vi.fn(),
  getLegalStatus: vi.fn(),
}))
vi.mock('../feedback/ToastContext', () => ({
  useToast: () => ({ showError: vi.fn(), showSuccess: vi.fn(), showInfo: vi.fn() }),
}))

import type { LegalDocumentStatus } from '../../api/auth'
import { LegalDocumentCheckbox, buildAutoCheckedAgreements } from './LegalAcceptanceGate'

function makeDoc(document_id: string, document_key: string, title: string, content_sha256: string): LegalDocumentStatus {
  return {
    document_id,
    document_key,
    title,
    subtitle: '',
    version: 'kb-ai-legal-v1',
    content_sha256,
    category: 'legal',
    status: 'active',
    effective_at: '2026-01-01',
    published_at: '2026-01-01',
    content_url: `/api/auth/legal/documents/${document_key}`,
    accepted: false,
    accepted_at: '',
  }
}

const sampleDocs: LegalDocumentStatus[] = [
  makeDoc('doc-terms', 'terms', '用户服务协议', 'sha-terms'),
  makeDoc('doc-privacy', 'privacy', '隐私政策', 'sha-privacy'),
  makeDoc('doc-ai', 'ai-compliance', 'AI内容与数字人合规承诺', 'sha-ai'),
]

describe('LegalAcceptanceGate', () => {
  it('renders checkboxes enabled immediately without requiring pre-read', () => {
    const html = renderToStaticMarkup(
      <StaticRouter location="/">
        <LegalDocumentCheckbox
          document={sampleDocs[0]}
          checked={false}
          initialFocus
          documentHref="/legal/terms?returnTo=%2F"
          openInNewTab
          onChange={vi.fn()}
        />
      </StaticRouter>,
    )
    expect(html).not.toContain('disabled=""')
    expect(html).not.toContain('cursor-not-allowed')
    expect(html).toContain('用户服务协议')
  })

  it('auto-checks all agreements and builds complete submission payload on confirm', () => {
    const result = buildAutoCheckedAgreements(sampleDocs)
    expect(result.checkedMap).toEqual({
      terms: true,
      privacy: true,
      'ai-compliance': true,
    })
    expect(result.payload).toEqual([
      { document_id: 'doc-terms', document_key: 'terms', version: 'kb-ai-legal-v1', content_sha256: 'sha-terms' },
      { document_id: 'doc-privacy', document_key: 'privacy', version: 'kb-ai-legal-v1', content_sha256: 'sha-privacy' },
      { document_id: 'doc-ai', document_key: 'ai-compliance', version: 'kb-ai-legal-v1', content_sha256: 'sha-ai' },
    ])
  })
})
