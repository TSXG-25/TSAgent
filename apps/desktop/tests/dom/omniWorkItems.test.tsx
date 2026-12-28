// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { HashRouter, MemoryRouter } from "react-router-dom";
import { afterEach, expect, test, vi } from "vitest";
import SunWorkspace from "../../src/workspaces/sun/SunWorkspace";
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
  const dispatch = vi.spyOn(service, "startWorkItem");
  const adopt = vi.spyOn(service, "adoptWorkItemVersion");
  const mounted = mount();
  await screen.findByRole("link", { name: /Another idea/ });
  fireEvent.change(screen.getByLabelText(t("wi.idea")), { target: { value: "  Repair search  " } });
  expect(button(t("wi.prepare")).hasAttribute("disabled")).toBe(true);
  await screen.findByRole("option", { name: /Project A/ });
  fireEvent.change(screen.getByLabelText(t("wi.repo")), { target: { value: "repo-a" } });
  fireEvent.click(button(t("wi.prepare")));
  await screen.findByText(t("wi.reviewPlan"));
  await screen.findByText(t("wi.codex-default") + " · max");
  expect(pending("Another idea")).toBeUndefined();
  expect(dispatch).not.toHaveBeenCalled();
  fireEvent.click(screen.getByLabelText(t("wi.manage")));
  fireEvent.change(screen.getByLabelText(t("wi.paths")), { target: { value: "src/index.py\ntests/test_index.py" } });
  fireEvent.change(screen.getByLabelText(t("wi.command")), { target: { value: "pytest -q" } });
  fireEvent.click(button(t("wi.confirmWork")));
  await screen.findByText(t("wi.passed"));
  const [item] = (await service.listWorkItems()).filter((i) => i.taskId !== first.taskId);
  expect(item!.allowedPaths).toEqual(["src/index.py", "tests/test_index.py"]);
  expect(dispatch).toHaveBeenCalledWith({ approvedModel: "codex", taskId: item!.taskId, requestId: expect.any(String) });
  const { runs } = await service.getWorkItem(item!);
  const runId = runs[0]!.runId;
  fireEvent.click(await screen.findByRole("button", { name: t("wi.open-mars") }));
  expect(ctx.openRun).toHaveBeenCalledWith(runId, item!.sessionId, { planet: "mars" });
  fireEvent.click(button(t("wi.adopt")));
  await screen.findByText(t("wi.adopted-base"));
  expect(adopt).toHaveBeenCalledWith({ taskId: item!.taskId, verificationRunId: runId });
  fireEvent.click(button(t("wi.edit")));
  fireEvent.change(screen.getByLabelText(t("wi.next")), { target: { value: "Review indexing" } });
  fireEvent.click(button(t("wi.save")));
  await screen.findByText("Review indexing");
  mounted.unmount();
  mount(workItemLink(item!.taskId));
  await screen.findByText(t("wi.adopted-base"));
  fireEvent.click(button(t("wi.improve")));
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
  fireEvent.click(document.querySelector(".omni-pending summary")!);
  fireEvent.click(within(pending("Fix result")!).getByRole("button", { name: t("wi.reviewed") }));
  await waitFor(() => expect(pending("Fix result")).toBeUndefined());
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

test("preparation is optional, planning is mandatory and starts inside Work", async () => {
  const { service, mount } = await setup();
  const plan = vi.spyOn(service, "startRun");
  const run = vi.spyOn(service, "startWorkItem");
  await brief(mount);
  fireEvent.click(screen.getByLabelText(t("wi.researchOpt")));
  fireEvent.click(screen.getByLabelText(t("wi.skillsOpt")));
  fireEvent.click(button(t("wi.prepare")));
  await screen.findByText(t("wi.reviewPlan"));
  const [item] = await service.listWorkItems();
  expect(plan).toHaveBeenCalledWith(expect.objectContaining({ sessionId: item!.sessionId, requestText: "Repair index",
    metadata: { project_plan: { task_id: item!.taskId, research: true, skills: true, examples: false } } }));
  expect(run).not.toHaveBeenCalled();
  fireEvent.click(button(t("wi.confirmWork")));
  await waitFor(() => expect(run).toHaveBeenCalledWith(expect.objectContaining({ approvedModel: "aelia" })));
});

test("improving a candidate uses its commit without adopting it", async () => {
  const { service, mount } = await setup();
  const adopt = vi.spyOn(service, "adoptWorkItemVersion");
  await brief(mount);
  fireEvent.click(button(t("wi.prepare")));
  fireEvent.click(await screen.findByRole("button", { name: t("wi.confirmWork") }));
  fireEvent.click(await screen.findByRole("button", { name: t("wi.improve") }));
  fireEvent.change(screen.getByLabelText(t("wi.goal")), { target: { value: "Index titles too" } });
  fireEvent.click(button(t("wi.prepare")));
  await screen.findByText(t("wi.reviewPlan"));
  fireEvent.click(button(t("wi.confirmWork")));
  const [item] = await service.listWorkItems();
  await waitFor(async () => expect((await service.getWorkItem(item!)).runs).toHaveLength(2));
  const result = await service.getWorkItem(item!);
  expect(adopt).not.toHaveBeenCalled();
  expect(result.item.adoptedVerificationRunId).toBeNull();
  expect(result.runs[0]!.baseCommit).toBe(result.verifications[1]!.candidateCommit);
});

test("editing an older request rewinds to its own base and requires a fresh plan", async () => {
  const { service, mount } = await setup();
  const revise = vi.spyOn(service, "reviseWorkItemGoal");
  await brief(mount);
  fireEvent.click(button(t("wi.prepare")));
  fireEvent.click(await screen.findByRole("button", { name: t("wi.confirmWork") }));
  fireEvent.click(await screen.findByRole("button", { name: t("wi.adopt") }));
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
  expect(changed.runs).toHaveLength(1);
  expect(changed.plan?.prompt).toBe("Index only headings");
});

test("a saved candidate resumes verification without buying a coding attempt", async () => {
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
  fireEvent.click(await screen.findByRole("button",{name:t("wi.recheck")}));
  await waitFor(() => expect(launch).toHaveBeenCalledWith(expect.objectContaining({taskId, resumeRunId:original.runId})));
  expect(screen.queryByText(t("wi.quota"))).toBeNull();
});

test("cloud roles are explicitly enabled and require a public topic", async () => {
  const { service, mount } = await setup();
  const plan = vi.spyOn(service, "startRun");
  await brief(mount);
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
  fireEvent.click(button(t("wi.prepare")));
  await screen.findByText("offline");
  expect((screen.getByLabelText(t("wi.idea")) as HTMLTextAreaElement).value).toBe("Repair index");
  fireEvent.click(button(t("wi.prepare")));
  await screen.findByText(t("wi.reviewPlan"));
  expect(await service.listWorkItems()).toHaveLength(1);
});

test("Research is folded under project information and opens the original Run", async () => {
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
      reportText: [
        "# 协同调研报告：个人知识库",
        "| G1 | 存储格式 | 已覆盖 | qwen |",
        "| G2 | 多端同步冲突 | **缺失** | — |",
        "### 右栏 · 霄的建议（推断与取舍）",
        "1. **[霄的建议]** 采用本地 Markdown 与 SQLite 索引分离架构",
      ].join("\n"),
    },
  });
  mount(workItemLink(created.taskId));
  await screen.findByText(t("wi.projectInfo"));
  expect(screen.queryByText(/已核验 4 条原文事实/)).toBeNull();
  fireEvent.click(button(t("wi.deliveryReport")));
  expect(ctx.openRun).toHaveBeenCalledWith("run-research-1", "sess-sun-1");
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
  expect(screen.getByText("旅行清单")).toBeTruthy();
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
  vi.spyOn(service, "getWorkItem").mockResolvedValue(detail);
  mount(workItemLink(item.taskId));
  fireEvent.click(await screen.findByRole("button", { name: t("wi.pause") }));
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
  await waitFor(() => expect(start).toHaveBeenCalledWith({ sessionId: "omni", requestText: "How is the weather?",
    originPlanet: "sun", metadata: { chat_only: true } }));
  expect(list).not.toHaveBeenCalled();
  expect(screen.queryByLabelText(t("wi.repo"))).toBeNull();
});
