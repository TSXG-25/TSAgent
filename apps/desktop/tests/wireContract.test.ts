import { test } from "vitest";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { LocalAgentServiceClient } from "../src/service/localAgentServiceClient";
import { toRunView } from "../src/service/viewMapper";

/** A16: Python wire DTOs are the source of truth — this fixture is
 *  asserted on BOTH sides.  A deliberate field/enum change on either
 *  side must fail a test. */
const fixture = JSON.parse(
  readFileSync("../../tests/fixtures/wire_contract.json", "utf8"),
) as {
  methods: Record<string, {
    request: Record<string, unknown>;
    request_fields: string[];
    response_fields: string[];
    ts_result_fields: string[];
    // Real dispatcher-serialized output, populated for covered methods.
    response?: any;
  }>;
};

const snake = (camel: string) =>
  camel.replace(/[A-Z]/g, (c) => `_${c.toLowerCase()}`);

class SpyTransport {
  calls: Array<{ method: string; params: unknown }> = [];
  responses: Record<string, unknown> = {};
  async request(method: string, params: unknown) {
    this.calls.push({ method, params });
    const r = this.responses[method];
    return typeof r === "function" ? (r as () => unknown)() : r;
  }
  async close() {}
}

function client(transport: SpyTransport) {
  return new LocalAgentServiceClient(transport as never, {
    identity: { tenantId: "t", userId: "u", sessionId: "s" },
  });
}

test("Omni scopes work item requests to their owner and selects a verification by its Run", async () => {
  const transport = new SpyTransport();
  const service = client(transport);
  const item = { task_id: "item", session_id: "private", original_text: "idea", goal: "goal", next_step: "",
    adopted_verification_run_id: "v2", created_at: "a", updated_at: "b", baseline_commit: "base",
    repository_root: "/repo", workspace_id: "project", allowed_paths: ["src"], verification_command: "make test" };
  const questions = [{ question: "Layout?", options: ["One", "Two"], default: "One" }];
  transport.responses.get_work_item = {
    plan_run_id: "plan", plan_status: "COMPLETED", plan_text: "goal", local_asset_manifest: "local only", plan_questions: questions,
    item, runs: [{ run_id: "v3", session_id: "attempt", status: "FAILED_TERMINAL", updated_at: "c" }],
    verifications: [{ run_id: "v2", base_commit: "base", candidate_commit: "passed-sha", command: "make test", exit_code: 0, checked_at: "b" }],
  };
  transport.responses.adopt_work_item_version = item;
  transport.responses.review_work_item_result = item;
  const scope = { taskId: "item", requestId: "request" };
  const detail = await service.getWorkItem(scope);
  assert.deepEqual(detail.plan?.questions, questions);
  assert.equal(detail.plan?.localAssetManifest, "local only");
  assert.equal(detail.plan?.text, "goal");
  transport.responses.confirm_work_item = item;
  await service.confirmWorkItem({ ...scope, workspaceId: "project", goal: "goal", planRunId: "plan",
    allowedPaths: ["src"], verificationCommand: "make test", clarifications: "- Layout? Two" });
  assert.equal(detail.item.workspaceId, "project");
  assert.equal(detail.runs[0].status, "failed");
  assert.equal(detail.runs[0].sessionId, "attempt");
  assert.equal(detail.verifications[0].candidateCommit, "passed-sha");
  await service.reviewWorkItemResult({ ...scope, runId: "v3" });
  await service.adoptWorkItemVersion({ ...scope, verificationRunId: "v2", applyToWorkspace: true });
  transport.responses.revert_work_item_version = item;
  await service.revertWorkItemVersion({ ...scope, runId: "v2" });
  transport.responses.preview_work_item_version = { path: "/preview", commit: "passed-sha" };
  transport.responses.create_directory = { path: "/home/project" };
  assert.equal((await service.previewWorkItemVersion({ ...scope, runId: "v2" })).commit, "passed-sha");
  assert.equal((await service.createDirectory("/home", "project")).path, "/home/project");
  const common = { tenant_id: "t", user_id: "u", request_id: "request", task_id: "item" };
  assert.deepEqual(transport.calls, [
    { method: "get_work_item", params: common },
    { method: "confirm_work_item", params: { ...common, workspace_id: "project", goal: "goal", plan_run_id: "plan",
      allowed_paths: ["src"], verification_command: "make test", aelia_managed: false, clarifications: "- Layout? Two" } },
    { method: "review_work_item_result", params: { ...common, run_id: "v3" } },
    { method: "adopt_work_item_version", params: { ...common, verification_run_id: "v2", apply_to_workspace: true } },
    { method: "revert_work_item_version", params: { ...common, run_id: "v2" } },
    { method: "preview_work_item_version", params: { ...common, run_id: "v2" } },
    { method: "create_directory", params: { parent: "/home", name: "project" } },
  ]);
});

test("Codex settings preserve an explicit false and corrected checks target the original attempt", async () => {
  const transport = new SpyTransport();
  const service = client(transport);
  transport.responses.get_settings = { provider_mode: "llama_cpp", codex_external_access: true };
  transport.responses.update_settings = { provider_mode: "llama_cpp", codex_external_access: false };
  transport.responses.start_work_item = {
    tenant_id: "t", session_id: "s", run_id: "check", task_id: "task",
    status: "CREATED", request_id: "retry", revision: 1, created_at: "x",
  };
  assert.equal((await service.getSettings({ sessionId: "s" })).codexExternalAccess, true);
  assert.equal((await service.updateSettings({ requestId: "save", codexExternalAccess: false })).codexExternalAccess, false);
  await service.startWorkItem({ taskId: "task", requestId: "retry", approvedModel: "codex",
    resumeRunId: "failed", verificationCommand: "node --test test" });
  assert.deepEqual(transport.calls.slice(1), [
    { method: "update_settings", params: { tenant_id: "t", user_id: "u", session_id: "s", request_id: "save", codex_external_access: false } },
    { method: "start_work_item", params: { tenant_id: "t", user_id: "u", task_id: "task", request_id: "retry",
      approved_model: "codex", feedback_run_id: "", resume_run_id: "failed", verification_command: "node --test test" } },
  ]);
});

test("start_run params match the wire fixture", async () => {
  const t = new SpyTransport();
  t.responses.start_run = {
    tenant_id: "t", session_id: "s", run_id: "run-1", task_id: "task-1",
    status: "CREATED", request_id: "r1", created_at: "x", updated_at: "x",
    revision: 1,
  };
  const c = client(t);
  const result = await c.startRun({
    sessionId: "s", requestId: "r1", requestText: "x",
    taskId: "task-1", workspaceRoot: "/w", originPlanet: "neptune",
    animation: { styleId: "A1", durationSeconds: 12, width: 1920, height: 1080 },
    contextRefs: ["file:a"],
    metadata: { agent_profile: { model_ref: "m" }, delegation_depth: 1 },
  });
  assert.equal(t.calls.length, 1);
  const params = t.calls[0].params as Record<string, unknown>;
  const expected = fixture.methods.start_run.request;
  assert.deepEqual(Object.keys(params).sort(), Object.keys(expected).sort());
  assert.deepEqual(params.animation, expected.animation);
  assert.equal(result.runId, "run-1");
  assert.equal(result.status, "pending"); // TS maps wire status to its own enum
});

test("get_run params match the wire fixture", async () => {
  const t = new SpyTransport();
  t.responses.get_run = {
    tenant_id: "t", session_id: "s", run_id: "run-1", task_id: "task-1",
    status: "RUNNING", request_id: "r2", request_text: "x",
    revision: 1, created_at: "x", updated_at: "x",
    active_workflow_id: "", completed_workflow_ids: [],
    pending_workflow_ids: [], artifacts: [], verifier_summary: null,
    output: null, failure_summary: null, resume_summary: null,
    animation: {
      style_id: "A1", duration_seconds: 12, width: 1920, height: 1080,
      style_name: "字雨", source_path: "animations/r/animation.html",
      video_path: "animations/r/animation.mp4", workspace_root: "/w",
      source_artifact_id: "source", video_artifact_id: "movie",
    },
  };
  const c = client(t);
  const result = await c.getRun({ sessionId: "s", runId: "run-1" });
  const params = t.calls[0].params as Record<string, unknown>;
  const expected = fixture.methods.get_run.request;
  assert.deepEqual(Object.keys(params).sort(), Object.keys(expected).sort());
  assert.equal(result.runId, "run-1");
  assert.equal(result.status, "active"); // TS maps wire status to its own enum
  assert.deepEqual(result.animation, {
    styleId: "A1", durationSeconds: 12, width: 1920, height: 1080,
    styleName: "字雨", sourcePath: "animations/r/animation.html",
    videoPath: "animations/r/animation.mp4", workspaceRoot: "/w",
    sourceArtifactId: "source", videoArtifactId: "movie",
  });
});

test("Venus revision carries the base and the committed workspace path through the wire", async () => {
  const transport = new SpyTransport();
  const scope = { tenant_id: "t", session_id: "s", run_id: "run-v", task_id: "task-v" };
  const base = { base_path: "notes/draft.md", base_digest: "base-sha", workspace_root: "/project" };
  const outputPath = "notes/draft-rev-1.md";
  const reference = "artifact://t/run-v/art-v";
  transport.responses.start_run = { ...scope, status: "CREATED", request_id: "req", revision: 1, created_at: "x" };
  transport.responses.get_run = {
    ...scope, status: "COMPLETED", origin_planet: "venus",
    request_id: "req", request_text: "x", revision: 2, created_at: "x", updated_at: "x",
    completed_workflow_ids: [], pending_workflow_ids: [],
    writing: { ...base, style_source: "project", style_text: "style", output_path: outputPath },
  };
  transport.responses.list_artifacts = [{
    artifact_id: "art-v", artifact_type: "file", run_id: scope.run_id,
    display_name: "draft-rev-1.md", reference, workspace_path: outputPath,
    digest: "saved-sha", exists: true, verified: true, created_revision: 2, created_at: "x",
  }];
  const service = client(transport);
  await service.startRun({
    sessionId: "s", requestText: "x", originPlanet: "venus",
    writing: { basePath: base.base_path, baseDigest: base.base_digest, workspaceRoot: base.workspace_root },
  });
  assert.deepEqual((transport.calls[0].params as Record<string, unknown>).writing, base);

  const locator = { sessionId: "s", runId: scope.run_id };
  const snapshot = await service.getRun(locator);
  const artifacts = await service.listArtifacts(locator);
  const view = toRunView(snapshot, artifacts, []);
  assert.equal(view.writing?.outputPath, outputPath);
  assert.equal(view.writing?.workspaceRoot, base.workspace_root);
  assert.equal(view.artifacts[0].workspacePath, outputPath);
  assert.equal(view.artifacts[0].reference, reference);
});

test("list_approvals params match the wire fixture", async () => {
  const t = new SpyTransport();
  t.responses.list_approvals = [{
    approval_id: "ap-1", run_id: "run-1", action: "x", scope: "",
    params: {}, risk_level: "low", status: "PENDING",
    decided_at: "", decided_by: "", created_at: "x",
  }];
  const c = client(t);
  const result = await c.listApprovals({ tenantId: "t", sessionId: "s", runId: "" } as never);
  const params = t.calls[0].params as Record<string, unknown>;
  const expected = fixture.methods.list_approvals.request;
  assert.deepEqual(Object.keys(params).sort(), Object.keys(expected).sort());
  assert.equal(result[0].approvalId, "ap-1");
  assert.equal(result[0].status, "PENDING");
});

test("decide_approval params and values match the wire fixture", async () => {
  const t = new SpyTransport();
  // The fixture's response is the real dispatcher-serialized output —
  // the Python test asserts the produced values, so a Python-side
  // semantic change (approve→deny) is caught upstream.
  t.responses.decide_approval = fixture.methods.decide_approval.response;
  const c = client(t);
  const result = await c.decideApproval({
    tenantId: "t", sessionId: "s", runId: "run-1",
    approvalId: "ap-1", decision: "approve", requestId: "r4", response: {},
  } as never);
  const params = t.calls[0].params as Record<string, unknown>;
  const expected = fixture.methods.decide_approval.request;
  assert.deepEqual(Object.keys(params).sort(), Object.keys(expected).sort());
  const produced = fixture.methods.decide_approval.response;
  assert.equal(result.approvalId, produced.approval_id);
  assert.deepEqual(result.response, produced.response);
  assert.equal(result.status, produced.status); // "APPROVED" verbatim
});

test("delegate_run params and mapped fields match the fixture", async () => {
  const t = new SpyTransport();
  t.responses.delegate_run = {
    task_id: "task-1", handoff_id: "h-1", session_id: "s",
    target_planet: "mars", workspace_root: "/w",
    agent_profile: { model_ref: "m" }, request_text: "[Agent: p] x",
  };
  const c = client(t);
  const result = await c.delegateRun({
    sessionId: "s", requestId: "r5",
    parentRunId: "run-1", requestText: "x",
    targetPlanet: "mars", profileId: "p1", contextRefs: [],
  });
  const params = t.calls[0].params as Record<string, unknown>;
  const expected = fixture.methods.delegate_run.request;
  assert.deepEqual(Object.keys(params).sort(), Object.keys(expected).sort());
  const mapped = result as unknown as Record<string, unknown>;
  for (const field of fixture.methods.delegate_run.ts_result_fields) {
    assert.ok(field in mapped, `mapped field missing: ${field}`);
  }
  assert.equal(result.agentProfile?.model_ref, "m");
});

test("run_graph steps carry node status per the fixture", async () => {
  const t = new SpyTransport();
  // Same serialized output the Python dispatch test produces.
  t.responses.run_graph = fixture.methods.run_graph.response;
  const c = client(t);
  const steps = await c.runGraph({
    sessionId: "s", requestId: "r6",
    graphId: "g-1", parentRunId: "run-1",
  });
  const params = t.calls[0].params as Record<string, unknown>;
  const expected = fixture.methods.run_graph.request;
  assert.deepEqual(Object.keys(params).sort(), Object.keys(expected).sort());
  const produced = fixture.methods.run_graph.response[0];
  assert.equal(steps[0].nodeId, produced.node_id);
  assert.equal(steps[0].status, produced.status); // "PENDING" verbatim
});

test("ts_result_fields derive from wire response_fields", () => {
  // Every TS-mapped field must have a wire counterpart — a field the
  // client surfaces that the wire never sends is drift.
  for (const [method, entry] of Object.entries(fixture.methods)) {
    for (const camel of entry.ts_result_fields) {
      assert.ok(
        entry.response_fields.includes(snake(camel)),
        `${method}: ts_result_fields.${camel} has no wire counterpart`,
      );
    }
  }
});
