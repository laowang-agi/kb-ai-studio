type SavePickerFileHandle = {
  createWritable: () => Promise<{
    write: (data: Blob | BufferSource | string) => Promise<void>
    close: () => Promise<void>
    abort?: () => Promise<void>
  }>
}

type SavePickerWindow = Window & {
  showSaveFilePicker?: (options: {
    suggestedName?: string
    types?: Array<{
      description: string
      accept: Record<string, string[]>
    }>
  }) => Promise<SavePickerFileHandle>
}

export type BlobSaveResult = 'saved' | 'download-started' | 'cancelled'

export async function saveZipBlob(
  blob: Blob,
  suggestedName: string,
  description: string,
  extensions: string[] = ['.zip'],
): Promise<BlobSaveResult> {
  const saveFilePicker = (window as SavePickerWindow).showSaveFilePicker
  if (typeof saveFilePicker === 'function') {
    try {
      const handle = await saveFilePicker({
        suggestedName,
        types: [
          {
            description,
            accept: { 'application/octet-stream': extensions },
          },
        ],
      })
      const writable = await handle.createWritable()
      await writable.write(blob)
      await writable.close()
      return 'saved'
    } catch (error) {
      if (error instanceof DOMException && error.name === 'AbortError') {
        return 'cancelled'
      }
      console.warn('Save file picker failed, falling back to browser download.', error)
    }
  }

  const url = window.URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = suggestedName
  document.body.appendChild(link)
  link.click()
  link.remove()
  window.URL.revokeObjectURL(url)
  return 'download-started'
}

async function getDownloadErrorMessage(response: Response, fallback: string) {
  const data = await response.json().catch(() => null)
  if (data && typeof data === 'object') {
    const detail = (data as Record<string, unknown>).detail
    if (typeof detail === 'string' && detail.trim()) {
      return detail
    }
    const message = (data as Record<string, unknown>).message
    if (typeof message === 'string' && message.trim()) {
      return message
    }
  }
  return fallback
}

export async function saveUrlToFile(
  url: string,
  suggestedName: string,
  description: string,
  extensions: string[] = ['.zip'],
  init?: RequestInit,
): Promise<BlobSaveResult> {
  const saveFilePicker = (window as SavePickerWindow).showSaveFilePicker
  if (typeof saveFilePicker === 'function') {
    let writable: Awaited<ReturnType<SavePickerFileHandle['createWritable']>> | null = null
    try {
      const handle = await saveFilePicker({
        suggestedName,
        types: [
          {
            description,
            accept: { 'application/octet-stream': extensions },
          },
        ],
      })
      const response = await fetch(url, { ...init, credentials: init?.credentials ?? 'include' })
      if (!response.ok) {
        throw new Error(await getDownloadErrorMessage(response, '文件下载失败'))
      }

      writable = await handle.createWritable()
      if (!response.body) {
        await writable.write(await response.blob())
      } else {
        const reader = response.body.getReader()
        while (true) {
          const { done, value } = await reader.read()
          if (done) break
          if (value) {
            await writable.write(value)
          }
        }
      }
      await writable.close()
      return 'saved'
    } catch (error) {
      if (writable?.abort) {
        await writable.abort().catch(() => undefined)
      }
      if (error instanceof DOMException && error.name === 'AbortError') {
        return 'cancelled'
      }
      throw error
    }
  }

  const link = document.createElement('a')
  link.href = url
  link.download = suggestedName
  document.body.appendChild(link)
  link.click()
  link.remove()
  return 'download-started'
}
