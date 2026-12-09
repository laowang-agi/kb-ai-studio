import { describe, expect, it, vi } from 'vitest';
import { enqueueCurrentProjectTask } from './enqueueCurrentProject';

describe('enqueueCurrentProjectTask', () => {
  it('does not start preflight until the active draft flush has completed', async () => {
    const calls: string[] = [];
    let preflightInput: { source_project_name: string; client_request_id: string } | null = null;
    let createInput: { source_project_name: string; client_request_id: string } | null = null;
    let releaseFlush!: () => void;
    const flushBarrier = new Promise<void>((resolve) => {
      releaseFlush = resolve;
    });

    const pending = enqueueCurrentProjectTask({
      sourceProjectName: '时序测试项目',
      clientRequestId: 'wf-test-barrier-0001',
      flushDraft: async () => {
        calls.push('flush:start');
        await flushBarrier;
        calls.push('flush:done');
      },
      preflight: async (input) => {
        calls.push('preflight');
        preflightInput = input;
        return { valid: true, errors: [], warnings: [] };
      },
      createRun: async (input) => {
        calls.push('create');
        createInput = input;
        return {
          run_id: 'run-barrier',
          status: 'active',
          item_total: 1,
          item_done: 0,
          item_failed: 0,
          version: 1,
          created_at: '2026-07-15T00:00:00Z',
          items: [],
        };
      },
    });

    await Promise.resolve();
    expect(calls).toEqual(['flush:start']);

    releaseFlush();
    await pending;
    expect(calls).toEqual(['flush:start', 'flush:done', 'preflight', 'create']);
    expect(preflightInput).toEqual({
      source_project_name: '时序测试项目',
      client_request_id: 'wf-test-barrier-0001',
    });
    expect(createInput).toEqual({
      source_project_name: '时序测试项目',
      client_request_id: 'wf-test-barrier-0001',
    });
  });

  it('flushes a setting changed inside the debounce window before snapshot creation', async () => {
    vi.useFakeTimers();
    let persistedSetting = '旧值';
    const visibleSetting = '新值';
    let snapshottedSetting = '';
    setTimeout(() => {
      persistedSetting = visibleSetting;
    }, 1200);

    try {
      const result = await enqueueCurrentProjectTask({
        sourceProjectName: '竞态测试项目',
        clientRequestId: 'wf-test-snapshot-0001',
        flushDraft: async () => {
          persistedSetting = visibleSetting;
        },
        preflight: async () => ({ valid: true, errors: [], warnings: [] }),
        createRun: async () => {
          snapshottedSetting = persistedSetting;
          return {
            run_id: 'run-1',
            status: 'active',
            item_total: 1,
            item_done: 0,
            item_failed: 0,
            version: 1,
            created_at: '2026-07-15T00:00:00Z',
            items: [],
          };
        },
      });

      expect(result.run?.run_id).toBe('run-1');
      expect(snapshottedSetting).toBe(visibleSetting);
      expect(vi.getTimerCount()).toBe(1);
    } finally {
      vi.clearAllTimers();
      vi.useRealTimers();
    }
  });
});
