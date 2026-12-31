import { describe, expect, it } from 'vitest'

import { sanitizeMobileReturnTo } from './MobileWorkspace'

describe('sanitizeMobileReturnTo', () => {
  it('keeps supported nested mobile routes and their query state', () => {
    expect(sanitizeMobileReturnTo('/voices/new?type=bgm')).toBe('/voices/new?type=bgm')
    expect(sanitizeMobileReturnTo('/settings/templates/rewrite/品牌仿写')).toBe(
      '/settings/templates/rewrite/%E5%93%81%E7%89%8C%E4%BB%BF%E5%86%99',
    )
    expect(sanitizeMobileReturnTo('/settings/materials/asset-1?library=产品素材')).toBe(
      '/settings/materials/asset-1?library=%E4%BA%A7%E5%93%81%E7%B4%A0%E6%9D%90',
    )
    expect(sanitizeMobileReturnTo('/creation?project=七月发布&step=2&edit=2')).toBe(
      '/creation?project=%E4%B8%83%E6%9C%88%E5%8F%91%E5%B8%83&step=2&edit=2',
    )
    expect(sanitizeMobileReturnTo('/task-logs?task_id=task-1')).toBe(
      '/task-logs?task_id=task-1',
    )
    expect(sanitizeMobileReturnTo('/updates#desktop-download')).toBe(
      '/updates#desktop-download',
    )
  })

  it('fails closed for unsupported or external destinations', () => {
    expect(sanitizeMobileReturnTo('/admin')).toBe('/home')
    expect(sanitizeMobileReturnTo('https://evil.example/settings')).toBe('/home')
    expect(sanitizeMobileReturnTo('//evil.example/settings')).toBe('/home')
    expect(sanitizeMobileReturnTo('/%2F%2Fevil.example')).toBe('/home')
  })
})
