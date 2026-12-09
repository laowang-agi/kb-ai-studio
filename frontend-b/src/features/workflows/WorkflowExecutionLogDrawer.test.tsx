import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import type { WorkflowExecutionTask } from '../../api/workflows'
import WorkflowExecutionTaskTimelineItem from './WorkflowExecutionTaskTimelineItem'

describe('WorkflowExecutionLogDrawer presentation', () => {
  it('renders the friendly task timeline without exposing internal ids or task codes', () => {
    const task: WorkflowExecutionTask = {
      task_id: 'secret-task-id',
      task_type: 'subtitle_render',
      step_index: 5,
      phase: 'subtitle_render',
      status: 'running',
      queue_name: 'subtitle',
      worker_id: 'subtitle-worker-0',
      message: '正在生成字幕画面',
      created_at: '2026-07-15T08:00:00Z',
      started_at: '2026-07-15T08:00:30Z',
      events: [{
        id: 1,
        event: 'progress',
        message: '字幕帧已准备完成',
        stage: '字幕合成',
        progress: 0.5,
        created_at: '2026-07-15T08:01:00Z',
      }],
    }

    const html = renderToStaticMarkup(
      <WorkflowExecutionTaskTimelineItem task={task} now={Date.parse('2026-07-15T08:02:30Z')} last />,
    )

    expect(html).toContain('第 5/7 步 · 字幕生成')
    expect(html).toContain('字幕渲染')
    expect(html).toContain('字幕队列')
    expect(html).toContain('执行节点：subtitle-worker-0')
    expect(html).toContain('字幕合成')
    expect(html).toContain('50%')
    expect(html).not.toContain('secret-task-id')
    expect(html).not.toContain('subtitle_render')
  })
})
