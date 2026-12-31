import { beforeEach, describe, expect, it, vi } from 'vitest'

const clientMocks = vi.hoisted(() => ({
  post: vi.fn(),
}))

vi.mock('./client', () => ({
  default: {
    delete: vi.fn(),
    get: vi.fn(),
    post: clientMocks.post,
    postForm: vi.fn(),
    put: vi.fn(),
  },
  API_BASE_URL: 'http://127.0.0.1:8777',
  getAuthHeaders: vi.fn(() => ({})),
}))

import {
  buildCoverTemplatePreviewComposition,
  type CoverTemplatePreviewCompositionRequest,
} from './coverTemplate'

describe('cover template preview requests', () => {
  beforeEach(() => {
    clientMocks.post.mockReset()
  })

  it('uses silent API feedback because the preview card owns its fallback UI', async () => {
    clientMocks.post.mockResolvedValue({
      success: true,
      html: '<html></html>',
      width: 1080,
      height: 1920,
      composition_template: 'classic-title',
    })
    const payload: CoverTemplatePreviewCompositionRequest = {
      style: {} as CoverTemplatePreviewCompositionRequest['style'],
      title_text: '封面标题',
      base_image_url: '/api/cover-templates/template-a/cover-image',
      composition_template: 'classic-title',
      overlay_text: true,
    }

    await buildCoverTemplatePreviewComposition(payload)

    expect(clientMocks.post).toHaveBeenCalledWith(
      '/api/cover-templates/preview-composition',
      payload,
      { timeoutMs: 60000, silentError: true },
    )
  })
})
