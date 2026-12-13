// @vitest-environment jsdom
import { afterEach, describe, expect, test, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import VenusWorkspace from "../../src/workspaces/venus/VenusWorkspace";
import { MockAgentServiceClient } from "../../src/service/mockAgentService";
import type { RunCtx } from "../../src/app/runCtx";
import type { RunView } from "../../src/types";
import { RunController } from "../../src/features/runs/runController";
import type { ArtifactSummary, RunSnapshot, WorkspaceFileContent } from "../../src/types/service";
import { t } from "../../src/app/i18n";

afterEach(cleanup);

const SESSION = "sess-venus-1";
const ROOT = "/mock/workspaces/sess-venus-1";

function ctxFor(service: MockAgentServiceClient, runs: RunView[] = []): RunCtx {
  return {
    service,
    sessionId: SESSION,
    workspacePath: ROOT,
    runs,
    selectSession: vi.fn(),
    reportError: vi.fn(),
    openRun: vi.fn(),
    controller: { startRun: vi.fn(), selectRun: vi.fn(), refreshRun: vi.fn(), loadTenantCatalog: vi.fn(), pauseRun: vi.fn(), cancelRun: vi.fn() },
  } as unknown as RunCtx;
}

function runFixture(overrides: Partial<RunView> = {}): RunView {
  return {
    runId: "run-venus-1",
    status: "completed",
    request: "写一篇发布说明",
    activeWorkflowId: "",
    createdAt: "", updatedAt: "", duration: "",
    sessionId: SESSION,
    originPlanet: "venus",
    workflows: [], events: [], conversation: [],
    artifacts: [{
      artifactId: "art-draft", path: "draft.md", kind: "text",
      reference: "artifact://t/run-venus-1/art-draft", workspacePath: "notes/draft.md",
      size: "1 KB", updatedAt: "", status: "verified",
    }],
    verifier: { status: "passed", checks: [], stdout: "", detail: "" },
    writing: { basePath: "", baseDigest: "", outputPath: "", styleSource: "personal", styleText: "个人：简短", workspaceRoot: ROOT },
    ...overrides,
  } as RunView;
}

function data(service: MockAgentServiceClient) {
  return service as unknown as {
    snapshots: Map<string, RunSnapshot>;
    artifacts: Map<string, ArtifactSummary[]>;
    artifactText: Map<string, string>;
    wsFiles: Map<string, string>;
  };
}

function artifact(runId: string, id: string, path: string): ArtifactSummary {
  return {
    artifactId: id, runId, workspacePath: path, displayName: path.split("/").pop()!,
    reference: `artifact://t/${runId}/${id}`, type: "text", size: 42, digest: "digest",
    exists: true, verified: true, createdRevision: 2, createdAt: "",
  };
}

function seedDraft(service: MockAgentServiceClient, text: string) {
  const state = data(service);
  state.snapshots.set("run-venus-1", {
    tenantId: service.identity.tenantId, sessionId: SESSION,
  } as RunSnapshot);
  state.artifacts.set("run-venus-1", [artifact("run-venus-1", "art-draft", "notes/draft.md")]);
  state.artifactText.set("art-draft", text);
  state.wsFiles.set("notes/draft.md", text);
}

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((done) => { resolve = done; });
  return { promise, resolve };
}

function pickDoc(path: string) {
  fireEvent.click(screen.getByRole("button", { name: new RegExp(path) }));
}

const waitDocs = () => waitFor(() => {
  if (!document.querySelector(".muse-file")) throw new Error("docs not loaded");
});

describe("Venus writing workspace", () => {
  test("an explicit item link opens the named artifact from its producer, even if another Run has the same filename", async () => {
    const service = new MockAgentServiceClient();
    seedDraft(service, "original");
    const normal = runFixture();
    const foreign = runFixture({ runId: "code-attempt", originPlanet: "mars", writing: undefined,
      artifacts: [{ ...normal.artifacts[0]!, artifactId: "other-draft" }] });
    const read = vi.spyOn(service, "readArtifact").mockResolvedValue({ artifactId: "other-draft", reference: "",
      text: "exact delivered document", stale: false, result: "ok" });
    render(<MemoryRouter initialEntries={["/w/venus?run=code-attempt&artifact=other-draft"]}>
      <VenusWorkspace ctx={ctxFor(service, [normal, foreign])} /></MemoryRouter>);
    await screen.findByText("exact delivered document");
    expect(read).toHaveBeenCalledWith({ runId: "code-attempt", sessionId: SESSION, artifactId: "other-draft" });
    expect(read).not.toHaveBeenCalledWith(expect.objectContaining({ artifactId: "art-draft" }));
  });
  test("lists agent artifacts and project files with sources, loads content", async () => {
    const service = new MockAgentServiceClient();
    seedDraft(service, "# 草稿\n\n第一版内容");
    data(service).wsFiles.set("other/draft.md", "第二篇同名文稿");
    const run = runFixture();
    render(<MemoryRouter><VenusWorkspace ctx={ctxFor(service, [run])} /></MemoryRouter>);
    await waitDocs();
    const files = [...document.querySelectorAll(".muse-file")].map((b) => b.textContent);
    // draft.md（Agent 生成）+ spec.md（项目文件）；main.py/util.py 不是文稿
    expect(files.filter((file) => file?.includes("notes/draft.md"))).toHaveLength(1);
    expect(files.some((file) => file?.includes("other/draft.md"))).toBe(true);
    expect(files.some((f) => f?.includes("spec.md"))).toBe(true);
    expect(files.some((f) => f?.includes("main.py"))).toBe(false);
    await waitFor(() => {
      if (!document.body.textContent?.includes("第一版内容")) throw new Error("content not loaded");
    });
    // 生成该版本的 Run 带着风格记录
    expect(document.body.textContent).toContain(t("ven.used-personal"));
  });

  test("personal style saves; project style.md wins when present", async () => {
    const service = new MockAgentServiceClient();
    render(<MemoryRouter><VenusWorkspace ctx={ctxFor(service)} /></MemoryRouter>);
    await waitDocs();
    expect(screen.getByText(t("ven.style-none"))).toBeTruthy();

    const styleButton = screen.getByRole("button", { name: t("ven.create-style") });
    expect(screen.queryByRole("textbox", { name: t("ven.project-style") })).toBeNull();
    const personalToggle = screen.getByText(t("ven.personal-style"));
    const personalPanel = personalToggle.closest("details")!;
    expect(personalPanel.open).toBe(false);
    fireEvent.click(personalToggle);
    expect(personalPanel.open).toBe(true);
    const personalBox = screen.getByRole("textbox", { name: t("ven.personal-style") });
    fireEvent.change(personalBox, { target: { value: "冷静克制" } });
    fireEvent.click(screen.getByRole("button", { name: t("ven.save-style") }));
    await screen.findByText(t("ven.style-personal"));
    expect((service as unknown as { venusStyle: { text: string } }).venusStyle.text).toBe("冷静克制");

    // 创建项目 style.md → 项目层优先生效
    fireEvent.click(personalToggle);
    fireEvent.click(styleButton);
    const projectBox = screen.getByRole("textbox", { name: t("ven.project-style") });
    expect(document.activeElement).toBe(projectBox);
    fireEvent.change(projectBox, { target: { value: "# 项目风格\n\n- 先列验收标准" } });
    fireEvent.click(within(projectBox.closest("details")!).getByRole("button", { name: t("ven.save-style") }));
    await screen.findByText(t("ven.style-project"));
    expect(projectBox.closest("details")!.open).toBe(false);
  });

  test("cancelling a new project style discards the draft without writing a file", async () => {
    const service = new MockAgentServiceClient();
    const write = vi.spyOn(service, "writeWorkspaceFile");
    render(<MemoryRouter><VenusWorkspace ctx={ctxFor(service)} /></MemoryRouter>);
    const create = { name: t("ven.create-style") };
    fireEvent.click(await screen.findByRole("button", create));
    fireEvent.change(screen.getByRole("textbox", { name: t("ven.project-style") }), { target: { value: "未保存" } });
    fireEvent.click(screen.getByRole("button", { name: t("ven.cancel") }));
    expect(screen.queryByRole("textbox", { name: t("ven.project-style") })).toBeNull();
    expect(screen.getByRole("button", create)).toBeTruthy();
    expect(write).not.toHaveBeenCalled();
  });

  test("edits a document and reports conflict without overwriting", async () => {
    const service = new MockAgentServiceClient();
    render(<MemoryRouter><VenusWorkspace ctx={ctxFor(service)} /></MemoryRouter>);
    await waitDocs();
    const spec = [...document.querySelectorAll(".muse-file")].find((b) => b.textContent?.includes("spec.md"))!;
    fireEvent.click(spec);
    await waitFor(() => {
      if (!document.body.textContent?.includes("Draft spec")) throw new Error("spec not loaded");
    });

    fireEvent.click(screen.getByRole("button", { name: t("ven.edit") }));
    const editor = await waitFor(() => {
      const el = document.querySelector(".ven-editor") as HTMLTextAreaElement | null;
      if (!el) throw new Error("editor missing");
      return el;
    });
    // 别处先改了文件 → 旧 digest
    fireEvent.change(editor, { target: { value: "本地新内容" } });
    const svc = service as unknown as { wsFiles: Map<string, string> };
    svc.wsFiles.set("spec.md", "别处已修改的内容");
    fireEvent.click(screen.getByRole("button", { name: t("ven.save") }));
    await waitFor(() => {
      if (!document.body.textContent?.includes(t("ven.conflict"))) throw new Error("conflict not shown");
    });
    expect(svc.wsFiles.get("spec.md")).toBe("别处已修改的内容"); // 未覆盖

    // 重新载入后保存成功
    fireEvent.click(screen.getByRole("button", { name: t("ven.reload") }));
    await waitFor(() => {
      const el = document.querySelector(".ven-editor") as HTMLTextAreaElement | null;
      if (!el || el.value !== "别处已修改的内容") throw new Error("reload failed");
    });
  });

  test("switching documents discards a late edit read even when the files have equal digests", async () => {
    const service = new MockAgentServiceClient();
    data(service).wsFiles.set("a/brief.md", "原文");
    data(service).wsFiles.set("b/brief.md", "原文");
    const read = service.readWorkspaceFile.bind(service);
    const pending = deferred<WorkspaceFileContent>();
    let editingA = false;
    const baseline = { text: "原文", digest: "same-content", redacted: false, workspaceRoot: ROOT };
    vi.spyOn(service, "readWorkspaceFile").mockImplementation((request) => {
      if (request.path === "a/brief.md" && editingA) return pending.promise;
      if (request.path === "b/brief.md") return Promise.resolve({ ...baseline, path: request.path });
      return read(request);
    });
    const write = vi.spyOn(service, "writeWorkspaceFile").mockImplementation(async (request) => ({
      ...baseline, path: request.path, digest: "saved", text: "saved",
    }));
    render(<MemoryRouter><VenusWorkspace ctx={ctxFor(service)} /></MemoryRouter>);
    await screen.findByRole("button", { name: /a\/brief.md/ });
    pickDoc("a/brief.md");
    editingA = true;
    fireEvent.click(screen.getByRole("button", { name: t("ven.edit") }));
    pickDoc("b/brief.md");
    fireEvent.click(screen.getByRole("button", { name: t("ven.edit") }));
    const editor = await screen.findByRole("textbox", { name: t("ven.edit") });
    fireEvent.change(editor, { target: { value: "B 的草稿" } });
    await act(async () => pending.resolve({ ...baseline, path: "a/brief.md" }));
    expect((editor as HTMLTextAreaElement).value).toBe("B 的草稿");
    fireEvent.click(screen.getByRole("button", { name: t("ven.save") }));
    expect(write).toHaveBeenCalledWith({
      sessionId: SESSION, path: "b/brief.md", baseDigest: baseline.digest,
      workspaceRoot: baseline.workspaceRoot, content: "B 的草稿",
    });
  });

  test("a failed read does not open an editor with an empty baseline", async () => {
    const service = new MockAgentServiceClient();
    render(<MemoryRouter><VenusWorkspace ctx={ctxFor(service)} /></MemoryRouter>);
    await screen.findByText(/Draft spec/);
    vi.spyOn(service, "readWorkspaceFile").mockRejectedValue(new Error("read failed"));
    const write = vi.spyOn(service, "writeWorkspaceFile");
    fireEvent.click(screen.getByRole("button", { name: t("ven.edit") }));
    await screen.findByText("read failed");
    expect(screen.queryByRole("button", { name: t("ven.save") })).toBeNull();
    expect(write).not.toHaveBeenCalled();
  });

  test("saving retains edits made in flight and uses the returned digest next time", async () => {
    const service = new MockAgentServiceClient();
    const pending = deferred<WorkspaceFileContent>();
    const write = vi.spyOn(service, "writeWorkspaceFile").mockReturnValue(pending.promise);
    render(<MemoryRouter><VenusWorkspace ctx={ctxFor(service)} /></MemoryRouter>);
    await screen.findByText(/Draft spec/);
    fireEvent.click(screen.getByRole("button", { name: t("ven.edit") }));
    const editor = (await screen.findByRole("textbox", { name: t("ven.edit") })) as HTMLTextAreaElement;
    fireEvent.change(editor, { target: { value: "保存的版本" } });
    fireEvent.click(screen.getByRole("button", { name: t("ven.save") }));
    fireEvent.change(editor, { target: { value: "在途新草稿" } });
    await act(async () => pending.resolve({
      path: "spec.md", text: "saved", digest: "written-digest", workspaceRoot: ROOT, redacted: false,
    }));
    expect(editor.value).toBe("在途新草稿");
    fireEvent.click(screen.getByRole("button", { name: t("ven.save") }));
    expect(write).toHaveBeenLastCalledWith({
      sessionId: SESSION, path: "spec.md", content: "在途新草稿", baseDigest: "written-digest", workspaceRoot: ROOT,
    });
  });

  test("a same-session rebind does not reuse the old project style draft", async () => {
    const service = new MockAgentServiceClient();
    const pending = deferred<WorkspaceFileContent>();
    const read = service.readWorkspaceFile.bind(service);
    const style = { path: "style.md", digest: "same-digest", redacted: false };
    const workspaceA = { ...ctxFor(service), workspacePath: "project-a" };
    const workspaceB = { ...workspaceA, workspacePath: "project-b" };
    let root = "project-a";
    vi.spyOn(service, "readWorkspaceFile").mockImplementation((request) => {
      if (request.path !== "style.md") return read(request);
      if (root === "project-a") return pending.promise;
      return Promise.resolve({ ...style, workspaceRoot: root, text: "B 风格" });
    });
    const write = vi.spyOn(service, "writeWorkspaceFile").mockResolvedValue({
      ...style, workspaceRoot: "project-b", text: "saved", digest: "saved-digest",
    });
    const view = render(<MemoryRouter><VenusWorkspace ctx={workspaceA} /></MemoryRouter>);
    root = "project-b";
    view.rerender(<MemoryRouter><VenusWorkspace ctx={workspaceB} /></MemoryRouter>);
    const projectToggle = await screen.findByText(t("ven.project-style"));
    expect(projectToggle.closest("details")!.open).toBe(false);
    fireEvent.click(projectToggle);
    const editor = screen.getByRole("textbox", { name: t("ven.project-style") }) as HTMLTextAreaElement;
    fireEvent.change(editor, { target: { value: "B 的修改" } });
    await act(async () => pending.resolve({ ...style, workspaceRoot: "project-a", text: "A 的迟到回复" }));
    expect(editor.value).toBe("B 的修改");
    fireEvent.click(within(editor.closest("details")!).getByRole("button", { name: t("ven.save-style") }));
    expect(write).toHaveBeenCalledWith({
      sessionId: SESSION, path: "style.md", content: "B 的修改",
      baseDigest: style.digest, workspaceRoot: "project-b", createOnly: false,
    });
  });

  test.each(["new-version", "no-version"])("revision uses the Run controller and the verified output (%s)", async (delivery) => {
    const service = new MockAgentServiceClient();
    const controller = new RunController(service);
    const start = vi.spyOn(service, "startRun");
    const read = vi.spyOn(service, "readArtifact");
    const baseline = "第一行\n保留行\n结尾";
    seedDraft(service, baseline);
    const base = await service.readWorkspaceFile({ sessionId: SESSION, path: "notes/draft.md" });
    const ctx = ctxFor(service, [runFixture()]);
    const ui = (runs: RunView[]) => (
      <MemoryRouter><VenusWorkspace ctx={{ ...ctx, controller, runs: [...runs, runFixture()] }} /></MemoryRouter>
    );
    const view = render(ui([]));
    const unsubscribe = controller.subscribe(({ runs }) => view.rerender(ui(runs)));
    try {
      await screen.findByText("保留行", { exact: false });
      fireEvent.click(screen.getByRole("button", { name: t("ven.edit-this") }));
      fireEvent.change(screen.getByRole("textbox", { name: t("ven.revise-ph") }), { target: { value: "更紧凑" } });
      fireEvent.click(screen.getByRole("button", { name: t("ven.revise-go") }));

      const revision = await waitFor(() => {
        const run = controller.getState().runs[0];
        expect(run?.originPlanet).toBe("venus");
        expect(run?.status).toBe("active");
        return run!;
      });
      expect(start).toHaveBeenCalledWith(expect.objectContaining({
        sessionId: SESSION, originPlanet: "venus", requestText: "更紧凑",
        writing: { basePath: "notes/draft.md", baseDigest: base.digest, workspaceRoot: ROOT },
      }));
      expect(document.querySelector(".ws-tasks")?.textContent).toContain("更紧凑");

      const state = data(service);
      const snapshot = state.snapshots.get(revision.runId)!;
      const outputPath = snapshot.writing!.outputPath;
      expect(outputPath).toMatch(/^notes\/draft-rev-/);
      state.snapshots.set(revision.runId, { ...snapshot, status: "completed" });
      const other = artifact(revision.runId, "unrelated", "notes/irrelevant.md");
      const version = artifact(revision.runId, "art-v2", outputPath);
      state.artifacts.set(revision.runId, delivery === "new-version" ? [other, version] : [other]);
      state.artifactText.set("art-v2", "第一行\n保留行\n新增段落\n结尾");
      await act(async () => { await controller.refreshRun(revision.runId); });

      if (delivery === "new-version") {
        await waitFor(() => expect(document.querySelector(".ven-diff-line.add")?.textContent).toContain("新增段落"));
        expect(read).toHaveBeenCalledWith({ sessionId: SESSION, runId: revision.runId, artifactId: "art-v2" });
        expect(read).not.toHaveBeenCalledWith(expect.objectContaining({ artifactId: "unrelated" }));
        fireEvent.click(screen.getByRole("button", { name: t("ven.diff-close") }));
        expect(document.querySelector(".ven-diff")).toBeNull();
      } else {
        await screen.findByText(t("ven.revise-failed", { runId: revision.runId }));
        expect(read).not.toHaveBeenCalledWith(expect.objectContaining({ runId: revision.runId }));
      }
    } finally {
      unsubscribe();
      controller.dispose();
    }
  });
});
