// @vitest-environment jsdom
import { afterEach, expect, test, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, useLocation } from "react-router-dom";
import { loadPlanetSessions, savePlanetSessions } from "../../src/app/workstationScopes";
import App from "../../src/App";
import { t } from "../../src/app/i18n";
import { getWorkspaceRunId } from "../../src/app/workspaceSelection";
import { createMockRuns } from "../../src/mocks/runData";
import { MockAgentServiceClient } from "../../src/service/mockAgentService";

const probe = vi.hoisted(() => ({ service: null as MockAgentServiceClient | null }));
vi.mock("../../src/service/clientFactory", () => ({ createAgentServiceClient: () => probe.service }));
vi.mock("../../src/app/motionTier", () => ({ motionTier: () => "minimal" }));

Object.assign(Element.prototype, { scrollTo: vi.fn() });
afterEach(() => { cleanup(); localStorage.clear(); vi.unstubAllGlobals(); });

function RoutePath() {
  return <output aria-label="current route">{useLocation().pathname + useLocation().search}</output>;
}

test("Omni opens the owning workstation and approves in that Run's session", async () => {
  vi.stubGlobal("matchMedia", vi.fn(() => Object.assign(new EventTarget(), { matches: true })));
  const sessionId = "mars-approval-session";
  const run = { ...createMockRuns()[0]!, sessionId, originPlanet: "mars" };
  const service = probe.service = new MockAgentServiceClient([run]);
  const pending = (await service.listApprovals({ sessionId, status: "PENDING" }))[0]!;
  vi.spyOn(service, "listApprovals").mockImplementation(async (request) =>
    request.sessionId === sessionId && pending.status === "PENDING" ? [pending] : [],
  );
  const decide = vi.spyOn(service, "decideApproval").mockImplementation(async (request) => {
    pending.status = "APPROVED";
    return pending;
  });
  vi.spyOn(service, "listPendingItems").mockImplementation(async () => pending.status === "PENDING" ? [{
    kind: "approval",
    sessionId,
    runId: run.runId,
    title: pending.action,
    detail: pending.scope,
    approvalId: pending.approvalId,
    createdAt: pending.createdAt,
    scheduleId: "",
    fireId: "",
    planet: "mars",
  }] : []);

  const { container } = render(
    <MemoryRouter initialEntries={["/w/sun"]}><App /><RoutePath /></MemoryRouter>,
  );
  const pendingPanel = await waitFor(() => {
    const panel = container.querySelector<HTMLElement>(".omni-pending");
    expect(panel).not.toBeNull();
    return panel!;
  });
  fireEvent.click(within(pendingPanel).getByRole("button", { name: t("omni.pending-open") }));
  await waitFor(() => expect(screen.getByLabelText("current route").textContent).toBe("/w/mars"));
  expect(getWorkspaceRunId(service.identity.tenantId, sessionId, "mars")).toBe(run.runId);

  fireEvent.click(await screen.findByRole("button", { name: t("tray.approve-once") }));
  await waitFor(() => expect(decide).toHaveBeenCalledWith(expect.objectContaining({
    sessionId, runId: run.runId, approvalId: pending.approvalId, decision: "approve",
  })));
  await waitFor(() => expect(screen.queryByRole("button", { name: t("tray.approve-once") })).toBeNull());
});

test("the floating dock sends the workstation draft and leaves Omni's draft alone", async () => {
  vi.stubGlobal("matchMedia", vi.fn(() => Object.assign(new EventTarget(), { matches: true })));
  const service = probe.service = new MockAgentServiceClient([]);
  const { draftKey, saveDraft, loadDraft } = await import("../../src/app/draftStore");
  const { tenantId, userId, sessionId } = service.identity;
  savePlanetSessions(tenantId, userId, { sun: sessionId, mercury: "m-dock" });
  const sun = draftKey(tenantId, sessionId, "sun");
  const local = draftKey(tenantId, "m-dock", "mercury");
  saveDraft(sun, { text: "private omni", files: ["file:omni.md"] });
  saveDraft(local, { text: "research request", files: ["file:research.md"] });
  const start = vi.spyOn(service, "startRun");
  const { container } = render(<MemoryRouter initialEntries={["/w/mercury"]}><App /><RoutePath /></MemoryRouter>);
  fireEvent.click(await screen.findByLabelText(t("chat.dock")));
  const input = await screen.findByPlaceholderText(t("chat.placeholder")) as HTMLTextAreaElement;
  expect(input.value).toBe("research request");
  fireEvent.submit(input.form!);
  await waitFor(() => expect(start).toHaveBeenCalledWith(expect.objectContaining({
    requestText: "research request", sessionId: "m-dock", originPlanet: "mercury", contextRefs: ["file:research.md"],
  })));
  await waitFor(() => expect(container.querySelector(".chat-host")).toBeNull());
  expect(loadDraft(sun).text).toBe("private omni");
  expect(loadDraft(local).text).toBe("");
  expect(screen.getByLabelText("current route").textContent).toBe("/w/mercury");
  sessionStorage.clear();
});

test("opening a Work attempt keeps Chat selection unchanged", async () => {
  vi.stubGlobal("matchMedia", vi.fn(() => Object.assign(new EventTarget(), { matches: true })));
  const internal = "item-hidden";
  const run = { ...createMockRuns()[0]!, sessionId: internal, originPlanet: "mars", status: "completed" as const };
  const service = probe.service = new MockAgentServiceClient([run]);
  savePlanetSessions(service.identity.tenantId, service.identity.userId, { mars: internal });
  const ordinary = await service.createSession({ sessionId: "visible", planet: "sun" });
  vi.spyOn(service, "listSessions").mockResolvedValue([ordinary]);
  const { container } = render(<MemoryRouter initialEntries={["/w/mars"]}><App /><RoutePath /></MemoryRouter>);
  fireEvent.click(await screen.findByTitle(t("app.open-run") + " · " + run.runId));
  await waitFor(() => expect(screen.getByLabelText("current route").textContent)
    .toBe("/w/sun?item=task-hidden&attempt=" + run.runId));
  expect(container.querySelector(".omni-chat")).toBeNull();
  expect(loadPlanetSessions(service.identity.tenantId, service.identity.userId).sun).toBe(service.identity.sessionId);
  expect(getWorkspaceRunId(service.identity.tenantId, internal, "sun")).not.toBe(run.runId);
});

test.each([true, false])("Chat recovers a persisted Work session, existing chat = %s", async (existing) => {
  vi.stubGlobal("matchMedia", vi.fn(() => Object.assign(new EventTarget(), { matches: true })));
  const service = probe.service = new MockAgentServiceClient([]);
  const { tenantId, userId } = service.identity;
  savePlanetSessions(tenantId, userId, { sun: "item-hidden" });
  const hidden = await service.createSession({ sessionId: "item-hidden", planet: "sun" });
  const chats = existing ? [
    { ...hidden, sessionId: "older", latestUpdatedAt: "2025-01-01" },
    { ...hidden, sessionId: "recent", latestUpdatedAt: "2026-01-01" },
  ] : [];
  vi.spyOn(service, "listSessions").mockResolvedValue([hidden, ...chats]);
  const { container } = render(<MemoryRouter initialEntries={["/w/sun?tab=chat"]}><App /></MemoryRouter>);
  await screen.findByLabelText(t("sun.search-sessions"));
  await waitFor(() => expect(loadPlanetSessions(tenantId, userId).sun).toMatch(existing ? /^recent$/ : /^session-sun-/));
  await waitFor(() => expect(container.querySelectorAll(".omni-sess3")).toHaveLength(chats.length));
  expect(container.querySelector(".omni-chat .sess-run")).toBeNull();
});
