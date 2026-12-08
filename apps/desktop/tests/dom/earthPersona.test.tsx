// @vitest-environment jsdom
import { afterEach, describe, expect, test, vi } from "vitest";
import { cleanup, fireEvent, render, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import EarthWorkspace from "../../src/workspaces/earth/EarthWorkspace";
import { MockAgentServiceClient } from "../../src/service/mockAgentService";
import type { RunCtx } from "../../src/app/runCtx";
import { t } from "../../src/app/i18n";

afterEach(cleanup);

function ctxFor(service: MockAgentServiceClient, extra: Partial<RunCtx> = {}): RunCtx {
  return {
    service,
    sessionId: "sess-earth-1",
    runs: [],
    selectSession: vi.fn(),
    reportError: vi.fn(),
    openRun: vi.fn(),
    controller: { startRun: vi.fn(), selectRun: vi.fn(), refreshRun: vi.fn(), loadTenantCatalog: vi.fn(), pauseRun: vi.fn(), cancelRun: vi.fn() },
    ...extra,
  } as Partial<RunCtx> as RunCtx;
}

const waitLoaded = () => waitFor(() => {
  if (!document.querySelector(".earth-grid")) throw new Error("persona not loaded");
});

describe("Earth persona workbench", () => {
  test("loads draft, edits core and saves it", async () => {
    const service = new MockAgentServiceClient();
    const ctx = ctxFor(service);
    render(<MemoryRouter><EarthWorkspace ctx={ctx} /></MemoryRouter>);
    await waitLoaded();
    const nameInput = [...document.querySelectorAll(".earth-edit input")]
      .find((i) => (i as HTMLInputElement).value.includes("霄")) as HTMLInputElement;
    expect(nameInput).toBeDefined();
    fireEvent.change(nameInput, { target: { value: "霄二号" } });
    const save = [...document.querySelectorAll(".earth-actions .btn")]
      .find((b) => b.textContent === t("per.save"))!;
    fireEvent.click(save);
    await waitFor(() => {
      const draft = (service as unknown as { personaDraft: { core: { name: string } } }).personaDraft;
      if (draft?.core?.name !== "霄二号") throw new Error("draft not saved");
    });
    // 保存草稿不发布 —— 生效人格不变
    const p = await service.getPersona();
    expect(p.published).toBeNull();
  });

  test("publish creates a version shown in the timeline", async () => {
    const service = new MockAgentServiceClient();
    const ctx = ctxFor(service);
    render(<MemoryRouter><EarthWorkspace ctx={ctx} /></MemoryRouter>);
    await waitLoaded();
    const publish = [...document.querySelectorAll(".earth-actions .btn")]
      .find((b) => b.textContent === t("per.publish"))!;
    fireEvent.click(publish);
    await waitFor(() => {
      if (!document.querySelector(".earth-version")) throw new Error("version not listed");
    });
    expect(document.querySelector(".verd.current")).toBeTruthy();
  });

  test("trial chat sends draft and shows reply — writes nothing", async () => {
    const service = new MockAgentServiceClient();
    const ctx = ctxFor(service);
    render(<MemoryRouter><EarthWorkspace ctx={ctx} /></MemoryRouter>);
    await waitLoaded();
    const input = document.querySelector(".earth-trial-input input") as HTMLInputElement;
    fireEvent.change(input, { target: { value: "你好" } });
    fireEvent.keyDown(input, { key: "Enter" });
    await waitFor(() => {
      if (!document.querySelector(".earth-msg.assistant")) throw new Error("no reply");
    });
    expect(document.querySelector(".earth-msg.assistant")!.textContent).toContain("试聊回复");
    // 试聊不产出会话、Run、版本或建议
    const versions = await service.getPersona();
    expect(versions.versions.length).toBe(0);
  });

  test("pending suggestion shows before/after and accept applies it", async () => {
    const service = new MockAgentServiceClient();
    const ctx = ctxFor(service);
    render(<MemoryRouter><EarthWorkspace ctx={ctx} /></MemoryRouter>);
    await waitLoaded();
    await waitFor(() => {
      if (!document.querySelector(".earth-suggestion")) throw new Error("suggestion not listed");
    });
    const card = document.querySelector(".earth-suggestion")!;
    expect(card.textContent).toContain("以后给我短一点的回答");
    expect(card.querySelector(".earth-diff-after")!.textContent).toBe("brief");
    const accept = [...card.querySelectorAll(".btn")]
      .find((b) => b.textContent === t("per.accept"))!;
    fireEvent.click(accept);
    await waitFor(() => {
      if (document.querySelector(".earth-suggestion")) throw new Error("suggestion still pending");
    });
    const p = await service.getPersona();
    expect(p.published?.source).toBe("suggestion");
    expect(p.published?.expression.verbosity).toBe("brief");
  });

  test("provenance click selects the source session and opens the run", async () => {
    const service = new MockAgentServiceClient();
    const ctx = ctxFor(service);
    render(<MemoryRouter><EarthWorkspace ctx={ctx} /></MemoryRouter>);
    await waitLoaded();
    await waitFor(() => {
      if (!document.querySelector(".earth-suggestion")) throw new Error("suggestion not listed");
    });
    const open = [...document.querySelectorAll(".earth-suggestion .btn")]
      .find((b) => b.textContent === t("per.open-run"))!;
    fireEvent.click(open);
    expect(ctx.selectSession).toHaveBeenCalledWith("sess-demo");
    expect(ctx.openRun).toHaveBeenCalledWith("run-2041", "sess-demo");
  });
});
