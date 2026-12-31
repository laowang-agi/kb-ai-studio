import api from './client'
import type { TaskCreated } from './extract'

export type BenchmarkVideo = {
  aweme_id: string
  desc: string
  create_time: number
  create_date: string
  statistics: {
    digg_count: number
    comment_count: number
    share_count: number
    play_count: number
    collect_count: number
  }
  author: {
    sec_uid: string
    nickname: string
    unique_id: string
    avatar: string
    follower_count: number
  }
  video: {
    duration: number
    width: number
    height: number
    video_url: string
    cover_url: string
    dynamic_cover_url: string
  }
  music: {
    id: string
    title: string
    author: string
    duration: number
    play_url: string
  }
  is_ads: boolean
  is_cloud_brand: boolean
}

export type BenchmarkAccount = {
  nickname: string
  unique_id: string
  avatar: string
  follower_count: number
  following_count: number
  total_favorited: number
  aweme_count: number
}

export type BenchmarkVideosResponse = {
  success: boolean
  account: BenchmarkAccount | null
  sec_user_id: string
  total_videos: number
  videos: BenchmarkVideo[]
  error?: string
}

export type FetchBenchmarkVideosParams = {
  url: string
  cookie?: string
  max_pages?: number
  earliest_date?: string
  latest_date?: string
  tab?: 'post' | 'favorite'
}

export type BenchmarkLibrary = {
  id: string
  name: string
  platform: string
  sourceCreatorUrl: string
  titles: string[]
  updatedAt: string
}

export const fetchBenchmarkVideos = async (
  params: FetchBenchmarkVideosParams,
): Promise<TaskCreated> => {
  return api.post<TaskCreated>('/api/benchmark/account/videos-task', params, {
    timeoutMs: 120000,
  })
}

export const listBenchmarkLibraries = async (): Promise<BenchmarkLibrary[]> => {
  const data = await api.get<{ libraries: BenchmarkLibrary[] }>('/api/benchmark/libraries')
  return Array.isArray(data.libraries) ? data.libraries : []
}

export const saveBenchmarkLibrary = async (library: BenchmarkLibrary) => {
  return api.post<{ success: boolean; message: string; library: BenchmarkLibrary }>(
    '/api/benchmark/libraries',
    { library },
  )
}

export const deleteBenchmarkLibrary = async (libraryId: string) => {
  return api.delete<{ success: boolean; message: string }>(`/api/benchmark/libraries/${encodeURIComponent(libraryId)}`)
}
