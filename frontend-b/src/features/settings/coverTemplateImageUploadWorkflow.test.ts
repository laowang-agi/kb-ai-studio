import { describe, expect, it, vi } from 'vitest'

import type { CoverTemplate } from '../../api/coverTemplate'
import {
  persistCoverTemplateThenUploadImage,
  toCoverTemplateUploadProgress,
} from './coverTemplateImageUploadWorkflow'

function template(): CoverTemplate {
  return {
    id: 'cover-template-new',
    name: 'New cover',
    description: '',
    style: {} as CoverTemplate['style'],
    layoutVersion: 2,
    sourceMode: 'clean_first_frame',
    customCoverMode: 'overlay_text',
    coverImagePath: '',
    previewTitleText: 'Preview',
    previewClassName: 'from-zinc-950 via-zinc-900 to-neutral-800',
    compositionTemplate: 'classic-title',
    isDefault: false,
    updatedAt: '2026-07-28 16:20',
  }
}

describe('cover template image upload workflow', () => {
  it('switches to processing as soon as browser transfer reaches 100%', () => {
    expect(toCoverTemplateUploadProgress({
      loaded: 1024,
      total: 1024,
      percent: 1,
      bytesPerSecond: 512,
      remainingMs: 0,
      elapsedMs: 2000,
    })).toMatchObject({
      phase: 'processing',
      loaded: 1024,
      total: 1024,
      percent: 1,
      speedBytesPerSecond: 0,
      remainingMs: null,
    })

    expect(toCoverTemplateUploadProgress({
      loaded: 512,
      total: 1024,
      percent: 0.5,
      bytesPerSecond: 256,
      remainingMs: 2000,
      elapsedMs: 2000,
    })).toMatchObject({
      phase: 'uploading',
      percent: 0.5,
    })
  })

  it('creates a new template before uploading its image', async () => {
    const calls: string[] = []
    const draft = template()
    const result = await persistCoverTemplateThenUploadImage({
      template: draft,
      alreadyPersisted: false,
      createTemplate: vi.fn(async (value) => {
        calls.push(`create:${value.id}`)
        return value
      }),
      updateTemplate: vi.fn(async () => {
        throw new Error('update should not run')
      }),
      onPersisted: vi.fn((_value, created) => {
        calls.push(`persisted:${created}`)
      }),
      uploadImage: vi.fn(async (templateId) => {
        calls.push(`upload:${templateId}`)
        return { success: true, message: 'ok', path: 'cover.png' }
      }),
    })

    expect(calls).toEqual([
      'create:cover-template-new',
      'persisted:true',
      'upload:cover-template-new',
    ])
    expect(result).toMatchObject({
      created: true,
      upload: { path: 'cover.png' },
    })
  })

  it('updates existing metadata before replacing the image', async () => {
    const calls: string[] = []
    const draft = template()
    await persistCoverTemplateThenUploadImage({
      template: draft,
      alreadyPersisted: true,
      createTemplate: vi.fn(async () => {
        throw new Error('create should not run')
      }),
      updateTemplate: vi.fn(async (value) => {
        calls.push(`update:${value.id}`)
        return value
      }),
      uploadImage: vi.fn(async (templateId) => {
        calls.push(`upload:${templateId}`)
        return { success: true, message: 'ok', path: 'replacement.png' }
      }),
    })

    expect(calls).toEqual([
      'update:cover-template-new',
      'upload:cover-template-new',
    ])
  })

  it('never uploads when template persistence fails', async () => {
    const uploadImage = vi.fn()

    await expect(persistCoverTemplateThenUploadImage({
      template: template(),
      alreadyPersisted: false,
      createTemplate: vi.fn(async () => {
        throw new Error('create failed')
      }),
      updateTemplate: vi.fn(async (value) => value),
      uploadImage,
    })).rejects.toThrow('create failed')

    expect(uploadImage).not.toHaveBeenCalled()
  })
})
