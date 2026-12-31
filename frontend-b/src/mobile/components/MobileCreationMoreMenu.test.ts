import { describe, expect, it } from 'vitest'

import { MOBILE_CREATION_MORE_MENU_COPY } from './MobileCreationMoreMenu'

describe('mobile creation more menu', () => {
  it('offers only supported navigation and close actions', () => {
    expect(MOBILE_CREATION_MORE_MENU_COPY.allStepsLabel).toBe('查看全部步骤')
    expect(MOBILE_CREATION_MORE_MENU_COPY.tasksLabel).toBe('查看任务中心')
    expect(MOBILE_CREATION_MORE_MENU_COPY.closeLabel).toBe('取消')

    const copy = Object.values(MOBILE_CREATION_MORE_MENU_COPY).join(' ')
    expect(copy).not.toContain('暂停任务')
    expect(copy).not.toContain('取消任务')
  })
})
