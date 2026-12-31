import { describe, expect, it, vi } from 'vitest'
import {
  bindHyperframesVideoFrameSync,
  type HyperframesVideoSyncSource,
} from './hyperframesVideoSync'

class FakeVideo implements HyperframesVideoSyncSource {
  currentTime = 0
  paused = true
  ended = false
  private nextHandle = 1
  private listeners = new Map<string, Set<EventListener>>()
  private frameCallbacks = new Map<number, (now: number, metadata: { mediaTime?: number }) => void>()

  addEventListener(type: string, listener: EventListener) {
    const listeners = this.listeners.get(type) ?? new Set<EventListener>()
    listeners.add(listener)
    this.listeners.set(type, listeners)
  }

  removeEventListener(type: string, listener: EventListener) {
    this.listeners.get(type)?.delete(listener)
  }

  requestVideoFrameCallback(callback: (now: number, metadata: { mediaTime?: number }) => void) {
    const handle = this.nextHandle++
    this.frameCallbacks.set(handle, callback)
    return handle
  }

  cancelVideoFrameCallback(handle: number) {
    this.frameCallbacks.delete(handle)
  }

  dispatch(type: string) {
    for (const listener of this.listeners.get(type) ?? []) listener(new Event(type))
  }

  presentFrame(mediaTime: number) {
    const entry = this.frameCallbacks.entries().next().value as [number, (now: number, metadata: { mediaTime?: number }) => void] | undefined
    if (!entry) throw new Error('No video frame callback is scheduled')
    this.frameCallbacks.delete(entry[0])
    entry[1](performance.now(), { mediaTime })
  }

  get scheduledFrameCount() {
    return this.frameCallbacks.size
  }
}

const unusedScheduler = {
  requestAnimationFrame: vi.fn(() => 1),
  cancelAnimationFrame: vi.fn(),
}

describe('HyperFrames video frame synchronization', () => {
  it('seeks once per decoded video frame while playback is active', () => {
    const video = new FakeVideo()
    const seek = vi.fn()
    const detach = bindHyperframesVideoFrameSync(video, seek, unusedScheduler)

    video.currentTime = 1.25
    video.paused = false
    video.dispatch('play')
    expect(seek).toHaveBeenLastCalledWith(1.25)
    expect(video.scheduledFrameCount).toBe(1)

    video.presentFrame(1.283)
    video.presentFrame(1.316)
    expect(seek.mock.calls.map(([time]) => time)).toEqual([1.25, 1.283, 1.316])
    expect(video.scheduledFrameCount).toBe(1)

    video.paused = true
    video.dispatch('pause')
    expect(video.scheduledFrameCount).toBe(0)
    detach()
  })

  it('resynchronizes an in-progress seek without starting a paused loop', () => {
    const video = new FakeVideo()
    const seek = vi.fn()
    const detach = bindHyperframesVideoFrameSync(video, seek, unusedScheduler)

    video.currentTime = 2.4
    video.dispatch('seeked')
    expect(seek).not.toHaveBeenCalled()

    video.paused = false
    video.dispatch('play')
    video.currentTime = 4.1
    video.dispatch('seeking')
    expect(seek).toHaveBeenLastCalledWith(4.1)
    expect(video.scheduledFrameCount).toBe(1)
    detach()
  })
})
