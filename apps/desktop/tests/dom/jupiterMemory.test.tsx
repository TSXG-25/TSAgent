// @vitest-environment jsdom
import { afterEach, describe, expect, test, vi } from "vitest";
import { cleanup, fireEvent, render, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import JupiterWorkspace from "../../src/workspaces/jupiter/JupiterWorkspace";
import PlutoWorkspace from "../../src/workspaces/pluto/PlutoWorkspace";
import { setOpenTarget, takeOpenTarget } from "../../src/app/openTarget";
import { MockAgentServiceClient } from "../../src/service/mockAgentService";
import type { RunCtx } from "../../src/app/runCtx";

afterEach(cleanup);

function ctxFor(service: MockAgentServiceClient, sessionId = "sess-jup-1", extra: Partial<RunCtx> = {}): RunCtx {
  return {
    service,
    sessionId,
    runs: [],
    selectSession: vi.fn(),
    reportError: vi.fn(),
    openRun: vi.fn(),
    controller: {
      startRun: vi.fn().mockResolvedValue({ runId: "run-new" }),
      selectRun: vi.fn(),
      refreshRun: vi.fn().mockResolvedValue(undefined),
      loadTenantCatalog: vi.fn(),
      pauseRun: vi.fn(),
      cancelRun: vi.fn(),
    },
    ...extra,
  } as Partial<RunCtx> as RunCtx;
}

const renderJupiter = (ctx: RunCtx) =>
  render(<MemoryRouter initialEntries={["/w/jupiter"]}><JupiterWorkspace ctx={ctx} /></MemoryRouter>);

const waitFacts = () => waitFor(() => {
  if (!document.querySelectorAll(".jup-row").length) throw new Error("facts not loaded");
});

describe("Jupiter memory list", () => {
  test("search matches fact content, filters by scope/category/source", async () => {
    const ctx = ctxFor(new MockAgentServiceClient());
    renderJupiter(ctx);
    await waitFacts();
    const rows = () => [...document.querySelectorAll(".jup-row strong")].map((n) => n.textContent);
    expect(rows()).toContain("motif:motif-01");

    const q = document.querySelector(".jup-q") as HTMLInputElement;
    fireEvent.change(q, { target: { value: "桌面端" } });
    expect(rows()).toEqual(["motif:motif-01"]);
    fireEvent.change(q, { target: { value: "" } });

    const [scopeSel, catSel, srcSel] = [...document.querySelectorAll(".jup-filters select")];
    fireEvent.change(scopeSel, { target: { value: "session" } });
    expect(rows()).toEqual(["session:scratch"]);
    fireEvent.change(scopeSel, { target: { value: "user" } });
    fireEvent.change(catSel, { target: { value: "motif" } });
    expect(rows()).toEqual(["motif:motif-01"]);
    fireEvent.change(catSel, { target: { value: "" } });
    fireEvent.change(srcSel, { target: { value: "manual" } });
    expect(rows()).not.toContain("motif:motif-01");
  });

  test("selecting a motif fact resolves its provenance chain", async () => {
    const ctx = ctxFor(new MockAgentServiceClient());
    renderJupiter(ctx);
    await waitFacts();
    const motifRow = [...document.querySelectorAll(".jup-row")].find((r) => r.textContent?.includes("motif:motif-01"))!;
    fireEvent.click(motifRow);
    await waitFor(() => {
      if (!document.querySelector(".jup-provenance")) throw new Error("no provenance");
    });
    const prov = document.querySelector(".jup-provenance")!;
    expect(prov.textContent).toContain("工作台形态探索");
    expect(prov.textContent).toContain("run-motif-01");

    // 证据 Run 链接 → openRun with the run's real session (projected by service).
    fireEvent.click([...prov.querySelectorAll(".jup-row")][1]);
    expect(ctx.openRun).toHaveBeenCalledWith("run-motif-01", "sess-pluto-1");
  });

  test("map view clusters facts and draws the selected provenance chain only", async () => {
    const ctx = ctxFor(new MockAgentServiceClient());
    renderJupiter(ctx);
    await waitFacts();
    // switch to map view
    fireEvent.click(document.querySelector(".jup-cloud-toggle")!);
    expect(document.querySelectorAll(".jup-cluster").length).toBeGreaterThan(2);
    expect(document.querySelector(".jup-chain")).toBeNull();

    const motifRow = [...document.querySelectorAll(".jup-cluster-nodes .jup-node")];
    // select via list then return to map — click the node inside the motif cluster
    const motifCluster = [...document.querySelectorAll(".jup-cluster")].find((c) => c.querySelector(".jup-cluster-label")?.textContent === "motif")!;
    fireEvent.click(motifCluster.querySelector(".jup-node")!);
    const chain = document.querySelector(".jup-chain")!;
    expect(chain.querySelectorAll(".jup-chain-node").length).toBe(3);
    expect(chain.textContent).toContain("工作台形态探索");
    expect(chain.textContent).toContain("run-motif-01");

    // switch selection to a non-motif fact → no edges
    const prefCluster = [...document.querySelectorAll(".jup-cluster")].find((c) => c.querySelector(".jup-cluster-label")?.textContent === "preference")!;
    fireEvent.click(prefCluster.querySelector(".jup-node")!);
    expect(document.querySelector(".jup-chain")!.querySelectorAll(".jup-chain-node").length).toBe(1);
  });

  test("forget refreshes the list and clears the selection", async () => {
    const ctx = ctxFor(new MockAgentServiceClient());
    renderJupiter(ctx);
    await waitFacts();
    const forget = document.querySelector(".jup-forget") as HTMLElement;
    const rowText = forget.closest(".jup-row")!.querySelector("strong")!.textContent;
    fireEvent.click(forget.closest(".jup-row")!);
    fireEvent.click(forget);
    await waitFor(() => {
      if ([...document.querySelectorAll(".jup-row strong")].some((n) => n.textContent === rowText)) {
        throw new Error("fact still listed");
      }
    });
  });

  test("an open target from Pluto selects the corresponding fact", async () => {
    setOpenTarget({ planet: "jupiter", kind: "fact", scope: "user", category: "motif", key: "motif-01", view: "map" });
    const ctx = ctxFor(new MockAgentServiceClient());
    renderJupiter(ctx);
    await waitFor(() => {
      if (!document.querySelector(".jup-chain")) throw new Error("map chain not shown");
    });
    expect(document.querySelector(".jup-node.on")).toBeTruthy();
  });
});

describe("Pluto → Jupiter handoff", () => {
  test("resolved motif offers a link that targets the written fact", async () => {
    const ctx = ctxFor(new MockAgentServiceClient(), "sess-pluto-1");
    render(<MemoryRouter initialEntries={["/w/pluto"]}><PlutoWorkspace ctx={ctx} /></MemoryRouter>);
    await waitFor(() => {
      if (![...document.querySelectorAll(".gen-ingested .ven-link")].some((b) => b.textContent?.includes("Jupiter") || b.textContent === "在 Jupiter 查看记忆")) {
        throw new Error("memory link not shown");
      }
    });
    const links = [...document.querySelectorAll(".gen-ingested .ven-link")];
    const memoryLink = links.find((b) => b.getAttribute("title") === "在 Jupiter 查看记忆" || b.getAttribute("title") === "View memory in Jupiter")!;
    fireEvent.click(memoryLink);
    expect(takeOpenTarget()).toEqual({
      planet: "jupiter", kind: "fact", scope: "user", category: "motif", key: "motif-01", view: "list",
    });
  });
});
