import { afterEach, describe, expect, it, vi } from 'vitest'

import {
  MATERIAL_LIBRARY_MAX_ITEMS,
  isMaterialLibraryFull,
  materialLibraryCountLabel,
  materialUploadErrorMessage,
  readMaterialVideoDuration,
  validateMaterialLibrarySelectionCount,
  validateMaterialUploadSelection,
  validateMaterialVideoDuration,
} from './materialUploadValidation'

function videoFile(name: string) {
  return { name } as File
}

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('material library upload limits', () => {
  it('allows exactly 20 items and blocks any selection beyond the remaining capacity', () => {
    expect(validateMaterialLibrarySelectionCount(19, 1)).toBeNull()
    expect(validateMaterialLibrarySelectionCount(19, 2)).toContain('本次最多还能上传 1 个')
    expect(validateMaterialLibrarySelectionCount(20, 1)).toContain('已达到 20 个上限')
    expect(isMaterialLibraryFull(19)).toBe(false)
    expect(isMaterialLibraryFull(20)).toBe(true)
    expect(materialLibraryCountLabel(20)).toBe(`20/${MATERIAL_LIBRARY_MAX_ITEMS}`)
  })

  it('accepts a 10.0-second video and rejects any duration over 10 seconds', () => {
    expect(validateMaterialVideoDuration('ten.mp4', 10)).toBeNull()
    expect(validateMaterialVideoDuration('too-long.mp4', 10.001)).toContain('时长 10.001 秒，超过 10 秒上限')
  })

  it('rejects missing, non-finite, and non-positive metadata', () => {
    expect(validateMaterialVideoDuration('missing.mp4', null)).toContain('无法读取')
    expect(validateMaterialVideoDuration('nan.mp4', Number.NaN)).toContain('无法读取')
    expect(validateMaterialVideoDuration('zero.mp4', 0)).toContain('无法读取')
  })

  it('reads browser video metadata and releases the temporary object URL', async () => {
    const revokeObjectURL = vi.fn()
    const fakeVideo = {
      duration: 10,
      preload: '',
      src: '',
      onloadedmetadata: null as null | (() => void),
      onerror: null as null | (() => void),
      removeAttribute: vi.fn(),
      load: vi.fn(),
    }
    vi.stubGlobal('URL', {
      createObjectURL: vi.fn(() => 'blob:material-video'),
      revokeObjectURL,
    })
    vi.stubGlobal('document', {
      createElement: vi.fn(() => fakeVideo),
    })

    const durationPromise = readMaterialVideoDuration(videoFile('ten.mp4'))
    fakeVideo.onloadedmetadata?.()

    await expect(durationPromise).resolves.toBe(10)
    expect(fakeVideo.preload).toBe('metadata')
    expect(fakeVideo.removeAttribute).toHaveBeenCalledWith('src')
    expect(revokeObjectURL).toHaveBeenCalledWith('blob:material-video')
  })

  it('checks batch capacity before reading metadata so an oversized PC selection never partially uploads', async () => {
    const readDuration = vi.fn(async () => 5)
    const result = await validateMaterialUploadSelection(
      [videoFile('one.mp4'), videoFile('two.mp4')],
      19,
      { readDuration },
    )

    expect(result.ok).toBe(false)
    expect(result.ok ? '' : result.message).toContain('你选择了 2 个')
    expect(readDuration).not.toHaveBeenCalled()
  })

  it('rejects the complete selection when one chosen video is too long or unreadable', async () => {
    const durations = new Map([
      ['ready.mp4', 10],
      ['long.mp4', 10.2],
      ['broken.mov', null],
    ])
    const result = await validateMaterialUploadSelection(
      [videoFile('ready.mp4'), videoFile('long.mp4'), videoFile('broken.mov')],
      10,
      { readDuration: async (file) => durations.get(file.name) ?? null },
    )

    expect(result.ok).toBe(false)
    const message = result.ok ? '' : result.message
    expect(message).toContain('long.mp4')
    expect(message).toContain('10.2 秒')
    expect(message).toContain('broken.mov')
    expect(message).toContain('无法读取')
  })

  it('uses friendly backend quota and duration errors when server authority rejects a stale client', () => {
    expect(materialUploadErrorMessage({
      detail: {
        code: 'material_library_limit_exceeded',
        currentCount: 20,
        maxCount: 20,
      },
    }, '上传失败')).toContain('已达到 20 个上限')

    expect(materialUploadErrorMessage({
      detail: {
        code: 'material_duration_exceeded',
        durationSeconds: 12.45,
        maxDurationSeconds: 10,
      },
    }, '上传失败')).toContain('12.45 秒')

    expect(materialUploadErrorMessage({
      detail: {
        code: 'material_duration_invalid',
      },
    }, '上传失败')).toContain('服务器无法读取视频时长')

    expect(materialUploadErrorMessage({
      detail: {
        code: 'material_library_limit_exceeded',
        message: '服务端提供的明确错误',
      },
    }, '上传失败')).toBe('服务端提供的明确错误')
  })
})
