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
  fireEvent.click(button(t("wi.capture")));
  await screen.findByRole("region", { name: t("wi.detail") });
  await waitFor(() => expect(document.querySelector("blockquote")?.textContent).toBe("  Repair search  "));
  expect(pending("Another idea")).toBeUndefined();
  expect(dispatch).not.toHaveBeenCalled();
  fireEvent.click(button(t("wi.begin")));
  await screen.findByLabelText(t("wi.repo"));
  fireEvent.change(screen.getByLabelText(t("wi.repo")), { target: { value: "repo-a" } });
  fireEvent.change(screen.getByLabelText(t("wi.goal")), { target: { value: "Fix the index" } });
  fireEvent.change(screen.getByLabelText(t("wi.paths")), { target: { value: "src/index.py\ntests/test_index.py" } });
  fireEvent.change(screen.getByLabelText(t("wi.command")), { target: { value: "pytest -q" } });
  fireEvent.click(button(t("wi.confirm")));
  fireEvent.click(await screen.findByRole("button", { name: t("wi.dispatch") }));
  expect(dispatch).not.toHaveBeenCalled();
  fireEvent.click(button(t("common.cancel")));
  expect(dispatch).not.toHaveBeenCalled();
  fireEvent.click(button(t("wi.dispatch")));
  fireEvent.click(button(t("wi.authorize")));
  await screen.findByText(t("wi.passed"));
  const [item] = (await service.listWorkItems()).filter((i) => i.taskId !== first.taskId);
  expect(item!.allowedPaths).toEqual(["src/index.py", "tests/test_index.py"]);
  expect(dispatch).toHaveBeenCalledWith({ approvedModel: "gpt-6-luna/max", taskId: item!.taskId, requestId: expect.any(String) });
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
  fireEvent.click(button(t("wi.continue")));
  fireEvent.click(button(t("wi.authorize")));
  await waitFor(async () => expect((await service.getWorkItem(item!)).runs).toHaveLength(2));
  const receipts = (await service.getWorkItem(item!)).verifications;
  expect(receipts[0]!.baseCommit).toBe(receipts[1]!.candidateCommit);
  expect((await service.getWorkItem(first)).runs).toEqual([]);
});

test("a failed latest check cannot be adopted and viewing a previous commit loads that Run's evidence", async () => {
  const { service, mount } = await setup();
  const item = await service.createWorkItem({ originalText: "Fix result" });
  await service.confirmWorkItem({ taskId: item.taskId, goal: "Fix", workspaceId: "repo-a", allowedPaths: ["src"], verificationCommand: "pytest" });
  const old = await service.startWorkItem({taskId: item.taskId, approvedModel: "gpt-6-luna/max"});
  await service.adoptWorkItemVersion({ taskId: item.taskId, verificationRunId: old.runId });
  const latest = await service.startWorkItem({taskId: item.taskId, approvedModel: "gpt-6-luna/max"});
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

test("Omni plans locally and imports the result only into the editable scope", async () => {
  const { service, ctx, mount } = await setup();
  const item = await service.createWorkItem({ originalText: "Card adventure" });
  const start = vi.fn();
  ctx.controller.startRun = start;
  const dispatch = vi.spyOn(service, "startWorkItem");
  const read = service.getWorkItem.bind(service);
  vi.spyOn(service, "getWorkItem").mockImplementation(async (request) => ({
    ...await read(request),
    plan: { runId: "plan-run", sessionId: "original-session", status: "completed", text: "Compare two builds" },
  }));
  mount();
  fireEvent.click(await screen.findByRole("link", { name: /Card adventure/ }));
  await screen.findByText("Compare two builds");
  fireEvent.click(button(t("wi.planRun")));
  expect(ctx.openRun).toHaveBeenCalledWith("plan-run", "original-session");
  fireEvent.click(button(t("wi.planStart")));
  expect(start).toHaveBeenCalledWith(expect.objectContaining({
    sessionId: "omni", originPlanet: "sun",
    metadata: { project_plan: { task_id: item.taskId, public_topic: "", flash_design_review: false } },
  }));
  await waitFor(() => expect((button(t("wi.begin")) as HTMLButtonElement).disabled).toBe(false));
  fireEvent.click(button(t("wi.begin")));
  const goal = await screen.findByLabelText(t("wi.goal")) as HTMLTextAreaElement;
  expect(goal.value).toBe("Card adventure");
  fireEvent.click(button(t("wi.planApply")));
  expect(goal.value).toBe("Card adventure\n\nCompare two builds");
  expect(dispatch).not.toHaveBeenCalled();
});

test("a managed item hands the decision to Aelia without one-shot approval", async () => {
  const { service, mount } = await setup();
  const item = await service.createWorkItem({ originalText: "Lantern adventure" });
  const dispatch = vi.spyOn(service, "startWorkItem");
  mount();
  fireEvent.click(await screen.findByRole("link", { name: /Lantern adventure/ }));
  fireEvent.click(await screen.findByRole("button", { name: t("wi.begin") }));
  fireEvent.change(await screen.findByLabelText(t("wi.repo")), { target: { value: "repo-a" } });
  fireEvent.change(screen.getByLabelText(t("wi.paths")), { target: { value: "game.html" } });
  fireEvent.change(screen.getByLabelText(t("wi.command")), { target: { value: "python verify.py" } });
  fireEvent.click(screen.getByLabelText(t("wi.manage")));
  fireEvent.click(button(t("wi.confirm")));
  fireEvent.click(await screen.findByRole("button", { name: t("wi.delegate") }));
  await waitFor(() => expect(dispatch).toHaveBeenCalledWith(expect.objectContaining({
    taskId: item.taskId, approvedModel: "aelia",
  })));
  expect(screen.queryByText(t("wi.authorize"))).toBeNull();
});

test("a saved candidate resumes verification without buying a coding attempt", async () => {
  const { service, mount } = await setup();
  const item = await service.createWorkItem({originalText:"Resume check"});
  const taskId = item.taskId;
  await service.confirmWorkItem({ taskId, goal:"Goal", workspaceId:"repo-a", allowedPaths:["src"], verificationCommand:"pytest" });
  const original = await service.startWorkItem({taskId, approvedModel:"gpt-6-luna/max"});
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

test("cloud roles require fresh planning consent after changing vendor", async () => {
  const { service, ctx, mount } = await setup();
  const item = await service.createWorkItem({ originalText: "Shop contrast" });
  const start = vi.fn();
  ctx.controller.startRun = start;
  mount();
  fireEvent.click(await screen.findByRole("link", { name: /Shop contrast/ }));
  fireEvent.change(await screen.findByLabelText(t("wi.planTopic")), { target: { value: "shop" } });
  const consent = screen.getByRole("checkbox", {name: new RegExp(t("wi.planFlash").slice(0, 7))}) as HTMLInputElement;
  fireEvent.click(consent);
  fireEvent.change(screen.getByLabelText(t("wi.planner")), { target: { value: "kimi-k3" } });
  expect(consent.checked).toBe(false);
  fireEvent.change(screen.getByLabelText(t("wi.coordinator")), { target: { value: "qwen3.8-max" } });
  fireEvent.click(consent);
  fireEvent.click(button(t("wi.planStart")));
  expect(start).toHaveBeenCalledWith(expect.objectContaining({metadata: {project_plan: {
    public_topic: "shop", task_id: item.taskId, planner: "kimi-k3", coordinator: "qwen3.8-max",
    flash_design_review: true, allow_ogrouter: true,
  }}}));
});

test("only the selected idea starts, and removing a requirement changes the handoff", async () => {
  const { service, mount } = await setup();
  const ideas = await Promise.all(["旅行相册和公开分享", "露营清单", "咖啡日记"].map(originalText =>
    service.createWorkItem({ originalText })));
  mount(workItemLink(ideas[0]!.taskId));
  fireEvent.click(await screen.findByRole("button", { name: t("wi.begin") }));
  const field = await screen.findByLabelText(t("wi.goal")) as HTMLTextAreaElement;
  fireEvent.change(field, { target: { value: "旅行相册" } });
  fireEvent.click(button("+ " + t("wi.outOfScope")));
  fireEvent.change(field, { target: { value: field.value + "不联网" } });
  fireEvent.click(button("+ " + t("wi.success")));
  fireEvent.change(field, { target: { value: field.value + "可离线打开" } });
  const goal = field.value;
  fireEvent.change(screen.getByLabelText(t("wi.repo")), { target: { value: "repo-a" } });
  fireEvent.change(screen.getByLabelText(t("wi.paths")), { target: { value: "src" } });
  fireEvent.change(screen.getByLabelText(t("wi.command")), { target: { value: "pytest" } });
  fireEvent.click(button(t("wi.confirm")));
  const card = await screen.findByRole("region", { name: t("wi.goalCard") });
  expect(card.textContent).toContain(goal);
  expect(card.textContent).not.toContain("公开分享");
  const started = (await service.listWorkItems()).filter(item => item.scopeRequested);
  expect(started.map(i => i.taskId)).toEqual([ideas[0]!.taskId]);
  expect(started[0]!.goal).toBe(goal);
});

test("G1 delivery card renders single card face, opens key outputs with folded gaps, and shows wave running state", async () => {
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
  const card = await screen.findByRole("region", { name: t("wi.deliveryCard") });
  // Collapsed card face shows only concise summary, gap count & cost
  expect(card.textContent).toContain("已核验 4 条原文事实");
  expect(card.textContent).toContain("¥0.0027");
  expect(screen.queryByRole("button", { name: t("wi.deliveryOpen") })).toBeNull();
  // Click card to expand key outputs only
  fireEvent.click(within(card).getByRole("button", { expanded: false }));
  expect(card.textContent).toContain("采用本地 Markdown 与 SQLite 索引分离架构");
  // Deduplicated gaps are folded inside <details> by default
  const gapsFold = card.querySelector<HTMLDetailsElement>(".wi-gaps-fold")!;
  expect(gapsFold.open).toBe(false);
  expect(gapsFold.querySelectorAll("li")).toHaveLength(1);
  expect(gapsFold.textContent).toContain("多端同步冲突");
  expect(gapsFold.textContent).not.toContain("建议下一轮查询");
  fireEvent.click(screen.getByRole("button", { name: t("wi.deliveryOpen") }));
  expect(ctx.openRun).toHaveBeenCalledWith("run-research-1", "sess-sun-1");
});

test("Omni work item shows pulsing running badge while active and starts collaborative research", async () => {
  const { service, ctx, mount } = await setup();
  const run = { runId: "research-1", sessionId: "omni", status: "active" };
  const startRun = vi.fn().mockImplementation(async () => {
    Object.assign(ctx, { runs: [run] });
    return run;
  });
  ctx.controller.startRun = startRun;
  const created = await service.createWorkItem({ originalText: "调研个人 Agent 协调架构" });
  mount(workItemLink(created.taskId));
  fireEvent.change(await screen.findByLabelText(t("wi.researchTopic")), { target: { value: "个人 Agent 协调架构与 Skills" } });
  fireEvent.change(screen.getByLabelText(t("wi.researchGoals")), { target: { value: "派工机制\n独立验收" } });
  fireEvent.click(screen.getByLabelText(t("wi.researchFlash")));
  fireEvent.click(screen.getByRole("button", { name: t("wi.researchStart") }));
  await waitFor(() => expect(startRun).toHaveBeenCalledWith({
    sessionId: "omni",
    originPlanet: "sun",
    requestText: t("wi.research"),
    metadata: {
      project_research: {
        task_id: created.taskId,
        public_topic: "个人 Agent 协调架构与 Skills",
        collaborative: true,
        allow_flash: true,
        goal_items: ["派工机制", "独立验收"],
      },
    },
  }));
  // Wave-gradient running indicator appears immediately when launched
  expect((await screen.findByRole("status")).textContent).toContain(t("wi.running"));
  expect((button(t("wi.researchStart")) as HTMLButtonElement).disabled).toBe(true);
});

test("a failed research submission leaves no phantom run, and restart is explicit", async () => {
  const { service, ctx, mount } = await setup();
  const start = vi.fn().mockRejectedValue(new Error("Rejected research"));
  ctx.controller.startRun = start;
  const item = await service.createWorkItem({ originalText: "游戏测试" });
  Object.assign(ctx, { runs: [{ runId: "unrelated", sessionId: "omni", status: "active" }] });
  mount(workItemLink(item.taskId));
  fireEvent.change(await screen.findByLabelText(t("wi.researchTopic")), { target: { value: "RPG" } });
  fireEvent.click(screen.getByLabelText(t("wi.researchFresh")));
  fireEvent.click(button(t("wi.researchStart")));
  await screen.findByText("Rejected research");
  expect(start.mock.calls[0]![0].metadata.project_research.fresh).toBe(true);
  expect(screen.queryByText(t("wi.running"))).toBeNull();
  expect((button(t("wi.researchStart")) as HTMLButtonElement).disabled).toBe(false);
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
  await service.startWorkItem({ taskId: item.taskId, approvedModel: "gpt-6-luna/max" });
  const detail = await service.getWorkItem(item);
  detail.runs = detail.runs.map((r, i) => i === 0 ? { ...r, status: "active" as never } : r);
  const stop = vi.spyOn(service, "stopWorkItem");
  vi.spyOn(service, "getWorkItem").mockResolvedValue(detail);
  mount(workItemLink(item.taskId));
  fireEvent.click(await screen.findByRole("button", { name: t("wi.stop-item") }));
  await waitFor(() => expect(stop).toHaveBeenCalledWith({ taskId: item.taskId }));
});

test("delivery card submit of a one-line follow-up calls continueWorkItem", async () => {
  const { service, mount } = await setup();
  const item = await service.createWorkItem({ originalText: "research delivery" });
  await service.confirmWorkItem({ taskId: item.taskId, goal: "Research", workspaceId: "repo-a", allowedPaths: ["src"], verificationCommand: "pytest" });
  const detail = await service.getWorkItem(item);
  detail.delivery = {
    runId: "run-delivery", sessionId: item.sessionId, status: "completed",
    summary: "公开调研「锁机制」：已核验 3 条原文事实", factsCount: 3, skillsCount: 0,
    gaps: [], costMicroCny: 800, nextStep: "", reportText: "",
  };
  vi.spyOn(service, "getWorkItem").mockResolvedValue(detail);
  const cont = vi.spyOn(service, "continueWorkItem");
  mount(workItemLink(item.taskId));
  fireEvent.click(await screen.findByText(/公开调研「锁机制」/));
  const input = await screen.findByLabelText(t("wi.continue-placeholder"));
  fireEvent.change(input, { target: { value: "再补一轮部署方式的调研" } });
  fireEvent.click(button(t("wi.continue-send")));
  await waitFor(() => expect(cont).toHaveBeenCalledWith(expect.objectContaining({
    taskId: item.taskId, instruction: "再补一轮部署方式的调研",
  })));
});
