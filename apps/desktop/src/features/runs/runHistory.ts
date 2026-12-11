import type { AgentServiceClient, EventStreamRequest, RunEvent } from "../../types/service";

/** Drains the event stream — the sidecar may end a batch at a terminal
 *  event (run_blocked) even when history continues, so a short page is not
 *  end-of-stream.  Page until an empty batch or no cursor progress. */
export async function readAllEvents(client: Pick<AgentServiceClient, "readEvents">, request: Omit<EventStreamRequest, "afterSequence">, afterSequence: number): Promise<RunEvent[]> {
  const pageSize = request.limit ?? 100;
  const events: RunEvent[] = [];
  let cursor = afterSequence;
  for (;;) {
    const batch = await client.readEvents({ ...request, afterSequence: cursor, limit: pageSize });
    if (batch.length === 0) return events;
    events.push(...batch);
    const last = batch[batch.length - 1].sequenceNumber;
    if (last <= cursor) return events;
    cursor = last;
  }
}
