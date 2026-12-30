import { readAllEvents } from "./runHistory";
import {
  AgentServiceClientError,
  type DesktopAgentServiceClient,
  type EventStreamRequest,
  type GetRunRequest,
  type ResumeRunRequest,
  type RunEvent,
  type RunSnapshot,
  type ServiceErrorDTO,
  type SessionScope,
  type StartRunRequest,
} from "../../types/service";
import type { RunView } from "../../types";
import { foldAssistantNotes, foldLiveDelta, mapArtifacts, mergeRunEvents, projectRuntimeWorkflow, toRunView } from "../../service/viewMapper";

export interface RunControllerState {
  runs: RunView[];
  activeRunId: string;
  isInitializing: boolean;
  error: ServiceErrorDTO | null;
  operationState: "idle" | "starting" | "resuming" | "cancelling" | "pausing";
}

export interface RunControllerOptions {
  pollIntervalMs?: number;
}

type Listener = (state: RunControllerState) => void;

interface CursorState {
  lastSequence: number;
  eventIds: Set<string>;
}

const DEFAULT_POLL_INTERVAL_MS = 250;

function serviceError(error: unknown): ServiceErrorDTO {
  if (error instanceof AgentServiceClientError) return error.toDTO();
  return {
    code: "INTERNAL_ERROR",
    message: "AgentService returned an unexpected error.",
    retryable: false,
  };
}

function isLiveStatus(status: RunView["status"]): boolean {
  return status === "pending" || status === "active" || status === "cancelling";
}

function locator(snapshot: Pick<RunSnapshot, "sessionId" | "runId">): GetRunRequest {
  return {
    sessionId: snapshot.sessionId,
    runId: snapshot.runId,
  };
}

/**
 * Application-layer coordinator for one desktop AgentService client.
 *
 * It owns only UI hydration concerns: durable cursors, event de-duplication,
 * snapshot projection and polling lifecycle. Runtime decisions remain in the
 * Python AgentService and are consumed as Snapshot/Event facts.
 */
export class RunController {
  private readonly runs = new Map<string, RunView>();
  private readonly cursors = new Map<string, CursorState>();
  private readonly listeners = new Set<Listener>();
  private readonly pollTimers = new Map<string, { stop(): void }>();
  private pollingStopped = false;
  private readonly inFlight = new Set<string>();
  private readonly pollIntervalMs: number;
  private activeRunId = "";
  private currentError: ServiceErrorDTO | null = null;
  // What raised currentError — a background read clears only an error it
  // raised itself; operation errors stay until dismissed or superseded.
  private errorSource: string | null = null;
  private readonly controlOps = new Map<string, "resuming" | "cancelling" | "pausing">();
  private startingCount = 0;
  private get operationState(): RunControllerState["operationState"] {
    if (this.startingCount > 0) return "starting";
    return this.controlOps.get(this.activeRunId) ?? "idle";
  }
  // Per-session catalog batches — the store is a union of every loaded
  // scope, so a reload invalidates only that session's in-flight batch:
  // a late response for session A can never commit onto session B.
  private readonly scopeSeq = new Map<string, number>();
  private loadedOnce = false;

  constructor(
    private readonly client: DesktopAgentServiceClient,
    options: RunControllerOptions = {},
  ) {
    this.pollIntervalMs = options.pollIntervalMs ?? DEFAULT_POLL_INTERVAL_MS;
    if (!Number.isFinite(this.pollIntervalMs) || this.pollIntervalMs <= 0) {
      throw new Error("pollIntervalMs must be a positive finite number");
    }
  }

  getState(): RunControllerState {
    return {
      runs: [...this.runs.values()].sort((a, b) => b.updatedAt.localeCompare(a.updatedAt)),
      activeRunId: this.activeRunId,
      // Catalog refreshes must not unmount an already initialized shell.
      isInitializing: !this.loadedOnce,
      error: this.currentError,
      operationState: this.operationState,
    };
  }

  subscribe(listener: Listener): () => void {
    // App can subscribe again after effect cleanup (React StrictMode).
    if (this.pollingStopped) {
      this.pollingStopped = false;
      for (const run of this.runs.values()) this.startPollingIfLive(run);
    }
    this.listeners.add(listener);
    listener(this.getState());
    return () => this.listeners.delete(listener);
  }

  loadScope(sessionId: string): Promise<void> {
    return this.loadCatalog({ sessionId }, `scope:${sessionId}`);
  }

  loadTenantCatalog(originPlanet?: string): Promise<void> {
    return this.loadCatalog({ sessionId: "", originPlanet }, `tenant:${originPlanet ?? "*"}`);
  }

  /** Both lists are partial pages. Omission cannot establish deletion.
   *  Commit each view and its event cursor together after the batch wins. */
  private async loadCatalog(scope: SessionScope, key: string): Promise<void> {
    const seq = (this.scopeSeq.get(key) ?? 0) + 1;
    this.scopeSeq.set(key, seq);
    try {
      await this.client.ready();
      const snapshots = await this.client.listRuns(scope);
      if (seq !== this.scopeSeq.get(key)) return;
      const entries = await Promise.all(snapshots.map((snapshot) => this.hydrateRun(snapshot)));
      if (seq !== this.scopeSeq.get(key)) return;
      for (const [index, { view, cursor }] of entries.entries()) {
        const existing = this.runs.get(view.runId);
        if (existing?.revision !== undefined && existing.revision > snapshots[index].revision) continue;
        this.runs.set(view.runId, view);
        this.loadArtifacts(view);
        this.cursors.set(view.runId, cursor);
        if (isLiveStatus(view.status)) this.startPollingIfLive(view);
        else this.stopPolling(view.runId);
      }
      if (!this.activeRunId) this.activeRunId = entries[0]?.view.runId ?? "";
      this.clearErrorFrom(key);
    } catch (error) {
      if (seq === this.scopeSeq.get(key)) this.setError(error, key);
    } finally {
      if (seq === this.scopeSeq.get(key)) {
        this.loadedOnce = true;
        this.emit();
      }
    }
  }

  async startRun(request: StartRunRequest): Promise<RunView> {
    // Parallel acceptance: every submission is independently admitted; the
    // returned view is always the Run this request created, never an
    // unrelated in-flight Run.
    this.startingCount += 1;
    this.emit();
    this.dismissError();
    try {
      const handle = await this.client.startRun(request);
      if (request.metadata?.chat_only) {
        const pending = toRunView({
          ...handle, status: "pending", requestText: request.requestText, originPlanet: request.originPlanet,
          completedWorkflows: [], pendingWorkflows: [], workflows: [], conversation: [],
        }, [], []);
        this.runs.set(handle.runId, pending);
        this.activeRunId = handle.runId;
        this.emit();
        // Admission succeeded. A read failure must not resubmit the message.
        void this.refreshRun(handle.runId).catch(() => { /* refreshRun publishes the read error */ });
        return pending;
      }
      const requestLocator = locator(handle);
      const snapshot = await this.client.getRun(requestLocator);
      const { view, cursor } = await this.hydrateRun(snapshot);
      this.cursors.set(view.runId, cursor);
      this.runs.set(view.runId, view);
      this.loadArtifacts(view);
      this.activeRunId = view.runId;
      this.emit();
      this.startPollingIfLive(view);
      return view;
    } catch (error) {
      this.setError(error);
      throw error;
    } finally {
      this.startingCount -= 1;
      this.emit();
    }
  }

  async resumeRun(runId: string): Promise<RunView | undefined> {
    const current = this.runs.get(runId);
    if (!current || !current.resume || current.resume.action === null) return current;
    if (this.controlOps.has(runId)) return current;

    const request: ResumeRunRequest = {
      sessionId: current.sessionId,
      runId: current.runId,
      resumeRequestId: `${current.runId}.resume-${crypto.randomUUID()}`,
      checkpointId: current.resume.checkpointId,
      action: current.resume.action,
    };
    this.controlOps.set(runId, "resuming");
    this.dismissError();
    this.emit();
    try {
      await this.client.resumeRun(request);
      return await this.refreshRun(runId);
    } catch (error) {
      this.setError(error);
      throw error;
    } finally {
      this.controlOps.delete(runId);
      this.emit();
    }
  }

  async cancelRun(runId: string): Promise<RunView | undefined> {
    const current = this.runs.get(runId);
    if (!current || !["pending", "active"].includes(current.status) || this.controlOps.has(runId)) return current;

    this.controlOps.set(runId, "cancelling");
    this.dismissError();
    this.emit();
    try {
      const snapshot = await this.client.cancelRun({
        sessionId: current.sessionId,
        runId: current.runId,
        requestId: `cancel-${current.runId}`,
        requestedBy: this.client.identity.userId,
      });
      return await this.applySnapshot(snapshot);
    } catch (error) {
      this.setError(error);
      throw error;
    } finally {
      this.controlOps.delete(runId);
      this.emit();
    }
  }

  async pauseRun(runId: string): Promise<RunView | undefined> {
    const current = this.runs.get(runId);
    if (!current || current.status !== "active" || this.controlOps.has(runId)) return current;
    this.controlOps.set(runId, "pausing");
    this.dismissError();
    this.emit();
    try {
      await this.client.pauseRun({
        sessionId: current.sessionId,
        runId: current.runId,
        requestedBy: this.client.identity.userId,
      });
      this.inFlight.delete(runId);
      return await this.refreshRun(runId);
    } catch (error) {
      this.setError(error);
      throw error;
    } finally {
      this.controlOps.delete(runId);
      this.emit();
    }
  }

  async refreshRun(runId: string, sessionId?: string, prefetchedEvents?: RunEvent[]): Promise<RunView | undefined> {
    const current = this.runs.get(runId);
    if (this.inFlight.has(runId)) return current;

    const runSessionId = sessionId ?? current?.sessionId;
    if (!runSessionId) {
      const error = new AgentServiceClientError({
        code: "INVALID_REQUEST",
        message: "refreshRun requires a session locator for a run that is not in the catalog",
        retryable: false,
      });
      this.setError(error, `run:${runId}`);
      throw error;
    }
    this.inFlight.add(runId);
    try {
      const request = locator({
        sessionId: runSessionId,
        runId,
      });
      const snapshot = await this.client.getRun(request);
      return await this.applySnapshot(snapshot, prefetchedEvents);
    } catch (error) {
      const latest = this.runs.get(runId);
      if (latest && isLiveStatus(latest.status)) this.runs.set(runId, { ...latest, progressUnavailable: true });
      this.setError(error, `run:${runId}`);
      throw error;
    } finally {
      this.inFlight.delete(runId);
    }
  }

  selectRun(runId: string): void {
    if (!this.runs.has(runId)) return;
    this.activeRunId = runId;
    this.emit();
  }

  stopAllPolling(): void {
    this.pollingStopped = true;
    for (const runId of this.pollTimers.keys()) this.stopPolling(runId);
  }

  dispose(): void {
    this.stopAllPolling();
    this.listeners.clear();
  }

  private async applySnapshot(
    snapshot: RunSnapshot,
    prefetchedEvents?: RunEvent[],
  ): Promise<RunView> {
    const request = locator(snapshot);
    const afterSequence = this.cursors.get(snapshot.runId)?.lastSequence ?? -1;
    const incomingEvents = prefetchedEvents ?? await this.client.readEvents({ ...request, afterSequence });
    const latest = this.runs.get(snapshot.runId);
    if (latest && (latest.revision ?? 0) > snapshot.revision) return latest;

    const cursor = this.cursors.get(snapshot.runId) ?? { lastSequence: afterSequence, eventIds: new Set<string>() };
    const unseenEvents = incomingEvents.filter((event) => !cursor.eventIds.has(event.eventId));
    for (const event of incomingEvents) cursor.eventIds.add(event.eventId);
    cursor.lastSequence = Math.max(afterSequence, ...incomingEvents.map((event) => event.sequenceNumber));
    this.cursors.set(snapshot.runId, cursor);

    const next = toRunView(snapshot, snapshot.artifacts ?? [], []);
    if (!snapshot.artifacts && latest) next.artifacts = latest.artifacts;
    next.events = mergeRunEvents(latest?.events ?? [], unseenEvents);
    next.conversation = foldLiveDelta(
      foldAssistantNotes(next.conversation, next.events),
      next.events,
    );
    this.projectRuntimeWorkflowIfMissing(next);
    // The store is a union across loaded scopes keyed by runId — every
    // view carries its own session locator, so a refreshed run lands in
    // its owning scope without a per-session write gate.
    this.runs.set(snapshot.runId, next);
    this.loadArtifacts(next);
    this.clearErrorFrom(`run:${snapshot.runId}`);
    this.emit();
    if (isLiveStatus(next.status)) this.startPollingIfLive(next);
    else this.stopPolling(snapshot.runId);
    return next;
  }

  private loadArtifacts(view: RunView): void {
    const { runId } = view;
    this.client.listArtifacts(locator(view)).then(
      items => ({ artifacts: mapArtifacts(items) }),
      () => ({ artifactsUnavailable: true }),
    ).then(update => {
      if (this.runs.get(runId) !== view) return;
      if ("artifacts" in update && !update.artifacts.length && !view.artifacts.length) return;
      this.runs.set(runId, { ...view, ...update });
      this.emit();
    });
  }

  private async hydrateRun(snapshot: RunSnapshot): Promise<{ view: RunView; cursor: CursorState }> {
    const request = locator(snapshot);
    const events = await readAllEvents(this.client, request, -1);
    const view = toRunView(snapshot, snapshot.artifacts ?? [], events);
    if (!snapshot.artifacts) view.artifacts = this.runs.get(snapshot.runId)?.artifacts ?? [];
    this.projectRuntimeWorkflowIfMissing(view);
    const eventIds = new Set(events.map((event) => event.eventId));
    const lastSequence = events.at(-1)?.sequenceNumber ?? -1;
    return { view, cursor: { lastSequence, eventIds } };
  }

  /** Local snapshots carry no workflow records — the durable stage events
   *  are the source of truth (mock snapshots ship their own workflows). */
  private projectRuntimeWorkflowIfMissing(view: RunView): void {
    if (view.workflows.length > 0) return;
    view.workflows = projectRuntimeWorkflow(view.events);
    if (!view.activeWorkflowId && view.workflows.length > 0) {
      view.activeWorkflowId = view.workflows[0].workflowId;
    }
  }

  private startPollingIfLive(view: RunView): void {
    if (!isLiveStatus(view.status) || this.pollTimers.has(view.runId) || this.pollingStopped) return;
    // Chained long-poll: subscribeEvents holds up to ~8s until new durable
    // events arrive, so live runs push instead of waiting on the interval.
    // On transport failure the loop backs off by pollIntervalMs and retries.
    let running = true;
    const timer = { stop: () => { running = false; } };
    this.pollTimers.set(view.runId, timer);
    const runId = view.runId;
    void (async () => {
      while (running) {
        try {
          const cursor = this.cursors.get(runId);
          const current = this.runs.get(runId) ?? view;
          const pushed = await this.client.subscribeEvents({
            sessionId: current.sessionId,
            runId,
            afterSequence: cursor?.lastSequence ?? -1,
          } satisfies EventStreamRequest);
          if (!running) break;
          await this.refreshRun(runId, undefined, pushed);
        } catch {
          if (!running) break;
          const latest = this.runs.get(runId);
          if (latest && !latest.progressUnavailable) {
            this.runs.set(runId, { ...latest, progressUnavailable: true });
            this.emit();
          }
          await new Promise((resolve) => globalThis.setTimeout(resolve, this.pollIntervalMs));
          if (!running) break;
          try { await this.refreshRun(runId); } catch { /* surfaced via setError */ }
        }
      }
    })();
  }

  private stopPolling(runId: string): void {
    const timer = this.pollTimers.get(runId);
    if (!timer) return;
    timer.stop();
    this.pollTimers.delete(runId);
  }

  dismissError(): void {
    if (!this.currentError) return;
    this.currentError = null;
    this.errorSource = null;
    this.emit();
  }

  private setError(error: unknown, source: string | null = null): void {
    this.currentError = serviceError(error);
    this.errorSource = source;
    this.emit();
  }

  private clearErrorFrom(source: string): void {
    if (this.errorSource !== source) return;
    this.currentError = null;
    this.errorSource = null;
  }

  private emit(): void {
    const state = this.getState();
    for (const listener of this.listeners) listener(state);
  }
}
