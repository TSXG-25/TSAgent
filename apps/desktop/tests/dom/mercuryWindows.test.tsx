// @vitest-environment jsdom
import { afterEach, describe, expect, test, vi } from "vitest";
import { t } from "../../src/app/i18n";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import MercuryWorkspace from "../../src/workspaces/mercury/MercuryWorkspace";
import { DisplayChannel, MercuryWindowBoard } from "../../src/workspaces/mercury/windows";
import { MockAgentServiceClient } from "../../src/service/mockAgentService";
import type { RunCtx } from "../../src/app/runCtx";
import type { WindowSummary } from "../../src/types/service";

afterEach(cleanup);

function win(over: Partial<WindowSummary> = {}): WindowSummary {
  return {
    viewId: "view-1", title: "Alpha", url: "https://a.example/",
    loading: false, error: false, canBack: false, canForward: false,
    controller: "user", runId: "", owner: "workbench", docGeneration: 1,
    ...over,
  };
}

function ctxFor(service: MockAgentServiceClient, sessionId: string): RunCtx {
  return {
    service,
    sessionId,
    runs: [],
    activeRun: null,
    selectSession: vi.fn(),
    selectSessionFor: vi.fn(),
    selectRun: vi.fn(),
    openRun: vi.fn(),
    reportError: vi.fn(),
    controller: {
      startRun: vi.fn(),
      selectRun: vi.fn(),
      refreshRun: vi.fn().mockResolvedValue(undefined),
      loadTenantCatalog: vi.fn().mockResolvedValue(undefined),
      pauseRun: vi.fn(),
      cancelRun: vi.fn(),
    },
  } as unknown as RunCtx;
}

function mount(ctx: RunCtx) {
  return render(
    <MemoryRouter initialEntries={["/w/mercury"]}>
      <MercuryWorkspace ctx={ctx} />
    </MemoryRouter>,
  );
}

test("desktop trial targets a single app without inheriting browser windows", async () => {
  const ctx = ctxFor(new MockAgentServiceClient(), "desktop-session");
  vi.mocked(ctx.controller.startRun).mockResolvedValue({ runId: "trial" } as Awaited<ReturnType<typeof ctx.controller.startRun>>);
  mount(ctx);
  const form = screen.getByLabelText("Bundle ID").closest("form")!;
  for (const [name, value] of Object.entries({ app: "Counter", bundle: "app.counter", title: "Test", goal: "Increment" })) {
    (form.elements.namedItem(name) as HTMLInputElement).value = value;
  }
  fireEvent.submit(form);
  await waitFor(() => expect(ctx.controller.startRun).toHaveBeenCalledWith(expect.objectContaining({
    requestText: "Increment", sessionId: "desktop-session", originPlanet: "mercury",
    metadata: { desktop: { app_name: "Counter", bundle_id: "app.counter", title: "Test" } },
  })));
});

describe("MercuryWindowBoard", () => {
  test("two mounts and a summary refresh share one in-flight display connection", async () => {
    const service = new MockAgentServiceClient();
    vi.spyOn(service, "listWindows").mockResolvedValue([win()] as never);
    const board = new MercuryWindowBoard(service);
    board.bind("s");
    await board.refresh();
    let resolve!: () => void;
    const ready = new Promise<void>((done) => { resolve = done; });
    const connect = vi.spyOn(DisplayChannel.prototype, "connect").mockReturnValue(ready);
    try {
      const first = board.channelFor("view-1");
      await board.refresh();
      const second = board.channelFor("view-1");
      resolve();
      const channel = await first;
      expect(connect).toHaveBeenCalledTimes(1);
      expect(await second).toBe(channel);
      expect(await board.channelFor("view-1")).toBe(channel);
    } finally {
      board.stop();
      connect.mockRestore();
    }
  });

  test("window ops forward the session scope verbatim", async () => {
    const service = new MockAgentServiceClient();
    const listed = vi.spyOn(service, "listWindows").mockResolvedValue([] as never);
    const board = new MercuryWindowBoard(service);
    board.bind("sess-a");
    await board.refresh();
    expect(listed).toHaveBeenCalledWith({ sessionId: "sess-a" });
  });

  test("boundIds returns a snapshot the send owns", async () => {
    const service = new MockAgentServiceClient();
    vi.spyOn(service, "listWindows")
      .mockResolvedValueOnce([win({ viewId: "v-a" }), win({ viewId: "v-b" })] as never)
      .mockResolvedValueOnce([win({ viewId: "v-a" })] as never);
    const board = new MercuryWindowBoard(service);
    board.bind("s");
    await board.refresh();
    board.activeViewId = "v-b";
    const snapshot = board.boundIds();
    await board.refresh(); // v-b goes away
    // the snapshot the send captured is unaffected by the refresh
    expect(snapshot).toEqual(["v-b"]);
    expect(board.boundIds()).toEqual(["v-a"]);
  });

  test("session switch clears the previous session's windows", async () => {
    const service = new MockAgentServiceClient();
    vi.spyOn(service, "listWindows")
      .mockResolvedValueOnce([win({ viewId: "v-a" })] as never)
      .mockResolvedValueOnce([] as never);
    const board = new MercuryWindowBoard(service);
    board.bind("sess-a");
    await board.refresh();
    expect(board.windows.map((w) => w.summary.viewId)).toEqual(["v-a"]);
    board.bind("sess-b");
    expect(board.windows).toEqual([]);
    expect(board.activeViewId).toBeNull();
    await board.refresh();
    expect(board.windows).toEqual([]);
  });

  test("a stale listWindows response from an earlier session is dropped", async () => {
    const service = new MockAgentServiceClient();
    let resolveFirst!: (w: WindowSummary[]) => void;
    const first = new Promise<WindowSummary[]>((r) => { resolveFirst = r; });
    const spy = vi.spyOn(service, "listWindows")
      .mockReturnValueOnce(first as never)
      .mockResolvedValueOnce([] as never);
    const board = new MercuryWindowBoard(service);
    board.bind("sess-a");
    const pending = board.refresh();
    board.bind("sess-b");
    resolveFirst([win({ viewId: "v-stale" })]);
    await pending;
    await board.refresh();
    expect(board.windows).toEqual([]);
    expect(spy).toHaveBeenCalledTimes(2);
  });
});

describe("MercuryWorkspace live panes", () => {
  test("renders one pane per service window with real title/url", async () => {
    const service = new MockAgentServiceClient();
    vi.spyOn(service, "listWindows").mockResolvedValue([
      win({ viewId: "v-a", title: "Alpha", url: "https://a.example/" }),
      win({ viewId: "v-b", title: "Beta", url: "https://b.example/" }),
    ] as never);
    mount(ctxFor(service, "s-1"));
    await waitFor(() => expect(screen.getByText("Alpha")).toBeTruthy());
    expect(screen.getByText("Beta")).toBeTruthy();
    expect(document.querySelectorAll(".nav-view.live").length).toBe(2);
    expect(document.querySelector(".nav-grid.count-2")).toBeTruthy();
  });

  test("no windows and no live support show the honest states", async () => {
    const service = new MockAgentServiceClient();
    // mock client has no windows — listWindows returns [] truthfully
    mount(ctxFor(service, "s-1"));
    await waitFor(() =>
      expect(document.querySelector(".nav-grid.live")).toBeTruthy());
    expect(document.querySelectorAll(".nav-view.live").length).toBe(0);
  });
});

describe("session switch + binding", () => {
  test("switching sessions re-binds and shows the new session's windows", async () => {
    const service = new MockAgentServiceClient();
    vi.spyOn(service, "listWindows")
      .mockResolvedValueOnce([win({ viewId: "v-a", title: "Alpha" })] as never)
      .mockResolvedValueOnce([win({ viewId: "v-b", title: "Beta" })] as never);
    const ctx = ctxFor(service, "s-1");
    const { rerender } = mount(ctx);
    await waitFor(() => expect(screen.getByText("Alpha")).toBeTruthy());
    rerender(
      <MemoryRouter initialEntries={["/w/mercury"]}>
        <MercuryWorkspace ctx={{ ...ctx, sessionId: "s-2" }} />
      </MemoryRouter>,
    );
    await waitFor(() => expect(screen.getByText("Beta")).toBeTruthy());
    expect(screen.queryByText("Alpha")).toBeNull();
  });

  test("boundIds returns the active window unless some are selected", async () => {
    const service = new MockAgentServiceClient();
    vi.spyOn(service, "listWindows").mockResolvedValue([
      win({ viewId: "v-a" }), win({ viewId: "v-b" }), win({ viewId: "v-c" }),
    ] as never);
    const board = new MercuryWindowBoard(service);
    board.bind("s");
    await board.refresh();
    board.activeViewId = "v-b";
    // no explicit selection → the focused window, never the whole set
    expect(board.boundIds()).toEqual(["v-b"]);
    board.toggleSelected("v-a");
    board.toggleSelected("v-c");
    expect(board.boundIds()).toEqual(["v-a", "v-c"]);
    board.toggleSelected("v-a");
    board.toggleSelected("v-c");
    expect(board.boundIds()).toEqual(["v-b"]);
  });
});

describe("expanded pane lifecycle", () => {
  test("clicking the page or expanding a pane sets the target for an unpinned task", async () => {
    const service = new MockAgentServiceClient();
    vi.spyOn(service, "listWindows").mockResolvedValue([
      win(), win({viewId: "v-b", title: "Beta"}),
    ] as never);
    mount(ctxFor(service, "s-1"));
    const alpha = (await screen.findByText("Alpha")).closest(".nav-view")!;
    const beta = screen.getByText("Beta").closest(".nav-view")!;
    (beta.querySelector(".ime-host") as HTMLElement).click();
    await waitFor(() => expect(beta.classList.contains("active")).toBe(true));
    screen.getAllByText("⊞")[0].click();
    await waitFor(() => expect(alpha.classList.contains("active")).toBe(true));
  });

  test("closing the expanded window restores the remaining panes", async () => {
    const service = new MockAgentServiceClient();
    const beta = win({viewId: "v-b", title: "Beta"});
    let windows = [win(), beta];
    vi.spyOn(service, "listWindows").mockImplementation(async () => windows as never[]);
    vi.spyOn(service, "closeWindow").mockImplementation(async () => {
      windows = [beta];
      return { closed: true };
    });
    mount(ctxFor(service, "s-1"));
    await screen.findByText("Alpha");
    screen.getAllByText("⊞")[0].click();
    await waitFor(() => expect(screen.queryByText("Beta")).toBeNull());
    screen.getByTitle("close").click();
    await screen.findByText("Beta");
    expect(screen.queryByText("Alpha")).toBeNull();
  });

  test("expanding in session A then switching to B shows B's windows", async () => {
    const service = new MockAgentServiceClient();
    vi.spyOn(service, "listWindows")
      .mockResolvedValueOnce([win({ viewId: "v-a", title: "Alpha" })] as never)
      .mockResolvedValueOnce([win({ viewId: "v-b", title: "Beta" })] as never);
    const ctx = ctxFor(service, "s-1");
    const { rerender } = mount(ctx);
    await waitFor(() => expect(screen.getByText("Alpha")).toBeTruthy());
    const expandBtn = document.querySelector('button[title*="xpand"], button[title*="展开"]')
      ?? screen.getAllByRole("button").find((b) => b.textContent === "⊞");
    (expandBtn as HTMLElement).click();
    expect(document.querySelectorAll(".nav-view.live").length).toBe(1);
    rerender(
      <MemoryRouter initialEntries={["/w/mercury"]}>
        <MercuryWorkspace ctx={{ ...ctx, sessionId: "s-2" }} />
      </MemoryRouter>,
    );
    await waitFor(() => expect(screen.getByText("Beta")).toBeTruthy());
    expect(document.querySelectorAll(".nav-view.live").length).toBe(1);
  });
});

describe("controller handover", () => {
  test("agent-held window shows take-over and locked nav; claim restores control", async () => {
    const service = new MockAgentServiceClient();
    vi.spyOn(service, "listWindows").mockResolvedValue([
      win({ viewId: "v-a", title: "Alpha", controller: "agent", runId: "run-1" }),
    ] as never);
    const claim = vi.spyOn(service, "claimWindow").mockResolvedValue(
      win({ viewId: "v-a", title: "Alpha", controller: "user" }) as never,
    );
    mount(ctxFor(service, "s-1"));
    await waitFor(() => expect(screen.getByText("Alpha")).toBeTruthy());
    // agent holds it: the affordance is take-over, nav controls locked
    const takeover = document.querySelector('button[title*="ake over"], button[title*="接管"]') as HTMLButtonElement;
    expect(takeover).toBeTruthy();
    const back = document.querySelector('button[title="back"]') as HTMLButtonElement;
    const fwd = document.querySelector('button[title="forward"]') as HTMLButtonElement;
    const reload = document.querySelector('button[title="reload"]') as HTMLButtonElement;
    const addr = document.querySelector(".nav-addr input") as HTMLInputElement;
    for (const el of [back, fwd, reload, addr]) expect(el.disabled).toBe(true);
    takeover.click();
    await waitFor(() => expect(claim).toHaveBeenCalled());
    await waitFor(() => expect(reload.disabled).toBe(false));
    expect(addr.disabled).toBe(false);
    // human now drives: the affordance flips to hand-back
    expect(document.querySelector('button[title*="and back"], button[title*="交还"]')).toBeTruthy();
  });

  test("user-held window with no agent owner disables hand-back", async () => {
    // A workbench window was never borrowed by a run — there is nobody to
    // hand control to, so the affordance must be inert rather than a no-op.
    const service = new MockAgentServiceClient();
    vi.spyOn(service, "listWindows").mockResolvedValue([
      win({ viewId: "v-b", title: "Mine", controller: "user", runId: "" }),
    ] as never);
    mount(ctxFor(service, "s-1"));
    await waitFor(() => expect(screen.getByText("Mine")).toBeTruthy());
    const handback = document.querySelector(
      'button[title*="and back"], button[title*="交还"]',
    ) as HTMLButtonElement;
    expect(handback).toBeTruthy();
    expect(handback.disabled).toBe(true);
  });
});

describe("BrowserPane input composition", () => {
  test("composition suppresses intermediate keys and commits once", async () => {
    const sent: { kind: string; value: unknown }[] = [];
    const channel = {
      text: (s: string) => sent.push({ kind: "text", value: s }),
      key: (k: string, mods: string[]) => sent.push({ kind: "key", value: [k, mods] }),
      click: () => {}, down: () => {}, move: () => {}, up: () => {},
      scroll: () => {}, stamp: () => {}, close: () => {},
      onFrame: null, onClose: null,
    };
    const board = {
      channelFor: async () => channel,
      selected: new Set<string>(),
      navigate: vi.fn(),
      toggleSelect: vi.fn(),
      refresh: vi.fn(),
    };
    const { default: BrowserPane } = await import(
      "../../src/workspaces/mercury/BrowserPane"
    );
    const { fireEvent } = await import("@testing-library/react");
    render(
      <BrowserPane
        board={board as never}
        summary={win()}
        active={true}
        onSelect={() => {}}
        onExpand={() => {}}
        expanded={false}
      />,
    );
    await waitFor(() =>
      expect(document.querySelector(".nav-view.live .ime-host")).toBeTruthy());
    const host = document.querySelector(".ime-host")!;
    fireEvent.compositionStart(host);
    fireEvent.keyDown(host, { key: "n" });
    fireEvent.compositionEnd(host, { data: "你" });
    expect(sent).toEqual([{ kind: "text", value: "你" }]);
  });

  test("shifted character types text; chorded modifiers send keys", async () => {
    const sent: { kind: string; value: unknown }[] = [];
    const channel = {
      text: (s: string) => sent.push({ kind: "text", value: s }),
      key: (k: string, mods: string[]) => sent.push({ kind: "key", value: [k, mods] }),
      click: () => {}, down: () => {}, move: () => {}, up: () => {},
      scroll: () => {}, stamp: () => {}, close: () => {},
      onFrame: null, onClose: null,
    };
    const board = {
      channelFor: async () => channel,
      selected: new Set<string>(),
      navigate: vi.fn(),
      toggleSelect: vi.fn(),
      refresh: vi.fn(),
    };
    const { default: BrowserPane } = await import(
      "../../src/workspaces/mercury/BrowserPane"
    );
    const { fireEvent } = await import("@testing-library/react");
    render(
      <BrowserPane
        board={board as never}
        summary={win()}
        active={true}
        onSelect={() => {}}
        onExpand={() => {}}
        expanded={false}
      />,
    );
    await waitFor(() =>
      expect(document.querySelector(".ime-host")).toBeTruthy());
    const host = document.querySelector(".ime-host")!;
    // Shift+A is text input — the DOM key already carries "A";
    // Cmd+C is a shortcut chord, Shift+ArrowLeft extends selection.
    fireEvent.keyDown(host, { key: "A", shiftKey: true });
    fireEvent.keyDown(host, { key: "c", metaKey: true });
    fireEvent.keyDown(host, { key: "ArrowLeft", shiftKey: true });
    expect(sent).toEqual([
      { kind: "text", value: "A" },
      { kind: "key", value: ["C", ["meta"]] },
      { kind: "key", value: ["ArrowLeft", ["shift"]] },
    ]);
  });
});

describe("BrowserPane pointer forwarding", () => {
  test("mouse down/move/up and wheel reach the channel from the host", async () => {
    const sent: { t: string; x?: number; y?: number }[] = [];
    const channel = {
      text: () => {}, key: () => {},
      click: () => {},
      down: (x: number, y: number) => sent.push({ t: "down", x, y }),
      move: (x: number, y: number) => sent.push({ t: "move", x, y }),
      up: (x: number, y: number) => sent.push({ t: "up", x, y }),
      scroll: (x: number, y: number) => sent.push({ t: "scroll", x, y }),
      stamp: () => {}, close: () => {},
      onFrame: null as null | ((b: unknown, m: Record<string, number>) => void),
      onClose: null,
    };
    const board = {
      channelFor: async () => channel,
      selected: new Set<string>(),
      navigate: vi.fn(),
      toggleSelect: vi.fn(),
      refresh: vi.fn(),
    };
    const { default: BrowserPane } = await import(
      "../../src/workspaces/mercury/BrowserPane"
    );
    const { fireEvent } = await import("@testing-library/react");
    render(
      <BrowserPane
        board={board as never}
        summary={win()}
        active={true}
        onSelect={() => {}}
        onExpand={() => {}}
        expanded={false}
      />,
    );
    await waitFor(() =>
      expect(document.querySelector(".ime-host")).toBeTruthy());
    // real layout: canvas at 0,0 sized 200x100, device 200x100
    const canvas = document.querySelector("canvas")!;
    vi.spyOn(canvas, "getBoundingClientRect").mockReturnValue({
      left: 0, top: 0, width: 200, height: 100,
      right: 200, bottom: 100, x: 0, y: 0,
      toJSON: () => ({}),
    } as DOMRect);
    channel.onFrame?.(null, { deviceWidth: 200, deviceHeight: 100 });
    const host = document.querySelector(".ime-host")!;
    fireEvent.mouseDown(host, { clientX: 20, clientY: 10 });
    fireEvent.mouseMove(host, { clientX: 60, clientY: 40 });
    fireEvent.mouseUp(host, { clientX: 60, clientY: 40 });
    fireEvent.wheel(host, { clientX: 50, clientY: 50, deltaX: 0, deltaY: 30 });
    expect(sent).toEqual([
      { t: "down", x: 20, y: 10 },
      { t: "move", x: 60, y: 40 },
      { t: "up", x: 60, y: 40 },
      { t: "scroll", x: 50, y: 50 },
    ]);
  });

  test("letterboxed canvas maps only the drawn region; gutter clicks drop", async () => {
    const sent: { t: string; x?: number; y?: number }[] = [];
    const channel = {
      down: (x: number, y: number) => sent.push({ t: "down", x, y }),
      move: (x: number, y: number) => sent.push({ t: "move", x, y }),
      up: (x: number, y: number) => sent.push({ t: "up", x, y }),
      scroll: (x: number, y: number) => sent.push({ t: "scroll", x, y }),
      text: () => {}, key: () => {}, click: () => {}, stamp: () => {},
      viewport: () => {}, close: () => {},
      onFrame: null as null | ((b: unknown, m: Record<string, number>) => void),
      onClose: null,
    };
    const board = {
      channelFor: async () => channel,
      selected: new Set<string>(),
      navigate: vi.fn(),
      toggleSelect: vi.fn(),
      refresh: vi.fn(),
    };
    const { default: BrowserPane } = await import(
      "../../src/workspaces/mercury/BrowserPane"
    );
    const { fireEvent } = await import("@testing-library/react");
    render(
      <BrowserPane
        board={board as never}
        summary={win()}
        active={true}
        onSelect={() => {}}
        onExpand={() => {}}
        expanded={false}
      />,
    );
    await waitFor(() =>
      expect(document.querySelector(".ime-host")).toBeTruthy());
    // Pane box 400x100, remote bitmap 200x100 → object-fit:contain draws it
    // at scale 1 centered: drawn region x∈[100,300), pillarbox gutters
    // x∈[0,100) and x∈[300,400).
    const canvas = document.querySelector("canvas")!;
    canvas.width = 200;
    canvas.height = 100;
    vi.spyOn(canvas, "getBoundingClientRect").mockReturnValue({
      left: 0, top: 0, width: 400, height: 100,
      right: 400, bottom: 100, x: 0, y: 0,
      toJSON: () => ({}),
    } as DOMRect);
    channel.onFrame?.(null, { deviceWidth: 200, deviceHeight: 100 });
    const host = document.querySelector(".ime-host")!;
    // Gutter click — outside the page entirely; nothing may be forwarded.
    fireEvent.mouseDown(host, { clientX: 50, clientY: 50 });
    expect(sent).toEqual([]);
    // Center of the drawn region → center of the remote viewport.
    fireEvent.mouseDown(host, { clientX: 200, clientY: 50 });
    expect(sent).toEqual([{ t: "down", x: 100, y: 50 }]);
  });
});
