import { describe, expect, it } from 'vitest'

import { taskEventContextLabel } from '../mobileTaskPresentation'

describe('taskEventContextLabel', () => {
  it('shows a repeated stage and event label only once', () => {
    expect(taskEventContextLabel({ stage: '口型推理', event: '口型推理' })).toBe('口型推理')
    expect(taskEventContextLabel({ stage: '完成', event: '完成' })).toBe('完成')
    expect(taskEventContextLabel({ stage: ' 完成 ', event: '完成' })).toBe('完成')
  })

  it('keeps distinct context labels and ignores blank values', () => {
    expect(taskEventContextLabel({ stage: '内容安全检测', event: '通过' })).toBe('内容安全检测 · 通过')
    expect(taskEventContextLabel({ stage: ' 处理 ', event: '' })).toBe('处理')
    expect(taskEventContextLabel({ stage: '', event: '入队' })).toBe('入队')
    expect(taskEventContextLabel({ stage: ' ', event: '' })).toBe('')
  })
})
