// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { HashRouter, MemoryRouter } from "react-router-dom";
import { afterEach, expect, test, vi } from "vitest";
import WorkItemResult from "../../src/workspaces/sun/WorkItemResult";
import SunWorkspace from "../../src/workspaces/sun/SunWorkspace";
import GlobalSettings from "../../src/app/GlobalSettings";
import { MarkdownText } from "../../src/app/ui";
import { t } from "../../src/app/i18n";
import type { RunCtx } from "../../src/app/runCtx";
import { workItemLink } from "../../src/app/artifactLinks";
import { MockAgentServiceClient } from "../../src/service/mockAgentService";
import { rpcErrorToClientError } from "../../src/service/localTransport";
import type { WorkItemDetail } from "../../src/types/service";

afterEach(cleanup);
const button = (name: string) => screen.getByRole("button", { name });
const pending = (title: string) => [...document.querySelectorAll<HTMLElement>(".omni-pending-item")].find((el) => el.querySelector("strong")?.textContent === title);
async function setup() {
  const service = new MockAgentServiceClient([]);
  await service.upsertWorkspace({ sessionId: "omni", workspaceId: "repo-a", path: "/projects/a", displayName: "Project A" });
  const ctx = {
    service, sessionId: "omni", runs: [], reportError: vi.fn(), openRun: vi.fn(), selectSession: vi.fn(),
    controller: { loadTenantCatalog: vi.fn(), refreshRun: vi.fn() },
  } as unknown as RunCtx;
  const mount = (entry = "/w/sun") => render(<MemoryRouter initialEntries={[entry]}><SunWorkspace ctx={ctx} /></MemoryRouter>);
  return { service, ctx, mount };
}

test("Omni captures the original idea, confirms a registered repo, dispatches and adopts the exact attempt", async () => {
  const { service, ctx, mount } = await setup();
  const first = await service.createWorkItem({ originalText: "Another idea" });
  const confirm = vi.spyOn(service, "confirmWorkItem");
  const dispatch = vi.spyOn(service, "startWorkItem");
  const revert = vi.spyOn(service, "revertWorkItemVersion");
  const adopt = vi.spyOn(service, "adoptWorkItemVersion");
  const mounted = mount();
  await screen.findByRole("link", { name: /Another idea/ });
  fireEvent.change(screen.getByLabelText(t("wi.idea")), { target: { value: "  Repair search  " } });
  fireEvent.click(screen.getByLabelText(t("wi.planOpt")));
  expect(button(t("wi.prepare")).hasAttribute("disabled")).toBe(true);
  await screen.findByRole("option", { name: /Project A/ });
  fireEvent.change(screen.getByLabelText(t("wi.repo")), { target: { value: "repo-a" } });
  fireEvent.click(button(t("wi.prepare")));
  await screen.findByText(t("wi.reviewPlan"));
  await screen.findByText(t("wi.codex-default") + " · max");
  expect(screen.getByText(t("wi.external")).closest("details")).toBeNull();
  expect(pending("Another idea")).toBeUndefined();
  expect(dispatch).not.toHaveBeenCalled();
  const scope = screen.getByText(t("wi.scopeSettings"));
  expect(scope.closest("details")?.open).toBe(false);
  fireEvent.click(scope);
  fireEvent.click(screen.getByLabelText(t("wi.manage")));
  fireEvent.change(screen.getByLabelText(t("wi.paths")), { target: { value: "src/index.py\ntests/test_index.py" } });
  fireEvent.change(screen.getByLabelText(t("wi.command")), { target: { value: "pytest -q" } });
  fireEvent.click(button(t("wi.confirmWork")));
  await screen.findByText(t("wi.passed"));
  const [item] = (await service.listWorkItems()).filter((i) => i.taskId !== first.taskId);
  expect(confirm).toHaveBeenCalledWith(expect.objectContaining({ clarifications: "" }));
  expect(item!.allowedPaths).toEqual(["src/index.py", "tests/test_index.py"]);
  expect(dispatch).toHaveBeenCalledWith({ approvedModel: "codex", taskId: item!.taskId, requestId: expect.any(String) });
  const { runs } = await service.getWorkItem(item!);
  const runId = runs[0]!.runId;
  fireEvent.click(await screen.findByRole("button", { name: t("wi.open-mars") }));
  expect(ctx.openRun).toHaveBeenCalledWith(runId, item!.sessionId, { planet: "mars" });
  // Auto-applied on completion: already applied to folder with Revert button instead of manual Adopt
  await screen.findByText(t("wi.adopted-base"));
  expect(screen.queryByRole("button", { name: t("wi.adopt") })).toBeNull();
  fireEvent.click(button(t("wi.revert")));
  await waitFor(() => expect(revert).toHaveBeenCalledWith({ taskId: item!.taskId, runId }));
  fireEvent.click(await screen.findByRole("button", { name: t("wi.adopt") }));
  await screen.findByText(t("wi.adopted-base"));
  expect(adopt).toHaveBeenCalledWith({ taskId: item!.taskId, verificationRunId: runId, applyToWorkspace: true });
  fireEvent.click(button(t("wi.edit")));
  fireEvent.change(screen.getByLabelText(t("wi.next")), { target: { value: "Review indexing" } });
  fireEvent.click(button(t("wi.save")));
  await screen.findByText("Review indexing");
  mounted.unmount();
  mount(workItemLink(item!.taskId));
  await screen.findByText(t("wi.adopted-base"));
  fireEvent.click(await screen.findByRole("button", { name: t("wi.replan") }));
  fireEvent.change(screen.getByLabelText(t("wi.goal")), { target: { value: "Index titles too" } });
  fireEvent.click(button(t("wi.prepare")));
  await screen.findByText(t("wi.reviewPlan"));
  fireEvent.click(button(t("wi.confirmWork")));
  await waitFor(async () => expect((await service.getWorkItem(item!)).runs).toHaveLength(2));
  const receipts = (await service.getWorkItem(item!)).verifications;
  expect(receipts[0]!.baseCommit).toBe(receipts[1]!.candidateCommit);
  expect((await service.getWorkItem(first)).runs).toEqual([]);
});

test("Work displays the provider's actual quota gate on dispatch", async () => {
  const { service, mount } = await setup();
  const item = await service.createWorkItem({ originalText: "Fix result" });
  await service.confirmWorkItem({
    taskId: item.taskId, goal: "Fix", workspaceId: "repo-a", allowedPaths: ["src"],
    verificationCommand: "pytest", aeliaManaged: true,
  });
  const message = "Codex 剩余额度不足（窗口 primary 剩余 29.0%，保留阈值 50%），已暂停新派工";
  vi.spyOn(service, "startWorkItem").mockRejectedValue(
    rpcErrorToClientError({ code: "PROVIDER_UNAVAILABLE", message, retryable: false }),
  );
  mount(workItemLink(item.taskId));
  fireEvent.click(await screen.findByRole("button", { name: t("wi.delegate") }));
  expect((await screen.findByRole("alert")).textContent).toBe(message);
});

test("a failed latest check cannot be adopted and viewing a previous commit loads that Run's evidence", async () => {
  const { service, mount } = await setup();
  const item = await service.createWorkItem({ originalText: "Fix result" });
  await service.confirmWorkItem({ taskId: item.taskId, goal: "Fix", workspaceId: "repo-a", allowedPaths: ["src"], verificationCommand: "pytest" });
  const old = await service.startWorkItem({taskId: item.taskId, approvedModel: "codex"});
  await service.adoptWorkItemVersion({ taskId: item.taskId, verificationRunId: old.runId });
  const latest = await service.startWorkItem({taskId: item.taskId, approvedModel: "codex"});
  await service.revertWorkItemVersion({ taskId: item.taskId, runId: latest.runId });
  const history = await service.getWorkItem(item);
  history.runs[0]!.status = "failed";
  history.verifications[0]!.exitCode = 1;
  history.runs[0]!.progress = { canRework: true, stage: "failed", calls: 1, plan: "", parent: "",
    commit: "", files: [], error: "", detail: "", retryAt: "" };
  vi.spyOn(service, "getWorkItem").mockResolvedValue(history);
  const actual = service.getRun.bind(service);
  vi.spyOn(service, "getRun").mockImplementation(async (request) => ({
    ...await actual(request), status: request.runId === latest.runId ? "failed" : "completed",
  }));
  vi.spyOn(service, "readEvents").mockImplementation(async (request) => {
    if (request.afterSequence > 0 || request.runId !== latest.runId) return [];
    return [{
      runId: latest.runId, tenantId: "t", sessionId: item.sessionId, eventId: "checked", sequenceNumber: 1,
      eventType: "run_failed", runRevision: 2, timestamp: "today",
      payload: { continuation: { workspace_changes: { agent_files: ["tests/test_index.py"], modified: ["tests/test_index.py"],
        verification_files: ["tests/test_index.py"], diff: { "tests/test_index.py": "+ edited assertion" } },
        observations: [{ tool: "shell", input: { cmd: "pytest" }, result: { ok: false, content: "one failure" } }] } },
    }];
  });
  mount();
  await waitFor(() => expect(pending("Fix result")).toBeTruthy());
  fireEvent.click(within(pending("Fix result")!).getByRole("link"));
  await screen.findByText(t("wi.failed"));
  fireEvent.click(button(t("wi.rework")));
  expect(screen.getByText(t("wi.rework") + " · " + latest.runId)).toBeTruthy();
  fireEvent.click(button(t("common.cancel")));
  expect(screen.queryByRole("button", { name: t("wi.adopt") })).toBeNull();
  await screen.findByText(t("wsthread.verification-file"));
  expect(screen.getByText("+ edited assertion")).toBeTruthy();
  expect(screen.getByText("one failure")).toBeTruthy();
  expect(pending("Fix result")).toBeUndefined();
  fireEvent.click(document.querySelector<HTMLAnchorElement>(".wi-version a")!);
  await screen.findByText(t("wi.passed"));
  expect(screen.queryByText("one failure")).toBeNull();
  expect((await service.getWorkItem(item)).item.adoptedVerificationRunId).toBe(old.runId);
});

test("a late detail response cannot replace a different item opened from Pending", async () => {
  const { service, mount } = await setup();
  const a = await service.createWorkItem({ originalText: "A idea" });
  const b = await service.createWorkItem({ originalText: "B idea" });
  await service.requestWorkItemScope(b);
  const original = service.getWorkItem.bind(service);
  const da = await original(a);
  let resolve!: (d: WorkItemDetail) => void;
  const delayed = new Promise<WorkItemDetail>((done) => { resolve = done; });
  vi.spyOn(service, "getWorkItem").mockImplementation((r) => r.taskId === a.taskId ? delayed : original(r));
  mount(workItemLink(a.taskId));
  await waitFor(() => expect(pending("B idea")).toBeTruthy());
  fireEvent.click(within(pending("B idea")!).getByRole("link"));
  await waitFor(() => expect(document.querySelector("blockquote")?.textContent).toBe(b.originalText));
  await act(() => { resolve(da); });
  expect(document.querySelector("blockquote")?.textContent).toBe(b.originalText);
});

test("chat receipt opens the specific work item in the current window", async () => {
  const { service, ctx } = await setup();
  const item = await service.createWorkItem({ originalText: "Private draft" });
  window.location.hash = "#/w/sun";
  try {
    render(<HashRouter>
      <MarkdownText text={`已记下。[打开事项](#/w/sun?item=${item.taskId}) [来源](https://example.org)`} />
      <SunWorkspace ctx={ctx} />
    </HashRouter>);
    const link = screen.getByRole("link", { name: "打开事项" });
    expect(link.getAttribute("target")).toBe("_self");
    expect(screen.getByRole("link", { name: "来源" }).getAttribute("target")).toBe("_blank");
    fireEvent.click(link);
    await screen.findByRole("region", { name: t("wi.detail") });
    await waitFor(() => expect(document.querySelector("blockquote")?.textContent).toBe("Private draft"));
  } finally {
    window.location.hash = "";
  }
});

async function brief(mount: () => void) {
  mount();
  await screen.findByRole("option", { name: /Project A/ });
  fireEvent.change(screen.getByLabelText(t("wi.repo")), { target: { value: "repo-a" } });
  fireEvent.change(screen.getByLabelText(t("wi.idea")), { target: { value: "Repair index" } });
}

test("Work defaults to Codex with a confirmed scope, an optional check and a reusable candidate", async () => {
  const { service, mount } = await setup();
  const confirm = vi.spyOn(service, "confirmWorkItem");
  const dispatch = vi.spyOn(service, "startWorkItem");
  const start = vi.spyOn(service, "startRun");
  await brief(mount);
  for (const label of [t("wi.researchOpt"), t("wi.planOpt")]) {
    expect(screen.getByLabelText<HTMLInputElement>(label).checked).toBe(false);
  }
  expect(screen.queryByLabelText(t("wi.skillsOpt"))).toBeNull();
  expect(screen.queryByLabelText(t("wi.planner"))).toBeNull();
  const paths = screen.getByLabelText<HTMLTextAreaElement>(t("wi.paths"));
  expect(paths.value).toBe(".");
  fireEvent.change(paths, { target: { value: "  " } });
  expect(button(t("wi.direct")).hasAttribute("disabled")).toBe(true);
  fireEvent.change(paths, { target: { value: "." } });
  fireEvent.click(button(t("wi.direct")));
  const delivery = await screen.findByLabelText(t("wi.deliveryCard"));
  expect(delivery.textContent).toContain(t("wi.manual"));
  expect(delivery.textContent).not.toContain(t("wi.passed"));
  const [item] = await service.listWorkItems();
  expect(confirm).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({
    taskId: item!.taskId, workspaceId: "repo-a", goal: "Repair index", allowedPaths: ["."],
    verificationCommand: "", aeliaManaged: false,
  }));
  expect(dispatch).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ approvedModel: "codex" }));
  expect(start.mock.calls.some(([request]) => request.originPlanet === "sun")).toBe(false);
  expect(screen.queryByRole("button", { name: t("wi.preview") })).toBeNull();
  expect(button(t("wi.revert"))).toBeTruthy();
  expect(screen.queryByRole("button", { name: t("wi.adopt") })).toBeNull();
  const next = screen.getByLabelText(t("wi.followUp"));
  for (const label of [t("wi.continueResearch"), t("wi.continuePlan")]) {
    expect(screen.getByLabelText<HTMLInputElement>(label).checked).toBe(false);
  }
  fireEvent.change(next, { target: { value: "Fix sort order" } });
  fireEvent.keyDown(next, { key: "Enter" });
  await waitFor(() => expect(document.querySelector(".wi-attempt blockquote")?.textContent).toBe("Fix sort order"));
  const { runs, verifications } = await service.getWorkItem(item!);
  expect(runs[0]!.baseCommit).toBe(verifications[1]!.candidateCommit);
  expect(verifications.map(v => v.command)).toEqual(["", ""]);
  expect(confirm).toHaveBeenCalledTimes(1);
});

test.each(["direct", "plan"])("research alone shows the dossier and supports %s without repeating research", async action => {
  const { service, mount } = await setup();
  const start = vi.spyOn(service, "startRun");
  const dispatch = vi.spyOn(service, "startWorkItem");
  await brief(mount);
  fireEvent.click(screen.getByLabelText(t("wi.researchOpt")));
  fireEvent.click(screen.getByLabelText(t("wi.examplesOpt")));
  fireEvent.click(button(t("wi.researchOnly")));
  await screen.findByText("演示调研摘要 · Repair index");
  expect(screen.getByText(t("wi.deliveryReport")).closest("details")?.open).toBe(false);
  expect(dispatch).not.toHaveBeenCalled();
  const [item] = await service.listWorkItems();
  expect(start).toHaveBeenCalledTimes(1);
  expect(start.mock.calls[0]![0].metadata?.project_research).toMatchObject({
    task_id: item!.taskId, collaborative: true, allow_flash: false, query_kinds: ["mechanism", "project"],
  });
  if (action === "direct") {
    fireEvent.click(button(t("wi.direct")));
    await screen.findByLabelText(t("wi.followUp"));
    expect(dispatch).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ taskId: item!.taskId, approvedModel: "codex" }));
  } else {
    fireEvent.click(button(t("wi.fromResearch")));
    await screen.findByText(t("wi.reviewPlan"));
    expect(start.mock.calls[1]![0].metadata?.project_plan).toMatchObject({
      task_id: item!.taskId, planner: "deepseek-flash", reuse_research: true,
    });
    expect(dispatch).not.toHaveBeenCalled();
  }
  expect(start.mock.calls.filter(([req]) => req.metadata?.project_research)).toHaveLength(1);
});

test("a plan alone defaults to DeepSeek without independent review, a topic or a required check", async () => {
  const { service, mount } = await setup();
  const start = vi.spyOn(service, "startRun");
  const confirm = vi.spyOn(service, "confirmWorkItem");
  await brief(mount);
  fireEvent.click(screen.getByLabelText(t("wi.planOpt")));
  expect(screen.getByLabelText<HTMLSelectElement>(t("wi.planner")).value).toBe("deepseek-flash");
  expect(screen.queryByLabelText(t("wi.planTopic"))).toBeNull();
  expect(screen.getByLabelText<HTMLInputElement>(t("wi.planFlash")).checked).toBe(false);
  fireEvent.click(button(t("wi.prepare")));
  await screen.findByText(t("wi.reviewPlan"));
  expect(start.mock.calls[0]![0].metadata?.project_plan).toEqual({
    task_id: expect.any(String), research: false, skills: false, examples: false, planner: "deepseek-flash",
  });
  fireEvent.change(screen.getByLabelText(t("wi.command")), { target: { value: " " } });
  fireEvent.click(button(t("wi.confirmWork")));
  await screen.findByLabelText(t("wi.followUp"));
  expect(confirm).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ planRunId: expect.any(String), verificationCommand: "" }));
});

test("research and DeepSeek planning share one Work request and wait for confirmation", async () => {
  const { service, mount, ctx } = await setup();
  const plan = vi.spyOn(service, "startRun");
  const run = vi.spyOn(service, "startWorkItem");
  await brief(mount);
  const prompt = "##### Plan\n- **`index`**";
  fireEvent.change(screen.getByLabelText(t("wi.idea")), { target: { value: prompt } });
  fireEvent.click(screen.getByLabelText(t("wi.researchOpt")));
  fireEvent.click(screen.getByLabelText(t("wi.skillsOpt")));
  fireEvent.click(screen.getByLabelText(t("wi.planOpt")));
  fireEvent.click(button(t("wi.researchPlan")));
  await screen.findByText(t("wi.reviewPlan"));
  const [item] = await service.listWorkItems();
  expect(document.querySelector(".wi-plan-body .md-h4")?.textContent).toBe("Plan");
  expect(document.querySelector(".wi-plan-body li strong code")?.textContent).toBe("index");
  fireEvent.click(screen.getByText(t("wi.planRun")));
  expect(screen.getByText(t("wi.planRun")).closest("details")?.querySelector("strong code")?.textContent).toBe("index");
  expect(ctx.openRun).not.toHaveBeenCalled();
  expect(plan).toHaveBeenCalledWith(expect.objectContaining({ sessionId: item!.sessionId, requestText: prompt,
    metadata: { project_plan: { task_id: item!.taskId, research: true, skills: true, examples: false, planner: "deepseek-flash" } } }));
  expect(plan).toHaveBeenCalledTimes(1);
  expect(run).not.toHaveBeenCalled();
  fireEvent.click(button(t("wi.confirmWork")));
  await waitFor(() => expect(run).toHaveBeenCalledWith(expect.objectContaining({ approvedModel: "aelia" })));
});

test("improving a candidate uses its commit without adopting it", async () => {
  const { service, mount } = await setup();
  const adopt = vi.spyOn(service, "adoptWorkItemVersion");
  await brief(mount);
  fireEvent.click(button(t("wi.direct")));
  fireEvent.click(await screen.findByRole("button", { name: t("wi.replan") }));
  fireEvent.change(screen.getByLabelText(t("wi.goal")), { target: { value: "Index titles too" } });
  fireEvent.click(button(t("wi.prepare")));
  await screen.findByText(t("wi.reviewPlan"));
  fireEvent.click(button(t("wi.confirmWork")));
  const [item] = await service.listWorkItems();
  await waitFor(async () => expect((await service.getWorkItem(item!)).runs).toHaveLength(2));
  const result = await service.getWorkItem(item!);
  expect(adopt).not.toHaveBeenCalled();
  expect(result.item.adoptedVerificationRunId).toBe(result.runs[0]!.runId);
  expect(result.runs[0]!.baseCommit).toBe(result.verifications[1]!.candidateCommit);
});

test("editing an older request rewinds to its own base with a fresh plan", async () => {
  const { service, mount } = await setup();
  const revise = vi.spyOn(service, "reviseWorkItemGoal");
  await brief(mount);
  fireEvent.click(button(t("wi.direct")));
  await screen.findByText(t("wi.adopted-base"));
  const [item] = await service.listWorkItems();
  const original = item!.adoptedVerificationRunId;
  fireEvent.click(button(t("wi.redo")));
  const goal = screen.getByLabelText(t("wi.goal")) as HTMLTextAreaElement;
  expect(goal.value).toBe("Repair index");
  fireEvent.change(goal, { target: { value: "Index only headings" } });
  fireEvent.click(button(t("wi.rewindGo")));
  await screen.findByText(t("wi.reviewPlan"));
  expect(revise).toHaveBeenCalledWith(expect.objectContaining({ rewindRunId: original, newGoal: "Index only headings" }));
  const changed = await service.getWorkItem(item!);
  expect(changed.item.adoptedVerificationRunId).toBeNull();
  expect(changed.item.verificationCommand).toBe("");
  expect(changed.item.allowedPaths).toEqual([]);
  expect(changed.runs).toHaveLength(1);
  expect(changed.plan?.prompt).toBe("Index only headings");
});

test.each([
  { aeliaManaged: false, entry: "first attempt" },
  { aeliaManaged: true, entry: "first attempt" },
  { aeliaManaged: true, entry: "failed repair" },
  { aeliaManaged: true, entry: "original after failed repair" },
])("correcting a failed check from $entry reuses the candidate (managed $aeliaManaged)", async ({ aeliaManaged, entry }) => {
  const { service, mount } = await setup();
  const { taskId } = await service.createWorkItem({ originalText: "Test project" });
  const approvedModel = aeliaManaged ? "aelia" : "codex";
  await service.confirmWorkItem({ taskId, aeliaManaged, goal: "Test", workspaceId: "repo-a", allowedPaths: ["."],
    verificationCommand: "node --test test/" });
  const original = await service.startWorkItem({ taskId, approvedModel });
  const repair = entry === "first attempt" ? undefined :
    await service.startWorkItem({ taskId, approvedModel, feedbackRunId: original.runId });
  const read = service.getWorkItem.bind(service);
  vi.spyOn(service, "getWorkItem").mockImplementation(async request => {
    const detail = await read(request);
    if (detail.item.adoptedVerificationRunId === original.runId || detail.item.adoptedVerificationRunId === repair?.runId) {
      detail.item.adoptedVerificationRunId = null;
    }
    detail.runs.find(r => r.runId === original.runId)!.status = "failed";
    detail.verifications.find(v => v.runId === original.runId)!.exitCode = 1;
    if (repair) {
      detail.runs.find(r => r.runId === repair.runId)!.status = "failed";
      detail.verifications = detail.verifications.filter(v => v.runId !== repair.runId);
    }
    return detail;
  });
  const launch = vi.spyOn(service, "startWorkItem");
  mount(workItemLink(taskId, entry === "original after failed repair" ? original.runId : undefined));
  fireEvent.click(await screen.findByText(t("wi.editCheck")));
  const command = screen.getByLabelText<HTMLTextAreaElement>(t("wi.command"));
  expect(command.value).toBe("node --test test/");
  fireEvent.change(command, { target: { value: "  " } });
  expect(button(t("wi.recheck")).hasAttribute("disabled")).toBe(true);
  fireEvent.change(command, { target: { value: " node --test test " } });
  fireEvent.click(button(t("wi.recheck")));
  await screen.findByText(t("wi.passed"));
  expect(launch).toHaveBeenCalledExactlyOnceWith({ taskId, requestId: expect.any(String), approvedModel,
    resumeRunId: original.runId, verificationCommand: "node --test test" });
  const { verifications } = await service.getWorkItem({ taskId });
  expect(verifications[0]!.candidateCommit).toBe(verifications[1]!.candidateCommit);
  expect(verifications[0]!.command).toBe("node --test test");
  expect(screen.queryByText(t("wi.quota"))).toBeNull();
  expect(screen.queryByText(t("wi.editCheck"))).toBeNull();
});

test.each([false, true])("a timed-out candidate resumes verification without dispatch (edit=%s)", async edit => {
  const { service, mount } = await setup();
  const item = await service.createWorkItem({originalText:"Resume check"});
  const taskId = item.taskId;
  await service.confirmWorkItem({ taskId, goal:"Goal", workspaceId:"repo-a", allowedPaths:["src"], verificationCommand:"pytest" });
  const original = await service.startWorkItem({taskId, approvedModel:"codex"});
  const history = await service.getWorkItem(item);
  history.verifications = [];
  history.runs[0]!.status = "failed";
  history.runs[0]!.progress = {stage:"candidate", calls:1, plan:"Saved plan", files:["src/game"], parent:"",
    commit:"sha", error:"VERIFICATION_TIMEOUT", detail:"timeout",retryAt:""};
  vi.spyOn(service,"getWorkItem").mockResolvedValue(history);
  const launch = vi.spyOn(service,"startWorkItem").mockResolvedValue(original);
  mount(workItemLink(taskId));
  const editLabel = await screen.findByText(t("wi.editCheck"));
  expect(button(t("wi.previewUnchecked"))).toBeTruthy();
  expect(screen.queryByRole("button", {name:t("wi.adopt")})).toBeNull();
  if (edit) {
    fireEvent.click(editLabel);
    fireEvent.change(screen.getByLabelText(t("wi.command")), {target:{value:"pytest -q"}});
    fireEvent.click(within(editLabel.parentElement!).getByRole("button", {name:t("wi.recheck")}));
  } else {
    fireEvent.click(screen.getAllByRole("button", {name:t("wi.recheck")})[0]!);
  }
  await waitFor(() => expect(launch).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({
    taskId, resumeRunId:original.runId, ...(edit ? {verificationCommand:"pytest -q"} : {}),
  })));
  expect(screen.queryByText(t("wi.quota"))).toBeNull();
});

test("opting into an independent cloud review requires a public topic", async () => {
  const { service, mount } = await setup();
  const plan = vi.spyOn(service, "startRun");
  await brief(mount);
  fireEvent.click(screen.getByLabelText(t("wi.planOpt")));
  fireEvent.click(screen.getByLabelText(t("wi.planFlash")));
  expect(button(t("wi.prepare")).hasAttribute("disabled")).toBe(true);
  fireEvent.change(screen.getByLabelText(t("wi.planTopic")), { target: { value: "Index" } });
  fireEvent.change(screen.getByLabelText(t("wi.planner")), { target: { value: "kimi-k3" } });
  fireEvent.click(button(t("wi.prepare")));
  await screen.findByText(t("wi.reviewPlan"));
  expect(plan.mock.calls[0]![0].metadata?.project_plan).toMatchObject({
    flash_design_review: true, public_topic: "Index", planner: "kimi-k3", allow_ogrouter: true,
  });
});

test("saving an idea does not plan or dispatch it", async () => {
  const { service, mount } = await setup();
  const run = vi.spyOn(service, "startRun");
  await brief(mount);
  fireEvent.click(button(t("wi.keep")));
  await screen.findByLabelText(t("wi.goal"));
  expect(run).not.toHaveBeenCalled();
  const [item] = await service.listWorkItems();
  expect(item!.scopeRequested).toBe(false);
  expect(item!.repositoryRoot).toBe("/projects/a");
});

test("a rejected submission keeps the draft and retry does not duplicate Work", async () => {
  const { service, mount } = await setup();
  vi.spyOn(service, "startRun").mockRejectedValueOnce(new Error("offline"));
  await brief(mount);
  fireEvent.click(screen.getByLabelText(t("wi.planOpt")));
  fireEvent.click(button(t("wi.prepare")));
  await screen.findByText("offline");
  expect((screen.getByLabelText(t("wi.idea")) as HTMLTextAreaElement).value).toBe("Repair index");
  fireEvent.click(button(t("wi.prepare")));
  await screen.findByText(t("wi.reviewPlan"));
  expect(await service.listWorkItems()).toHaveLength(1);
});

test.each([true, false])("Work shows the inline research report only when populated (%s)", async populated => {
  const { service, ctx, mount } = await setup();
  const created = await service.createWorkItem({ originalText: "调研个人知识库架构" });
  const baseGet = service.getWorkItem.bind(service);
  service.getWorkItem = async (req) => ({
    ...(await baseGet(req)),
    delivery: {
      runId: "run-research-1",
      sessionId: "sess-sun-1",
      status: "partial",
      summary: "公开调研「个人知识库」：已核验 4 条原文事实、2 份技能",
      factsCount: 4,
      skillsCount: 2,
      gaps: [
        "目标 G2 尚缺已核验证据：多端同步冲突；建议下一轮查询：\"sync conflict\"",
        "目标缺失：G2: 多端同步冲突",
      ],
      costMicroCny: 2700,
      nextStep: "补查多端同步冲突",
      reportText: populated ? [
        "# 协同调研报告：个人知识库",
        "| G1 | 存储格式 | 已覆盖 | qwen |",
        "| G2 | 多端同步冲突 | **缺失** | — |",
        "### 右栏 · 霄的建议（推断与取舍）",
        "1. **[霄的建议]** 采用本地 Markdown 与 SQLite 索引分离架构",
      ].join("\n") : "   ",
    },
  });
  mount(workItemLink(created.taskId));
  await screen.findByText(t("wi.projectInfo"));
  expect(screen.getByText(/已核验 4 条原文事实/).closest("details")).toBeNull();
  if (!populated) {
    expect(screen.queryByText(t("wi.deliveryReport"))).toBeNull();
    return;
  }
  fireEvent.click(screen.getByText(t("wi.deliveryReport")));
  expect(screen.getByText("协同调研报告：个人知识库").closest("details")?.open).toBe(true);
  expect(ctx.openRun).not.toHaveBeenCalled();
});

test("morning brief collapsible bar renders summary and notifications", async () => {
  const { service, mount } = await setup();
  vi.spyOn(service, "getMorningBrief").mockResolvedValue({
    generatedAt: "now", summary: "# 霄 · 每日简报\n\n## 进行中 / 等待中\n- 旅行清单", completedCount: 1,
    failedCount: 0,
    pendingDecisions: [{ taskId: "task-x", kind: "scope", title: "旅行清单", link: "#/w/sun?item=task-x" }],
    notifications: [{ kind: "completed", runId: "run-x", taskId: "task-x", title: "旅行清单", link: "", retryCount: 1, detail: "已完成待你查看" }],
  });
  mount();
  const summary = await screen.findByText(new RegExp(t("wi.brief")));
  expect(summary.closest("details")).toBeTruthy();
  fireEvent.click(summary);
  await screen.findByText(/每日简报/);
  expect(document.querySelector(".wi-brief-summary li")?.textContent).toBe("旅行清单");
  expect(document.querySelector(".wi-brief-summary .md-h1")?.textContent).toContain("每日简报");
  expect(screen.getByText(/已完成待你查看/)).toBeTruthy();
});

test("search box queries searchWorkItems and merge triggers mergeWorkItems with immediate list refresh", async () => {
  const { service, mount } = await setup();
  await service.createWorkItem({ originalText: "旅行清单工具" });
  await service.createWorkItem({ originalText: "出行勾选清单" });
  const search = vi.spyOn(service, "searchWorkItems");
  const merge = vi.spyOn(service, "mergeWorkItems");
  const list = vi.spyOn(service, "listWorkItems");
  mount();
  await screen.findByRole("link", { name: /旅行清单工具/ });
  fireEvent.change(screen.getByLabelText(t("wi.search")), { target: { value: "勾选" } });
  await waitFor(() => expect(search).toHaveBeenCalledWith(expect.objectContaining({ query: "勾选" })), { timeout: 2000 });
  await waitFor(() => {
    expect(screen.queryByRole("link", { name: /旅行清单工具/ })).toBeNull();
    expect(screen.getByRole("link", { name: /出行勾选清单/ })).toBeTruthy();
  });
  fireEvent.change(screen.getByLabelText(t("wi.search")), { target: { value: "" } });
  await screen.findByRole("link", { name: /旅行清单工具/ });

  const listCallsBeforeMerge = list.mock.calls.length;
  fireEvent.click(button(t("wi.merge")));
  fireEvent.click(screen.getByRole("link", { name: /旅行清单工具/ }));
  fireEvent.click(screen.getByRole("link", { name: /出行勾选清单/ }));
  await waitFor(() => expect(merge).toHaveBeenCalledWith(expect.objectContaining({
    primaryTaskId: expect.any(String), duplicateTaskId: expect.any(String),
  })));
  const [first, second] = merge.mock.calls[0]![0]!.primaryTaskId
    ? [merge.mock.calls[0]![0].primaryTaskId, merge.mock.calls[0]![0].duplicateTaskId]
    : [];
  expect(first).not.toBe(second);
  // immediate refresh: the list query reruns right after the merge, not 10s later
  await waitFor(() => expect(list.mock.calls.length).toBeGreaterThan(listCallsBeforeMerge), { timeout: 2000 });
  expect(listCallsBeforeMerge).toBeGreaterThan(0);
});

test("a running item's stop button calls stopWorkItem", async () => {
  const { service, mount } = await setup();
  const item = await service.createWorkItem({ originalText: "long running fix" });
  await service.confirmWorkItem({ taskId: item.taskId, goal: "Fix", workspaceId: "repo-a", allowedPaths: ["src"], verificationCommand: "pytest" });
  await service.startWorkItem({ taskId: item.taskId, approvedModel: "codex" });
  const detail = await service.getWorkItem(item);
  detail.runs = detail.runs.map((r, i) => i === 0 ? { ...r, status: "active" as never } : r);
  const stop = vi.spyOn(service, "stopWorkItem");
  const snapshot = await service.getRun(detail.runs[0]!);
  vi.spyOn(service, "getRun").mockResolvedValue({ ...snapshot, createdAt: "invalid" });
  vi.spyOn(service, "getWorkItem").mockResolvedValue(detail);
  mount(workItemLink(item.taskId));
  const pause = await screen.findByRole("button", { name: t("wi.pause") });
  await waitFor(() => expect(document.querySelector(".wi-rail [aria-current=page] em")?.textContent).toBe(t("wi.running")));
  const time = document.querySelector(".wi-running-wave time")!;
  expect(time.textContent).toMatch(/^\d+:\d{2}$/);
  const initial = time.textContent;
  await waitFor(() => expect(time.textContent).not.toBe(initial), { timeout: 2500 });
  fireEvent.click(pause);
  await waitFor(() => expect(stop).toHaveBeenCalledWith({ taskId: item.taskId }));
});

test("Chat sends without a folder or a project plan", async () => {
  const { ctx, service, mount } = await setup();
  const start = vi.fn().mockResolvedValue({});
  ctx.controller.startRun = start;
  const list = vi.spyOn(service, "listWorkspaces");
  mount("/w/sun?tab=chat");
  fireEvent.change(screen.getByLabelText(t("sun.chat-hint")), { target: { value: "How is the weather?" } });
  fireEvent.click(button(t("composer.send-enter")));
  await waitFor(() => expect(start).toHaveBeenCalledWith({ requestId: expect.any(String), sessionId: "omni", requestText: "How is the weather?",
    originPlanet: "sun", metadata: { chat_only: true } }));
  expect(list).not.toHaveBeenCalled();
  expect(screen.queryByLabelText(t("wi.repo"))).toBeNull();
});

test("Work shows all milestones, compact command groups, delivery and folded evidence", async () => {
  const { ctx, service } = await setup();
  const handle = await service.startRun({ sessionId: "item-demo", requestText: "Build" });
  const run = await service.getRun(handle);
  const output = { runId: run.runId, revision: 1, text: "###### Delivery\n- **Done**", evidenceIds: [], artifactIds: [], createdAt: "now" };
  vi.spyOn(service, "getRun").mockResolvedValue({ ...run, status: "completed", output });
  const path = "Assets/Scripts/Logic/main.ts";
  const command = (id: string, exit_code?: number) => ({
    type: exit_code == null ? "item.started" : "item.completed",
    item: { type: "command_execution", id, command: "echo " + id, exit_code },
  });
  const message = (text: string) => ({ type: "item.completed", item: { type: "agent_message", text } });
  const log = "start" + "-".repeat(1600) + "end";
  const events: [string, Record<string, unknown>][] = [
    ["project.preparing", {}],
    ["project.designing", { preparation_note: "**Sources**" }],
    ["project.assignment", { reason: "Ready", brief: "## Brief", plan: "- **Build**" }],
    ["project.progress", { stage: "coding" }],
    ["codex_event", command("a")], ["codex_event", command("a", 0)], ["codex_event", command("b", 1)],
    ["codex_event", message("  ")], ["codex_event", message("**Testing**")],
    ["codex_event", message("**Testing**")], ["codex_event", command("c")],
    ["codex_event", { ...message("Unfinished draft"), type: "item.started" }],
    ["codex_event", message("  - **Done**\n")],
    ["project.progress", { stage: "candidate" }],
    ["codex_event", { type: "process.exited", exit_code: 0 }],
    ["run_completed", { continuation: {
      observations: [{ tool: "shell", result: { ok: true, content: log } }],
      workspace_changes: { agent_files: [path, "Assets/Scripts/box.ts", "old.txt"], added: [path],
        deleted: ["old.txt"], diff: { [path]: "+ok" } },
    } }],
  ];
  vi.spyOn(service, "readEvents").mockResolvedValueOnce(events.map(([eventType, payload], i) => ({
    tenantId: run.tenantId, sessionId: run.sessionId, runId: run.runId, eventId: String(i),
    sequenceNumber: i + 1, eventType, payload, runRevision: 1, timestamp: run.createdAt,
  }))).mockResolvedValue([]);
  const { container } = render(<WorkItemResult ctx={ctx} attempt={{ ...run, status: "completed" }}
    receipt={{ runId: run.runId, command: "pytest", exitCode: 0, baseCommit: "base", candidateCommit: "sha", checkedAt: "now" }} />);
  const card = await screen.findByLabelText(t("wi.deliveryCard"));
  expect(card.closest("details")).toBeNull();
  expect(screen.queryByText(t("wi.executor-exit", { code: "0" }))).toBeNull();
  expect(card.compareDocumentPosition(container.querySelector(".run-evidence")!) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  expect(card.textContent).toContain(t("wi.ended"));
  expect(card.querySelector(".md-h4")?.textContent).toBe("Delivery");
  expect(card.querySelector("li strong")?.textContent).toBe("Done");
  expect(container.textContent).not.toContain("**");
  expect(screen.getByText("Sources").tagName).toBe("STRONG");
  expect(screen.getByText("Testing").closest(".wi-activity")).not.toBeNull();
  expect(screen.queryByText("Unfinished draft")).toBeNull();
  expect(screen.getByText("Done").closest(".wi-delivery-card")).toBe(card);
  expect(screen.getByText("Brief").closest("details")?.querySelector("li strong")?.textContent).toBe("Build");
  const groups = container.querySelectorAll<HTMLDetailsElement>(".wi-commands");
  expect(groups.length).toBe(2);
  expect(groups[0]!.open).toBe(false);
  fireEvent.click(screen.getByText(t("wi.commands", { n: 2 })));
  expect(groups[0]!.open).toBe(true);
  expect(groups[0]!.textContent).toContain("echo a · exit 0");
  expect(groups[0]!.textContent).toContain("echo b · exit 1");
  const [changes, checks] = container.querySelectorAll<HTMLDetailsElement>(".run-evidence > details");
  expect(changes!.open).toBe(false);
  for (const key of ["wsthread.f.added", "wsthread.f.modified", "wsthread.f.deleted"] as const) {
    expect(changes!.querySelector("summary")?.textContent).toContain(t(key) + " 1");
  }
  expect(changes!.textContent).toContain("Assets/Scripts (2)");
  for (const selector of [".ev-files", ".ev-diff"]) {
    const short = changes!.querySelector(selector + " .short-path");
    expect(short?.getAttribute("title")).toBe(path);
    expect(short?.textContent).toBe("Logic/main.ts");
  }
  expect(checks!.open).toBe(false);
  expect(checks!.querySelector("summary")?.textContent).toContain("1/1 " + t("wsthread.pass"));
  expect(checks!.querySelector("pre")?.textContent).toBe(log);
});

test.each(["failed", "cancelled", "timed_out"] as const)("Work shows %s without hiding the next step", async status => {
  const { ctx, service } = await setup();
  const run = await service.getRun(await service.startRun({ sessionId: "item-demo", requestText: "Build" }));
  const output = { runId: run.runId, revision: 1, text: "**Next step**", evidenceIds: [], artifactIds: [], createdAt: "now" };
  vi.spyOn(service, "getRun").mockResolvedValue({ ...run, status, output });
  render(<WorkItemResult ctx={ctx} attempt={{ ...run, status }} receipt={status === "failed" ?
    { runId: run.runId, command: "pytest", exitCode: 1, baseCommit: "base", candidateCommit: "sha", checkedAt: "now" } : undefined} />);
  const card = await screen.findByLabelText(t("wi.deliveryCard"));
  expect(card.textContent).toContain(t(status === "failed" ? "wi.failed" : status === "cancelled" ? "wi.stopped" : "status.timed_out"));
  expect(screen.getByText("Next step").tagName).toBe("STRONG");
  expect(screen.getByText("Next step").closest("details")).toBeNull();
});

test("Work rail switches projects and creates a Git subfolder without entering Chat", async () => {
  const { service, ctx, mount } = await setup();
  await service.createWorkItem({ originalText: "First project" });
  await service.createWorkItem({ originalText: "Second project" });
  const create = vi.spyOn(service, "createDirectory");
  const createWork = vi.spyOn(service, "createWorkItem");
  mount();
  const rail = screen.getByRole("complementary", { name: t("wi.items") });
  for (const name of ["First project", "Second project"]) {
    fireEvent.click(await within(rail).findByRole("link", { name: new RegExp(name) }));
    await waitFor(() => expect((screen.getByLabelText(t("wi.goal")) as HTMLTextAreaElement).value).toBe(name));
  }
  fireEvent.click(within(rail).getByText(/新建工作|New work/));
  fireEvent.click(await screen.findByRole("button", { name: t("wi.browse") }));
  fireEvent.change(await screen.findByLabelText(t("wi.folderName")), { target: { value: "New project" } });
  fireEvent.click(screen.getByText(new RegExp(t("wi.createFolder"))));
  expect((await screen.findByLabelText(t("wi.initGit")) as HTMLInputElement).checked).toBe(true);
  expect(create).toHaveBeenCalledWith("/mock", "New project");
  fireEvent.change(screen.getByLabelText(t("wi.idea")), { target: { value: "Build" } });
  fireEvent.click(button(t("wi.direct")));
  await screen.findByLabelText(t("wi.followUp"));
  expect(createWork).toHaveBeenCalledWith(expect.objectContaining({ workspaceId: "/mock/New project", initializeGit: true }));
  expect(ctx.selectSession).not.toHaveBeenCalled();
});

test("Work continues directly, preserves drafts, lazily opens history and reveals the preview", async () => {
  const { service, mount } = await setup();
  const item = await service.createWorkItem({ originalText: "Draft version" });
  await service.confirmWorkItem({ taskId: item.taskId, goal: "Draft version", workspaceId: "repo-a",
    allowedPaths: ["src"], verificationCommand: "npm test", aeliaManaged: true });
  const first = await service.startWorkItem({ taskId: item.taskId, approvedModel: "aelia" });
  const send = vi.spyOn(service, "continueWorkItem");
  const start = vi.spyOn(service, "startRun");
  const preview = vi.spyOn(service, "previewWorkItemVersion");
  const reveal = vi.spyOn(service, "revealPath").mockResolvedValue({ revealed: true });
  const mounted = mount(workItemLink(item.taskId));
  await screen.findByText(t("wi.passed"));
  const input = await screen.findByLabelText(t("wi.followUp"));
  fireEvent.change(input, { target: { value: "Improve the title" } });
  fireEvent.keyDown(input, { key: "Enter", isComposing: true });
  fireEvent.keyDown(input, { key: "Enter", shiftKey: true });
  expect(send).not.toHaveBeenCalled();
  mounted.unmount();
  mount(workItemLink(item.taskId));
  const restored = await screen.findByLabelText(t("wi.followUp")) as HTMLTextAreaElement;
  expect(restored.value).toBe("Improve the title");
  fireEvent.keyDown(restored, { key: "Enter" });
  await waitFor(() => expect(document.querySelector(".wi-attempt blockquote")?.textContent).toBe("Improve the title"));
  expect(send).toHaveBeenCalledWith({ taskId: item.taskId, requestId: expect.any(String), instruction: "Improve the title", approvedModel: "aelia" });
  expect(start.mock.calls.some(([req]) => req.metadata?.project_plan)).toBe(false);
  expect(restored.value).toBe("");
  const history = document.querySelector<HTMLDetailsElement>(".wi-round")!;
  expect(history.open).toBe(false);
  expect(history.querySelector(".wi-evidence")).toBeNull();
  const detail = await service.getWorkItem(item);
  expect(detail.runs[1]!.runId).toBe(first.runId);
  expect(detail.runs[0]!.baseCommit).toBe(detail.verifications[1]!.candidateCommit);
  const revert = await screen.findByRole("button", { name: t("wi.revert") });
  expect(screen.queryByRole("button", { name: t("wi.preview") })).toBeNull();
  fireEvent.click(revert);
  fireEvent.click(await screen.findByRole("button", { name: t("wi.preview") }));
  await waitFor(() => expect(reveal).toHaveBeenCalledWith("/projects/a-preview-" + detail.verifications[0]!.candidateCommit.slice(0, 8)));
  expect(preview).toHaveBeenCalledWith({ taskId: item.taskId, runId: detail.runs[0]!.runId });
  fireEvent.click(history.querySelector("summary")!);
  await waitFor(() => expect(history.querySelector(".wi-delivery-card")).toBeTruthy());
});

test.each([false, true])("continuing with a plan uses the latest candidate and defers coding (research %s)", async research => {
  const { service, mount } = await setup();
  await brief(mount);
  fireEvent.click(button(t("wi.direct")));
  const input = await screen.findByLabelText(t("wi.followUp"));
  const [item] = await service.listWorkItems();
  const { verifications } = await service.getWorkItem(item!);
  const revise = vi.spyOn(service, "reviseWorkItemGoal");
  const start = vi.spyOn(service, "startRun");
  const send = vi.spyOn(service, "continueWorkItem");
  fireEvent.change(input, { target: { value: "Add a title" } });
  if (research) fireEvent.click(screen.getByLabelText(t("wi.continueResearch")));
  fireEvent.click(screen.getByLabelText(t("wi.continuePlan")));
  await act(async () => { fireEvent.keyDown(input, { key: "Enter" }); });
  await screen.findByText(t("wi.reviewPlan"));
  expect(send).not.toHaveBeenCalled();
  expect(revise).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({
    taskId: item!.taskId, workspaceId: "repo-a", newGoal: "Add a title", improveRunId: verifications[0]!.runId,
  }));
  expect(start).toHaveBeenCalledTimes(1);
  expect(start.mock.calls[0]![0].metadata?.project_plan).toMatchObject({
    task_id: item!.taskId, research, planner: "deepseek-flash",
  });
  const detail = await service.getWorkItem(item!);
  expect(detail.item.allowedPaths).toEqual([]);
  expect(detail.item.adoptedVerificationRunId).toBe(verifications[0]!.runId);
  expect(detail.runs).toHaveLength(1);
  await waitFor(() => {
    const startButton = button(t("wi.confirmWork"));
    expect(startButton.closest("fieldset")!.disabled).toBe(false);
    expect(startButton.hasAttribute("disabled")).toBe(false);
  });
  fireEvent.click(button(t("wi.confirmWork")));
  expect((await screen.findByLabelText<HTMLTextAreaElement>(t("wi.followUp"))).value).toBe("");
  expect(screen.getByLabelText<HTMLInputElement>(t("wi.continuePlan")).checked).toBe(false);
  expect((await service.getWorkItem(item!)).runs[0]!.baseCommit).toBe(verifications[0]!.candidateCommit);
});

test("continuation research refreshes the dossier on completion, keeps the scope and preserves newer input", async () => {
  const { service, mount } = await setup();
  const item = await service.createWorkItem({ originalText: "Build a search page", workspaceId: "repo-a" });
  await service.confirmWorkItem({ taskId: item.taskId, goal: item.originalText, workspaceId: "repo-a",
    allowedPaths: ["src"], verificationCommand: "npm test" });
  await service.startWorkItem({ taskId: item.taskId, approvedModel: "codex" });
  const before = await service.getWorkItem(item);
  const revise = vi.spyOn(service, "reviseWorkItemGoal");
  const read = service.getWorkItem.bind(service);
  let ended = false;
  vi.spyOn(service, "getWorkItem").mockImplementation(async request => {
    const detail = await read(request);
    if (!ended) delete detail.delivery;
    return detail;
  });
  const getRun = service.getRun.bind(service);
  vi.spyOn(service, "getRun").mockImplementation(async request => {
    const run = await getRun(request);
    if (run.runId !== before.runs[0]!.runId && run.status === "completed") ended = true;
    return run;
  });
  let accept!: () => void;
  const delay = new Promise<void>(resolve => { accept = resolve; });
  const launch = service.startRun.bind(service);
  const start = vi.spyOn(service, "startRun").mockImplementationOnce(async request => {
    await delay;
    return launch(request);
  });
  mount(workItemLink(item.taskId));
  const input = await screen.findByLabelText<HTMLTextAreaElement>(t("wi.followUp"));
  fireEvent.change(input, { target: { value: "Compare indexes" } });
  fireEvent.click(screen.getByLabelText(t("wi.continueResearch")));
  fireEvent.keyDown(input, { key: "Enter" });
  await waitFor(() => expect(start).toHaveBeenCalledTimes(1));
  expect(start.mock.calls[0]![0].metadata?.project_research).toMatchObject({
    task_id: item.taskId, collaborative: true, fresh: true, allow_flash: false, query_kinds: ["mechanism"],
  });
  fireEvent.change(input, { target: { value: "Keep typing" } });
  await act(async () => { accept(); });
  await screen.findByText("演示调研摘要 · Compare indexes");
  expect(screen.getByLabelText<HTMLTextAreaElement>(t("wi.followUp")).value).toBe("Keep typing");
  expect(screen.getByLabelText<HTMLInputElement>(t("wi.continueResearch")).checked).toBe(false);
  expect(revise).not.toHaveBeenCalled();
  expect(start).toHaveBeenCalledTimes(1);
  const after = await read(item);
  expect(after.item.allowedPaths).toEqual(["src"]);
  expect(after.item.verificationCommand).toBe("npm test");
  expect(after.verifications).toEqual(before.verifications);
});

async function answeredPlan() {
  const { service, mount } = await setup();
  await service.updateSettings({ codexExternalAccess: false });
  const read = service.getWorkItem.bind(service);
  vi.spyOn(service, "getWorkItem").mockImplementation(async request => {
    const detail = await read(request);
    if (detail.plan) detail.plan.paths = [];
    if (detail.plan?.prompt === "New layout") detail.plan.questions = [
      { question: "主题？", options: ["浅色", "深色"], default: "浅色" },
      { question: "布局？", options: ["单栏", "双栏"], default: "单栏" },
    ];
    return detail;
  });
  const confirm = vi.spyOn(service, "confirmWorkItem");
  const dispatch = vi.spyOn(service, "startWorkItem");
  mount();
  await screen.findByRole("option", { name: /Project A/ });
  fireEvent.change(screen.getByLabelText(t("wi.idea")), { target: { value: "New layout" } });
  fireEvent.change(screen.getByLabelText(t("wi.repo")), { target: { value: "repo-a" } });
  fireEvent.click(screen.getByLabelText(t("wi.researchOpt")));
  fireEvent.click(screen.getByLabelText(t("wi.skillsOpt")));
  fireEvent.click(screen.getByLabelText(t("wi.planOpt")));
  fireEvent.change(screen.getByLabelText(t("wi.planner")), { target: { value: "local" } });
  fireEvent.click(button(t("wi.researchPlan")));
  await screen.findByText(t("wi.questions"));
  expect((screen.getByRole("radio", { name: /浅色/ }) as HTMLInputElement).checked).toBe(true);
  fireEvent.click(screen.getByRole("radio", { name: "深色" }));
  const note = screen.getByLabelText("主题？ " + t("wi.answerNote"));
  fireEvent.change(note, { target: { value: " 低对比 " } });
  expect(fireEvent.keyDown(note, { key: "Enter" })).toBe(false);
  expect(confirm).not.toHaveBeenCalled();
  fireEvent.change(screen.getByLabelText(t("wi.direction")), { target: { value: "保留导航" } });
  const answers = "- 主题？ 深色 — 低对比\n- 布局？ 单栏\n- " + t("wi.extra") + " — 保留导航";
  return { service, read, confirm, dispatch, answers };
}

test("plan confirmation carries recommended choices, overrides and notes separately from the approved plan", async () => {
  const { service, read, confirm, answers } = await answeredPlan();
  await screen.findByText(t("wi.offline"));
  expect(screen.getByLabelText<HTMLTextAreaElement>(t("wi.paths")).value).toBe(".");
  const settings = render(<MemoryRouter><GlobalSettings service={service} sessionId="omni" onClose={() => {}} /></MemoryRouter>);
  fireEvent.click(await screen.findByLabelText(t("settings.codex-external")));
  fireEvent.click(button(t("settings.codex-save")));
  await screen.findByText(t("wi.external"));
  settings.unmount();
  fireEvent.click(button(t("wi.confirmWork")));
  await screen.findByText(t("wi.passed"));
  const request = confirm.mock.calls[0]![0];
  expect(request.allowedPaths).toEqual(["."]);
  expect(request.goal).not.toContain("深色");
  expect(request.clarifications).toBe(answers);
  expect((await read(request)).item.goal).toBe(request.goal + "\n\n### 用户开工前确认\n" + request.clarifications);
});

test("research again saves the answers and opens a fresh plan without dispatching Codex", async () => {
  const { service, read, confirm, dispatch, answers } = await answeredPlan();
  const [item] = await service.listWorkItems();
  const revise = vi.spyOn(service, "reviseWorkItemGoal");
  const start = vi.spyOn(service, "startRun");
  const newGoal = "New layout\n\n### " + t("wi.confirmedAnswers") + "\n" + answers;
  fireEvent.click(button(t("wi.researchAgain")));
  await waitFor(() => expect(document.querySelector(".wi-plan-body")?.textContent).toContain("低对比"));
  expect(revise).toHaveBeenCalledExactlyOnceWith({
    taskId: item!.taskId, workspaceId: "repo-a", newGoal, revisionNote: item!.nextStep,
  });
  expect(start).toHaveBeenCalledExactlyOnceWith({
    sessionId: item!.sessionId, originPlanet: "sun", requestText: newGoal,
    metadata: { project_plan: { task_id: item!.taskId, research: true, skills: true, examples: false, fresh: true, clarified: true, planner: "local" } },
  });
  expect((await read(item!)).item.goal).toBe(newGoal);
  expect(screen.queryByText(t("wi.questions"))).toBeNull();
  expect(confirm).not.toHaveBeenCalled();
  expect(dispatch).not.toHaveBeenCalled();
});

test("W1 W2 keep the submitted request and confirmation visible until admission", async () => {
  const { service, mount } = await setup();
  const real = service.startRun.bind(service);
  let release!: () => void;
  const delay = new Promise<void>(resolve => { release = resolve; });
  vi.spyOn(service, "startRun").mockImplementationOnce(async r => { await delay; return real(r); });
  vi.spyOn(service, "startWorkItem").mockImplementation(() => new Promise(() => {}));
  await brief(mount);
  fireEvent.click(screen.getByLabelText(t("wi.planOpt")));
  fireEvent.click(button(t("wi.prepare")));
  await screen.findByText(t("wi.requestPlan"));
  release();
  fireEvent.click(await screen.findByRole("button", { name: t("wi.confirmWork") }));
  await screen.findByText(t("wi.launching"));
});

test("W3 slow artifacts do not hold progress and their failure keeps evidence", async () => {
  const { service, ctx } = await setup();
  const handle = await service.startRun({ sessionId: "item-demo", requestText: "Build" });
  let reject!: () => void;
  vi.spyOn(service, "listArtifacts").mockImplementation(() => new Promise((_, fail) => { reject = () => fail(new Error("offline")); }));
  vi.spyOn(service, "readEvents").mockResolvedValueOnce([{
    ...handle, eventId: "p", sequenceNumber: 1, eventType: "project.progress", timestamp: "now",
    runRevision: 1, payload: { stage: "prepared" },
  }]).mockResolvedValue([]);
  render(<WorkItemResult ctx={ctx} attempt={handle} />);
  await screen.findByText(t("wi.prepared"));
  reject();
  await screen.findByText(t("wi.artifactError"));
  expect(screen.getByText(t("wi.prepared"))).toBeTruthy();
});

test.each([
  ["pending", "", "wi.waiting"], ["blocked", "prepared", "wi.block"], ["active", "trial", "wi.playing"],
  ["active", "review", "wi.trialOutcome"], ["active", "candidate", "wi.candidateReady"],
] as const)("Work header and rail agree for %s / %s", async (status, stage, key) => {
  const { service, mount } = await setup();
  const item = await service.createWorkItem({ originalText: "Undo" });
  await service.confirmWorkItem({ taskId: item.taskId, goal: "Undo", workspaceId: "repo-a", allowedPaths: ["."], verificationCommand: "pytest" });
  await service.startWorkItem({ taskId: item.taskId, approvedModel: "codex" });
  const detail = await service.getWorkItem(item);
  const run = detail.runs[0]!;
  const snapshot = await service.getRun(run);
  detail.verifications = [];
  detail.runs = [{ ...run, status, progress: { stage, calls: 0, files: [], plan: "", parent: "", commit: "", error: "", detail: "", retryAt: "" } }];
  vi.spyOn(service, "getWorkItem").mockResolvedValue(detail);
  vi.spyOn(service, "getRun").mockResolvedValue({ ...snapshot, status, output: undefined });
  vi.spyOn(service, "readEvents").mockResolvedValue([]);
  mount(workItemLink(item.taskId));
  await waitFor(() => expect(document.querySelector(".wi-rail [aria-current=page] em")?.textContent).toBe(t(key)));
  expect(document.querySelector(".wi-running-wave")?.textContent).toContain(t(key));
});

test("Chat shows one pending Work badge per task, excluding schedule failures", async () => {
  const { service, mount } = await setup();
  const item = await service.createWorkItem({ originalText: "Undo" });
  await service.requestWorkItemScope({ taskId: item.taskId });
  mount("/w/sun?tab=chat");
  expect((await screen.findByLabelText(t("wi.awaitDecision"))).textContent).toContain("1");
});

test("a candidate without a check never promises verification", async () => {
  const { stageLabel } = await import("../../src/workspaces/sun/workItemStatus");
  expect(stageLabel("candidate", "")).toBe(t("wi.trialWaiting"));
  expect(stageLabel("verifying", "pytest")).toBe(t("wi.verifyNow"));
});

async function interactive(action: string, params: Record<string, unknown>, awaiting = false) {
  const { service, mount } = await setup();
  const item = await service.createWorkItem({ originalText: "design" });
  await service.confirmWorkItem({ taskId: item.taskId, goal: "design", workspaceId: "repo-a", allowedPaths: ["src"] });
  await service.startWorkItem({ taskId: item.taskId, approvedModel: "codex" });
  const detail = await service.getWorkItem(item);
  const run = detail.runs[0]!;
  const snapshot = await service.getRun(run);
  run.status = awaiting ? "completed" : "blocked";
  detail.verifications = [];
  if (awaiting) run.progress = { ...run.progress!, stage: "awaiting_reply", detail: "A or B?", files: [] };
  vi.spyOn(service, "getWorkItem").mockResolvedValue(detail);
  vi.spyOn(service, "getRun").mockResolvedValue({ ...snapshot, status: run.status });
  vi.spyOn(service, "listApprovals").mockResolvedValue([{ approvalId: "a", runId: run.runId, action, params,
    status: "PENDING", riskLevel: "R1", scope: item.taskId, decidedAt: "", decidedBy: "", createdAt: "now" }]);
  const decide = vi.spyOn(service, "decideApproval");
  const confirm = vi.spyOn(service, "confirmWorkItem");
  const follow = vi.spyOn(service, "continueWorkItem");
  mount(workItemLink(item.taskId));
  return { decide, confirm, follow, item, run };
}

test("Work answers choices, free text and a private field in the same run", async () => {
  const { decide, run } = await interactive("codex.user_input", { questions: [
    { id: "color", header: "Theme", question: "Color?", options: [{ label: "Blue", description: "Cool" }] },
    { id: "note", header: "Note", question: "Extra?", isOther: true, options: [{ label: "Default" }] },
    { id: "private", header: "Private", question: "Secret?", isSecret: true },
  ] });
  fireEvent.click(await screen.findByLabelText(/Blue/));
  fireEvent.click(screen.getByLabelText(t("wi.otherAnswer")));
  fireEvent.change(screen.getByLabelText("Extra?"), { target: { value: "Sky" } });
  const secret = screen.getByLabelText("Secret?");
  expect(secret.getAttribute("type")).toBe("password");
  fireEvent.change(secret, { target: { value: "test" } });
  fireEvent.click(button(t("wi.replyContinue")));
  await waitFor(() => expect(decide).toHaveBeenCalledWith({
    sessionId: run.sessionId, runId: run.runId, approvalId: "a", decision: "approve",
    response: { answers: { color: { answers: ["Blue"] }, note: { answers: ["Sky"] }, private: { answers: ["test"] } } },
  }));
});

test.each([
  ["codex.command", "wi.allowOnce", "approve", "once"],
  ["codex.permissions", "wi.allowSession", "approve", "session"],
  ["codex.file_change", "wi.declineAction", "deny", "decline"],
  ["codex.command", "wi.cancelTurn", "deny", "cancel"],
] as const)("Work %s %s responds without starting another run", async (action, label, decision, mode) => {
  const { decide, follow } = await interactive(action, { reason: "Read docs" });
  await screen.findByText("Read docs");
  fireEvent.click(button(t(label)));
  expect(decide).toHaveBeenCalledWith(expect.objectContaining({ decision, response: { mode } }));
  expect(follow).not.toHaveBeenCalled();
});

test("plain Codex answer offers project-wide continuation", async () => {
  const { item, confirm, follow } = await interactive("", {}, true);
  fireEvent.click(await screen.findByRole("button", { name: t("wi.widenScope") }));
  expect(confirm).toHaveBeenCalledWith(expect.objectContaining({ taskId: item.taskId, allowedPaths: ["."] }));
  await waitFor(() => expect(follow).toHaveBeenCalledTimes(1));
});

test("Work timeline renders triaging, research brief, and research rework events", async () => {
  const { ctx, service } = await setup();
  const handle = await service.startRun({ sessionId: "item-plan-ev", requestText: "Optimize game" });
  const run = await service.getRun(handle);
  vi.spyOn(service, "getRun").mockResolvedValue({ ...run, status: "completed" });
  const events: [string, Record<string, unknown>][] = [
    ["project.triaging", {}],
    ["project.research_plan", { public_topic: "HTML5 2D pixel HUD" }],
    ["project.research_rework", { attempt: 1, reason: "偏题到了 Unity 3D" }],
  ];
  vi.spyOn(service, "readEvents").mockResolvedValueOnce(events.map(([eventType, payload], i) => ({
    tenantId: run.tenantId, sessionId: run.sessionId, runId: run.runId, eventId: String(i),
    sequenceNumber: i + 1, eventType, payload, runRevision: 1, timestamp: run.createdAt,
  }))).mockResolvedValue([]);
  render(<WorkItemResult ctx={ctx} attempt={{ ...run, status: "completed" }} />);
  await screen.findByText(t("wi.triaging"));
  expect(screen.getByText(t("wi.researchBrief", { topic: "HTML5 2D pixel HUD" }))).toBeTruthy();
  expect(screen.getByText(t("wi.researchRework", { attempt: 1, reason: "偏题到了 Unity 3D" }))).toBeTruthy();
});

test("clarify phase hides scope settings and submits clarified plan request without confirming", async () => {
  const { service, mount } = await setup();
  const item = await service.createWorkItem({ originalText: "优化一下这款游戏", workspaceId: "repo-a" });
  const base = await service.getWorkItem(item);
  vi.spyOn(service, "getWorkItem").mockResolvedValue({
    ...base,
    plan: {
      runId: "plan-clarify-1",
      sessionId: item.sessionId,
      status: "completed",
      phase: "clarify",
      text: "这是一个 2D Canvas 像素游戏，页面较简陋。",
      prompt: "优化一下这款游戏",
      options: { research: true, skills: false, examples: false, planner: "deepseek-flash" },
      paths: [],
      command: "",
      questions: [{ question: "首要优化方向？", options: ["画面与页面", "玩法"], default: "画面与页面" }],
    },
  });
  const confirm = vi.spyOn(service, "confirmWorkItem");
  const startRun = vi.spyOn(service, "startRun");
  mount(workItemLink(item.taskId));
  await screen.findByText(t("wi.clarifyTitle"));
  expect(screen.queryByText(t("wi.scopeSettings"))).toBeNull();
  expect(screen.queryByText(t("wi.confirmWork"))).toBeNull();
  fireEvent.change(screen.getByLabelText(t("wi.direction")), { target: { value: "主要是优化页面" } });
  fireEvent.click(button(t("wi.clarifySubmit")));
  await waitFor(() => expect(startRun).toHaveBeenCalledWith(expect.objectContaining({
    metadata: expect.objectContaining({
      project_plan: expect.objectContaining({ task_id: item.taskId, clarified: true, research: true,
        previous_plan_run_id: "plan-clarify-1", reuse_research: true }),
    }),
  })));
  expect(confirm).not.toHaveBeenCalled();
});

test("a paused draft can only be updated, never dispatched", async () => {
  const { service, mount } = await setup();
  const item = await service.createWorkItem({ originalText: "优化游戏", workspaceId: "repo-a" });
  const base = await service.getWorkItem(item);
  vi.spyOn(service, "getWorkItem").mockResolvedValue({ ...base,
    plan: { runId: "pending-review", sessionId: item.sessionId, status: "completed", phase: "pause",
      text: "已保留草案，需确认存档风险", prompt: "优化游戏", paths: [], command: "", questions: [] },
  });
  const confirm = vi.spyOn(service, "confirmWorkItem");
  const start = vi.spyOn(service, "startRun");
  mount(workItemLink(item.taskId));
  await screen.findByText(t("wi.planPaused"));
  expect(screen.queryByText(t("wi.confirmWork"))).toBeNull();
  fireEvent.click(button(t("wi.updatePlan")));
  await waitFor(() => expect(start).toHaveBeenCalledWith(expect.objectContaining({
    metadata: expect.objectContaining({ project_plan: expect.objectContaining({
      previous_plan_run_id: "pending-review", reuse_research: true }) }),
  })));
  expect(confirm).not.toHaveBeenCalled();
});

test("Confirmation supports direct Markdown editing and keeps start vs update plan independent", async () => {
  const { service, mount } = await setup();
  const item = await service.createWorkItem({ originalText: "美化页面", workspaceId: "repo-a" });
  const base = await service.getWorkItem(item);
  const planDetail = {
    ...base,
    plan: {
      runId: "plan-edit-1",
      localAssetManifest: "private-tile.png",
      sessionId: item.sessionId,
      status: "completed" as const,
      phase: "plan" as const,
      text: "1. 重做布局\n2. 删除冗余文案",
      prompt: "美化页面",
      options: { research: false, skills: false, examples: false, planner: "deepseek-flash" },
      paths: ["."],
      command: "",
      questions: [{ question: "风格？", options: ["像素暗色", "浅色"], default: "像素暗色" }],
    },
  };
  vi.spyOn(service, "getWorkItem").mockResolvedValue(planDetail);
  const confirm = vi.spyOn(service, "confirmWorkItem");
  const startWork = vi.spyOn(service, "startWorkItem");
  const startRun = vi.spyOn(service, "startRun");
  const revise = vi.spyOn(service, "reviseWorkItemGoal");
  mount(workItemLink(item.taskId));

  fireEvent.click(await screen.findByRole("button", { name: t("wi.editMarkdown") }));
  const editor = screen.getByLabelText(t("wi.planMarkdownLabel")) as HTMLTextAreaElement;
  expect(screen.getByText("private-tile.png")).toBeTruthy();
  expect(editor.value).toBe("1. 重做布局\n2. 删除冗余文案");
  fireEvent.change(editor, { target: { value: "1. 只重做首页布局" } });
  fireEvent.change(screen.getByLabelText(t("wi.direction")), { target: { value: "顺便改按钮颜色" } });

  // Clicking "Update plan with edits" triggers revise_plan without confirming/starting Codex
  fireEvent.click(button(t("wi.updatePlan")));
  await waitFor(() => expect(startRun).toHaveBeenCalledWith(expect.objectContaining({
    metadata: expect.objectContaining({
      project_plan: expect.objectContaining({
        task_id: item.taskId, revise_plan: true, previous_plan_run_id: "plan-edit-1", clarified: true,
      }),
    }),
  })));
  expect(revise).toHaveBeenCalledWith(expect.objectContaining({
    newGoal: expect.stringContaining("1. 只重做首页布局"),
  }));
  expect(confirm).not.toHaveBeenCalled();

  expect(JSON.stringify([revise.mock.calls, startRun.mock.calls])).not.toContain("private-tile.png");

  // Remount on the confirmation card: editing Markdown and clicking "Start with current plan"
  // confirms the edited Markdown directly without forcing a replan.
  cleanup();
  mount(workItemLink(item.taskId));
  fireEvent.click(await screen.findByRole("button", { name: t("wi.editMarkdown") }));
  fireEvent.change(screen.getByLabelText(t("wi.planMarkdownLabel")), { target: { value: "1. 只重做首页布局" } });
  fireEvent.change(screen.getByLabelText(t("wi.direction")), { target: { value: "顺便改按钮颜色" } });
  fireEvent.click(button(t("wi.confirmWork")));
  await waitFor(() => expect(confirm).toHaveBeenCalledWith(expect.objectContaining({
    taskId: item.taskId,
    planRunId: "plan-edit-1",
    goal: "1. 只重做首页布局",
    clarifications: expect.stringContaining("顺便改按钮颜色"),
  })));
  await waitFor(() => expect(startWork).toHaveBeenCalledTimes(1));
});

test("delivery card clearly distinguishes unadopted vs applied-to-folder status", async () => {
  const { ctx, service } = await setup();
  const handle = await service.startRun({ sessionId: "item-adopt-badge", requestText: "Polish UI" });
  const run = await service.getRun(handle);
  vi.spyOn(service, "getRun").mockResolvedValue({ ...run, status: "completed" });
  vi.spyOn(service, "readEvents").mockResolvedValue([]);
  const receipt = { runId: run.runId, command: "", exitCode: 0, baseCommit: "base", candidateCommit: "sha", checkedAt: "now" };

  const { rerender } = render(<WorkItemResult ctx={ctx} attempt={{ ...run, status: "completed" }} receipt={receipt} adopted={false} />);
  await screen.findByText(t("wi.unadopted"));
  expect(screen.queryByText(t("wi.appliedToFolder"))).toBeNull();

  rerender(<WorkItemResult ctx={ctx} attempt={{ ...run, status: "completed" }} receipt={receipt} adopted={true} />);
  await screen.findByText(t("wi.appliedToFolder"));
  expect(screen.queryByText(t("wi.unadopted"))).toBeNull();
});

test.each([".", "project.godot"])("delivery card exposes manual visual review and Before/After comparison for %s", async entry => {
  const { service, mount } = await setup();
  const item = await service.createWorkItem({ originalText: "优化游戏界面" });
  await service.confirmWorkItem({
    taskId: item.taskId, goal: "优化游戏界面", workspaceId: "repo-a", allowedPaths: [entry],
    verificationCommand: "pytest", aeliaManaged: false,
  });
  await service.startWorkItem({ taskId: item.taskId, approvedModel: "codex" });
  const detail = await service.getWorkItem(item);
  const codingRun = detail.runs[0]!;
  const startWork = vi.spyOn(service, "startWorkItem");

  // 1) Before visual review exists, manual "视觉审图" button is visible for the confirmed scope
  mount(workItemLink(item.taskId));
  fireEvent.click(await screen.findByRole("button", { name: t("wi.visualReview") }));
  await waitFor(() => expect(startWork).toHaveBeenCalledWith(expect.objectContaining({
    taskId: item.taskId, trialRunId: codingRun.runId, approvedModel: "codex",
  })));

  // 2) Once visual review finishes (and is newer than codingRun in detail.runs),
  //    the main delivery card stays on codingRun, renders Before/After 2x2 images, and offers visual rework.
  cleanup();
  startWork.mockClear();
  const trialRun = {
    runId: "run-visual-1",
    sessionId: codingRun.sessionId,
    status: "failed" as const,
    updatedAt: "2026-12-31T01:00:00Z",
    progress: {
      stage: "review", visualDecision: "fix", calls: 0, files: [], plan: "", parent: "", commit: detail.verifications[0]!.candidateCommit,
      error: "", detail: "首屏按钮文字重叠，请下移 16px", retryAt: "", trial: codingRun.runId,
    },
  };
  vi.spyOn(service, "getWorkItem").mockResolvedValue({
    ...detail,
    runs: [trialRun, codingRun],
  });
  const realGetRun = service.getRun.bind(service);
  vi.spyOn(service, "getRun").mockImplementation(async req => {
    if (req.runId === trialRun.runId) {
      return {
        tenantId: "t", sessionId: trialRun.sessionId, runId: trialRun.runId, status: "failed",
        requestId: "visual-review", requestText: "视觉审图", revision: 1,
        createdAt: "now", updatedAt: trialRun.updatedAt,
        completedWorkflows: [], pendingWorkflows: [], workflows: [], conversation: [],
        output: { runId: trialRun.runId, revision: 1, createdAt: trialRun.updatedAt,
          text: "### 视觉审图发现需修复的明显缺陷\n\n首屏按钮文字重叠", evidenceIds: [], artifactIds: [] },
      };
    }
    return realGetRun(req);
  });
  vi.spyOn(service, "listArtifacts").mockImplementation(async req => {
    if (req.runId === trialRun.runId) {
      return ["before_initial", "after_initial", "before_middle", "after_middle", "before_active", "after_active"].map(role => ({
        artifactId: `visual-${role}-${trialRun.runId}`, runId: trialRun.runId,
        type: "text" as const, displayName: role.replace("_", "-") + ".png",
        reference: `artifact://t/${trialRun.runId}/visual-${role}-${trialRun.runId}`,
        digest: "sha", size: 8, exists: true, verified: true, createdRevision: 1, createdAt: trialRun.updatedAt,
      }));
    }
    return [];
  });
  vi.spyOn(service, "readArtifactPreview").mockImplementation(async ({ artifactId }) => ({
    artifactId, result: "ok", mime: "image/png", dataB64: "iVBORw0KGgo=", size: 8, stale: false,
  }));

  mount(workItemLink(item.taskId));
  await screen.findByText(t("wi.visualCompare"));
  await waitFor(() => expect(document.querySelectorAll(".wi-visual-cell img")).toHaveLength(6));
  expect(screen.getByText(/首屏按钮文字重叠/)).toBeTruthy();

  fireEvent.click(screen.getByRole("button", { name: t("wi.visualRework") }));
  // Direct mode opens authorization bar before calling startWorkItem
  fireEvent.click(await screen.findByRole("button", { name: t("wi.authorize") }));
  await waitFor(() => expect(startWork).toHaveBeenCalledWith(expect.objectContaining({
    taskId: item.taskId,
    feedbackRunId: codingRun.runId,
    visualFeedback: "首屏按钮文字重叠，请下移 16px",
  })));
});
