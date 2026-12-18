import type { QueryClient } from '@tanstack/react-query';
import { api } from '../api';

// A creation failure can be retried. After creation, always open the saved
// record, even if the queue is unavailable, to avoid duplicate submissions.
export async function startInvestigation(client: QueryClient, payload: Parameters<typeof api.createRun>[0]) {
  const run = await api.createRun(payload);
  try {
    const job = await api.enqueueRun(run.id);
    client.setQueryData(['jobs', run.id], [job]);
  } catch (error) {
    const reason = error instanceof Error ? error.message : String(error);
    client.setQueryData(['execute-error', run.id], 'Investigation saved, but queueing failed. ' + reason);
  }
  await client.invalidateQueries({ queryKey: ['runs'] });
  return '/workflows/' + encodeURIComponent(run.id);
}
