// @vitest-environment jsdom
import { afterEach, describe, expect, test, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { t } from "../../src/app/i18n";
import SessionRail from "../../src/workspaces/sun/SessionRail";
import RunThread from "../../src/workspaces/sun/RunThread";
import ApprovalCards from "../../src/workspaces/sun/ApprovalCards";
import { MockAgentServiceClient } from "../../src/service/mockAgentService";
import { rememberRunAttachments } from "../../src/app/runAttachments";
import type { RunCtx } from "../../src/app/runCtx";
import type { RunView } from "../../src/types";
import type { ApprovalSummary, SessionSummary } from "../../src/types/service";

afterEach(cleanup);

// jsdom has no layout engine — scroll targets are no-ops there.
if (!("scrollTo" in Element.prototype)) {
  Object.assign(Element.prototype, { scrollTo: () => {} });
}

function ctxFor(service: MockAgentServiceClient, sessionId: string, extra: Partial<RunCtx> = {}): RunCtx {
  return {
    service,
    sessionId,
    runs: [],
    selectSession: vi.fn(),
    reportError: vi.fn(),
    controller: { refreshRun: vi.fn().mockResolvedValue(undefined), loadTenantCatalog: vi.fn() },
    ...extra,
  } as Partial<RunCtx> as RunCtx;
}

const session = (sessionId: string, planet?: string): SessionSummary => ({
  tenantId: "t",
  sessionId,
  userId: "u",
  createdAt: "2024-01-01T00:00:00Z",
  runCount: 1,
  latestRunId: "",
  latestStatus: "completed",
  latestUpdatedAt: "2024-01-01T00:00:00Z",
  planet,
});

function railProps(service: MockAgentServiceClient, sessions: SessionSummary[]) {
  return {
    ctx: ctxFor(service, "s-omni"),
    sessions,
    titleOf: (sid: string) => `title-${sid}`,
    onNewSession: vi.fn().mockResolvedValue(session("s-new")),
    onSessionsChanged: vi.fn(),
  };
}

describe("SessionRail", () => {
  test("Chat hides workstations and searches only conversation titles", async () => {
    const service = new MockAgentServiceClient([], { tenantId: "t", userId: "u", sessionId: "s-omni" });
    const props = railProps(service, [session("s-omni"), session("s-mars", "mars")]);
    render(<SessionRail {...props} />);

    expect(screen.getByText("title-s-omni")).toBeTruthy();
    expect(screen.queryByText("title-s-mars")).toBeNull();

    fireEvent.change(screen.getByRole("searchbox"), { target: { value: "mars" } });
    expect(screen.queryByText("title-s-mars")).toBeNull();
  });

  test("clicking a session row selects it", () => {
    const service = new MockAgentServiceClient([], { tenantId: "t", userId: "u", sessionId: "s-omni" });
    const props = railProps(service, [session("s-omni")]);
    render(<SessionRail {...props} />);

    fireEvent.click(screen.getByText("title-s-omni"));
    expect(props.ctx.selectSession).toHaveBeenCalledWith("s-omni");
  });

  test("deleting a session requires explicit inline confirmation", () => {
    const service = new MockAgentServiceClient([], { tenantId: "t", userId: "u", sessionId: "s-omni" });
    const props = railProps(service, [session("s-omni")]);
    const { container } = render(<SessionRail {...props} />);

    fireEvent.click(container.querySelector(".omni-sess-del")!);
    const deleteSession = vi.spyOn(service, "deleteSession");
    expect(deleteSession).not.toHaveBeenCalled();
    fireEvent.click(container.querySelector(".chat-remove button:last-child")!);
    expect(deleteSession).toHaveBeenCalledWith(expect.objectContaining({ sessionId: "s-omni" }));
  });
});

const runView = (over: Partial<RunView>): RunView => ({
  runId: "run-1",
  status: "completed",
  request: "fix the parser",
  activeWorkflowId: "",
  createdAt: "2024-01-01T00:00:00Z",
  updatedAt: "2024-01-01T00:00:00Z",
  duration: "",
  sessionId: "s-omni",
  workflows: [],
  artifacts: [],
  events: [],
  conversation: [],
  ...over,
} as RunView);

describe("RunThread", () => {
  test("retrying a previous Chat message edits its text and leaves the original conversation intact", async () => {
    const service = new MockAgentServiceClient([]);
    const ctx = ctxFor(service, "s-omni", { runs: [runView({}), runView({ runId: "run-2", request: "later" })] });
    const branch = vi.spyOn(service, "createSession");
    const send = vi.fn().mockResolvedValue({});
    ctx.controller.startRun = send;
    render(<RunThread ctx={ctx} viewRun={ctx.runs[1]} />);
    fireEvent.click(screen.getAllByRole("button", { name: t("sun.retry-edit") })[0]!);
    const text = screen.getByRole("textbox", { name: t("sun.retry-edit") }) as HTMLTextAreaElement;
    expect(text.value).toBe("fix the parser");
    fireEvent.change(text, { target: { value: "explain the parser" } });
    fireEvent.click(screen.getByRole("button", { name: t("sun.retry-send") }));
    await waitFor(() => expect(ctx.selectSession).toHaveBeenCalled());
    const next = send.mock.calls[0]![0];
    expect(branch).toHaveBeenCalledWith(expect.objectContaining({ forkBeforeRunId: "run-1" }));
    expect(next.sessionId).not.toBe(ctx.sessionId);
    expect(next.requestText).toBe("explain the parser");
    expect(next.metadata).toEqual({ chat_only: true });
    expect(ctx.runs[0]!.request).toBe("fix the parser");
  });
  test("renders the run request and attachments the composer sent", () => {
    const service = new MockAgentServiceClient([], { tenantId: "t", userId: "u", sessionId: "s-omni" });
    rememberRunAttachments("run-1", ["/tmp/spec.py"]);
    const ctx = ctxFor(service, "s-omni", { runs: [runView({})] });
    render(<RunThread ctx={ctx} viewRun={ctx.runs[0]} />);

    expect(screen.getByText("fix the parser")).toBeTruthy();
    expect(screen.getByText("📎 spec.py")).toBeTruthy();
  });
});

describe("ApprovalCards", () => {
  test("approve decides through the service and clears the card error", async () => {
    const service = new MockAgentServiceClient([], { tenantId: "t", userId: "u", sessionId: "s-omni" });
    const decideApproval = vi.spyOn(service, "decideApproval");
    const approval: ApprovalSummary = {
      approvalId: "appr-1", runId: "run-1", action: "file.write", scope: "workspace:/out",
      params: { path: "out/x.md" }, riskLevel: "R1", status: "PENDING",
      decidedBy: "", decidedAt: "", createdAt: "2024-01-01T00:00:00Z",
    };
    const ctx = ctxFor(service, "s-omni");
    const { container } = render(<ApprovalCards approvals={[approval]} ctx={ctx} />);

    fireEvent.click(container.querySelector(".btn.primary")!);
    await waitFor(() => expect(decideApproval).toHaveBeenCalledWith(
      expect.objectContaining({ approvalId: "appr-1", decision: "approve" }),
    ));
  });
});

test("a delayed preview cannot replace the more recently selected document", async () => {
  const service = new MockAgentServiceClient([]);
  const run = runView({ artifacts: ["a", "b"].map(artifactId => ({
    artifactId, path: artifactId + ".md", kind: "text", status: "generated", size: "1", updatedAt: "",
  })) });
  const ctx = ctxFor(service, "s-omni", { runs: [run] });
  const content = (id: string) => ({ artifactId: id, reference: id, text: "body-" + id, stale: false, result: "ok" });
  let release!: () => void;
  const gate = new Promise<void>(resolve => { release = resolve; });
  vi.spyOn(service, "readArtifact").mockImplementationOnce(async () => { await gate; return content("a"); })
    .mockResolvedValueOnce(content("b"));
  const { container } = render(<RunThread ctx={ctx} viewRun={run} />);
  const buttons = container.querySelectorAll(".artifact-acts button[aria-expanded]");
  fireEvent.click(buttons[0]);
  fireEvent.click(buttons[1]);
  await screen.findByText("body-b");
  await act(async () => { release(); });
  expect(screen.queryByText("body-a")).toBeNull();
  expect(screen.getByText("body-b")).toBeTruthy();
});
