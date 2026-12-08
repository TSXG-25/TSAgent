// @vitest-environment jsdom
import { afterEach, expect, test, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, useLocation } from "react-router-dom";
import App from "../../src/App";
import { t } from "../../src/app/i18n";
import { getWorkspaceRunId } from "../../src/app/workspaceSelection";
import { createMockRuns } from "../../src/mocks/runData";
import { MockAgentServiceClient } from "../../src/service/mockAgentService";

const probe = vi.hoisted(() => ({ service: null as MockAgentServiceClient | null }));
vi.mock("../../src/service/clientFactory", () => ({ createAgentServiceClient: () => probe.service }));
vi.mock("../../src/components/Cursor", () => ({ default: () => null }));
vi.mock("../../src/app/motionTier", () => ({ motionTier: () => "minimal" }));

Object.assign(Element.prototype, { scrollTo: vi.fn() });
afterEach(() => { cleanup(); localStorage.clear(); vi.unstubAllGlobals(); });

function RoutePath() {
  return <output aria-label="current route">{useLocation().pathname}</output>;
}

test("Omni opens the owning workstation and approves in that Run's session", async () => {
  vi.stubGlobal("matchMedia", vi.fn(() => ({ matches: true })));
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
