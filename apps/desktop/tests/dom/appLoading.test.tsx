// @vitest-environment jsdom
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import type { RunCtx } from "../../src/app/runCtx";
import { AgentServiceClientError, type RunSnapshot } from "../../src/types/service";
import { MockAgentServiceClient } from "../../src/service/mockAgentService";
import App from "../../src/App";

const probe = vi.hoisted(() => ({
  service: null as unknown as MockAgentServiceClient,
  ctx: null as RunCtx | null,
  mount: vi.fn(),
  unmount: vi.fn(),
}));
vi.mock("../../src/service/clientFactory", () => ({ createAgentServiceClient: () => probe.service }));
vi.mock("../../src/app/WorkspaceHost", async () => {
  const { useEffect } = await import("react");
  return { default: ({ ctx }: { ctx: RunCtx }) => {
    probe.ctx = ctx;
    useEffect(() => { probe.mount(); return () => { probe.unmount(); }; }, []);
    return <input aria-label="workspace draft" defaultValue="" />;
  } };
});
vi.mock("../../src/components/MissionControl", () => ({ default: () => null }));
vi.mock("../../src/app/TaskTray", () => ({ default: () => null }));
vi.mock("../../src/app/PlanetSwitcher", () => ({ default: () => null }));
vi.mock("../../src/app/motionTier", () => ({ motionTier: () => "minimal" }));

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason: unknown) => void;
  const promise = new Promise<T>((yes, no) => { resolve = yes; reject = no; });
  return { promise, resolve, reject };
}

beforeEach(() => {
  localStorage.clear();
  probe.ctx = null;
  probe.mount.mockClear();
  probe.unmount.mockClear();
  probe.service = new MockAgentServiceClient([], { tenantId: "loading-test", userId: "u", sessionId: "empty" });
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); });

test.each(["session", "tenant", "failure"] as const)(
  "empty workspace stays mounted during a %s catalog refresh",
  async (kind) => {
    const boot = deferred<RunSnapshot[]>();
    const refresh = deferred<RunSnapshot[]>();
    const listRuns = vi.spyOn(probe.service, "listRuns")
      .mockReturnValueOnce(boot.promise).mockReturnValueOnce(refresh.promise);
    const { container } = render(<MemoryRouter initialEntries={["/w/mercury"]}><App /></MemoryRouter>);
    await waitFor(() => expect(listRuns).toHaveBeenCalledTimes(1));
    expect(container.querySelector(".app-loading")).not.toBeNull();
    expect(probe.mount).not.toHaveBeenCalled();
    await act(async () => { boot.resolve([]); await boot.promise; });
    const draft = await screen.findByLabelText("workspace draft") as HTMLInputElement;
    fireEvent.change(draft, { target: { value: "unfinished URL" } });

    let pending!: Promise<void>;
    await act(async () => {
      pending = kind === "tenant"
        ? probe.ctx!.controller.loadTenantCatalog("mercury")
        : probe.ctx!.controller.loadScope("empty");
    });
    await waitFor(() => expect(listRuns).toHaveBeenCalledTimes(2));
    expect(container.querySelector(".app-loading")).toBeNull();
    expect(screen.getByLabelText("workspace draft")).toBe(draft);
    expect(draft.value).toBe("unfinished URL");
    expect(probe.unmount).not.toHaveBeenCalled();

    await act(async () => {
      if (kind === "failure") refresh.reject(new AgentServiceClientError({
        code: "PROVIDER_UNAVAILABLE", message: "catalog unavailable", retryable: true,
      }));
      else refresh.resolve([]);
      await pending;
    });
    expect(screen.getByLabelText("workspace draft")).toBe(draft);
    expect(draft.value).toBe("unfinished URL");
    expect(probe.mount).toHaveBeenCalledTimes(1);
    expect(probe.unmount).not.toHaveBeenCalled();
    if (kind === "failure") expect(screen.getByRole("alert").textContent).toContain("catalog unavailable");
  },
);

test("the launcher preserves input composition, switches workspaces and returns focus on escape", async () => {
  Object.defineProperty(HTMLElement.prototype, "scrollIntoView", { configurable: true, value: vi.fn() });
  try {
    render(<MemoryRouter initialEntries={["/w/mercury"]}><App /></MemoryRouter>);
    const draft = await screen.findByLabelText("workspace draft");
    draft.focus();
    fireEvent.keyDown(draft, { key: "k", metaKey: true });
    const input = screen.getByRole("combobox");
    fireEvent.change(input, { target: { value: "火星" } });
    fireEvent.keyDown(input, { key: "Enter", isComposing: true });
    expect(screen.getByRole("option").textContent).toContain("Forge");
    fireEvent.keyDown(input, { key: "Escape" });
    expect(document.activeElement).toBe(draft);
    fireEvent.keyDown(draft, { key: "k", ctrlKey: true });
    const search = screen.getByRole("combobox");
    fireEvent.keyDown(search, { key: "ArrowUp" });
    expect(fireEvent.keyDown(search, { key: "Enter" })).toBe(false);
    expect(screen.getByRole("heading", { name: "Genesis" })).toBeTruthy();
  } finally {
    Reflect.deleteProperty(HTMLElement.prototype, "scrollIntoView");
  }
});
