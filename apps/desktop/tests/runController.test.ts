import { AgentServiceClientError } from "../src/types/service";
import { UnavailableDesktopAgentServiceClient } from "../src/service/clientFactory";
import assert from "node:assert/strict";
import { test } from "vitest";
import { RunController } from "../src/features/runs/runController";
import type {
  PauseRunRequest,
  ArtifactSummary,
  CancelRunRequest,
  DesktopAgentServiceClient,
  DesktopIdentity,
  EventStreamRequest,
  GetRunRequest,
  ListArtifactsRequest,
  ResumeRunRequest,
  RunEvent,
  RunHandle,
  RunSnapshot,
  StartRunRequest,
} from "../src/types/service";

const identity: DesktopIdentity = {
  tenantId: "tenant-1",
  userId: "user-1",
  sessionId: "session-1",
};

function event(sequenceNumber: number, eventId: string, eventType: string, payload: Record<string, unknown> = {}): RunEvent {
  return {
    eventId,
    sequenceNumber,
    eventType,
    tenantId: identity.tenantId,
    sessionId: identity.sessionId,
    runId: "run-1",
    runRevision: sequenceNumber,
    timestamp: `2026-08-11T00:00:0${sequenceNumber}Z`,
    payload: { title: eventType, description: eventType, tone: "info", ...payload },
  };
}

function snapshot(status: RunSnapshot["status"]): RunSnapshot {
  return {
    ...identity,
    runId: "run-1",
    requestId: "request-1",
    requestText: "write a result",
    status,
    revision: status === "completed" ? 3 : 2,
    createdAt: "2026-08-11T00:00:00Z",
    updatedAt: "2026-08-11T00:00:02Z",
    completedWorkflows: [],
    pendingWorkflows: ["workflow-1"],
    workflows: [],
    conversation: [],
    verifierSummary: { status: status === "completed" ? "verified" : "waiting", checks: "—", stdout: "—", detail: "test" },
    ...(status === "completed"
      ? {
          output: {
            runId: "run-1",
            revision: 3,
            text: "durable answer",
            evidenceIds: ["evidence-1"],
            artifactIds: [],
            createdAt: "2026-08-11T00:00:02Z",
          },
        }
      : {}),
  };
}

const TERMINAL_TYPES = new Set(["run_completed", "run_failed", "run_blocked", "run_cancelled", "run_timed_out"]);

class FakeAgentServiceClient extends UnavailableDesktopAgentServiceClient {
  readonly snapshots = new Map<string, RunSnapshot>();
  readonly events = new Map<string, RunEvent[]>();
  readonly eventCursors: number[] = [];
  sessionId = identity.sessionId;
  readonly listRunsExcludes = new Set<string>();
  private heldGetRun: ((value: RunSnapshot) => void) | null = null;
  holdGetRun = false;

  constructor(initial: RunSnapshot | null, initialEvents: RunEvent[]) {
    super("local", identity, new AgentServiceClientError({ code: "PROVIDER_UNAVAILABLE", message: "unavailable in test", retryable: true }));
    if (initial) this.snapshots.set(initial.runId, initial);
    this.events.set("run-1", initialEvents);
  }

  releaseGetRun(): void {
    this.holdGetRun = false;
    this.heldGetRun?.(this.snapshots.get("run-1")!);
    this.heldGetRun = null;
  }

  async ready(): Promise<void> {}

  async listRuns(scope: { tenantId: string; sessionId: string }): Promise<RunSnapshot[]> {
    return [...this.snapshots.values()].filter(
      (s) => s.sessionId === scope.sessionId && !this.listRunsExcludes.has(s.runId),
    );
  }

  async startRun(request: StartRunRequest): Promise<RunHandle> {
    const next = snapshot("active");
    next.requestId = request.requestId ?? "minted-start";
    next.requestText = request.requestText;
    this.snapshots.set(next.runId, next);
    this.events.set(next.runId, [event(1, "event-1", "run_created")]);
    return {
      tenantId: next.tenantId,
      sessionId: next.sessionId,
      runId: next.runId,
      requestId: next.requestId,
      status: "active",
      revision: next.revision,
      createdAt: next.createdAt,
      updatedAt: next.updatedAt,
    };
  }

  async getRun(request: GetRunRequest): Promise<RunSnapshot> {
    const value = this.snapshots.get(request.runId);
    if (!value) throw new Error("missing run");
    if (this.holdGetRun) {
      return new Promise<RunSnapshot>((resolve) => {
        this.heldGetRun = resolve;
      });
    }
    return value;
  }

  async cancelRun(_request: CancelRunRequest): Promise<RunSnapshot> {
    return this.snapshots.get("run-1")!;
  }

  async resumeRun(_request: ResumeRunRequest): Promise<RunHandle> {
    return this.startRun({ sessionId: identity.sessionId, requestId: "resume-1", requestText: "resume" });
  }

  async listArtifacts(_request: ListArtifactsRequest): Promise<ArtifactSummary[]> {
    return [];
  }

  async readEvents(request: EventStreamRequest): Promise<RunEvent[]> {
    this.eventCursors.push(request.afterSequence);
    const rest = (this.events.get(request.runId) ?? []).filter((item) => item.sequenceNumber > request.afterSequence);
    const limit = request.limit ?? rest.length;
    const batch: RunEvent[] = [];
    for (const item of rest) {
      if (batch.length >= limit) break;
      batch.push(item);
      // sidecar 在终态事件处结束批次 — 后续历史要等下一次读取。
      if (TERMINAL_TYPES.has(item.eventType)) break;
    }
    return batch;
  }

  // Never resolves — the controller's chained subscription parks here, so
  // eventCursors only records the explicit readEvents calls under test.
  async subscribeEvents(): Promise<RunEvent[]> {
    return new Promise<RunEvent[]>(() => {});
  }
}

test("4B01 controller hydrates a Run and advances the exclusive event cursor", async () => {
  const client = new FakeAgentServiceClient(snapshot("active"), [event(1, "event-1", "run_created")]);
  const controller = new RunController(client, { pollIntervalMs: 1000 });
  await controller.loadScope("session-1");

  assert.equal(controller.getState().runs[0]?.status, "active");
  assert.deepEqual(controller.getState().runs[0]?.events.map((item) => item.eventId), ["event-1"]);
  assert.deepEqual(client.eventCursors, [-1, 1]);
  controller.stopAllPolling();
});

test("4B02 controller de-duplicates events and displays authoritative durable RunOutput", async () => {
  const client = new FakeAgentServiceClient(snapshot("active"), [event(1, "event-1", "run_created")]);
  const controller = new RunController(client, { pollIntervalMs: 1000 });
  await controller.loadScope("session-1");

  client.snapshots.set("run-1", snapshot("completed"));
  client.events.set("run-1", [
    event(1, "event-1", "run_created"),
    event(2, "event-2", "run_step"),
    event(2, "event-2", "run_step"),
    event(3, "event-3", "run_completed"),
  ]);
  await controller.refreshRun("run-1");

  const run = controller.getState().runs[0];
  assert.equal(run?.status, "completed");
  assert.equal(run?.output?.text, "durable answer");
  assert.deepEqual(run?.events.map((item) => item.eventId), ["event-1", "event-2", "event-3"]);
  assert.deepEqual(client.eventCursors, [-1, 1, 1]);
  controller.stopAllPolling();
});

test("4B03 startRun returns a hydrated active Run without waiting for terminal completion", async () => {
  const client = new FakeAgentServiceClient(null, []);
  const controller = new RunController(client, { pollIntervalMs: 1000 });
  await controller.loadScope("session-1");

  const run = await controller.startRun({
    sessionId: identity.sessionId,
    requestId: "request-2",
    requestText: "write a result",
  });

  assert.equal(run.status, "active");
  assert.equal(controller.getState().activeRunId, "run-1");
  assert.equal(controller.getState().isInitializing, false);
  controller.stopAllPolling();
});

test("4B04 dismissError clears the single controller-owned error", async () => {
  class UnavailableClient extends FakeAgentServiceClient {
    override async ready(): Promise<void> {
      throw new AgentServiceClientError({ code: "PROVIDER_UNAVAILABLE", message: "sidecar down", retryable: true });
    }
  }
  const controller = new RunController(new UnavailableClient(null, []), { pollIntervalMs: 1_000 });
  const observed: Array<string | null> = [];
  controller.subscribe((state) => observed.push(state.error?.code ?? null));
  await controller.loadScope("session-1");
  assert.equal(controller.getState().error?.code, "PROVIDER_UNAVAILABLE");
  controller.dismissError();
  assert.equal(controller.getState().error, null);
  assert.equal(observed.at(-1), null);
  controller.dispose();
});

test("4B05 local stage events project a runtime workflow", async () => {
  const client = new FakeAgentServiceClient(snapshot("active"), [
    event(1, "event-1", "run_created"),
    event(2, "event-2", "stage_started", { stage_id: "planning", phase: "planning" }),
    event(3, "event-3", "stage_completed", { stage_id: "planning", phase: "planning", task_count: 1 }),
    event(4, "event-4", "stage_started", { stage_id: "loop", phase: "execution" }),
    // planning re-entered on a later goal round — latest event wins.
    event(5, "event-5", "stage_started", { stage_id: "planning", phase: "planning" }),
    event(7, "event-7", "stage_completed", { stage_id: "planning", phase: "planning", task_count: 2 }),
  ]);
  const controller = new RunController(client, { pollIntervalMs: 1000 });
  await controller.loadScope("session-1");

  const run = controller.getState().runs[0];
  assert.equal(run?.activeWorkflowId, "runtime");
  assert.equal(run?.workflows.length, 1);
  assert.equal(run?.workflows[0]?.status, "active");
  assert.deepEqual(
    run?.workflows[0]?.stages.map((stage) => [stage.stageId, stage.status, stage.duration]),
    [["planning", "completed", "00:02"], ["loop", "running", ""]],
  );
  controller.stopAllPolling();
});

test("4B06 chained subscribe applies returned events without re-reading", async () => {
  const pushed = event(4, "event-4", "assistant_delta", { delta: "hello" });
  class PushOnceClient extends FakeAgentServiceClient {
    subscribeCalls = 0;
    async subscribeEvents(): Promise<RunEvent[]> {
      this.subscribeCalls += 1;
      if (this.subscribeCalls === 1) return [pushed];
      return new Promise<RunEvent[]>(() => {});
    }
  }
  const client = new PushOnceClient(snapshot("active"), [event(1, "event-1", "run_created")]);
  const controller = new RunController(client, { pollIntervalMs: 10 });
  await controller.loadScope("session-1");
  const readsAfterHydrate = client.eventCursors.length;
  await new Promise((resolve) => setTimeout(resolve, 40));
  const run = controller.getState().runs[0];
  assert.ok(run?.events.some((e) => e.eventId === "event-4"), "pushed event merged");
  assert.equal(client.eventCursors.length, readsAfterHydrate, "readEvents not re-called after subscribe returned events");
  controller.stopAllPolling();
});

test("4B07 pause requests leave the idempotency id to the client", async () => {
  const requests: PauseRunRequest[] = [];
  class PauseClient extends FakeAgentServiceClient {
    async pauseRun(request: PauseRunRequest): Promise<RunHandle> {
      requests.push(request);
      return { tenantId: identity.tenantId, sessionId: identity.sessionId, runId: "run-1", requestId: "minted", status: "blocked", revision: 2, createdAt: "", updatedAt: "" };
    }
  }
  const client = new PauseClient(snapshot("active"), [event(1, "event-1", "run_created")]);
  const controller = new RunController(client, { pollIntervalMs: 1000 });
  await controller.loadScope("session-1");
  await controller.pauseRun("run-1");
  assert.equal(requests.length, 1);
  assert.equal(requests[0]!.requestId, undefined, "each pause gesture gets a fresh id minted by the client");
  controller.stopAllPolling();
});

test("4B-hydrate drains every event batch when reopening a completed run", async () => {
  const many = Array.from({ length: 250 }, (_, i) =>
    event(i + 1, `event-${i + 1}`, i === 249 ? "run_completed" : "run_step"));
  const client = new FakeAgentServiceClient(snapshot("completed"), many);
  const controller = new RunController(client, { pollIntervalMs: 1000 });
  await controller.loadScope("session-1");

  const view = controller.getState().runs[0];
  assert.equal(view?.events.length, 250, "completed run's timeline must include events beyond the first batch");
  assert.ok(client.eventCursors.length >= 3, "hydrate must page readEvents until the stream is drained");
  assert.deepEqual(client.eventCursors.slice(0, 3), [-1, 100, 200]);
  controller.stopAllPolling();
});

test("4B-hydrate reads past a mid-history terminal batch (blocked then resumed)", async () => {
  // created → blocked → resumed → completed — the sidecar ends batch one at
  // run_blocked; a short page must not truncate the resumed history.
  const client = new FakeAgentServiceClient(snapshot("completed"), [
    event(1, "event-1", "run_created"),
    event(2, "event-2", "run_blocked"),
    event(3, "event-3", "run_resumed"),
    event(4, "event-4", "run_completed"),
  ]);
  const controller = new RunController(client, { pollIntervalMs: 1000 });
  await controller.loadScope("session-1");

  const view = controller.getState().runs[0];
  assert.deepEqual(view?.events.map((item) => item.eventId), ["event-1", "event-2", "event-3", "event-4"]);
  assert.deepEqual(client.eventCursors, [-1, 2, 4], "drain must continue past the run_blocked batch boundary until an empty page");
  controller.stopAllPolling();
});

test("openRun path: a cross-session refresh lands the run in its own scope", async () => {
  const client = new FakeAgentServiceClient(snapshot("active"), []);
  const controller = new RunController(client, { pollIntervalMs: 1000 });
  await controller.loadScope("session-1");

  // A run owned by another session — not in session-1's catalog page.
  const foreign: RunSnapshot = { ...snapshot("completed"), sessionId: "session-2", runId: "run-2" };
  client.snapshots.set("run-2", foreign);
  assert.equal(controller.getState().runs.find((r) => r.runId === "run-2"), undefined);
  // Stale-closure guard — selectRun must not be called before the load lands.
  controller.selectRun("run-2");
  assert.notEqual(controller.getState().activeRunId, "run-2");

  // The union store admits the run under its own session locator — no
  // session switch needed; selectRun then resolves it.
  const view = await controller.refreshRun("run-2", "session-2");
  assert.equal(view?.sessionId, "session-2");
  assert.equal(controller.getState().runs.find((r) => r.runId === "run-2")?.sessionId, "session-2");
  controller.selectRun("run-2");
  assert.equal(controller.getState().activeRunId, "run-2");
  controller.stopAllPolling();
});

test("openRun path: a target beyond the listRuns page is admitted by an explicit refresh", async () => {
  // Review probe: listRuns returns only the most recent page — a target
  // older than the page must still land after reload via the explicit
  // refreshRun in openRun, not via a bigger page.
  const client = new FakeAgentServiceClient(snapshot("completed"), []);
  const controller = new RunController(client, { pollIntervalMs: 1000 });
  await controller.loadScope("session-1");

  const foreign: RunSnapshot = { ...snapshot("completed"), sessionId: "session-2", runId: "run-2" };
  client.snapshots.set("run-2", foreign);
  // Simulate the page boundary — run-2 exists but is outside listRuns.
  client.listRunsExcludes.add("run-2");
  await controller.loadScope("session-2");
  assert.equal(controller.getState().runs.find((r) => r.runId === "run-2"), undefined);

  const view = await controller.refreshRun("run-2", "session-2");
  assert.equal(view?.sessionId, "session-2");
  controller.selectRun("run-2");
  assert.equal(controller.getState().activeRunId, "run-2");
  controller.stopAllPolling();
});

test("catalog isolation: a scope reload replaces only that session's slice", async () => {
  // Union store: loading session-2 must not evict session-1's runs, and a
  // late session-1 refresh lands in session-1's slice — never session-2's.
  const client = new FakeAgentServiceClient(snapshot("completed"), []);
  const controller = new RunController(client, { pollIntervalMs: 1000 });
  await controller.loadScope("session-1");

  client.holdGetRun = true;
  const refresh = controller.refreshRun("run-1"); // issued under session-1

  client.snapshots.set("run-2", { ...snapshot("completed"), sessionId: "session-2", runId: "run-2" });
  await controller.loadScope("session-2");
  const slice = (sid: string) => controller.getState().runs.filter((r) => r.sessionId === sid).map((r) => r.runId);
  assert.deepEqual(slice("session-2"), ["run-2"]);
  assert.deepEqual(slice("session-1"), ["run-1"]);

  client.releaseGetRun();
  await refresh;
  assert.deepEqual(
    slice("session-2"),
    ["run-2"],
    "the late session-1 response must not enter session-2's slice",
  );
  assert.deepEqual(slice("session-1"), ["run-1"]);
  controller.stopAllPolling();
});

test("error ownership: a background refresh never clears an operation error", async () => {
  class FailingCancelClient extends FakeAgentServiceClient {
    override async cancelRun(_request: CancelRunRequest): Promise<RunSnapshot> {
      throw new AgentServiceClientError({ code: "RUN_NOT_CANCELLABLE", message: "cancel rejected", retryable: false });
    }
  }
  const client = new FailingCancelClient(snapshot("active"), [event(1, "event-1", "run_created")]);
  const controller = new RunController(client, { pollIntervalMs: 1000 });
  await controller.loadScope("session-1");

  await assert.rejects(controller.cancelRun("run-1"));
  assert.equal(controller.getState().error?.code, "RUN_NOT_CANCELLABLE");
  await controller.refreshRun("run-1");
  await controller.loadScope("session-1");
  assert.equal(controller.getState().error?.code, "RUN_NOT_CANCELLABLE", "unrelated reads must not hide the operation error");
  controller.stopAllPolling();
});

test("error ownership: a refresh error clears once the same run refreshes again", async () => {
  const client = new FakeAgentServiceClient(snapshot("active"), [event(1, "event-1", "run_created")]);
  const controller = new RunController(client, { pollIntervalMs: 1000 });
  await controller.loadScope("session-1");

  const saved = client.snapshots.get("run-1")!;
  client.snapshots.delete("run-1");
  await assert.rejects(controller.refreshRun("run-1"));
  assert.equal(controller.getState().error?.code, "INTERNAL_ERROR");
  client.snapshots.set("run-1", saved);
  await controller.refreshRun("run-1");
  assert.equal(controller.getState().error, null);
  controller.stopAllPolling();
});

test("a partial planet catalog cannot evict a selected run from the same session", async () => {
  const client = new FakeAgentServiceClient(snapshot("completed"), []);
  const controller = new RunController(client);
  await controller.loadScope("session-1");
  controller.selectRun("run-1");
  client.listRuns = async () => [{ ...snapshot("completed"), runId: "run-2", originPlanet: "mars" }];
  await controller.loadTenantCatalog("mars");
  assert.equal(controller.getState().activeRunId, "run-1");
  assert.deepEqual(controller.getState().runs.map(r => r.runId).sort(), ["run-1", "run-2"]);
  controller.stopAllPolling();
});

test("StrictMode setup after disposal reconnects exactly one live subscription", async () => {
  const client = new FakeAgentServiceClient(snapshot("active"), []);
  let calls = 0;
  client.subscribeEvents = () => { calls++; return new Promise<RunEvent[]>(() => {}); };
  const controller = new RunController(client);
  const unsub = controller.subscribe(() => {});
  unsub();
  controller.dispose();
  controller.subscribe(() => {});
  await controller.loadScope("session-1");
  await controller.loadScope("session-1");
  assert.equal(calls, 1);
  controller.dispose();
});

test("a session page refresh keeps an explicitly opened older run and its cursor", async () => {
  const client = new FakeAgentServiceClient(snapshot("completed"), [event(1, "old", "run_created")]);
  const controller = new RunController(client);
  await controller.loadScope("session-1");
  client.listRunsExcludes.add("run-1");
  await controller.loadScope("session-1");
  assert.equal(controller.getState().activeRunId, "run-1");
  await controller.refreshRun("run-1");
  assert.equal(client.eventCursors.at(-1), 1);
});

test("C1 chat publishes admission, then events without waiting for artifacts", async () => {
  const client = new FakeAgentServiceClient(null, []);
  client.holdGetRun = true;
  client.listArtifacts = () => new Promise(() => {});
  const controller = new RunController(client);
  controller.stopAllPolling();
  const handle = await controller.startRun({ sessionId: identity.sessionId, requestText: "Read this", metadata: { chat_only: true } });
  assert.equal(controller.getState().runs[0]?.request, "Read this");
  assert.equal(handle.status, "pending");
  client.releaseGetRun();
  await new Promise(resolve => setTimeout(resolve, 0));
  assert.equal(controller.getState().runs[0]?.events.length, 1);
  assert.equal(controller.getState().runs[0]?.status, "active");
});

test("accepted chat read failure can be refreshed without re-submission", async () => {
  const client = new FakeAgentServiceClient(null, []);
  const read = client.getRun.bind(client);
  let writes = 0;
  const submit = client.startRun.bind(client);
  client.startRun = r => { writes++; return submit(r); };
  client.getRun = async () => { throw new Error("offline"); };
  const controller = new RunController(client);
  controller.stopAllPolling();
  const handle = await controller.startRun({ sessionId: identity.sessionId, requestText: "Read this", metadata: { chat_only: true } });
  await new Promise(resolve => setTimeout(resolve, 0));
  assert.equal(controller.getState().runs[0]?.progressUnavailable, true);
  client.getRun = read;
  await controller.refreshRun(handle.runId);
  assert.equal(controller.getState().runs[0]?.status, "active");
  assert.equal(writes, 1);
});
