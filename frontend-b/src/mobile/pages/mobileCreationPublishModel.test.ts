import { describe, expect, it } from 'vitest'

import type { ProjectState } from '../../api/project'
import type { PublishAccount } from '../../api/settings'
import {
  MOBILE_PUBLISH_ACCESS,
  buildMobileDeferredPublishUpdates,
  presentMobilePublishAccounts,
  resolveMobilePublishSummary,
  resolveWorkflowPublishAsset,
} from './mobileCreationPublishModel'

function project(steps: ProjectState['steps']): ProjectState {
  return {
    project_name: '交付项目',
    user_id: 'user-1',
    created_at: '2026-07-24T00:00:00Z',
    last_updated: '2026-07-24T00:00:00Z',
    steps,
  }
}

function account(overrides: Partial<PublishAccount> = {}): PublishAccount {
  return {
    id: 'account-1',
    platform: 'douyin',
    account_name: '品牌主账号',
    status: 'active',
    ...overrides,
  }
}

describe('mobileCreationPublishModel', () => {
  it('selects the newest valid workflow result and its cover', () => {
    const asset = resolveWorkflowPublishAsset(project({
      step3_metahuman: {
        completed: true,
        generated_video_url: '/03_avatar.mp4',
        generated_at: 100,
      },
      step4_smart_edit: {
        completed: true,
        generated_video_url: '/04_edit.mp4',
        source_video_path: '/03_avatar.mp4',
        source_generated_at: 100,
        generated_at: 200,
      },
      step5_subtitle: {
        completed: true,
        generated_video_url: '/05_subtitle.mp4',
        source_video_path: '/04_edit.mp4',
        source_generated_at: 200,
        generated_at: 300,
      },
      step6_bgm: {
        completed: true,
        generated_video_url: '/06_bgm.mp4',
        source_video_path: '/05_subtitle.mp4',
        source_generated_at: 300,
        generated_at: 400,
      },
      step7_cover: {
        completed: true,
        cover_enabled: true,
        generated_video_url: '/07_cover.mp4',
        cover_image_path: '/cover.png',
        source_video_path: '/06_bgm.mp4',
        source_generated_at: 400,
        generated_at: 500,
      },
    }))

    expect(asset).toMatchObject({
      videoPath: '/07_cover.mp4',
      label: '带封面成片',
      generatedAt: 500,
      coverPath: '/cover.png',
      hasCover: true,
    })
  })

  it('falls back around skipped or stale downstream steps', () => {
    const asset = resolveWorkflowPublishAsset(project({
      step3_metahuman: {
        completed: true,
        generated_video_url: '/03_current.mp4',
        generated_at: 500,
      },
      step4_smart_edit: {
        completed: true,
        skip_smart_edit: true,
        generated_video_url: '/04_old.mp4',
      },
      step5_subtitle: {
        completed: true,
        generated_video_url: '/05_old.mp4',
        source_video_path: '/04_old.mp4',
        source_generated_at: 100,
      },
      step6_bgm: {
        completed: true,
        generated_video_url: '/06_old.mp4',
        source_video_path: '/05_old.mp4',
      },
      step7_cover: {
        completed: true,
        generated_video_url: '/07_old.mp4',
        cover_image_path: '/stale-cover.png',
        source_video_path: '/06_old.mp4',
      },
    }))

    expect(asset.videoPath).toBe('/03_current.mp4')
    expect(asset.label).toBe('口播视频')
    expect(asset.hasCover).toBe(false)
  })

  it('honors an already saved custom publish video without enabling upload', () => {
    const summary = resolveMobilePublishSummary(project({
      step3_metahuman: {
        completed: true,
        generated_video_url: '/03_avatar.mp4',
      },
      step8_publish: {
        completed: false,
        use_custom_video: true,
        custom_video_path: '/saved/custom.mp4',
        custom_video_name: '客户终版.mp4',
      },
    }))

    expect(summary.asset).toMatchObject({
      isCustomVideo: true,
      videoPath: '/saved/custom.mp4',
      label: '自定义视频 · 客户终版.mp4',
    })
  })

  it('restores title, topics and saved desktop targets as read-only summary', () => {
    const summary = resolveMobilePublishSummary(project({
      step1_copywriting: {
        completed: true,
        generated_title: '知识库如何提效',
        generated_topics: ['AI工具', '知识管理'],
      },
      step8_publish: {
        completed: false,
        selected_platforms: ['douyin', 'xhs'],
        account_ids: ['account-1'],
        selected_accounts: {
          douyin: ['account-1'],
          xhs: ['account-2'],
        },
        publish_mode: 'scheduled',
        publish_at: '2026-07-25T10:00:00+08:00',
      },
    }))

    expect(summary.title).toBe('知识库如何提效')
    expect(summary.tags).toEqual(['AI工具', '知识管理'])
    expect(summary.selectedAccountIds).toEqual(['account-1', 'account-2'])
    expect(summary.selectedPlatforms).toEqual(['douyin', 'xhs'])
    expect(summary.publishMode).toBe('scheduled')
  })

  it('marks a ready mobile result complete when publishing is deferred', () => {
    const value = project({
      step3_metahuman: {
        completed: true,
        generated_video_url: '/03_avatar.mp4',
        project_video_path: '/projects/03_avatar.mp4',
        generated_at: 100,
      },
    })

    expect(buildMobileDeferredPublishUpdates(value, true)).toEqual({
      completed: true,
      status: 'completed',
      skip_publish: true,
      publish_selected_video_path: '/projects/03_avatar.mp4',
      publish_selected_video_label: '口播视频',
    })
    expect(buildMobileDeferredPublishUpdates(value, false)).toMatchObject({
      completed: false,
      status: 'draft',
      skip_publish: false,
    })
  })

  it('does not complete deferred publishing before a final asset exists', () => {
    expect(buildMobileDeferredPublishUpdates(project({}), true)).toMatchObject({
      completed: false,
      status: 'draft',
      skip_publish: true,
    })
  })

  it('sorts selected and active accounts first without mutating them', () => {
    const accounts = [
      account({
        id: 'account-2',
        platform: 'xhs',
        account_name: '失效账号',
        status: 'expired',
      }),
      account(),
    ]
    const presented = presentMobilePublishAccounts(accounts, ['account-2'])

    expect(presented[0]).toMatchObject({
      selected: true,
      active: false,
      platformLabel: '小红书',
    })
    expect(presented[1]).toMatchObject({
      selected: false,
      active: true,
      platformLabel: '抖音',
    })
    expect(accounts[0].id).toBe('account-2')
  })

  it('inherits the existing fail-closed mobile publish policy', () => {
    expect(MOBILE_PUBLISH_ACCESS).toEqual({
      canReadAccountStatus: true,
      canAuthorizeAccount: false,
      canVerifyAccount: false,
      canReadPlatformWorks: false,
      canAutoPublish: false,
      canEditAccountCredentials: false,
      canPrepareDesktopHandoff: false,
      canPersistPublishDraft: false,
    })
  })
})
