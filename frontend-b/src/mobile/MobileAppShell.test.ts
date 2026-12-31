import { describe, expect, it } from 'vitest'

import {
  canUseMobileHistoryBack,
  getMobilePrimaryHeaderOwner,
  getMobileBackFallback,
  isMobileCreationEditorRoute,
  shouldShowMobileBottomNavigation,
  shouldUseDeterministicMobileBack,
} from './MobileAppShell'

describe('getMobilePrimaryHeaderOwner', () => {
  it('gives every primary destination exactly one shared top-bar owner', () => {
    expect(getMobilePrimaryHeaderOwner('/')).toBe('shell')
    expect(getMobilePrimaryHeaderOwner('/home')).toBe('shell')
    expect(getMobilePrimaryHeaderOwner('/creation')).toBe('shell')
    expect(getMobilePrimaryHeaderOwner('/tasks')).toBe('page')
    expect(getMobilePrimaryHeaderOwner('/works')).toBe('page')
    expect(getMobilePrimaryHeaderOwner('/me')).toBe('shell')
  })

  it('does not add a primary top bar to editors or secondary pages', () => {
    expect(getMobilePrimaryHeaderOwner(
      '/creation',
      '?project=demo&step=3&edit=3',
    )).toBe('none')
    expect(getMobilePrimaryHeaderOwner('/tasks/task-1')).toBe('none')
    expect(getMobilePrimaryHeaderOwner('/works/project-1')).toBe('none')
    expect(getMobilePrimaryHeaderOwner('/settings')).toBe('none')
    expect(getMobilePrimaryHeaderOwner('/me/sessions')).toBe('none')
  })
})

describe('isMobileCreationEditorRoute', () => {
  it('recognizes only valid Creation Studio editors', () => {
    expect(isMobileCreationEditorRoute('/creation', '?project=demo&step=3&edit=3')).toBe(true)
    expect(isMobileCreationEditorRoute('/creation', '?step=8&edit=8')).toBe(true)
    expect(isMobileCreationEditorRoute('/creation', '?edit=8')).toBe(false)
    expect(isMobileCreationEditorRoute('/creation', '?step=1&edit=2')).toBe(false)
    expect(isMobileCreationEditorRoute('/creation', '?edit=0')).toBe(false)
    expect(isMobileCreationEditorRoute('/creation', '?edit=9')).toBe(false)
    expect(isMobileCreationEditorRoute('/creation', '?edit=oops')).toBe(false)
    expect(isMobileCreationEditorRoute('/tasks', '?edit=3')).toBe(false)
  })
})

describe('shouldShowMobileBottomNavigation', () => {
  it('shows the five-tab bar only on primary destinations', () => {
    expect(shouldShowMobileBottomNavigation('/home')).toBe(true)
    expect(shouldShowMobileBottomNavigation('/home/')).toBe(true)
    expect(shouldShowMobileBottomNavigation('/creation', '?project=demo&step=3&edit=3')).toBe(true)
    expect(shouldShowMobileBottomNavigation('/tasks')).toBe(true)
    expect(shouldShowMobileBottomNavigation('/works')).toBe(true)
    expect(shouldShowMobileBottomNavigation('/me')).toBe(true)
  })

  it('keeps secondary pages focused on back navigation and contextual actions', () => {
    expect(shouldShowMobileBottomNavigation('/')).toBe(false)
    expect(shouldShowMobileBottomNavigation('/tasks/task-1')).toBe(false)
    expect(shouldShowMobileBottomNavigation('/works/project-1')).toBe(false)
    expect(shouldShowMobileBottomNavigation('/avatars')).toBe(false)
    expect(shouldShowMobileBottomNavigation('/voices')).toBe(false)
    expect(shouldShowMobileBottomNavigation('/settings')).toBe(false)
    expect(shouldShowMobileBottomNavigation('/settings/templates')).toBe(false)
    expect(shouldShowMobileBottomNavigation('/settings/materials')).toBe(false)
    expect(shouldShowMobileBottomNavigation('/settings/subtitles')).toBe(false)
    expect(shouldShowMobileBottomNavigation('/settings/covers')).toBe(false)
    expect(shouldShowMobileBottomNavigation('/settings/privacy')).toBe(false)
    expect(shouldShowMobileBottomNavigation('/settings/accounts')).toBe(false)
    expect(shouldShowMobileBottomNavigation('/settings/models')).toBe(false)
    expect(shouldShowMobileBottomNavigation('/me/sessions')).toBe(false)
    expect(shouldShowMobileBottomNavigation('/download')).toBe(false)
  })
})

describe('mobile shell back navigation', () => {
  it('uses router history only when the current app entry has a previous index', () => {
    expect(canUseMobileHistoryBack({ idx: 2 })).toBe(true)
    expect(canUseMobileHistoryBack({ idx: 0 })).toBe(false)
    expect(canUseMobileHistoryBack({ idx: -1 })).toBe(false)
    expect(canUseMobileHistoryBack({ idx: '2' })).toBe(false)
    expect(canUseMobileHistoryBack(null)).toBe(false)
  })

  it('falls back to the nearest reachable parent for direct deep links', () => {
    expect(getMobileBackFallback('/tasks/task-1')).toBe('/tasks')
    expect(getMobileBackFallback('/works/七月发布')).toBe('/works')
    expect(getMobileBackFallback('/avatars/new')).toBe('/avatars')
    expect(getMobileBackFallback('/voices/new')).toBe('/voices')
    expect(getMobileBackFallback('/avatars')).toBe('/me')
    expect(getMobileBackFallback('/voices')).toBe('/me')
    expect(getMobileBackFallback('/settings')).toBe('/me')
    expect(getMobileBackFallback('/settings/privacy')).toBe('/settings')
    expect(getMobileBackFallback('/me/sessions')).toBe('/me')
    expect(getMobileBackFallback('/download')).toBe('/home')
    expect(getMobileBackFallback('/settings/templates/rewrite/template-1')).toBe(
      '/settings/templates/rewrite',
    )
    expect(getMobileBackFallback(
      '/settings/materials/asset-1',
      '?library=产品素材&ignored=1',
    )).toBe('/settings/materials?library=%E4%BA%A7%E5%93%81%E7%B4%A0%E6%9D%90')
    expect(getMobileBackFallback('/unknown')).toBe('/home')
  })

  it('returns template management to the exact creation editor without losing context', () => {
    const returnTo = '/creation?project=七月发布&step=1&edit=1&source=topic'
    const encodedSearch = `?${new URLSearchParams({ returnTo }).toString()}`

    expect(getMobileBackFallback(
      '/settings/templates/style/template-1',
      encodedSearch,
    )).toBe(
      `/settings/templates/style?${new URLSearchParams({ returnTo }).toString()}`,
    )
    expect(getMobileBackFallback(
      '/settings/templates/style',
      encodedSearch,
    )).toBe(returnTo)
    expect(getMobileBackFallback(
      '/settings/templates',
      encodedSearch,
    )).toBe(returnTo)
  })

  it('rejects external template return targets and keeps the settings fallback', () => {
    expect(getMobileBackFallback(
      '/settings/templates/style',
      '?returnTo=https%3A%2F%2Fevil.example',
    )).toBe('/settings/templates')
    expect(getMobileBackFallback(
      '/settings/templates',
      '?returnTo=%2F%2Fevil.example',
    )).toBe('/settings')
  })

  it('keeps unsaved template editors on router-owned push navigation', () => {
    expect(shouldUseDeterministicMobileBack('/settings/templates/rewrite')).toBe(true)
    expect(shouldUseDeterministicMobileBack('/settings/templates/rewrite/template-1')).toBe(true)
    expect(shouldUseDeterministicMobileBack('/settings/templates')).toBe(false)
    expect(shouldUseDeterministicMobileBack('/settings/materials/asset-1')).toBe(false)
  })
})
