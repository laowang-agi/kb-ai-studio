import { useEffect, useRef } from 'react'
import { getTaskResult, type TaskResult } from '../../api/tasks'

type TaskFetcher<T> = (taskId: string) => Promise<TaskResult<T>>

type UseTaskPollingOptions<T> = {
  taskId: string | null | undefined
  enabled?: boolean
  intervalMs?: number
  pollImmediately?: boolean
  failureNoticeThreshold?: number
  getTask?: TaskFetcher<T>
  onTask: (task: TaskResult<T>) => void | Promise<void>
  onPollError?: (error: unknown, failureCount: number) => void
  onNoticeablePollError?: (error: unknown, failureCount: number) => void
}

const DEFAULT_INTERVAL_MS = 1500
const DEFAULT_FAILURE_NOTICE_THRESHOLD = 5

export function formatTaskPollErrorDetail(error: unknown) {
  return error instanceof Error && error.message ? `：${error.message}` : ''
}

export function useTaskPolling<T>({
  taskId,
  enabled = true,
  intervalMs = DEFAULT_INTERVAL_MS,
  pollImmediately = true,
  failureNoticeThreshold = DEFAULT_FAILURE_NOTICE_THRESHOLD,
  getTask = getTaskResult,
  onTask,
  onPollError,
  onNoticeablePollError,
}: UseTaskPollingOptions<T>) {
  const callbacksRef = useRef({
    getTask,
    onTask,
    onPollError,
    onNoticeablePollError,
  })

  callbacksRef.current = {
    getTask,
    onTask,
    onPollError,
    onNoticeablePollError,
  }

  useEffect(() => {
    if (!enabled || !taskId) return

    let cancelled = false
    let inFlight = false
    let failureCount = 0

    const poll = async () => {
      if (inFlight) return
      inFlight = true
      try {
        const task = await callbacksRef.current.getTask(taskId)
        if (cancelled) return
        failureCount = 0
        await callbacksRef.current.onTask(task)
      } catch (error) {
        if (cancelled) return
        failureCount += 1
        callbacksRef.current.onPollError?.(error, failureCount)
        if (failureCount === failureNoticeThreshold) {
          callbacksRef.current.onNoticeablePollError?.(error, failureCount)
        }
      } finally {
        inFlight = false
      }
    }

    if (pollImmediately) void poll()
    const timer = window.setInterval(() => void poll(), intervalMs)

    return () => {
      cancelled = true
      window.clearInterval(timer)
    }
  }, [enabled, failureNoticeThreshold, intervalMs, pollImmediately, taskId])
}
