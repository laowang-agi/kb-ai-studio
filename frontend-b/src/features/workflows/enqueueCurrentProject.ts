import type { WorkflowPreflightResult, WorkflowRun } from '../../api/workflows';

export async function enqueueCurrentProjectTask({
  sourceProjectName,
  clientRequestId,
  flushDraft,
  preflight,
  createRun,
}: {
  sourceProjectName: string;
  clientRequestId: string;
  flushDraft: () => Promise<void>;
  preflight: (input: { source_project_name: string; client_request_id: string }) => Promise<WorkflowPreflightResult>;
  createRun: (input: { source_project_name: string; client_request_id: string }) => Promise<WorkflowRun>;
}): Promise<{ preflight: WorkflowPreflightResult; run: WorkflowRun | null }> {
  // The flush must happen before either backend read. This is the hard barrier
  // that makes a click inside the 1.2s debounce window snapshot what is visible.
  await flushDraft();
  const preflightInput = {
    source_project_name: sourceProjectName,
    client_request_id: clientRequestId,
  };
  const result = await preflight(preflightInput);
  if (!result.valid || result.errors.length) return { preflight: result, run: null };
  return {
    preflight: result,
    run: await createRun({
      source_project_name: sourceProjectName,
      client_request_id: clientRequestId,
    }),
  };
}
