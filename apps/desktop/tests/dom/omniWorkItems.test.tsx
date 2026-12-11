// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, expect, test, vi } from "vitest";
import SunWorkspace from "../../src/workspaces/sun/SunWorkspace";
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
  await screen.findByText(t("wi.passed"));
  const [item] = (await service.listWorkItems()).filter((i) => i.taskId !== first.taskId);
  expect(item!.allowedPaths).toEqual(["src/index.py", "tests/test_index.py"]);
  expect(dispatch).toHaveBeenCalledWith({ taskId: item!.taskId, requestId: expect.any(String) });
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
  await waitFor(async () => expect((await service.getWorkItem(item!)).runs).toHaveLength(2));
  const receipts = (await service.getWorkItem(item!)).verifications;
  expect(receipts[0]!.baseCommit).toBe(receipts[1]!.candidateCommit);
  expect((await service.getWorkItem(first)).runs).toEqual([]);
});

test("a failed latest check cannot be adopted and viewing a previous commit loads that Run's evidence", async () => {
  const { service, mount } = await setup();
  const item = await service.createWorkItem({ originalText: "Fix result" });
  await service.confirmWorkItem({ taskId: item.taskId, goal: "Fix", workspaceId: "repo-a", allowedPaths: ["src"], verificationCommand: "pytest" });
  const old = await service.startWorkItem(item);
  await service.adoptWorkItemVersion({ taskId: item.taskId, verificationRunId: old.runId });
  const latest = await service.startWorkItem(item);
  const history = await service.getWorkItem(item);
  history.runs[0]!.status = "failed";
  history.verifications[0]!.exitCode = 1;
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
