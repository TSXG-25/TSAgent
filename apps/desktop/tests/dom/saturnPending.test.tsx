// @vitest-environment jsdom
import { afterEach, describe, expect, test, vi } from "vitest";
import { cleanup, fireEvent, render, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import SaturnWorkspace from "../../src/workspaces/saturn/SaturnWorkspace";
import PendingPanel from "../../src/workspaces/sun/PendingPanel";
import { MockAgentServiceClient } from "../../src/service/mockAgentService";
import type { RunCtx } from "../../src/app/runCtx";
import { t } from "../../src/app/i18n";

afterEach(cleanup);

function ctxFor(service: MockAgentServiceClient, extra: Partial<RunCtx> = {}): RunCtx {
  return {
    service,
    sessionId: "sess-sat-1",
    runs: [],
    selectSession: vi.fn(),
    reportError: vi.fn(),
    openRun: vi.fn(),
    controller: { startRun: vi.fn(), selectRun: vi.fn(), refreshRun: vi.fn(), loadTenantCatalog: vi.fn(), pauseRun: vi.fn(), cancelRun: vi.fn() },
    ...extra,
  } as Partial<RunCtx> as RunCtx;
}

const waitSchedules = () => waitFor(() => {
  if (!document.querySelectorAll(".chron-card").length) throw new Error("schedules not loaded");
});

describe("Saturn workspace", () => {
  test("selecting a card shows detail, fires and lifecycle actions", async () => {
    const service = new MockAgentServiceClient();
    const listFires = service.listScheduleFires.bind(service);
    vi.spyOn(service, "listScheduleFires").mockImplementation(async (request) =>
      (await listFires(request)).map((fire) => fire.fireId === "fire-demo-ok" ? { ...fire, runs: [] } : fire),
    );
    const ctx = ctxFor(service);
    render(<MemoryRouter><SaturnWorkspace ctx={ctx} /></MemoryRouter>);
    await waitSchedules();
    fireEvent.click(document.querySelector(".chron-card")!);
    await waitFor(() => {
      if (!document.querySelector(".chron-fires tr")) throw new Error("fires not loaded");
    });
    const labels = [...document.querySelectorAll(".chron-fires td")].map((n) => n.textContent);
    expect(labels.join(" ")).toContain("scheduled");
    expect(document.querySelector(".chron-actions")).toBeTruthy();
    for (const runId of ["run-demo-ok", "run-a1", "run-a2", "run-demo-fail"]) {
      const link = [...document.querySelectorAll(".chron-fires button")].find((b) => b.textContent === `${t("sat.open-run")} ${runId}`);
      expect(link).toBeDefined();
      fireEvent.click(link!);
      expect(ctx.openRun).toHaveBeenLastCalledWith(runId, "sess-saturn:sched:sched-nightly-index", { planet: "sun" });
    }
  });

  test("create sends trigger + retry contract", async () => {
    const service = new MockAgentServiceClient();
    const spy = vi.spyOn(service, "createSchedule");
    render(<MemoryRouter><SaturnWorkspace ctx={ctxFor(service)} /></MemoryRouter>);
    await waitSchedules();
    fireEvent.change(document.querySelector(".chron-create .chron-in")!, { target: { value: "每晚备份" } });
    fireEvent.click(document.querySelector(".chron-create .lab-run")!);
    await waitFor(() => expect(spy).toHaveBeenCalled());
    expect(spy.mock.calls[0]![0].trigger).toMatchObject({ kind: "interval" });
  });

  test("run now creates a manual fire; delete removes the card", async () => {
    const ctx = ctxFor(new MockAgentServiceClient());
    render(<MemoryRouter><SaturnWorkspace ctx={ctx} /></MemoryRouter>);
    await waitSchedules();
    fireEvent.click(document.querySelector(".chron-card")!);
    await waitFor(() => document.querySelector(".chron-actions"));
    const before = document.querySelectorAll(".chron-fires tr").length;
    fireEvent.click([...document.querySelectorAll(".chron-actions .btn")].find((b) => b.textContent!.includes("Run now"))!);
    await waitFor(() => {
      if (document.querySelectorAll(".chron-fires tr").length <= before) throw new Error("no new fire");
    });
    const del = [...document.querySelectorAll(".chron-actions .btn")].find((b) => b.textContent!.includes("Delete"))!;
    fireEvent.click(del);
    await waitFor(() => {
      if (document.querySelectorAll(".chron-card").length !== 1) throw new Error("not deleted");
    });
  });
});

describe("Omni pending panel", () => {
  test("lists approval + final failure; ack dismisses the failure", async () => {
    const ctx = ctxFor(new MockAgentServiceClient());
    render(<MemoryRouter><PendingPanel ctx={ctx} /></MemoryRouter>);
    await waitFor(() => {
      if (!document.querySelectorAll(".omni-pending-item").length) throw new Error("no pending");
    });
    const kinds = [...document.querySelectorAll(".omni-pending-item")].map((n) => n.className);
    expect(kinds.join(" ")).toContain("approval");
    expect(kinds.join(" ")).toContain("schedule_failure");
    const openBtn = [...document.querySelectorAll(".omni-pending-item.approval .ven-link")]
      .find((b) => b.textContent === "open")! as HTMLButtonElement;
    fireEvent.click(openBtn);
    expect(ctx.openRun).toHaveBeenCalledWith("run-2048", "session-desktop-mock", { planet: "", showApprovals: true });
    const failureLink = [...document.querySelectorAll(".omni-pending-item.schedule_failure .ven-link")]
      .find((b) => b.textContent === "view run")! as HTMLButtonElement;
    fireEvent.click(failureLink);
    expect(ctx.openRun).toHaveBeenLastCalledWith(
      "run-demo-fail", "sess-saturn:sched:sched-nightly-index", { planet: "saturn", showApprovals: false },
    );
    const ackBtn = [...document.querySelectorAll(".omni-pending-item.schedule_failure .ven-link")]
      .find((b) => b.textContent === "dismiss")! as HTMLButtonElement;
    fireEvent.click(ackBtn);
    await waitFor(() => {
      if (document.querySelectorAll(".omni-pending-item.schedule_failure").length) throw new Error("still listed");
    });
  });
});
