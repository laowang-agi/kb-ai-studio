import { describe, expect, it } from 'vitest'

import {
  getComplianceNoticeForPath,
  getComplianceNoticePresentation,
} from './ComplianceNotice'

describe('compliance notice presentation', () => {
  it('keeps the approved bottom sheet treatment on mobile', () => {
    const presentation = getComplianceNoticePresentation(true)

    expect(presentation.overlayClassName).toContain('items-end')
    expect(presentation.dialogClassName).toContain('rounded-t-[24px]')
    expect(presentation.dialogClassName).toContain('min-h-[305px]')
    expect(presentation.dragHandleClassName).not.toBe('hidden')
    expect(presentation.titleClassName).toContain('text-[15px]')
    expect(presentation.buttonClassName).toContain('w-full')
    expect(presentation.legalLinkTarget).toBeUndefined()
  })

  it('uses a centered desktop dialog with desktop typography', () => {
    const presentation = getComplianceNoticePresentation(false)

    expect(presentation.overlayClassName).toContain('items-center')
    expect(presentation.overlayClassName).not.toContain('items-end')
    expect(presentation.dialogClassName).toContain('rounded-[24px]')
    expect(presentation.dialogClassName).not.toContain('rounded-t-')
    expect(presentation.dragHandleClassName).toBe('hidden')
    expect(presentation.titleClassName).toContain('text-[19px]')
    expect(presentation.buttonClassName).not.toContain('w-full')
    expect(presentation.legalLinkTarget).toBe('_blank')
    expect(presentation.legalLinkRel).toBe('noreferrer')
  })

  it('continues to identify creation routes as creation compliance', () => {
    expect(getComplianceNoticeForPath('/creation')?.featureKey).toBe('creation')
    expect(getComplianceNoticeForPath('/creation?project=测试-1')?.featureKey).toBe('creation')
  })
})
