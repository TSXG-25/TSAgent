import { useCallback, useEffect, useMemo, useReducer, useState, type FormEvent } from "react";
import { SCENES } from "../../app/scenes";
import { WorkspaceFrame } from "../../design-system/WorkspaceFrame";
import AgentComposer from "../../app/AgentComposer";
import { t } from "../../app/i18n";
import { submitToPlanet } from "../../app/delegate";
import { selectWorkspaceRun, useWorkspaceCurrentRun } from "../../app/workspaceSelection";
import type {
  ApprovalSummary,
  RunEvent,
} from "../../types/service";
import type { RunCtx } from "../../app/runCtx";
import { WorkspaceTasks } from "../../app/WorkspaceTasks";
import { MercuryWindowBoard } from "./windows";
import BrowserPane from "./BrowserPane";

/** Navigator — live browser windows per the implementation plan.
 *  1 view fills the row, 2 split side-by-side, 3 puts one left and two
 *  stacked right, 4 grid 2×2; expanding promotes one pane to full
 *  width. Windows are real browser documents owned by this session's
 *  workbench scope — the frames are CDP screencast, not cards. */
function DesktopTrial({ ctx }: { ctx: RunCtx }) {
  const [sending, setSending] = useState(false);
  const [error, setError] = useState("");
  async function start(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const fields = new FormData(event.currentTarget);
    const value = (name: string) => String(fields.get(name)).trim();
    setSending(true);
    setError("");
    try {
      const runId = await submitToPlanet(ctx, "mercury", value("goal"), [], {
        desktop: { app_name: value("app"), bundle_id: value("bundle"), title: value("title") },
      });
      selectWorkspaceRun(ctx.service.identity.tenantId, ctx.sessionId, "mercury", runId);
    } catch (e) {
      setError(String(e));
    } finally {
      setSending(false);
    }
  }
  return <details className="nav-block">
    <summary className="ws-mod">{t("mer.desktop")} · Qwen4</summary>
    <form onSubmit={start} style={{ display: "grid", gap: 8 }}>
      <small>{t("mer.trial-note")}</small>
      <input required aria-label={t("mer.app-name")} name="app" placeholder={t("mer.app-name")} />
      <input required aria-label="Bundle ID" name="bundle" placeholder="Bundle ID" />
      <input required aria-label={t("mer.window-title")} name="title" placeholder={t("mer.window-title")} />
      <textarea required aria-label={t("mer.trial-goal")} name="goal" placeholder={t("mer.trial-goal")} />
      <button className="btn primary" disabled={sending}>{t("mer.trial-start")}</button>
      {error && <small role="alert">{error}</small>}
    </form>
  </details>;
}

export default function MercuryWorkspace({ ctx }: { ctx: RunCtx }) {
  const { service } = ctx;
  const scene = SCENES[1];
  const currentRun = useWorkspaceCurrentRun(ctx, "mercury");
  const [query, setQuery] = useState("");
  const [expandedId, setExpandedId] = useState<string | null>(null);
  const [steps, setSteps] = useState<{ plan: string; preview: string }[]>([]);
  const [runEvents, setRunEvents] = useState<RunEvent[]>([]);
  const [approvals, setApprovals] = useState<ApprovalSummary[]>([]);
  const [, bump] = useReducer((n: number) => n + 1, 0);

  const board = useMemo(() => new MercuryWindowBoard(service), [service]);

  // One lifecycle per (board, session): listener must be re-attached on
  // every bind because board.stop() clears it — a stale session's
  // windows otherwise linger with no repaint ever arriving. Declared
  // before the polling tick so bind precedes its first refresh.
  useEffect(() => {
    board.listener = () => bump();
    board.bind(ctx.sessionId);
    // The expanded window belongs to the previous session — a stale id
    // would filter the new session's panes down to zero.
    setExpandedId(null);
    return () => board.stop();
  }, [board, ctx.sessionId]);

  // Right rail reads the run's real event stream — tool calls carry
  // their bound view_id, so each action shows the window it drove.
  // The same cadence refreshes window summaries: controller changes
  // (agent acquire / settle / release) reach the UI without a second
  // subscription; board.seq drops responses that land after a re-bind.
  const runId = currentRun?.runId;
  const runActive = currentRun?.status === "active" || currentRun?.status === "pending";
  useEffect(() => {
    setRunEvents([]);
    setApprovals([]);
    let dead = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let after = 0;
    const tick = async () => {
      try {
        if (runId) {
          const batch = await service.readEvents({
            sessionId: ctx.sessionId, runId, afterSequence: after, limit: 200,
          });
          if (dead) return;
          if (batch.length) {
            after = Math.max(...batch.map((e) => e.sequenceNumber));
            setRunEvents((prev) => [...prev, ...batch].slice(-80));
          }
          const pending = await service.listApprovals({
            sessionId: ctx.sessionId, runId, status: "PENDING",
          });
          if (!dead) setApprovals(pending);
        }
        await board.refresh();
      } catch { /* next tick retries */ }
      if (!dead) timer = setTimeout(tick, runActive ? 1200 : 5000);
    };
    void tick();
    return () => { dead = true; if (timer) clearTimeout(timer); };
  }, [service, ctx.sessionId, runId, runActive, board]);

  const decideApproval = useCallback(
    async (approvalId: string, decision: "approve" | "deny") => {
      if (!runId) return;
      await service.decideApproval({
        sessionId: ctx.sessionId,
        runId,
        approvalId,
        decision,
      });
      setApprovals((prev) => prev.filter((a) => a.approvalId !== approvalId));
    },
    [service, ctx.sessionId, runId]
  );

  const windows = board.windows;
  const preview = runEvents.filter((e) => e.eventType === "task_completed").slice(-4);
  const expanded = windows.find((w) => w.summary.viewId === expandedId);
  const shown = expanded ? [expanded] : windows;
  const count = shown.length;

  const doSearch = useCallback(async (e: FormEvent) => {
    e.preventDefault();
    const q = query.trim();
    if (!q) return;
    // Address-bar semantics: a URL navigates the active window (or the
    // first one); anything else opens a new window on the query.
    const url = /^https?:\/\/|^about:|^[\w-]+(\.[\w-]+)+/.test(q)
      ? (/^[\w-]+(\.[\w-]+)+/.test(q) && !/^[a-z]+:/.test(q) ? `https://${q}` : q)
      : "";
    if (url && board.active) {
      setSteps((s) => [...s, { plan: `navigate → ${url}`, preview: "" }]);
      await board.navigate(board.active.summary.viewId, "navigate", url);
    } else {
      const target = url || `https://duckduckgo.com/?q=${encodeURIComponent(q)}`;
      setSteps((s) => [...s, { plan: `open → ${q}`, preview: target }]);
      setExpandedId(null);
      await board.open(target);
    }
  }, [query, board]);

  return (
    <WorkspaceFrame scene={scene}>
      <div className="nav2">
        <div className="nav-main">
          {currentRun && (
            <div className="ws-hud"><span className="hud-mark">◈</span>
              <div className="ws-hud-info"><strong>{currentRun.request?.slice(0, 60) || "Navigator"}</strong>
                <small><code>{currentRun.runId}</code> · {currentRun.status}</small></div>
            </div>
          )}

          <form className="nav-bar" onSubmit={doSearch}>
            <input onChange={(e) => setQuery(e.target.value)} placeholder={t("mer.placeholder")} value={query} />
            <button className="btn primary" type="submit">{t("mer.go")}</button>
            <button className="btn secondary" disabled={windows.length >= 4} title={`${windows.length} / 4`} type="button"
              onClick={() => { setExpandedId(null); void board.open(); }}>{t("mer.new-window")}</button>
          </form>
          {board.err && <p className="omni-empty" style={{ color: "var(--st-danger,#ff5a4f)" }}>{board.err}</p>}
          {board.available === false && <p className="omni-empty">{t("mer.windows-na")}</p>}

          <div className={`nav-grid live count-${count}`}>
            {shown.map((w) => (
              <BrowserPane
                key={w.summary.viewId}
                board={board}
                summary={w.summary}
                active={board.activeViewId === w.summary.viewId}
                expanded={expandedId === w.summary.viewId}
                onSelect={() => { board.activeViewId = w.summary.viewId; bump(); }}
                onExpand={() =>
                  setExpandedId((cur) =>
                    cur === w.summary.viewId ? null : w.summary.viewId,
                  )
                }
              />
            ))}
            {windows.length === 0 && board.available !== false && (
              <section className="nav-view">
                <div className="nav-view-body">
                  <div className="empty-state"><p>{t("mer.empty-view")}</p></div>
                </div>
              </section>
            )}
          </div>

          <div className="nav-foot">
            <div className="nav-vctl" />
            {/* Window ids bind only on same-planet flat sends — @planet
                delegation walks the handoff chain and never carries
                browser windows to another workstation. */}
            <AgentComposer
              ctx={ctx}
              planet="mercury"
              placeholder={t("mer.composer-ph")}
              boundViewIds={() => board.boundIds()}
            />
          </div>
        </div>

        <aside className="nav-side">
          {approvals.length > 0 && (
            <section className="nav-block">
              <h4 className="ws-mod">{t("mer.approvals")}</h4>
              {approvals.map((a) => {
                const vid = String(a.params?.view_id ?? "");
                return (
                  <div className="nav-step" key={a.approvalId}>
                    <code>{vid ? vid.slice(0, 8) : "!"}</code>
                    <span style={{ overflowWrap: "anywhere" }}>{a.action} · {a.scope}</span>
                    <button
                      className="approval-btn"
                      onClick={() => void decideApproval(a.approvalId, "approve")}
                    >
                      {t("mer.approve")}
                    </button>
                    <button
                      className="approval-btn deny"
                      onClick={() => void decideApproval(a.approvalId, "deny")}
                    >
                      {t("mer.deny")}
                    </button>
                  </div>
                );
              })}
            </section>
          )}
          <DesktopTrial key={ctx.sessionId} ctx={ctx} />
          <section className="nav-block">
            <h4 className="ws-mod">{t("mer.plan")}</h4>
            <div className="step-line">
              {runEvents
                .filter((e) => e.eventType === "task_started")
                .map((e) => {
                  const tool = String(e.payload.tool ?? e.payload.verb ?? "");
                  const vid = String(e.payload.view_id ?? "");
                  return (
                    <div className="nav-step" key={e.eventId}>
                      <code>{vid ? vid.slice(0, 8) : "·"}</code>
                      <span>{tool || e.eventType}</span>
                    </div>
                  );
                })}
              {steps.filter((s) => s.plan).map((s, i) => <div className="nav-step" key={`m${i}`}><code>ui</code><span>{s.plan}</span></div>)}
              {runEvents.length === 0 && steps.length === 0 && <p className="omni-empty">{t("mer.no-actions")}</p>}
            </div>
          </section>
          {preview.length > 0 && (
            <section className="nav-block">
              <h4 className="ws-mod">{t("mer.preview")}</h4>
              {preview.map((e) => {
                const vid = String(e.payload.view_id ?? "");
                const status = String(e.payload.status ?? "");
                return (
                  <div className="nav-step" key={e.eventId}>
                    <code>{vid ? vid.slice(0, 8) : "→"}</code>
                    <span>{status}{e.payload.error_code ? ` ${String(e.payload.error_code)}` : ""}</span>
                  </div>
                );
              })}
            </section>
          )}
          <WorkspaceTasks ctx={ctx} planet="mercury" />
        </aside>
      </div>
    </WorkspaceFrame>
  );
}
