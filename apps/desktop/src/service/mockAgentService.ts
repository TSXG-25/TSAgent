import { artifactTextFor, createMockRuns, createNewRun } from "../mocks/runData";
import type { RunView } from "../types";
import {
  AgentServiceClientError,
  HUMAN_EVALUATION_VERDICTS,
  type ArtifactSummary,
  type CancelRunRequest,
  type DesktopAgentServiceClient,
  type DesktopIdentity,
  type EventStreamRequest,
  type GetRunRequest,
  type ListArtifactsRequest,
  type ReadArtifactRequest,
  type ArtifactContent,
  type ArtifactPreview,
  type ApprovalSummary,
  type SessionScope,
  type SessionSummary,
  type HandoffSummary,
  type DelegateRunRequest,
  type CreateSessionRequest,
  type DelegateRunResult,
  type HistoryEntry,
  type MorningBrief,
  type ModelEntry,
  type PendingItem,
  type WorkItemDetail,
  type WorkItemSummary,
  type WorkItemDispatch,
  type WorkItemLookup,
  type WorkItemScope,
  type PersonaCore,
  type PersonaExpression,
  type PersonaSuggestionSummary,
  type PersonaSummary,
  type PersonaVersionSummary,
  type ScheduleFireSummary,
  type ScheduleSummary,
  type CreateScheduleRequest,
  type UpdateScheduleRequest,
  type ListHistoryRequest,
  type ListApprovalsRequest,
  type UpdateSettingsRequest,
  type UpsertProfileRequest,
  type CreateTaskRequest,
  type CapabilitySummary,
  type WebSearchRequest,
  type WebSearchResult,
  type SkillSummary,
  type FactRecordSummary,
  type FactForgetResult,
  type ForgetFactRequest,
  type ParticipantSummary,
  type JupiterArtifactSummary,
  type WorkflowDefinitionSummary,
  type WorkflowGraphSummary,
  type UpsertWorkflowGraphRequest,
  type RunWorkflowGraphRequest,
  type GraphExecutionRef,
  type GraphExecutionSummary,
  type GraphRunStepSummary,
  type MotifSummary,
  type WorkspaceFileSummary,
  type WorkspaceFileRequest,
  type WorkspaceFileContent,
  type EvaluationSummary,
  type ListEvaluationsRequest,
  type RecordEvaluationRequest,
  type UpsertWorkspaceRequest,
  type AssignSessionWorkspaceRequest,
  type DeleteWorkspaceRequest,
  type DirectoryListing,
  type DecideApprovalRequest,
  type ProfileSummary,
  type SettingsSummary,
  type VenusStyleSummary,
  type WorkspaceSummary,
  type TaskHandle,
  type TaskRecord,
  type ResumeRunRequest,
  type RunEvent,
  type RunHandle,
  type RunSnapshot,
  type StartRunRequest,
  type ServiceErrorCode,
} from "../types/service";
import {
  toRunView,
  toServiceArtifact,
  toServiceEvent,
  toServiceSnapshot,
} from "./viewMapper";

const LOCAL_TENANT_ID = "tenant-local";
const DEFAULT_IDENTITY: DesktopIdentity = {
  tenantId: LOCAL_TENANT_ID,
  userId: "user-local",
  sessionId: "session-desktop-mock",
};

function clone<T>(value: T): T {
  return JSON.parse(JSON.stringify(value)) as T;
}

function digestText(value: string): string {
  let hash = 2166136261;
  for (let index = 0; index < value.length; index += 1) {
    hash ^= value.charCodeAt(index);
    hash = Math.imul(hash, 16777619);
  }
  return `fnv1a-${(hash >>> 0).toString(16).padStart(8, "0")}`;
}

function keyForRequest(tenantId: string, requestId: string): string {
  return `${tenantId}\u0000${requestId}`;
}

function keyForResume(tenantId: string, runId: string, resumeRequestId: string): string {
  return `${tenantId}\u0000${runId}\u0000${resumeRequestId}`;
}

function keyForCancel(tenantId: string, runId: string, requestId: string): string {
  return `${tenantId}\u0000${runId}\u0000${requestId}`;
}

function cancelDigest(request: CancelRunRequest): string {
  return digestText([request.sessionId, request.runId, request.requestedBy].join("\u0000"));
}

function clientError(
  code: ServiceErrorCode,
  message: string,
  options: Omit<ConstructorParameters<typeof AgentServiceClientError>[0], "code" | "message" | "retryable"> & {
    retryable?: boolean;
  } = {},
): AgentServiceClientError {
  return new AgentServiceClientError({ ...options, code, message, retryable: options.retryable ?? false });
}

function toHandle(snapshot: RunSnapshot): RunHandle {
  return {
    tenantId: snapshot.tenantId,
    sessionId: snapshot.sessionId,
    runId: snapshot.runId,
    requestId: snapshot.requestId,
    status: snapshot.status,
    revision: snapshot.revision,
    createdAt: snapshot.createdAt,
    updatedAt: snapshot.updatedAt,
  };
}

function event(
  snapshot: RunSnapshot,
  sequenceNumber: number,
  eventId: string,
  eventType: string,
  title: string,
  description: string,
  tone: "info" | "success" | "warning" | "error" | "neutral",
): RunEvent {
  return {
    eventId,
    sequenceNumber,
    eventType,
    tenantId: snapshot.tenantId,
    sessionId: snapshot.sessionId,
    runId: snapshot.runId,
    workflowId: snapshot.activeWorkflowId,
    runRevision: snapshot.revision,
    timestamp: "刚刚",
    payload: { title, description, tone },
  };
}

export class MockAgentServiceClient implements DesktopAgentServiceClient {
  readonly mode = "mock" as const;
  identity: DesktopIdentity;

  private readonly snapshots = new Map<string, RunSnapshot>();
  private readonly workItems = new Map<string, WorkItemDetail>();
  private readonly workOrigins = new Map<string, Pick<WorkItemSummary, "adoptedVerificationRunId" | "workingCommit">>();
  private readonly workItemRequests = new Map<string, string>();
  private readonly reviewedResults = new Set<string>();
  private readonly artifacts = new Map<string, ArtifactSummary[]>();
  private readonly artifactText = new Map<string, string>();
  private readonly events = new Map<string, RunEvent[]>();
  private readonly requestIndex = new Map<string, { digest: string; runId: string }>();
  private readonly resumeIndex = new Map<string, { checkpointId: string; action: ResumeRunRequest["action"]; runId: string }>();
  private readonly cancelIndex = new Map<string, { digest: string; runId: string }>();
  private readonly oldestRetainedSequence = new Map<string, number>();
  private nextRunSequence = 2050;

  constructor(seed: RunView[] = createMockRuns(), identity: DesktopIdentity = DEFAULT_IDENTITY) {
    this.identity = { ...identity };
    this.seedSchedules();
    seed.forEach((run, index) => this.addSeedRun(run, index));
  }

  async listWindows() { return []; }
  async openWindow(): Promise<never> {
    throw new AgentServiceClientError({ code: "UNSUPPORTED_OPERATION", message: "mock: no browser", retryable: false });
  }
  async closeWindow() { return { closed: false }; }
  async navigateWindow(): Promise<never> {
    throw new AgentServiceClientError({ code: "UNSUPPORTED_OPERATION", message: "mock: no browser", retryable: false });
  }
  async claimWindow(): Promise<never> {
    throw new AgentServiceClientError({ code: "UNSUPPORTED_OPERATION", message: "mock: no browser", retryable: false });
  }
  async releaseWindow(): Promise<never> {
    throw new AgentServiceClientError({ code: "UNSUPPORTED_OPERATION", message: "mock: no browser", retryable: false });
  }
  async displayTicket(): Promise<never> {
    throw new AgentServiceClientError({ code: "UNSUPPORTED_OPERATION", message: "mock: no browser", retryable: false });
  }

  async ready(): Promise<void> {
    // The mock has no external process to probe, but it still participates in
    // the same composition-root readiness contract as the local client.
  }

  async close(): Promise<void> {}

  /** Composition-root helper for the first render; the UI still gets data from this adapter. */
  listRunViewsSync(): RunView[] {
    return [...this.snapshots.values()].map((snapshot) =>
      toRunView(snapshot, this.artifacts.get(snapshot.runId) ?? [], this.events.get(snapshot.runId) ?? []),
    );
  }

  listRunsSync(scope?: SessionScope): RunSnapshot[] {
    return [...this.snapshots.values()]
      .filter((snapshot) => !scope?.sessionId || snapshot.sessionId === scope.sessionId)
      .filter((snapshot) => scope?.originPlanet === undefined || (snapshot.originPlanet ?? "") === scope.originPlanet)
      .map((snapshot) => clone(snapshot));
  }

  async listRuns(scope: SessionScope): Promise<RunSnapshot[]> {
    return this.listRunsSync(scope);
  }

  private tasks: TaskRecord[] = [];

  async createTask(request: CreateTaskRequest): Promise<TaskHandle> {
    const task: TaskRecord = {
      tenantId: this.identity.tenantId,
      sessionId: request.sessionId,
      taskId: request.taskId ?? `task-${Math.random().toString(16).slice(2, 10)}`,
      parentTaskId: request.parentTaskId ?? "",
      originPlanet: request.originPlanet ?? "",
      ownerProfileId: request.ownerProfileId ?? "",
      createdAt: new Date().toISOString(),
      status: "pending",
      runIds: [],
      childTaskIds: [],
    };
    this.tasks = [task, ...this.tasks];
    return task;
  }

  async listTasks(scope: SessionScope): Promise<TaskRecord[]> {
    return [...this.tasks.filter((t) => t.sessionId === scope.sessionId),
      ...[...this.snapshots.values()].filter((run) => run.sessionId === scope.sessionId).map((run) => ({
      tenantId: run.tenantId,
      sessionId: run.sessionId,
      taskId: run.taskId ?? `task-${run.runId}`,
      parentTaskId: "",
      originPlanet: run.originPlanet ?? "",
      ownerProfileId: "",
      createdAt: run.createdAt,
      status: run.status,
      runIds: [run.runId],
      childTaskIds: [],
    }))];
  }

  async getTask(): Promise<TaskRecord> {
    throw clientError("UNSUPPORTED_OPERATION", "mock client does not manage tasks");
  }

  private approvals: ApprovalSummary[] = [
    {
      approvalId: "appr-demo-01",
      runId: "run-2048",
      action: "file.write",
      scope: "workspace:/output",
      params: { path: "output/summary.md" },
      riskLevel: "R1",
      status: "PENDING",
      decidedBy: "",
      decidedAt: "",
      createdAt: new Date().toISOString(),
    },
  ];

  async listApprovals(request: ListApprovalsRequest): Promise<ApprovalSummary[]> {
    const status = request.status;
    return this.approvals.filter(a => (!request.runId || a.runId === request.runId) && (!status || a.status === status));
  }

  async decideApproval(request: DecideApprovalRequest): Promise<ApprovalSummary> {
    this.approvals = this.approvals.map((a) =>
      a.approvalId === request.approvalId && a.runId === request.runId
        ? { ...a, response: request.response, status: request.decision === "approve" ? "APPROVED" : "DENIED", decidedBy: request.decidedBy ?? "user", decidedAt: new Date().toISOString() }
        : a,
    );
    return this.approvals.find((a) => a.approvalId === request.approvalId)!;
  }

  async createSession(request: CreateSessionRequest): Promise<SessionSummary> {
    const session: SessionSummary = {
      tenantId: this.identity.tenantId,
      sessionId: request.sessionId || `session-${Math.random().toString(16).slice(2, 10)}`,
      userId: this.identity.userId,
      createdAt: new Date().toISOString(),
      runCount: 0,
      latestRunId: "",
      latestStatus: "",
      latestUpdatedAt: new Date().toISOString(),
      // first claim wins — same ownership contract as the sidecar store
      planet: this.sessionPlanets.get(request.sessionId) || request.planet || "",
    };
    if (session.planet) this.sessionPlanets.set(session.sessionId, session.planet);
    const existing = this.extraSessions.findIndex((s) => s.sessionId === session.sessionId);
    if (existing >= 0) this.extraSessions[existing] = { ...this.extraSessions[existing], planet: session.planet };
    else this.extraSessions = [session, ...this.extraSessions];
    return session;
  }

  private sessionPlanets = new Map<string, string>();
  private modelEntries: ModelEntry[] = [
    { entryId: "model-ds", displayName: "DeepSeek 云端", provider: "deepseek", modelId: "deepseek-chat", isDefault: false, createdAt: "2026-04-01T00:00:00Z" },
    { entryId: "model-ol", displayName: "本地 Qwen", provider: "ollama", modelId: "qwen3:8b", isDefault: true, createdAt: "2026-04-01T00:00:00Z" },
  ];
  private personaVersions: PersonaVersionSummary[] = [];
  private personaDraft: { core: PersonaCore; expression: PersonaExpression } | null = null;
  private personaSuggestions: PersonaSuggestionSummary[] = [
    {
      suggestionId: "psg-demo-1",
      expression: { verbosity: "brief" },
      changedFields: ["verbosity"],
      quote: "以后给我短一点的回答",
      sessionId: "sess-demo",
      runId: "run-2041",
      factId: "",
      status: "PENDING",
      createdAt: "2026-04-12T09:30:00Z",
    },
  ];

  async deleteSession(request: CreateSessionRequest): Promise<{ removed: boolean }> {
    const before = this.extraSessions.length;
    this.extraSessions = this.extraSessions.filter((s) => s.sessionId !== request.sessionId);
    this.removedSessions.add(request.sessionId);
    return { removed: this.extraSessions.length !== before || true };
  }

  private extraSessions: SessionSummary[] = [];
  private removedSessions = new Set<string>();

  async listSessions(): Promise<SessionSummary[]> {
    const bySession = new Map<string, SessionSummary>();
    const itemSessions = new Set([...this.workItems.values()].map(({ item }) => item.sessionId));
    for (const run of this.snapshots.values()) {
      if (itemSessions.has(run.sessionId)) continue;
      if (!this.extraSessions.some((s) => s.sessionId === run.sessionId) && this.removedSessions.has(run.sessionId)) continue;
      const existing = bySession.get(run.sessionId);
      bySession.set(run.sessionId, {
        tenantId: run.tenantId,
        sessionId: run.sessionId,
        userId: this.identity.userId,
        createdAt: existing?.createdAt ?? run.createdAt,
        runCount: (existing?.runCount ?? 0) + 1,
        latestRunId: run.runId,
        latestStatus: run.status,
        latestUpdatedAt: run.updatedAt,
        workspaceId: this.sessionWorkspaces.get(run.sessionId),
        planet: this.sessionPlanets.get(run.sessionId),
      });
    }
    return [
      ...this.extraSessions.map((s) => ({ ...s, workspaceId: this.sessionWorkspaces.get(s.sessionId), planet: this.sessionPlanets.get(s.sessionId) ?? s.planet })),
      ...bySession.values(),
    ];
  }

  private handoffs: HandoffSummary[] = [
    {
      handoffId: "handoff-demo-01",
      sourceRunId: "run-2048",
      sourceTaskId: "task-run-2048",
      targetTaskId: "task-sub-research",
      targetRunId: "",
      targetPlanet: "mercury",
      contextRefs: ["artifact:research_notes"],
      approvalState: "not_required",
      createdAt: new Date().toISOString(),
    },
  ];

  async listHandoffs(): Promise<HandoffSummary[]> {
    return [...this.handoffs];
  }

  async upsertWorkspace(request: UpsertWorkspaceRequest): Promise<WorkspaceSummary> {
    const next: WorkspaceSummary = {
      workspaceId: request.workspaceId,
      displayName: request.displayName ?? "",
      path: request.path ?? "",
      paths: request.paths ?? (request.path ? [request.path] : []),
      capabilities: request.capabilities ?? [],
      defaultProfileId: request.defaultProfileId ?? "",
      description: request.description ?? "",
      updatedAt: new Date().toISOString(),
    };
    this.workspaces = [next, ...this.workspaces.filter((w) => w.workspaceId !== next.workspaceId)];
    return next;
  }

  private sessionWorkspaces = new Map<string, string>();

  async assignSessionWorkspace(
    request: AssignSessionWorkspaceRequest,
  ): Promise<{ sessionId: string; workspaceId: string }> {
    if (request.workspaceId) this.sessionWorkspaces.set(request.sessionId, request.workspaceId);
    else this.sessionWorkspaces.delete(request.sessionId);
    return { sessionId: request.sessionId, workspaceId: request.workspaceId };
  }

  async resolveSessionWorkspace(
    request: SessionScope,
  ): Promise<{ sessionId: string; workspaceId: string; path: string; bound: boolean }> {
    return this.sessionWorkspace(request.sessionId);
  }

  private sessionWorkspace(sessionId: string) {
    const boundId = this.sessionWorkspaces.get(sessionId) ?? "";
    if (boundId) {
      const path = this.workspaces.find((w) => w.workspaceId === boundId)?.path ?? "";
      return { sessionId, workspaceId: boundId, path, bound: true };
    }
    // Mirror the backend admission contract: unbound sessions get an
    // app-managed root, registered and bound so it is a visible fact.
    const workspaceId = `ws-auto-${sessionId}`;
    const path = `/mock/workspaces/${sessionId}`;
    const auto = {
      workspaceId, displayName: `session ${sessionId} workspace`,
      path, paths: [path], capabilities: [] as string[],
      defaultProfileId: "", description: "", updatedAt: new Date().toISOString(),
    };
    this.workspaces = [auto, ...this.workspaces.filter((w) => w.workspaceId !== workspaceId)];
    this.sessionWorkspaces.set(sessionId, workspaceId);
    return { sessionId, workspaceId, path, bound: true };
  }

  async deleteWorkspace(request: DeleteWorkspaceRequest): Promise<{ removed: boolean }> {
    const before = this.workspaces.length;
    this.workspaces = this.workspaces.filter((w) => w.workspaceId !== request.workspaceId);
    for (const [sid, wsId] of this.sessionWorkspaces) {
      if (wsId === request.workspaceId) this.sessionWorkspaces.delete(sid);
    }
    return { removed: this.workspaces.length !== before };
  }

  async pickFolder(): Promise<{ path: string | null }> {
    // Deterministic fake so the workspace-file flow is exercisable in mock mode.
    return { path: "/mock/picked-workspace" };
  }

  async pickFiles(): Promise<{ paths: string[] }> {
    return { paths: ["/mock/outside/report.txt"] };
  }

  async attachFiles(request: { paths: string[] }): Promise<{ contextRefs: string[] }> {
    return {
      contextRefs: request.paths.map(
        (p) => `file:.attachments/${p.split("/").filter(Boolean).pop()}`,
      ),
    };
  }

  async createDirectory(parent: string, name: string) {
    return { path: parent + "/" + name };
  }

  async listDirectory(path: string): Promise<DirectoryListing> {
    const current = path || "/mock";
    return { path: current, parent: "/", dirs: ["docs/", "src/", "output/"], home: "/mock" };
  }

  async revealPath(): Promise<{ revealed: boolean }> {
    return { revealed: false };
  }

  private workspaces: WorkspaceSummary[] = [
    {
      workspaceId: "ws-forge-default",
      displayName: "Forge Default",
      capabilities: ["file_write", "code_execution"],
      defaultProfileId: "profile-forge",
      description: "Engineering workspace for Mars/Forge runs",
      updatedAt: new Date().toISOString(),
    },
  ];

  async listWorkspaces(): Promise<WorkspaceSummary[]> {
    return this.workspaces.map((w) => ({
      ...w,
      memberCount: [...this.sessionWorkspaces.values()].filter((id) => id === w.workspaceId).length,
    }));
  }

  private workItem(taskId: string): WorkItemDetail {
    const detail = this.workItems.get(taskId);
    if (!detail) throw clientError("WORK_ITEM_NOT_FOUND", "Work item not found");
    return detail;
  }

  async createWorkItem({ originalText, requestId, workspaceId }: { originalText: string; requestId?: string; workspaceId?: string; initializeGit?: boolean }) {
    const existing = requestId && this.workItemRequests.get(requestId);
    if (existing) {
      const { item } = this.workItem(existing);
      if (item.originalText !== originalText) throw clientError("IDEMPOTENCY_CONFLICT", "Request already used");
      return clone(item);
    }
    const id = crypto.randomUUID();
    const now = new Date().toISOString();
    const item = {
      taskId: `task-${id}`, sessionId: `item-${id}`, originalText, createdAt: now, updatedAt: now,
      goal: "", nextStep: "", adoptedVerificationRunId: null, workingCommit: "", baselineCommit: "", repositoryRoot: "", workspaceId: "",
      allowedPaths: [], scopeRequested: false, aeliaManaged: false, verificationCommand: "",
    };
    if (workspaceId) {
      const repo = this.workspaces.find(w => w.workspaceId === workspaceId);
      if (!repo) throw clientError("INVALID_REQUEST", "Select a project");
      Object.assign(item, { workspaceId, repositoryRoot: repo.path, baselineCommit: "mock-baseline" });
      this.sessionWorkspaces.set(item.sessionId, workspaceId);
    }
    this.workItems.set(item.taskId, { item, runs: [], verifications: [] });
    if (requestId) this.workItemRequests.set(requestId, item.taskId);
    return clone(item);
  }

  async listWorkItems({ limit = 100 }: { limit?: number; requestId?: string } = {}) {
    return clone([...this.workItems.values()].map((d) => d.item)
      .sort((a, b) => b.updatedAt.localeCompare(a.updatedAt)).slice(0, limit));
  }

  async getWorkItem({ taskId }: WorkItemLookup) { return clone(this.workItem(taskId)); }

  async updateWorkItem({ taskId, goal, nextStep }: WorkItemLookup & { goal: string; nextStep: string }) {
    const { item } = this.workItem(taskId);
    if (goal !== item.goal) { item.allowedPaths = []; item.verificationCommand = ""; item.aeliaManaged = false; }
    Object.assign(item, { goal, nextStep, updatedAt: new Date().toISOString() });
    return clone(item);
  }

  async requestWorkItemScope({ taskId }: WorkItemLookup) {
    const { item } = this.workItem(taskId);
    item.scopeRequested = true;
    return clone(item);
  }

  async confirmWorkItem(request: WorkItemScope) {
    const { item } = this.workItem(request.taskId);
    const path = this.workspaces.find((w) => w.workspaceId === request.workspaceId)?.path;
    if (!path || (item.repositoryRoot && item.repositoryRoot !== path)) throw clientError("INVALID_REQUEST", "Choose the item's repository");
    this.sessionWorkspaces.set(item.sessionId, request.workspaceId);
    Object.assign(item, {
      scopeRequested: true, aeliaManaged: request.aeliaManaged ?? false, repositoryRoot: path, workspaceId: request.workspaceId, baselineCommit: item.baselineCommit || "mock-baseline",
      goal: request.goal + (request.clarifications?.trim() ? "\n\n### 用户开工前确认\n" + request.clarifications.trim() : ""),
      allowedPaths: [...request.allowedPaths], verificationCommand: request.verificationCommand ?? "", updatedAt: new Date().toISOString(),
    });
    return clone(item);
  }

  async startWorkItem({ taskId, requestId, resumeRunId, trialRunId, verificationCommand }: WorkItemDispatch) {
    const { item, runs, verifications } = this.workItem(taskId);
    if (!item.allowedPaths.length) throw clientError("INVALID_REQUEST", "Confirm scope first");
    const source = runs.find(r => r.runId === resumeRunId);
    if (trialRunId || source?.progress?.trial) throw clientError("INVALID_REQUEST", "Desktop trials require a real Mini sidecar");
    const receipt = verifications.find(v => v.runId === resumeRunId);
    const candidate = source?.progress?.stage === "candidate" ? source.progress.commit : receipt?.candidateCommit;
    if (verificationCommand && !candidate) throw clientError("INVALID_REQUEST", "No candidate");
    if (resumeRunId && !source?.progress && !receipt) throw clientError("INVALID_REQUEST", "Unknown checkpoint");
    const handle = await this.startRun({ sessionId: item.sessionId, originPlanet: "mars", requestText: item.goal,
      requestId: resumeRunId && !verificationCommand ? "work-recovery-" + resumeRunId : requestId });
    const snapshot = this.snapshots.get(handle.runId)!;
    if (runs.some((r) => r.runId === handle.runId)) return toHandle(clone(snapshot));
    const now = new Date().toISOString();
    const { workingCommit, adoptedVerificationRunId } = item;
    this.workOrigins.set(handle.runId, { workingCommit, adoptedVerificationRunId });
    if (verificationCommand) item.verificationCommand = verificationCommand;
    const baseCommit = receipt?.baseCommit || workingCommit || verifications.find(v => v.runId === adoptedVerificationRunId)?.candidateCommit || item.baselineCommit;
    const candidateCommit = candidate || `mock-${handle.runId}`;
    const output = item.verificationCommand ? "Mock verification" : "Mock candidate";
    snapshot.status = "completed";
    snapshot.updatedAt = now;
    snapshot.output = { runId: handle.runId, revision: 1, text: output, evidenceIds: [], artifactIds: [], createdAt: now };
    this.artifacts.set(handle.runId, []);
    this.events.set(handle.runId, [event(snapshot, 1, `${handle.runId}-checked`, "run_completed", output, "", "success")]);
    runs.unshift({ runId: handle.runId, sessionId: item.sessionId, status: snapshot.status, updatedAt: now,
      prompt: this.workItem(taskId).plan?.prompt || item.goal, baseCommit,
      progress: source?.progress && { ...source.progress, stage: "candidate", commit: candidateCommit,
        calls: candidate ? 0 : 1, parent: source.runId, error: "", detail: "", retryAt: "" } });
    verifications.unshift({ runId: handle.runId, baseCommit,
      candidateCommit, command: item.verificationCommand, exitCode: 0, checkedAt: now });
    item.adoptedVerificationRunId = handle.runId;
    item.workingCommit = "";
    item.updatedAt = now;
    return toHandle(clone(snapshot));
  }

  async previewWorkItemVersion({ taskId, runId }: WorkItemLookup & { runId: string }) {
    const { item, verifications, runs } = this.workItem(taskId);
    const progress = runs.find(r => r.runId === runId)?.progress;
    const commit = progress?.stage === "candidate" && progress.error === "VERIFICATION_TIMEOUT"
      ? progress.commit : verifications.find(v => v.runId === runId)?.candidateCommit;
    if (!commit) throw clientError("INVALID_REQUEST", "No candidate");
    return { path: item.repositoryRoot + "-preview-" + commit.slice(0, 8), commit };
  }

  async adoptWorkItemVersion({ taskId, verificationRunId }: WorkItemLookup & { verificationRunId: string; applyToWorkspace?: boolean }) {
    const { item, verifications } = this.workItem(taskId);
    if (!verifications.some((v) => v.runId === verificationRunId && v.exitCode === 0)) throw clientError("INVALID_REQUEST", "Choose a passing verification");
    item.adoptedVerificationRunId = verificationRunId;
    item.workingCommit = "";
    item.updatedAt = new Date().toISOString();
    this.reviewedResults.add(verificationRunId);
    return clone(item);
  }

  async revertWorkItemVersion({ taskId, runId }: WorkItemLookup & { runId: string }) {
    const { item, verifications } = this.workItem(taskId);
    const receipt = verifications.find((v) => v.runId === runId);
    if (!receipt || item.adoptedVerificationRunId !== runId) throw clientError("INVALID_REQUEST", "只能回退当前已写入目录的版本。");
    const prev = verifications.find((v) => v.runId !== runId && v.exitCode === 0 && v.candidateCommit === receipt.baseCommit);
    item.adoptedVerificationRunId = prev?.runId ?? null;
    item.workingCommit = "";
    item.updatedAt = new Date().toISOString();
    return clone(item);
  }

  async reviewWorkItemResult({ taskId, runId }: WorkItemLookup & { runId: string }) {
    const { item, runs } = this.workItem(taskId);
    if (!runs.some((r) => r.runId === runId && ["completed", "failed", "timed_out", "cancelled"].includes(r.status))) {
      throw clientError("INVALID_REQUEST", "Choose a finished run");
    }
    this.reviewedResults.add(runId);
    return clone(item);
  }

  async searchWorkItems({ query, limit = 50 }: { query: string; limit?: number; requestId?: string }) {
    const needle = query.trim().toLowerCase();
    if (!needle) return [];
    return clone([...this.workItems.values()].map((d) => d.item)
      .filter((item) => [item.originalText, item.goal, item.nextStep, item.repositoryRoot]
        .join("\n").toLowerCase().includes(needle))
      .slice(0, limit));
  }

  async mergeWorkItems({ primaryTaskId, duplicateTaskId }: { primaryTaskId: string; duplicateTaskId: string; requestId?: string }) {
    if (primaryTaskId === duplicateTaskId) throw clientError("INVALID_REQUEST", "Cannot merge a work item into itself");
    const primary = this.workItem(primaryTaskId).item;
    const dup = this.workItem(duplicateTaskId).item;
    if (!primary.goal.includes(dup.originalText)) {
      primary.goal = `${(primary.goal || primary.originalText).trimEnd()}\n（合并原话：${dup.originalText}）`;
    }
    primary.nextStep = `已合并重复想法 ${dup.taskId}`;
    primary.updatedAt = new Date().toISOString();
    return { primaryTaskId: primary.taskId, mergedTaskId: dup.taskId, item: clone(primary) };
  }

  async reviseWorkItemGoal({ taskId, newGoal, revisionNote = "", rewindRunId, improveRunId, workspaceId }: WorkItemLookup & { newGoal: string; revisionNote?: string; cancelledSteps?: string[]; rewindRunId?: string; improveRunId?: string; workspaceId?: string }) {
    const { item } = this.workItem(taskId);
    const detail = this.workItem(taskId);
    if (workspaceId) {
      const repo = this.workspaces.find(w => w.workspaceId === workspaceId);
      if (!repo) throw clientError("INVALID_REQUEST", "Select a project");
      Object.assign(item, { workspaceId, repositoryRoot: repo.path, baselineCommit: "mock-baseline",
        allowedPaths: [], aeliaManaged: false, verificationCommand: "", scopeRequested: true });
      delete detail.plan;
    }
    if (rewindRunId) {
      Object.assign(item, this.workOrigins.get(rewindRunId));
    } else if (improveRunId) {
      const version = detail.verifications.find(v => v.runId === improveRunId && !v.exitCode);
      if (!version) throw clientError("INVALID_REQUEST", "Choose a passing verification");
      item.workingCommit = improveRunId === item.adoptedVerificationRunId ? "" : version.candidateCommit;
    }
    Object.assign(item, { goal: newGoal.trim(), nextStep: revisionNote.trim(), updatedAt: new Date().toISOString() });
    return clone(item);
  }

  async workItemNextAction({ taskId }: WorkItemLookup) {
    const { item, runs, verifications } = this.workItem(taskId);
    const active = runs[0] && ["created", "running"].includes(runs[0].status);
    if (active) return { taskId, status: "running", nextAction: "霄正在执行当前步骤", waitingDecision: false, options: [] };
    if (!item.scopeRequested) return { taskId, status: "waiting_user", nextAction: "等你决定是否开工：点「开始」进入范围确认，未启动不花钱", waitingDecision: true, options: ["start"] };
    if (!item.allowedPaths.length) return { taskId, status: "waiting_user", nextAction: "等你确认执行范围：请确认项目仓库和允许修改路径", waitingDecision: true, options: ["confirm_scope"] };
    const latest = verifications[0];
    if (latest && latest.exitCode === 0 && item.adoptedVerificationRunId !== latest.runId) {
      return { taskId, status: "waiting_user", nextAction: `等你决定是否采用新版本：候选提交 ${latest.candidateCommit.slice(0, 12)} ${latest.command ? "已通过核验" : "待人工验收"}`, waitingDecision: true, options: ["adopt", "continue_adjust"] };
    }
    return { taskId, status: "working", nextAction: item.nextStep || "等待派发下一步", waitingDecision: false, options: [] };
  }

  async continueWorkItem({ taskId, requestId, instruction, approvedModel }: WorkItemLookup & { instruction: string; approvedModel?: "aelia" | "codex" }) {
    const { item, runs, verifications } = this.workItem(taskId);
    const passed = verifications.find(v => v.exitCode === 0);
    if (passed) item.workingCommit = passed.runId === item.adoptedVerificationRunId ? "" : passed.candidateCommit;
    item.nextStep = instruction.trim();
    item.updatedAt = new Date().toISOString();
    const handle = await this.startWorkItem({ taskId, requestId, approvedModel: approvedModel || (item.aeliaManaged ? "aelia" : "codex") });
    runs[0].prompt = item.nextStep;
    return handle;
  }

  async stopWorkItem({ taskId }: WorkItemLookup) {
    const { item, runs } = this.workItem(taskId);
    const cancelledRunIds: string[] = [];
    for (const run of runs) {
      if (["created", "running", "suspended", "waiting_user"].includes(run.status)) {
        const snapshot = this.snapshots.get(run.runId);
        if (snapshot) { snapshot.status = "cancelled"; cancelledRunIds.push(run.runId); }
      }
    }
    return { taskId: item.taskId, stopped: true, cancelledRunIds };
  }

  async getMorningBrief({ sinceHours = 24 }: { sinceHours?: number; requestId?: string } = {}): Promise<MorningBrief> {
    const cutoff = Date.now() - Math.max(1, sinceHours) * 3600_000;
    const completed: string[] = [];
    const waiting: string[] = [];
    const decisions: { taskId: string; kind: string; title: string; link: string }[] = [];
    for (const { item, runs } of this.workItems.values()) {
      const title = (item.goal.split("\n")[0] || item.originalText).trim().slice(0, 80);
      const link = `#/w/sun?item=${item.taskId}`;
      const latest = runs[0];
      if (latest?.status === "completed" && Date.parse(latest.updatedAt) >= cutoff) completed.push(title);
      else if (latest && ["created", "running", "suspended", "waiting_user"].includes(latest.status)) waiting.push(title);
      else if (!latest && item.scopeRequested) decisions.push({ taskId: item.taskId, kind: "scope", title, link });
    }
    const lines = ["# 霄 · 每日简报"];
    if (completed.length) lines.push("", "## 近期已完成", ...completed.map((t) => `- ${t}`));
    if (waiting.length) lines.push("", "## 进行中 / 等待中", ...waiting.map((t) => `- ${t}`));
    const empty = !completed.length && !waiting.length && !decisions.length;
    return {
      generatedAt: new Date().toISOString(),
      summary: empty ? "" : lines.join("\n"),
      completedCount: completed.length,
      failedCount: 0,
      pendingDecisions: decisions,
      notifications: [],
    };
  }

  private settings = {
    providerMode: "deepseek",
    deepseekModel: "deepseek-chat",
    ollamaModel: "llama3.1",
    codexMaxUsagePct: 50, codexModel: "", codexReasoningEffort: "max", codexExternalAccess: true,
  };

  async updateSettings(request: UpdateSettingsRequest): Promise<SettingsSummary> {
    this.settings = {
      ...this.settings,
      ...(request.providerMode !== undefined ? { providerMode: request.providerMode } : {}),
      ...(request.deepseekModel !== undefined ? { deepseekModel: request.deepseekModel } : {}),
      ...(request.ollamaModel !== undefined ? { ollamaModel: request.ollamaModel } : {}),
      codexModel: request.codexModel ?? this.settings.codexModel,
      codexReasoningEffort: request.codexReasoningEffort ?? this.settings.codexReasoningEffort,
      codexMaxUsagePct: request.codexMaxUsagePct ?? this.settings.codexMaxUsagePct,
      codexExternalAccess: request.codexExternalAccess ?? this.settings.codexExternalAccess,
    };
    return this.getSettings();
  }

  async listCodexModels(): ReturnType<DesktopAgentServiceClient["listCodexModels"]> {
    return { models: [], error: "" };
  }

  async getSettings(): Promise<SettingsSummary> {
    const selected = this.modelEntries.find((entry) => entry.isDefault);
    const activeProvider = selected?.provider ?? (this.settings.providerMode === "ollama" ? "ollama" : "deepseek");
    const activeModel = selected?.modelId ?? (activeProvider === "ollama" ? this.settings.ollamaModel : this.settings.deepseekModel);
    return { ...this.settings, activeProvider, activeModel };
  }

  private profiles: ProfileSummary[] = [
    {
      profileId: "profile-navigator",
      displayName: "Navigator",
      planetAffinity: "mercury",
      modelRef: "deepseek-chat",
      skillRefs: ["browser", "web_search"],
      permissionPolicy: { risk: "R1" },
      updatedAt: new Date().toISOString(),
    },
    {
      profileId: "profile-forge",
      displayName: "Forge",
      planetAffinity: "mars",
      modelRef: "deepseek-chat",
      skillRefs: ["filesystem", "terminal"],
      permissionPolicy: { risk: "R2" },
      updatedAt: new Date().toISOString(),
    },
  ];

  async upsertProfile(request: UpsertProfileRequest): Promise<ProfileSummary> {
    const next: ProfileSummary = {
      profileId: request.profileId,
      displayName: request.displayName ?? "",
      planetAffinity: request.planetAffinity ?? "",
      modelRef: request.modelRef ?? "",
      skillRefs: request.skillRefs ?? [],
      permissionPolicy: request.permissionPolicy ?? {},
      updatedAt: new Date().toISOString(),
    };
    this.profiles = [next, ...this.profiles.filter((p) => p.profileId !== next.profileId)];
    return next;
  }

  async listProfiles(): Promise<ProfileSummary[]> {
    return [...this.profiles];
  }

  async webSearch(request: WebSearchRequest): Promise<WebSearchResult> {
    return {
      provider: "duckduckgo",
      content: `Results for "${request.query}" — mock search returns canned content; the local client calls the real provider chain.`,
      sources: [],
    };
  }

  private wsFiles = new Map<string, string>([
    ["main.py", 'def main():\n    print("forge")\n'],
    ["spec.md", "# Spec\n\nDraft spec for the forge workspace.\n"],
    ["lib/util.py", "def clamp(v, lo, hi):\n    return max(lo, min(hi, v))\n"],
  ]);

  private evals: Array<{ summary: EvaluationSummary; tenantId: string; sessionId: string }> = [{
    summary: {
      evalId: "eval-mock-1", name: "baseline A vs candidate B", runId: "run-2048",
      baselineRef: "artifact-a", candidateRef: "artifact-b",
      score: 0.62, verdict: "pass", notes: "mock seed", createdAt: new Date().toISOString(),
    },
    tenantId: LOCAL_TENANT_ID, sessionId: DEFAULT_IDENTITY.sessionId,
  }];

  async recordEvaluation(request: RecordEvaluationRequest): Promise<EvaluationSummary> {
    const verdict = request.verdict ?? "neutral";
    if (!(HUMAN_EVALUATION_VERDICTS as readonly string[]).includes(verdict)) {
      throw clientError(
        "INVALID_REQUEST",
        `verdict must be one of ${HUMAN_EVALUATION_VERDICTS.join(", ")}`,
      );
    }
    const ev: EvaluationSummary = {
      evalId: request.evalId || `eval-${Math.random().toString(16).slice(2, 10)}`,
      name: request.name ?? "", runId: request.runId ?? "",
      baselineRef: request.baselineRef ?? "", candidateRef: request.candidateRef ?? "",
      score: request.score ?? 0, verdict,
      notes: request.notes ?? "", createdAt: new Date().toISOString(),
    };
    this.evals = [{ summary: ev, tenantId: this.identity.tenantId, sessionId: request.sessionId }, ...this.evals];
    return ev;
  }

  async listEvaluations(request: ListEvaluationsRequest): Promise<EvaluationSummary[]> {
    return this.evals
      .filter((e) => e.tenantId === this.identity.tenantId && (request.allSessions || e.sessionId === request.sessionId))
      .map((e) => e.summary);
  }

  async listWorkspaceFiles(): Promise<WorkspaceFileSummary[]> {
    return [...this.wsFiles.entries()].map(([path, text]) => ({
      path,
      size: text.length,
      modifiedAt: new Date().toISOString(),
    }));
  }

  async readWorkspaceFile(request: WorkspaceFileRequest): Promise<WorkspaceFileContent> {
    const { path: workspaceRoot } = this.sessionWorkspace(request.sessionId);
    const text = this.wsFiles.get(request.path);
    if (text === undefined) throw clientError("DOCUMENT_NOT_FOUND", `workspace file not found: ${request.path}`);
    return { path: request.path, text, digest: digestText(text), redacted: false, workspaceRoot };
  }

  async writeWorkspaceFile(request: WorkspaceFileRequest): Promise<WorkspaceFileContent> {
    const { path: workspaceRoot } = this.sessionWorkspace(request.sessionId);
    if (request.workspaceRoot && request.workspaceRoot !== workspaceRoot) {
      throw clientError("WORKSPACE_CHANGED", `document not bound to the active workspace: ${request.path}`);
    }
    const text = this.wsFiles.get(request.path);
    if ((request.createOnly && text !== undefined) ||
        (request.baseDigest && (text === undefined || request.baseDigest !== digestText(text)))) {
      throw clientError("STALE_DOCUMENT", `file changed since it was read: ${request.path}`);
    }
    const next = request.content ?? "";
    this.wsFiles.set(request.path, next);
    return { path: request.path, text: "saved", digest: digestText(next), redacted: false, workspaceRoot };
  }

  private workflowGraphs: WorkflowGraphSummary[] = [];
  private graphExecutions = new Map<string, GraphExecutionSummary>();

  async upsertWorkflowGraph(request: UpsertWorkflowGraphRequest): Promise<WorkflowGraphSummary> {
    const existing = this.workflowGraphs.find((g) => g.graphId === request.graphId);
    const summary: WorkflowGraphSummary = {
      graphId: request.graphId,
      name: request.name ?? existing?.name ?? "",
      definitionJson: JSON.stringify(request.definition ?? {}),
      owner: request.owner ?? existing?.owner ?? "",
      createdAt: existing?.createdAt ?? new Date().toISOString(),
      updatedAt: new Date().toISOString(),
    };
    this.workflowGraphs = [summary, ...this.workflowGraphs.filter((g) => g.graphId !== summary.graphId)];
    return summary;
  }

  async createMotif(): Promise<MotifSummary> {
    return {} as MotifSummary;
  }

  async assignMotif(): Promise<DelegateRunResult> {
    return {} as DelegateRunResult;
  }

  async resolveMotif(): Promise<MotifSummary[]> {
    return [];
  }

  async reportMotif(): Promise<MotifSummary[]> {
    return [];
  }

  async rejectMotif(): Promise<MotifSummary[]> {
    return [];
  }

  async listMotifs(): Promise<MotifSummary[]> {
    return [{
      motifId: "motif-01",
      text: "工作台形态探索",
      source: "user",
      status: "resolved",
      assignedTaskId: "task-motif-01",
      resolutionRunId: "run-motif-01",
      resolutionSessionId: "sess-pluto-1",
      resolution: "桌面端任务工作台形态",
      createdAt: "demo",
      updatedAt: "demo",
    }];
  }

  async runGraph(request: RunWorkflowGraphRequest): Promise<GraphRunStepSummary[]> {
    const graph = this.workflowGraphs.find((g) => g.graphId === request.graphId);
    if (!graph) throw clientError("RUN_NOT_FOUND", `workflow graph not found: ${request.graphId}`);
    const definition = JSON.parse(graph.definitionJson) as { nodes?: Array<{ id?: string }> };
    const executionId = `gexec:${request.graphId}:${request.requestId}`;
    const steps: GraphRunStepSummary[] = (definition.nodes ?? [])
      .filter((n) => n.id)
      .map((n) => ({
        nodeId: String(n.id), taskId: "", runId: "", sessionId: "",
        status: "PENDING", executionId,
      }));
    this.graphExecutions.set(executionId, {
      executionId, graphId: request.graphId, sessionId: request.sessionId, steps,
    });
    return steps;
  }

  async getGraphExecution(request: { executionId: string }): Promise<GraphExecutionSummary> {
    return this.graphExecutions.get(request.executionId)
      ?? { executionId: request.executionId, graphId: "", sessionId: "", steps: [] };
  }

  async listGraphExecutions(): Promise<GraphExecutionRef[]> {
    return [...this.graphExecutions.values()].map((e) => ({
      executionId: e.executionId,
      graphId: e.graphId,
      updatedAt: new Date().toISOString(),
    }));
  }

  async listWorkflowGraphs(): Promise<WorkflowGraphSummary[]> {
    return [...this.workflowGraphs];
  }

  async listWorkflows(): Promise<WorkflowDefinitionSummary[]> {
    return [];
  }

  async searchArtifacts(): Promise<JupiterArtifactSummary[]> {
    return [];
  }

  async listParticipants(): Promise<ParticipantSummary[]> {
    return [];
  }

  private readonly facts: FactRecordSummary[] = (() => {
    const f = (category: string, key: string, value: string, rev = 1, source: Partial<FactRecordSummary> = {}): FactRecordSummary => ({
      category, key, value, scope: "user", evidenceId: "ev-mock", sourceKind: "manual",
      sourceRef: "demo", revision: rev, createdAt: "demo", ...source,
    });
    return [
      f("preference", "code_style", "简洁直接，少注释", 4),
      f("preference", "ui_density", "紧凑高密度"),
      f("preference", "review_tone", "客观直白，不要讨好"),
      f("project", "tsagent_stack", "Tauri + React + Python sidecar", 6),
      f("project", "theme", "黑蓝机甲 + 行星壁纸"),
      f("project", "layout", "Omni v3 四段结构", 3),
      // 与 listMotifs 的 motif-01 对应 —— 母题确认后写入的记忆（真实写入走
      // canonical_key "motif.<motifId>"，见 service.resolve_motif）。
      f("motif", "motif-01", "桌面端任务工作台形态", 2, { sourceKind: "motif", sourceRef: "motif-01" }),
      f("user", "lang", "中文交流"),
      f("user", "role", "产品/设计评审"),
      f("sys", "sidecar_port", "4173 dev · 60192 preview"),
      f("memory", "scope", "user 级持久记忆", 2),
      f("session", "scratch", "本会话临时值", 1, { scope: "session" }),
      f("workflow", "graph_demo", "model→profile→skills→@planet"),
    ];
  })();

  async listFacts(): Promise<FactRecordSummary[]> {
    return [...this.facts];
  }

  async forgetFact(request: ForgetFactRequest): Promise<FactForgetResult> {
    const idx = this.facts.findIndex(
      (f) => f.category === request.category && f.key === request.key && f.scope === request.scope,
    );
    if (idx >= 0) this.facts.splice(idx, 1);
    return {} as FactForgetResult;
  }

  async delegateRun(request: DelegateRunRequest): Promise<DelegateRunResult> {
    const sourceTaskId = request.parentRunId
      ? `task-${request.parentRunId}`
      : request.parentTaskId ?? "";
    const task = await this.createTask({
      sessionId: request.sessionId,
      requestId: request.requestId,
      parentTaskId: sourceTaskId,
      originPlanet: request.targetPlanet ?? "",
    });
    const handoff: HandoffSummary = {
      handoffId: `handoff-${Math.random().toString(16).slice(2, 10)}`,
      sourceRunId: request.parentRunId ?? "",
      sourceTaskId,
      targetTaskId: task.taskId,
      targetRunId: "",
      targetPlanet: request.targetPlanet ?? "",
      contextRefs: request.contextRefs ?? [],
      approvalState: "not_required",
      createdAt: new Date().toISOString(),
    };
    this.handoffs = [handoff, ...this.handoffs];
    return { taskId: task.taskId, handoffId: handoff.handoffId, sessionId: request.sessionId, targetPlanet: request.targetPlanet ?? "" };
  }

  async listSkills(): Promise<SkillSummary[]> {
    return [
      { skillId: "web-research", name: "Web Research", description: "Search and cite sources for a topic" },
      { skillId: "code-refactor", name: "Code Refactor", description: "Refactor a module keeping tests green" },
    ];
  }

  async listCapabilities(): Promise<CapabilitySummary[]> {
    return [
      { capability: "file_read", tools: ["read_file"] },
      { capability: "file_write", tools: ["write_file"] },
      { capability: "web_search", tools: ["duckduckgo_search"] },
      { capability: "code_execution", tools: ["run_python"] },
    ];
  }

  private schedules: ScheduleSummary[] = [];

  private seedSchedules(): void {
    this.schedules = [
    {
      scheduleId: "sched-nightly-index",
      sessionId: this.identity.sessionId,
      userId: this.identity.userId,
      requestText: "同步知识索引并产出摘要 artifact",
      autoEval: false,
      targetPlanet: "jupiter",
      intervalSeconds: 86400,
      status: "ACTIVE",
      nextFireAt: new Date(Date.now() + 86400e3).toISOString(),
      lastFiredAt: "",
      lastRunId: "",
      fireCount: 0,
      createdAt: new Date().toISOString(),
      trigger: { kind: "daily", time: "09:00", tz: "Asia/Shanghai" },
      retryMax: 2,
      retryIntervalSeconds: 60,
    },
    {
      scheduleId: "sched-weekly-report",
      sessionId: this.identity.sessionId,
      userId: this.identity.userId,
      requestText: "起草本周进展汇报（Venus 草稿）",
      autoEval: false,
      targetPlanet: "venus",
      intervalSeconds: 604800,
      status: "PAUSED",
      nextFireAt: new Date(Date.now() + 604800e3).toISOString(),
      lastFiredAt: "",
      lastRunId: "",
      fireCount: 0,
      createdAt: new Date().toISOString(),
      trigger: { kind: "weekly", time: "18:00", tz: "Asia/Shanghai", weekdays: [5] },
      retryMax: 0,
      retryIntervalSeconds: 60,
    },
    ];
  }

  private fires: ScheduleFireSummary[] = [
    {
      fireId: "fire-demo-ok",
      scheduleId: "sched-nightly-index",
      kind: "scheduled",
      runId: "run-demo-ok",
      sessionId: "sess-saturn:sched:sched-nightly-index",
      status: "SUCCEEDED",
      attempt: 1,
      error: "",
      firedAt: new Date(Date.now() - 86400e3).toISOString(),
      finishedAt: new Date(Date.now() - 86000e3).toISOString(),
      retryDueAt: "",
      notified: false,
      acknowledged: false,
      runs: ["run-demo-ok"],
    },
    {
      fireId: "fire-demo-fail",
      scheduleId: "sched-nightly-index",
      kind: "scheduled",
      runId: "run-demo-fail",
      sessionId: "sess-saturn:sched:sched-nightly-index",
      status: "FAILED",
      attempt: 3,
      error: "provider is unavailable",
      firedAt: new Date(Date.now() - 3600e3).toISOString(),
      finishedAt: new Date(Date.now() - 3500e3).toISOString(),
      retryDueAt: "",
      notified: true,
      acknowledged: false,
      runs: ["run-a1", "run-a2", "run-demo-fail"],
    },
  ];

  async createSchedule(request: CreateScheduleRequest): Promise<ScheduleSummary> {
    const trigger = request.trigger ?? { kind: "interval" as const, seconds: request.intervalSeconds ?? 60 };
    const schedule: ScheduleSummary = {
      scheduleId: request.scheduleId ?? `sched-${Math.random().toString(16).slice(2, 10)}`,
      sessionId: request.sessionId,
      userId: this.identity.userId,
      requestText: request.requestText,
      autoEval: request.autoEval ?? false,
      targetPlanet: request.targetPlanet ?? "",
      intervalSeconds: trigger.kind === "interval" ? Number(trigger.seconds ?? 60) : 86400,
      status: "ACTIVE",
      nextFireAt: new Date(Date.now() + (trigger.kind === "interval" ? Number(trigger.seconds ?? 60) : 86400) * 1000).toISOString(),
      lastFiredAt: "",
      lastRunId: "",
      fireCount: 0,
      createdAt: new Date().toISOString(),
      trigger,
      retryMax: request.retryMax ?? 0,
      retryIntervalSeconds: request.retryIntervalSeconds ?? 60,
    };
    this.schedules = [schedule, ...this.schedules];
    return schedule;
  }

  async listSchedules(): Promise<ScheduleSummary[]> {
    return this.schedules.filter((s) => s.status !== "DELETED");
  }

  async updateSchedule(request: UpdateScheduleRequest): Promise<ScheduleSummary> {
    this.schedules = this.schedules.map((s) =>
      s.scheduleId === request.scheduleId
        ? {
            ...s,
            status: request.status || s.status,
            requestText: request.requestText ?? s.requestText,
            trigger: request.trigger ?? s.trigger,
            retryMax: request.retryMax ?? s.retryMax,
            retryIntervalSeconds: request.retryIntervalSeconds ?? s.retryIntervalSeconds,
            targetPlanet: request.targetPlanet ?? s.targetPlanet,
          }
        : s,
    );
    return this.schedules.find((s) => s.scheduleId === request.scheduleId)!;
  }

  async runScheduleNow(request: { sessionId: string; requestId?: string; scheduleId: string }): Promise<ScheduleFireSummary> {
    const fire: ScheduleFireSummary = {
      fireId: `fire-${Math.random().toString(16).slice(2, 10)}`,
      scheduleId: request.scheduleId,
      kind: "manual",
      runId: `run-${Math.random().toString(16).slice(2, 10)}`,
      sessionId: `${request.sessionId}:sched:${request.scheduleId}`,
      status: "RUNNING",
      attempt: 1,
      error: "",
      firedAt: new Date().toISOString(),
      finishedAt: "",
      retryDueAt: "",
      notified: false,
      acknowledged: false,
      runs: [],
    };
    this.fires = [fire, ...this.fires];
    return fire;
  }

  async listScheduleFires(request: { sessionId: string; requestId?: string; scheduleId: string }): Promise<ScheduleFireSummary[]> {
    return this.fires.filter((f) => f.scheduleId === request.scheduleId);
  }

  async acknowledgeScheduleFire(request: { sessionId: string; requestId?: string; fireId: string }): Promise<ScheduleFireSummary> {
    this.fires = this.fires.map((f) => f.fireId === request.fireId ? { ...f, acknowledged: true } : f);
    return this.fires.find((f) => f.fireId === request.fireId)!;
  }

  async listPendingItems(): Promise<PendingItem[]> {
    const failures = this.fires
      .filter((f) => f.status === "FAILED" && f.notified && !f.acknowledged)
      .map((f) => ({
        kind: "schedule_failure",
        sessionId: f.sessionId,
        runId: f.runId,
        title: this.schedules.find((s) => s.scheduleId === f.scheduleId)?.requestText ?? f.scheduleId,
        detail: f.error,
        approvalId: "",
        scheduleId: f.scheduleId,
        fireId: f.fireId,
        planet: "saturn",
        createdAt: f.firedAt,
      }));
    const approvals = this.approvals
      .filter((a) => a.status === "PENDING")
      .map((a) => ({
        kind: "approval",
        sessionId: this.identity.sessionId,
        runId: a.runId,
        title: a.action,
        detail: String(a.params?.path ?? a.scope),
        approvalId: a.approvalId,
        scheduleId: "",
        fireId: "",
        planet: "",
        createdAt: a.createdAt,
      }));
    const decisions: PendingItem[] = [];
    for (const { item, runs } of this.workItems.values()) {
      const base = { taskId: item.taskId, sessionId: item.sessionId, runId: "", title: item.originalText,
        detail: "", approvalId: "", scheduleId: "", fireId: "", planet: "sun", createdAt: item.updatedAt };
      if (item.scopeRequested && !item.allowedPaths.length) decisions.push({ ...base, kind: "work_item_scope" });
      for (const run of runs) {
        if (["completed", "failed", "timed_out", "cancelled"].includes(run.status)
            && !this.reviewedResults.has(run.runId)
            && run.runId !== item.adoptedVerificationRunId) {
          decisions.push({ ...base, kind: "work_item_result", runId: run.runId, sessionId: run.sessionId, createdAt: run.updatedAt });
        }
      }
    }
    return [...approvals, ...failures, ...decisions];
  }

  async listModelEntries(): Promise<ModelEntry[]> {
    return [...this.modelEntries];
  }

  async getAnimationRenderStatus(): Promise<{ missing: string[] }> {
    return { missing: ["local_sidecar"] };
  }

  private venusStyle = { text: "", updatedAt: "" };

  async getVenusStyle(): Promise<VenusStyleSummary> {
    return { ...this.venusStyle };
  }

  async saveVenusStyle(request: { text: string }): Promise<VenusStyleSummary> {
    this.venusStyle = { text: request.text, updatedAt: new Date().toISOString() };
    return { ...this.venusStyle };
  }

  async upsertModelEntry(request: { displayName: string; provider: string; modelId: string; entryId?: string }): Promise<ModelEntry> {
    const id = request.entryId || `model-${Date.now()}`;
    const existing = this.modelEntries.find((e) => e.entryId === id);
    if (existing) {
      Object.assign(existing, { displayName: request.displayName, provider: request.provider, modelId: request.modelId });
      return existing;
    }
    const entry: ModelEntry = {
      entryId: id, displayName: request.displayName, provider: request.provider,
      modelId: request.modelId, isDefault: this.modelEntries.length === 0,
      createdAt: new Date().toISOString(),
    };
    this.modelEntries.push(entry);
    return entry;
  }

  async setDefaultModel(request: { entryId: string }): Promise<ModelEntry> {
    const entry = this.modelEntries.find((e) => e.entryId === request.entryId);
    if (!entry) throw new Error("model entry not found");
    this.modelEntries = this.modelEntries.map((e) => ({ ...e, isDefault: e.entryId === request.entryId }));
    return { ...entry, isDefault: true };
  }

  async deleteModelEntry(request: { entryId: string }): Promise<{ ok: boolean }> {
    this.modelEntries = this.modelEntries.filter((e) => e.entryId !== request.entryId);
    return { ok: true };
  }

  private personaSummary(): PersonaSummary {
    const draftCore = this.personaDraft?.core ?? { name: "霄（Aelia）", address: "你", personality: "直接、简洁、重证据。先给结论。" };
    const draftExpression = this.personaDraft?.expression ?? { verbosity: "standard", tone: "", emoji: "never", proactivity: "reactive", avoidances: "" };
    return {
      draftCore,
      draftExpression,
      draftBaseVersionId: this.personaVersions[0]?.versionId ?? "",
      published: this.personaVersions[0] ?? null,
      versions: [...this.personaVersions],
      suggestions: [...this.personaSuggestions],
    };
  }

  async getPersona(): Promise<PersonaSummary> {
    return this.personaSummary();
  }

  async savePersonaDraft(request: { core: PersonaCore; expression: PersonaExpression }): Promise<PersonaSummary> {
    this.personaDraft = { core: { ...request.core }, expression: { ...request.expression } };
    return this.personaSummary();
  }

  async publishPersona(request?: { core?: PersonaCore; expression?: PersonaExpression }): Promise<PersonaSummary> {
    const draft = (request?.core && request?.expression)
      ? { core: request.core, expression: request.expression }
      : this.personaDraft ?? {
      core: { name: "霄（Aelia）", address: "你", personality: "直接、简洁、重证据。" },
      expression: { verbosity: "standard", tone: "", emoji: "never", proactivity: "reactive", avoidances: "" },
    };
    this.personaVersions = [{
      versionId: `persona-${Date.now()}`,
      core: draft.core, expression: draft.expression,
      source: "manual", suggestionId: "", note: "",
      publishedAt: new Date().toISOString(),
    }, ...this.personaVersions];
    return this.personaSummary();
  }

  async rollbackPersona(request: { versionId: string }): Promise<PersonaSummary> {
    const target = this.personaVersions.find((v) => v.versionId === request.versionId);
    if (!target) throw new Error("version not found");
    this.personaVersions = [{ ...target, versionId: `persona-${Date.now()}`, source: "rollback", note: `rollback to ${request.versionId}`, publishedAt: new Date().toISOString() }, ...this.personaVersions];
    return this.personaSummary();
  }

  async respondPersonaSuggestion(request: { suggestionId: string; accept: boolean }): Promise<PersonaSummary> {
    const patch = this.personaSuggestions.find((s) => s.suggestionId === request.suggestionId)?.expression ?? {};
    this.personaSuggestions = this.personaSuggestions.map((s) =>
      s.suggestionId === request.suggestionId ? { ...s, status: request.accept ? "ACCEPTED" : "REJECTED" } : s);
    if (request.accept) {
      const base = this.personaVersions[0]?.expression ?? { verbosity: "standard", tone: "", emoji: "never", proactivity: "reactive", avoidances: "" };
      const core = this.personaVersions[0]?.core ?? { name: "霄（Aelia）", address: "你", personality: "" };
      this.personaVersions = [{
        versionId: `persona-${Date.now()}`, core,
        expression: { ...base, ...patch }, source: "suggestion",
        suggestionId: request.suggestionId, note: "", publishedAt: new Date().toISOString(),
      }, ...this.personaVersions];
    }
    return this.personaSummary();
  }

  async trialPersona(request: { message: string; expression: PersonaExpression }): Promise<{ reply: string }> {
    const tag = request.expression.verbosity === "brief" ? "（简短）" : "";
    return { reply: `${tag}试聊回复：${request.message.slice(0, 40)}。这里不会写入会话或记忆。` };
  }

  async listHistory(request: ListHistoryRequest): Promise<HistoryEntry[]> {
    return this.listRuns({ sessionId: request.sessionId })
      .then((runs) => runs.slice(0, request.limit ?? 200).map((run) => ({
        runId: run.runId,
        taskId: "",
        requestText: run.requestText,
        answerText: "",
        status: run.status,
        updatedAt: run.updatedAt,
      })));
  }

  async startRun(request: StartRunRequest): Promise<RunHandle> {
    const requestId = request.requestId ?? `mock-start-${crypto.randomUUID()}`;
    if (!request.sessionId || !requestId.trim() || !request.requestText.trim()) {
      throw clientError("INVALID_REQUEST", "A session, request ID, and request text are required.", { requestId });
    }

    const digest = request.requestDigest ?? digestText(
      request.writing ? JSON.stringify([request.requestText, request.writing]) : request.requestText,
    );
    const requestKey = keyForRequest(this.identity.tenantId, requestId);
    const existing = this.requestIndex.get(requestKey);
    if (existing) {
      if (existing.digest !== digest) {
        throw clientError("IDEMPOTENCY_CONFLICT", "The request ID is already used for different request content.", { requestId });
      }
      const existingRun = this.snapshots.get(existing.runId);
      if (existingRun) return toHandle(clone(existingRun));
    }

    const workspaceRoot = request.originPlanet === "venus" ? this.sessionWorkspace(request.sessionId).path : "";
    if (request.writing) {
      if (request.originPlanet !== "venus") throw clientError("INVALID_REQUEST", "Revision requests must originate in Venus.");
      if (workspaceRoot !== request.writing.workspaceRoot) {
        throw clientError("WORKSPACE_CHANGED", "Revision base belongs to a different workspace.");
      }
      const baseText = this.wsFiles.get(request.writing.basePath);
      if (baseText === undefined || digestText(baseText) !== request.writing.baseDigest) {
        throw clientError("STALE_DOCUMENT", "Revision base changed on disk.");
      }
    }

    const run = createNewRun(request.requestText, this.nextRunSequence);
    this.nextRunSequence += 1;
    const snapshot = toServiceSnapshot(run, {
      tenantId: this.identity.tenantId,
      requestId,
      revision: 1,
    });
    snapshot.sessionId = request.sessionId;
    const spec = request.metadata?.project_plan as Record<string, unknown> | undefined;
    if (spec && typeof spec === "object" && !Array.isArray(spec)) {
      const detail = this.workItem(String(spec.task_id));
      snapshot.status = "completed";
      detail.item.scopeRequested = true;
      detail.plan = { runId: snapshot.runId, sessionId: request.sessionId, status: "completed",
        phase: "plan",
        text: request.requestText + "\n\n演示方案 · 修改项目并独立核验", prompt: request.requestText,
        paths: ["."], command: "npm test", questions: [], options: Object.fromEntries(
          Object.entries(spec).filter((entry): entry is [string, string | boolean] =>
            entry[0] !== "task_id" && (typeof entry[1] === "string" || typeof entry[1] === "boolean")),
        ) };
    }
    const research = request.metadata?.project_research as Record<string, unknown> | undefined;
    if (research) {
      const detail = this.workItem(String(research.task_id));
      snapshot.status = "completed";
      detail.delivery = { runId: snapshot.runId, sessionId: request.sessionId, status: "completed",
        prompt: request.requestText, summary: "演示调研摘要 · " + request.requestText,
        factsCount: 1, skillsCount: 0, gaps: [], costMicroCny: 0, nextStep: "",
        reportText: "演示调研报告 · " + request.requestText };

    }
    snapshot.taskId = request.taskId || `task-${snapshot.runId}`;
    snapshot.originPlanet = request.originPlanet ?? "";
    if (snapshot.originPlanet === "venus") {
      const projectText = (this.wsFiles.get("style.md") ?? "").trim();
      const personalText = this.venusStyle.text.trim();
      const basePath = request.writing?.basePath ?? "";
      snapshot.writing = {
        basePath,
        baseDigest: request.writing?.baseDigest ?? "",
        styleSource: projectText ? "project" : personalText ? "personal" : "",
        styleText: projectText || personalText,
        workspaceRoot,
        outputPath: basePath.replace(/(\.[^.]+)$/, `-rev-${run.runId}$1`),
      };
    }
    snapshot.updatedAt = "刚刚";
    snapshot.createdAt = new Date().toISOString();
    const serviceEvents = run.events.map((item, index) => toServiceEvent(item, snapshot, snapshot.revision, index + 1));

    this.snapshots.set(snapshot.runId, snapshot);
    this.artifacts.set(snapshot.runId, run.artifacts.map((item) => toServiceArtifact(item, snapshot)));
    for (const item of run.artifacts) {
      this.artifactText.set(item.artifactId, artifactTextFor(item.path, item.status === "verified"));
    }
    this.events.set(snapshot.runId, serviceEvents);
    this.oldestRetainedSequence.set(snapshot.runId, 1);
    this.requestIndex.set(requestKey, { digest, runId: snapshot.runId });
    return toHandle(clone(snapshot));
  }

  async getRun(request: GetRunRequest): Promise<RunSnapshot> {
    return clone(this.getScopedRun(request));
  }

  async cancelRun(request: CancelRunRequest): Promise<RunSnapshot> {
    const requestId = request.requestId ?? `mock-cancel-${crypto.randomUUID()}`;
    if (!requestId.trim() || !request.requestedBy.trim()) {
      throw clientError("INVALID_REQUEST", "A cancellation request ID and requester are required.", {
        requestId,
        runId: request.runId,
      });
    }

    const snapshot = this.getScopedRun(request);
    const cancelKey = keyForCancel(this.identity.tenantId, request.runId, requestId);
    const digest = cancelDigest(request);
    const previous = this.cancelIndex.get(cancelKey);
    if (previous) {
      if (previous.digest !== digest) {
        throw clientError("IDEMPOTENCY_CONFLICT", "The cancellation request ID is already used for different cancellation content.", {
          requestId: request.requestId,
          runId: request.runId,
        });
      }
      return clone(this.snapshots.get(previous.runId) ?? snapshot);
    }

    if (snapshot.status === "cancelling") {
      throw clientError("RUN_ALREADY_CANCELLING", "Cancellation is already converging for this Run.", {
        requestId: request.requestId,
        runId: request.runId,
      });
    }
    if (snapshot.status === "cancelled") {
      throw clientError("ALREADY_CANCELLED", "This Run is already cancelled.", { runId: request.runId });
    }
    if (snapshot.status === "completed") {
      throw clientError("ALREADY_COMPLETED", "This Run is already completed.", { runId: request.runId });
    }
    if (snapshot.status !== "active") {
      throw clientError("RUN_NOT_CANCELLABLE", "This Run is not currently cancellable.", { runId: request.runId });
    }

    const cancelling = withCancellationStatus(snapshot, "cancelling");
    this.snapshots.set(snapshot.runId, cancelling);
    this.cancelIndex.set(cancelKey, { digest, runId: snapshot.runId });
    this.appendEvent(
      cancelling,
      "run_cancelling",
      "Cancellation requested",
      "Durable cancellation accepted; waiting for a safe boundary.",
      "warning",
    );

    globalThis.setTimeout(() => {
      const current = this.snapshots.get(snapshot.runId);
      if (!current || current.status !== "cancelling") return;
      const cancelled = withCancellationStatus(current, "cancelled");
      this.snapshots.set(snapshot.runId, cancelled);
      this.appendEvent(
        cancelled,
        "run_cancelled",
        "Run cancelled",
        "Cancellation converged at a safe boundary. Verified artifacts are preserved.",
        "warning",
      );
    }, 120);

    return clone(cancelling);
  }

  async pauseRun(): Promise<RunSnapshot> {
    return {} as RunSnapshot;
  }

  async resumeRun(request: ResumeRunRequest): Promise<RunHandle> {
    const snapshot = this.getScopedRun(request);
    const resumeKey = keyForResume(this.identity.tenantId, request.runId, request.resumeRequestId);
    const previous = this.resumeIndex.get(resumeKey);
    if (previous) {
      if (previous.checkpointId !== request.checkpointId || previous.action !== request.action) {
        throw clientError("IDEMPOTENCY_CONFLICT", "The resume request ID is already used for a different resume action.", {
          requestId: request.resumeRequestId,
          runId: request.runId,
        });
      }
      return toHandle(clone(this.snapshots.get(previous.runId) ?? snapshot));
    }

    if (snapshot.status === "completed") {
      throw clientError("ALREADY_COMPLETED", "This Run is already completed.", { runId: request.runId });
    }
    if (snapshot.status === "active") {
      throw clientError("RUN_ALREADY_ACTIVE", "This Run is already active.", { runId: request.runId });
    }
    if (snapshot.status !== "blocked" || snapshot.resumeSummary?.outcome !== "ready") {
      throw clientError("RESUME_NOT_ALLOWED", "This Run has no recoverable checkpoint.", { runId: request.runId });
    }

    const nextRevision = snapshot.revision + 1;
    const resumedSnapshot: RunSnapshot = {
      ...snapshot,
      status: "completed",
      revision: nextRevision,
      updatedAt: "刚刚",
      completedWorkflows: snapshot.workflows.map((workflow) => workflow.workflowId),
      pendingWorkflows: [],
      workflows: snapshot.workflows.map((workflow) => ({
        ...workflow,
        status: "completed",
        progress: 100,
        stages: workflow.stages.map((stage) => ({
          ...stage,
          status: stage.stageId === "verification" ? "verified" : "completed",
          duration: stage.stageId === "verification" ? "00:35" : stage.duration,
          tasks: stage.tasks.map((task) => ({ ...task, status: "completed" })),
        })),
      })),
      resumeSummary: {
        ...snapshot.resumeSummary,
        action: request.action,
        outcome: "completed",
        resumedAt: "刚刚",
      },
      verifierSummary: {
        status: "verified",
        checks: "3 / 3 checks",
        stdout: "49",
        detail: "exit_code、stdout 与 artifact integrity 均已通过。",
      },
      conversation: [
        ...snapshot.conversation,
        {
          messageId: `${snapshot.runId}.resume`,
          role: "assistant",
          content: `已从 ${request.checkpointId} 恢复执行。跳过已完成的 Analysis，重新进入 Implementation 并完成 Verification。`,
          at: "刚刚",
        },
      ],
    };

    this.snapshots.set(snapshot.runId, resumedSnapshot);
    this.artifacts.set(
      snapshot.runId,
      (this.artifacts.get(snapshot.runId) ?? []).map((artifact) => ({
        ...artifact,
        verified: true,
        createdRevision: nextRevision,
        createdAt: "刚刚",
      })),
    );
    for (const artifact of this.artifacts.get(snapshot.runId) ?? []) {
      const text = this.artifactText.get(artifact.artifactId) ?? "";
      this.artifactText.set(
        artifact.artifactId,
        artifact.displayName === "output/verification.json"
          ? text.replace('"awaiting_resume"', '"verified"').replace('"checks": []', '"checks": ["exit_code", "stdout", "artifact"]')
          : artifact.displayName === "logs/stdout.txt"
            ? "49\n"
            : text,
      );
    }

    const runEvents = this.events.get(snapshot.runId) ?? [];
    const nextSequence = (runEvents[runEvents.length - 1]?.sequenceNumber ?? 0) + 1;
    this.events.set(snapshot.runId, [
      ...runEvents,
      event(
        resumedSnapshot,
        nextSequence,
        `${snapshot.runId}.resumed`,
        "resume.selected",
        "Resume exact accepted",
        `${request.checkpointId} · resumed without replaying Analysis.`,
        "info",
      ),
      event(
        resumedSnapshot,
        nextSequence + 1,
        `${snapshot.runId}.verified`,
        "run.verified",
        "Run verified",
        "exit_code 0 · stdout matched expected value 49.",
        "success",
      ),
    ]);
    this.resumeIndex.set(resumeKey, {
      checkpointId: request.checkpointId,
      action: request.action,
      runId: request.runId,
    });
    return toHandle(clone(resumedSnapshot));
  }

  private appendEvent(
    snapshot: RunSnapshot,
    eventType: string,
    title: string,
    description: string,
    tone: "info" | "success" | "warning" | "error" | "neutral",
  ): void {
    const runEvents = this.events.get(snapshot.runId) ?? [];
    const nextSequence = (runEvents[runEvents.length - 1]?.sequenceNumber ?? 0) + 1;
    this.events.set(snapshot.runId, [
      ...runEvents,
      event(snapshot, nextSequence, `${snapshot.runId}.${eventType}.${nextSequence}`, eventType, title, description, tone),
    ]);
  }

  async listArtifacts(request: ListArtifactsRequest): Promise<ArtifactSummary[]> {
    this.getScopedRun(request);
    return clone(this.artifacts.get(request.runId) ?? []);
  }

  async readArtifact(request: ReadArtifactRequest): Promise<ArtifactContent> {
    this.getScopedRun(request);
    const artifact = (this.artifacts.get(request.runId) ?? []).find((a) => a.artifactId === request.artifactId);
    if (!artifact) {
      throw clientError("INVALID_REQUEST", `Artifact not found: ${request.artifactId}`, { runId: request.runId });
    }
    return {
      artifactId: artifact.artifactId,
      reference: artifact.reference,
      text: this.artifactText.get(artifact.artifactId) ?? "",
      stale: false,
      result: "ok",
    };
  }

  async readArtifactPreview(request: ReadArtifactRequest): Promise<ArtifactPreview> {
    this.getScopedRun(request);
    const artifact = (this.artifacts.get(request.runId) ?? []).find((a) => a.artifactId === request.artifactId);
    if (!artifact) {
      throw clientError("INVALID_REQUEST", `Artifact not found: ${request.artifactId}`, { runId: request.runId });
    }
    return {
      artifactId: artifact.artifactId,
      mime: "",
      dataB64: "",
      size: 0,
      stale: false,
      result: "unsupported",
    };
  }

  async subscribeEvents(request: EventStreamRequest): Promise<RunEvent[]> {
    // Simulate the long-poll hold — real sidecar blocks ~8s; the mock paces
    // the loop so chained subscriptions don't hot-spin.
    await new Promise((resolve) => setTimeout(resolve, 250));
    return this.readEvents(request);
  }

  async readEvents(request: EventStreamRequest): Promise<RunEvent[]> {
    this.getScopedRun(request);
    if (!Number.isInteger(request.afterSequence) || request.afterSequence < -1) {
      throw clientError("CURSOR_INVALID", "afterSequence must be an integer greater than or equal to -1.", {
        runId: request.runId,
      });
    }

    const oldest = this.oldestRetainedSequence.get(request.runId) ?? 1;
    // -1 is the explicit initial-load sentinel used by the desktop client.
    // It must remain valid even when the retained window starts at sequence 1.
    if (request.afterSequence !== -1 && request.afterSequence < oldest - 1) {
      throw clientError("EVENT_CURSOR_EXPIRED", "The event cursor is older than the retained event window.", {
        runId: request.runId,
      });
    }

    const events = (this.events.get(request.runId) ?? [])
      .filter((item) => item.sequenceNumber > request.afterSequence)
      .sort((left, right) => left.sequenceNumber - right.sequenceNumber);
    return clone(typeof request.limit === "number" ? events.slice(0, Math.max(0, request.limit)) : events);
  }

  /** Test/demo hook for exercising EVENT_CURSOR_EXPIRED without a real store. */
  setOldestRetainedSequence(runId: string, sequenceNumber: number): void {
    this.oldestRetainedSequence.set(runId, Math.max(1, Math.floor(sequenceNumber)));
  }

  private addSeedRun(run: RunView, index: number): void {
    const snapshot = toServiceSnapshot(run, {
      tenantId: LOCAL_TENANT_ID,
      requestId: `seed-${run.runId}`,
      revision: index + 1,
    });
    const serviceEvents = run.events.map((item, eventIndex) => toServiceEvent(item, snapshot, snapshot.revision, eventIndex + 1));
    const serviceArtifacts = run.artifacts.map((item) => toServiceArtifact(item, snapshot));
    for (const item of run.artifacts) {
      this.artifactText.set(item.artifactId, artifactTextFor(item.path, item.status === "verified"));
    }
    this.snapshots.set(run.runId, snapshot);
    this.events.set(run.runId, serviceEvents);
    this.artifacts.set(run.runId, serviceArtifacts);
    this.oldestRetainedSequence.set(run.runId, 1);
    this.requestIndex.set(keyForRequest(snapshot.tenantId, snapshot.requestId), {
      digest: digestText(snapshot.requestText),
      runId: run.runId,
    });
  }

  private getScopedRun(request: { sessionId: string; runId: string }): RunSnapshot {
    const snapshot = this.snapshots.get(request.runId);
    if (!snapshot || snapshot.tenantId !== this.identity.tenantId || snapshot.sessionId !== request.sessionId) {
      // Keep scope mismatches indistinguishable from missing Runs.
      throw clientError("RUN_NOT_FOUND", "Run not found.");
    }
    return snapshot;
  }
}

function withCancellationStatus(
  snapshot: RunSnapshot,
  status: "cancelling" | "cancelled",
): RunSnapshot {
  return {
    ...snapshot,
    status,
    revision: snapshot.revision + 1,
    updatedAt: "刚刚",
    workflows: snapshot.workflows.map((workflow) => ({
      ...workflow,
      status: workflow.status === "active" ? status : workflow.status,
      stages: workflow.stages.map((stage) => ({
        ...stage,
        status: stage.status === "running" ? "interrupted" : stage.status,
        tasks: stage.tasks.map((task) => ({
          ...task,
          status: task.status === "running" ? "interrupted" : task.status,
        })),
      })),
    })),
  };
}
