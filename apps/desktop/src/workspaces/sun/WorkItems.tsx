import { useCallback, useEffect, useRef, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { workItemLink } from "../../app/artifactLinks";
import { t } from "../../app/i18n";
import type { RunCtx } from "../../app/runCtx";
import { Icon, StatusBadge } from "../../app/ui";
import { pickFolder } from "../../service/tauriBridge";
import type { WorkItemDelivery, WorkItemSummary, WorkspaceSummary } from "../../types/service";
import WorkItemResult from "./WorkItemResult";
import { useInboxQuery } from "./useInboxQuery";

type Props = {
  ctx: RunCtx;
  onChange: () => void;
};
type Action = (operation: () => Promise<unknown>) => Promise<boolean>;
const message = (error: unknown) => error instanceof Error ? error.message : String(error);

export function WorkItemList({ ctx, onChange }: Props) {
  const { service } = ctx;
  const navigate = useNavigate();
  const [limit, setLimit] = useState(100);
  const [listRev, setListRev] = useState(0);
  const list = useCallback(() => service.listWorkItems({ limit }), [service, limit]);
  const { data: items, error } = useInboxQuery(list, 10_000, listRev);
  const [text, setText] = useState("");
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState("");
  const request = useRef("");
  const mounted = useRef(false);
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; }; }, []);

  const readBrief = useCallback(() => service.getMorningBrief({ sinceHours: 24 }), [service]);
  const { data: brief } = useInboxQuery(readBrief, 60_000, 0);

  const [query, setQuery] = useState("");
  const [debouncedQuery, setDebouncedQuery] = useState("");
  useEffect(() => {
    const timer = setTimeout(() => setDebouncedQuery(query.trim()), 300);
    return () => clearTimeout(timer);
  }, [query]);
  const search = useCallback(
    () => debouncedQuery
      ? service.searchWorkItems({ query: debouncedQuery })
      : Promise.resolve(null),
    [service, debouncedQuery],
  );
  const { data: searchResults } = useInboxQuery(search, 30_000, listRev);
  const shown = debouncedQuery ? searchResults ?? undefined : items;

  const [mergeMode, setMergeMode] = useState(false);
  const [mergePrimary, setMergePrimary] = useState<string | null>(null);
  const [mergeError, setMergeError] = useState("");
  const [merging, setMerging] = useState(false);

  async function pickMerge(taskId: string) {
    if (!mergePrimary) { setMergePrimary(taskId); return; }
    if (mergePrimary === taskId) { setMergePrimary(null); return; }
    setMerging(true); setMergeError("");
    try {
      await service.mergeWorkItems({ primaryTaskId: mergePrimary, duplicateTaskId: taskId });
      if (mounted.current) { setMergeMode(false); setMergePrimary(null); setListRev((v) => v + 1); onChange(); }
    } catch (e) {
      setMergeError(message(e));
    } finally { setMerging(false); }
  }

  async function capture() {
    setSaving(true); setSaveError("");
    request.current ||= crypto.randomUUID();
    try {
      const item = await service.createWorkItem({ originalText: text, requestId: request.current });
      if (mounted.current) { onChange(); navigate(workItemLink(item.taskId)); }
    } catch (e) {
      setSaveError(message(e));
    } finally { setSaving(false); }
  }

  const briefActive = brief && (brief.summary || brief.pendingDecisions.length > 0 || brief.notifications.length > 0);

  return <section className="wi-page" aria-label={t("wi.items")}>
    {briefActive && <details className="wi-brief">
      <summary>{t("wi.brief")} · {t("wi.brief-counts", {
        done: brief.completedCount, pending: brief.pendingDecisions.length, failed: brief.failedCount,
      })}</summary>
      {brief.summary && <pre className="wi-brief-summary">{brief.summary}</pre>}
      {brief.notifications.length > 0 && <ul>
        {brief.notifications.map((note, i) => <li key={i}>
          <Link to={workItemLink(note.taskId)}>{note.title || note.taskId}</Link>
          {note.detail && <small> · {note.detail}</small>}
        </li>)}
      </ul>}
    </details>}
    <form className="wi-capture" onSubmit={(e) => { e.preventDefault(); void capture(); }}>
      <textarea aria-label={t("wi.idea")} rows={2} value={text} disabled={saving} placeholder={t("wi.idea")}
        onChange={(e) => { setText(e.target.value); request.current = ""; }} />
      <button className="btn primary" disabled={saving || !text.trim()}><Icon name="plus" size={14} />{t("wi.capture")}</button>
    </form>
    <div className="wi-list-tools">
      <input type="search" aria-label={t("wi.search")} placeholder={t("wi.search")} value={query}
        onChange={(e) => setQuery(e.target.value)} />
      <button type="button" className="btn compact" aria-pressed={mergeMode} onClick={() => {
        setMergeMode((v) => !v); setMergePrimary(null); setMergeError("");
      }}>{t("wi.merge")}</button>
    </div>
    {mergeMode && <p className="wi-merge-hint" role="status">
      {t(mergePrimary ? "wi.merge-pick-dup" : "wi.merge-pick-primary")}
      {merging && " …"}
    </p>}
    {mergeError && <p role="alert">{mergeError}</p>}
    {saveError && <p role="alert">{saveError}</p>}
    {error && <p role="alert">{error}</p>}
    {!items && !error && <p role="status">{t("settings.loading")}</p>}
    {items?.length === 0 && <p className="omni-empty">{t("wi.empty")}</p>}
    {debouncedQuery && searchResults?.length === 0 && <p className="omni-empty">{t("wi.empty")}</p>}
    <ul className="wi-cards" data-merge={mergeMode || undefined}>
      {shown?.map((item) => <li key={item.taskId} data-merge-primary={mergePrimary === item.taskId || undefined}>
        <Link to={workItemLink(item.taskId)} onClick={(e) => {
          if (mergeMode) { e.preventDefault(); void pickMerge(item.taskId); }
        }}>
          <div><strong>{item.goal || item.originalText}</strong>
            {item.repositoryRoot && <small>{item.repositoryRoot}</small>}
            {item.nextStep && <span>{t("wi.next")} · {item.nextStep}</span>}
          </div>
          <em>{t(!item.scopeRequested ? "wi.captured" : !item.verificationCommand ? "wi.await-scope" : item.adoptedVerificationRunId ? "wi.adopted" : "wi.confirmed")}</em>
          <Icon name="chevron-right" size={14} />
        </Link>
      </li>)}
    </ul>
    {!debouncedQuery && items?.length === limit && <button className="btn compact" type="button" onClick={() => setLimit(limit + 100)}>{t("wi.more")}</button>}
  </section>;
}

function ScopeForm({ ctx, item, workspaces, busy, perform, close, planText }: {
  planText?: string;
  ctx: RunCtx; item: WorkItemSummary; workspaces: WorkspaceSummary[]; busy: boolean; perform: Action; close: () => void;
}) {
  const [workspaceId, setWorkspaceId] = useState(item.workspaceId);
  const [picked, setPicked] = useState<WorkspaceSummary | null>(null);
  const [managed, setManaged] = useState(item.aeliaManaged);
  const [goal, setGoal] = useState(item.goal || item.originalText);
  const editor = useRef<HTMLTextAreaElement>(null);
  const [paths, setPaths] = useState(item.allowedPaths.join("\n"));
  const [command, setCommand] = useState(item.verificationCommand);
  const [picking, setPicking] = useState(false);
  const [pickError, setPickError] = useState("");
  const options = workspaces.filter((w) => w.path && (!item.repositoryRoot || w.workspaceId === item.workspaceId || w.path === item.repositoryRoot));
  if (picked && !options.some((w) => w.workspaceId === picked.workspaceId)) options.push(picked);
  const allowedPaths = paths.split("\n").map((p) => p.trim()).filter(Boolean);
  async function chooseProject() {
    setPicking(true); setPickError("");
    try {
      const folder = await pickFolder();
      if (!folder) return;
      const ws = await ctx.service.upsertWorkspace({ sessionId: item.sessionId, workspaceId: folder.path, displayName: folder.name, path: folder.path });
      setPicked(ws); setWorkspaceId(ws.workspaceId);
    } catch (e) { setPickError(message(e)); }
    finally { setPicking(false); }
  }

  return <form onSubmit={async (e) => {
    e.preventDefault();
    if (await perform(() => ctx.service.confirmWorkItem({ taskId: item.taskId, workspaceId, goal, allowedPaths, verificationCommand: command, aeliaManaged: managed }))) close();
  }}>
    <fieldset disabled={busy || picking} className="wi-fields"><legend>{t("wi.goalCard")}</legend>
      <small>{t("wi.goalGuide")}</small>
      <label>{t("wi.goal")}<textarea ref={editor} rows={planText ? 10 : 6} required value={goal} onChange={(e) => setGoal(e.target.value)} /></label>
      <div className="wi-actions">
        {[t("wi.outOfScope"), t("wi.success")].map(label =>
          <button type="button" key={label} className="btn compact" onClick={() => {
            setGoal(goal.trimEnd() + "\n\n" + label + "\n- ");
            editor.current?.focus();
          }}>+ {label}</button>)}
      </div>
      {planText && <button type="button" className="btn compact" disabled={goal.includes(planText)}
        onClick={() => setGoal(goal + "\n\n" + planText)}>{t("wi.planApply")}</button>}
    </fieldset>
    <fieldset disabled={busy || picking} className="wi-fields"><legend>{t("wi.scope")}</legend>
      <label>{t("wi.repo")}<select required value={workspaceId} onChange={(e) => setWorkspaceId(e.target.value)}>
        <option value="">{t("wi.choose")}</option>
        {item.workspaceId && !options.some((w) => w.workspaceId === item.workspaceId) && <option value={item.workspaceId}>{item.repositoryRoot || item.workspaceId}</option>}
        {options.map((w) => <option key={w.workspaceId} value={w.workspaceId}>{w.displayName || w.path} · {w.path}</option>)}
      </select></label>
      {!item.repositoryRoot && <button className="btn compact" type="button" onClick={() => void chooseProject()}>{t("wi.browse")}</button>}
      {pickError && <p role="alert">{pickError}</p>}
      <label>{t("wi.paths")}<textarea required rows={2} placeholder={"src/parser.py\ntests/test_parser.py"} value={paths} onChange={(e) => setPaths(e.target.value)} /></label>
      <label style={{ display: "flex", alignItems: "center" }}>
        <input type="checkbox" style={{ width: "auto" }} checked={managed} onChange={e => setManaged(e.target.checked)} />
        {t("wi.manage")}
      </label>
      <label>{t("wi.command")}<textarea required rows={2} spellCheck={false} value={command} onChange={(e) => setCommand(e.target.value)} /></label>
      <div className="wi-actions">
        <button className="btn primary" disabled={!workspaceId || !goal.trim() || !allowedPaths.length || !command.trim()}>{t("wi.confirm")}</button>
        <button className="btn compact" type="button" disabled={!goal.trim() || goal === item.goal} onClick={async () => {
          if (await perform(() => ctx.service.updateWorkItem({ taskId: item.taskId, goal, nextStep: item.nextStep }))) close();
        }}>{t("wi.save-goal")}</button>
        <button className="btn compact" type="button" onClick={close}>{t("wi.close")}</button>
      </div>
    </fieldset>
  </form>;
}

function NextStep({ item, busy, perform, ctx }: { item: WorkItemSummary; busy: boolean; perform: Action; ctx: RunCtx }) {
  const [draft, setDraft] = useState<string | null>(null);
  return <div className="wi-next">
    <label htmlFor="wi-next">{t("wi.next")}</label>
    {draft === null ? <>
      <span>{item.nextStep || "—"}</span>
      <button type="button" className="btn compact" disabled={busy} onClick={() => setDraft(item.nextStep)}>{t("wi.edit")}</button>
    </> : <form onSubmit={async (e) => {
      e.preventDefault();
      if (await perform(() => ctx.service.updateWorkItem({ taskId: item.taskId, goal: item.goal, nextStep: draft }))) setDraft(null);
    }}>
      <input id="wi-next" disabled={busy} value={draft} onChange={(e) => setDraft(e.target.value)} />
      <button className="btn compact" disabled={busy}>{t("wi.save")}</button>
      <button className="btn compact" type="button" disabled={busy} onClick={() => setDraft(null)}>{t("wi.close")}</button>
    </form>}
  </div>;
}

function dedupeGaps(rawGaps: string[]): string[] {
  const seenGoals = new Set<string>();
  const seenText = new Set<string>();
  const out: string[] = [];
  for (const raw of rawGaps) {
    const trimmed = raw.replace(/；建议下一轮查询：[\s\S]*$/, "").trim();
    if (!trimmed) continue;
    const goalMatch = trimmed.match(/目标\s*(G\d+)/);
    if (goalMatch) seenGoals.add(goalMatch[1]!);
    const dupGoal = trimmed.match(/^目标缺失[：:]\s*(G\d+)/);
    if (dupGoal && seenGoals.has(dupGoal[1]!)) continue;
    if (seenText.has(trimmed)) continue;
    seenText.add(trimmed);
    out.push(trimmed);
  }
  return out;
}

function extractKeyOutput(delivery: WorkItemDelivery) {
  const text = delivery.reportText || "";
  const goals: { id: string; goal: string; covered: boolean }[] = [];
  const recommendations: string[] = [];
  const facts: string[] = [];
  for (const line of text.split("\n")) {
    const tLine = line.trim();
    const gMatch = tLine.match(/^\|\s*(G\d+)\s*\|\s*([^|]+?)\s*\|\s*([^|]+?)\s*\|/);
    if (gMatch) {
      goals.push({ id: gMatch[1]!, goal: gMatch[2]!.trim(), covered: !gMatch[3]!.includes("缺失") });
      continue;
    }
    const rMatch = tLine.match(/^\d+\.\s+\*\*\[霄的建议\]\*\*\s*(.+)$/);
    if (rMatch && recommendations.length < 5) {
      recommendations.push(rMatch[1]!.replace(/\*\*/g, "").trim());
      continue;
    }
    const fMatch = tLine.match(/^-\s+\*\*\[E\d+\s*·\s*[^\]]+\]\*\*\s*(.+)$/);
    if (fMatch && facts.length < 4) {
      facts.push(fMatch[1]!.replace(/\*\*/g, "").trim());
    }
  }
  return {
    goals,
    keyPoints: recommendations.length > 0 ? recommendations : facts,
    gaps: dedupeGaps(delivery.gaps),
  };
}

function DeliveryCard({ delivery, ctx, taskId, perform, canContinue }: {
  delivery: WorkItemDelivery; ctx: RunCtx; taskId: string;
  perform?: Action; canContinue?: boolean;
}) {
  const [open, setOpen] = useState(false);
  const [followup, setFollowup] = useState("");
  const { goals, keyPoints, gaps } = extractKeyOutput(delivery);
  const completed = delivery.status === "completed";
  const cost = `¥${(delivery.costMicroCny / 1e6).toFixed(4)}`;

  return <section className="wi-delivery-card" aria-label={t("wi.deliveryCard")}>
    <button type="button" className="wi-delivery-trigger" aria-expanded={open} onClick={() => setOpen((v) => !v)}>
      <div className="wi-delivery-top">
        <span className="wi-delivery-badge" data-status={delivery.status}>
          {t(completed ? "wi.deliveryDone" : "wi.deliveryPartial")}
        </span>
        <span className="wi-delivery-meta">
          {gaps.length > 0 && <span>{t("wi.deliveryGapsCount", { n: gaps.length })}</span>}
          <span>{cost}</span>
          <span>{t(open ? "wi.deliveryCollapse" : "wi.deliveryDetail")} {open ? "▴" : "›"}</span>
        </span>
      </div>
      <div className="wi-delivery-summary">{delivery.summary}</div>
    </button>
    {open && <div className="wi-delivery-body">
      {goals.length > 0 && <div className="wi-goal-pills">
        {goals.map((g) => <span key={g.id} className="wi-goal-pill" data-covered={g.covered}>
          {g.id} · {g.goal}
        </span>)}
      </div>}
      {keyPoints.length > 0 && <ul className="wi-key-list" aria-label={t("wi.deliveryKeyPoints")}>
        {keyPoints.map((pt, i) => <li key={i}>{pt}</li>)}
      </ul>}
      {gaps.length > 0 ? <details className="wi-gaps-fold">
        <summary>{t("wi.deliveryGapsCount", { n: gaps.length })}</summary>
        <ul>{gaps.map((g, i) => <li key={i}>{g}</li>)}</ul>
      </details> : <small>{t("wi.deliveryNoGaps")}</small>}
      <div className="wi-delivery-foot">
        <span>{t("wi.deliveryCost")} {cost}</span>
        <button type="button" className="btn compact" onClick={() => ctx.openRun(delivery.runId, delivery.sessionId)}>
          {t("wi.deliveryOpen")}
        </button>
      </div>
      {canContinue && perform && <form className="wi-continue" onSubmit={async (e) => {
        e.preventDefault();
        const instruction = followup.trim();
        if (!instruction) return;
        if (await perform(() => ctx.service.continueWorkItem({ taskId, instruction }))) setFollowup("");
      }}>
        <input aria-label={t("wi.continue-placeholder")} placeholder={t("wi.continue-placeholder")}
          maxLength={300} value={followup} onChange={(e) => setFollowup(e.target.value)} />
        <button className="btn compact" disabled={!followup.trim()}>{t("wi.continue-send")}</button>
      </form>}
    </div>}
  </section>;
}

export function WorkItemPage({ ctx, taskId, linkedRun, workspaces, onChange }: Props & {
  taskId: string; linkedRun: string | null; workspaces: WorkspaceSummary[];
}) {
  const { service } = ctx;
  const navigate = useNavigate();
  const read = useCallback(() => service.getWorkItem({ taskId }), [service, taskId]);
  const [revision, setRevision] = useState(0);
  const { data, error, loadedRevision } = useInboxQuery(read, 3000, revision);
  const readNextAction = useCallback(() => service.workItemNextAction({ taskId }), [service, taskId]);
  const { data: nextAction } = useInboxQuery(readNextAction, 10_000, revision);
  const [topic, setTopic] = useState("");
  const [flash, setFlash] = useState(false);
  const [researchTopic, setResearchTopic] = useState("");
  const [researchGoals, setResearchGoals] = useState("");
  const [researchFlash, setResearchFlash] = useState(false);
  const [researchLaunchedRunId, setResearchLaunchedRunId] = useState<string | null>(null);
  const [planner, setPlanner] = useState("deepseek-flash");
  const [coordinator, setCoordinator] = useState("deepseek-flash");
  const [vision, setVision] = useState("");
  const gateway = planner !== "deepseek-flash" || coordinator !== "deepseek-flash";
  const choices = ["deepseek-flash", "kimi-k3", "qwen3.8-max"].map(m => <option key={m}>{m}</option>);
  const plan = data?.plan;
  const planning = plan && ["active", "pending", "cancelling"].includes(plan.status);
  const [editing, setEditing] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const busy = submitting || loadedRevision !== revision;
  const [actionError, setActionError] = useState("");
  const [dispatch, setDispatch] = useState<{ requestId: string; feedbackRunId?: string; resumeRunId?: string } | null>(null);
  const mounted = useRef(false);
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; }; }, []);

  async function perform(operation: () => Promise<unknown>) {
    setSubmitting(true); setActionError("");
    try {
      await operation();
      if (mounted.current) { setRevision((i) => i + 1); onChange(); }
      return true;
    } catch (e) {
      setActionError(message(e));
      return false;
    } finally { setSubmitting(false); }
  }
  const adopted = data?.verifications.find((v) => v.runId === data.item.adoptedVerificationRunId);
  const attempt = linkedRun ? data?.runs.find((r) => r.runId === linkedRun) : data?.runs[0];
  const receipt = attempt && data?.verifications.find((v) => v.runId === attempt.runId);
  const item = data?.item;
  const managedBusy = item?.aeliaManaged && data?.runs.some(r => ["active", "pending", "cancelling", "blocked"].includes(r.status));
  const progress = attempt?.progress;
  const trial = attempt && data?.runs.find(r => r.progress?.trial === attempt.runId);
  const recovered = attempt && data?.runs.find(r => r.progress?.parent === attempt.runId);
  const sessionActive = ctx.runs.some((r) => r.sessionId === ctx.sessionId && ["active", "pending"].includes(r.status));
  const workItemActive = Boolean(planning) || Boolean(data?.runs.some((r) => ["active", "pending"].includes(r.status)));
  const isRunning = sessionActive || workItemActive || (
    researchLaunchedRunId !== null && (data?.delivery?.runId ?? "") === researchLaunchedRunId
  );
  const sawActiveRef = useRef(false);
  useEffect(() => {
    if (sessionActive) {
      sawActiveRef.current = true;
    } else if (researchLaunchedRunId !== null && (sawActiveRef.current || (data?.delivery?.runId ?? "") !== researchLaunchedRunId)) {
      sawActiveRef.current = false;
      setResearchLaunchedRunId(null);
    }
  }, [researchLaunchedRunId, sessionActive, data?.delivery?.runId]);
  const showAdvanced = Boolean(
    editing || dispatch || plan || item?.scopeRequested || item?.verificationCommand || (data?.runs.length ?? 0) > 0,
  );
  function launch(feedbackRunId?: string, resumeRunId?: string, trialRunId?: string) {
    const request = { requestId: crypto.randomUUID(), feedbackRunId, resumeRunId, trialRunId,
      ...(trialRunId && vision && { visionModel: vision }) };
    if (!item?.aeliaManaged && !trialRunId && !(resumeRunId && (progress?.stage === "candidate" || progress?.trial))) return setDispatch(request);
    void perform(async () => {
      const run = await service.startWorkItem({ taskId, ...request, approvedModel: item?.aeliaManaged ? "aelia" : "gpt-6-luna/max" });
      if (mounted.current) navigate(workItemLink(taskId, run.runId), { replace: true });
    });
  }

  return <section className="wi-page" aria-label={t("wi.detail")}>
    <Link className="btn compact" to="/w/sun">‹ {t("wi.items")}</Link>
    {error && <p role="alert">{error}</p>}
    {actionError && <p role="alert">{actionError}</p>}
    {!item && !error && <p role="status">{t("settings.loading")}</p>}
    {item && data && <>
      <header className="wi-minimal-head">
        <h2>{item.goal.split("\n")[0] || item.originalText}</h2>
        {nextAction && nextAction.nextAction !== item.nextStep && <p className="wi-next-action" data-waiting={nextAction.waitingDecision || undefined}>
          {nextAction.nextAction}
        </p>}
        <blockquote aria-label={t("wi.original")}>{item.originalText}</blockquote>
      </header>

      <div className="wi-composer">
        <div className="wi-composer-row">
          <input aria-label={t("wi.researchTopic")} maxLength={160} placeholder={t("wi.researchTopic")}
            disabled={busy || editing} value={researchTopic} onChange={(e) => setResearchTopic(e.target.value)} />
          <label className="wi-flash-chip">
            <input type="checkbox" checked={researchFlash} disabled={busy || editing || !researchTopic.trim()}
              onChange={(e) => setResearchFlash(e.target.checked)} />
            {t("wi.researchFlash")}
          </label>
          <button type="button" className="btn primary" disabled={busy || editing || !researchTopic.trim()} onClick={() => {
            setResearchLaunchedRunId(data.delivery?.runId ?? "");
            void perform(() => ctx.controller.startRun({
              sessionId: ctx.sessionId, originPlanet: "sun", requestText: t("wi.research"),
              metadata: { project_research: {
                task_id: taskId,
                public_topic: researchTopic.trim(),
                collaborative: true,
                allow_flash: researchFlash,
                goal_items: researchGoals.split("\n").map((s) => s.trim()).filter(Boolean),
              } },
            }));
          }}>{t("wi.researchStart")}</button>
        </div>
        <details className="wi-fold-inline">
          <summary>{t("wi.researchGoalsOpt")}</summary>
          <textarea aria-label={t("wi.researchGoals")} rows={2} placeholder={t("wi.researchGoals")}
            disabled={busy || editing} value={researchGoals} onChange={(e) => setResearchGoals(e.target.value)} />
        </details>
      </div>

      {isRunning && <div className="wi-running-wave" role="status" aria-live="polite">
        <span className="wi-running-dot" aria-hidden="true" />
        <span>{t("wi.running")}</span>
        {data.runs.some((r) => ["active", "pending"].includes(r.status)) && <button type="button" className="btn compact"
          disabled={busy} onClick={() => void perform(() => service.stopWorkItem({ taskId }))}>{t("wi.stop-item")}</button>}
      </div>}

      {!isRunning && data.delivery && <DeliveryCard delivery={data.delivery} ctx={ctx} taskId={taskId}
        perform={perform} canContinue={Boolean(item.verificationCommand)} />}

      <details className="wi-advanced-fold" open={showAdvanced || undefined}>
        <summary>{t("wi.moreControls")}</summary>
        <div className="wi-advanced-inner">
          <NextStep item={item} busy={busy} perform={perform} ctx={ctx} />
          <fieldset className="wi-fields" disabled={busy || planning || editing}>
            <legend>{t("wi.plan")}</legend>
            <small>{t("wi.planHint")} {t("wi.publicOnly")}</small>
            <label>{t("wi.planTopic")}<input maxLength={120} value={topic}
              onChange={(e) => { setTopic(e.target.value); setFlash(false); }} /></label>
            <label>{t("wi.planner")}<select value={planner}
              onChange={e => { setPlanner(e.target.value); setFlash(false); }}>{choices}</select></label>
            <label>{t("wi.coordinator")}<select value={coordinator}
              onChange={e => { setCoordinator(e.target.value); setFlash(false); }}>{choices}</select></label>
            <label style={{ display: "flex", alignItems: "center" }}>
              <input type="checkbox" style={{ width: "auto" }} checked={flash} disabled={!topic.trim()}
                onChange={(e) => setFlash(e.target.checked)} />{t("wi.planFlash")} {gateway && t("wi.gateway")}
            </label>
            <button type="button" className="btn compact" onClick={() => void perform(() => ctx.controller.startRun({
              sessionId: ctx.sessionId, originPlanet: "sun", requestText: t("wi.plan"),
              metadata: { project_plan: { task_id: taskId, public_topic: topic.trim(), flash_design_review: flash,
                ...(flash && { planner, coordinator, allow_ogrouter: gateway }) } },
            }))}>{t("wi.planStart")}</button>
          </fieldset>
          {plan && <div className="wi-next">
            <StatusBadge status={plan.status} />
            <button className="btn compact" onClick={() => ctx.openRun(plan.runId, plan.sessionId)}>{t("wi.planRun")}</button>
            {plan.text && <details open><summary>{t("wi.planResult")}</summary>
              <pre style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere", font: "inherit" }}>{plan.text}</pre>
            </details>}
          </div>}
          {editing ? <ScopeForm planText={plan?.text} ctx={ctx} item={item} workspaces={workspaces} busy={busy} perform={perform} close={() => setEditing(false)} /> : <>
            {item.goal && <section className="wi-fields" aria-label={t("wi.goalCard")}>
              <strong>{t(item.verificationCommand ? "wi.handoff" : "wi.goalCard")}</strong>
              <div style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>{item.goal}</div>
              {item.verificationCommand && <small>{t("wi.stop")}</small>}
            </section>}
            {item.repositoryRoot && <dl className="wi-facts">
              <dt>{t("wi.repo")}</dt><dd>{item.repositoryRoot}</dd>
              <dt>{t("wi.baseline")}</dt><dd><code>{item.baselineCommit}</code></dd>
              <dt>{t("wi.paths")}</dt><dd>{item.allowedPaths.join("\n")}</dd>
              <dt>{t("wi.command")}</dt><dd><code>{item.verificationCommand || t("wi.await-scope")}</code></dd>
            </dl>}
            <div className="wi-actions">
              <button className="btn secondary" disabled={busy} onClick={async () => {
                if (item.scopeRequested || await perform(() => service.requestWorkItemScope({ taskId }))) setEditing(true);
              }} type="button">{t(!item.scopeRequested ? "wi.begin" : item.verificationCommand ? "wi.edit-scope" : "wi.confirm")}</button>
              {item.aeliaManaged && <small>{t("wi.managed")}</small>}
              {item.verificationCommand && !dispatch && <button className="btn primary" type="button" disabled={busy || managedBusy}
                onClick={() => launch()}>{t(item.aeliaManaged ? "wi.delegate" : data.runs.length ? "wi.continue" : "wi.dispatch")}</button>}
            </div>
          </>}
          {dispatch && !editing && item.verificationCommand && <section className="wi-version">
            <div><strong>GPT-6 Luna · Max</strong><p>{t("wi.quota")}</p>
              {dispatch.feedbackRunId && <p>{t("wi.rework")} · {dispatch.feedbackRunId}</p>}
              <button className="btn secondary" type="button" disabled={busy} onClick={() => setDispatch(null)}>{t("common.cancel")}</button>
              <button className="btn primary" type="button" disabled={busy} onClick={() => void perform(async () => {
                const run = await service.startWorkItem({ taskId, ...dispatch, approvedModel: "gpt-6-luna/max" });
                setDispatch(null);
                if (mounted.current) navigate(workItemLink(taskId, run.runId), { replace: true });
              })}>{t("wi.authorize")}</button>
            </div>
          </section>}
          {item.baselineCommit && <div className="wi-version">
            <Icon name="layers" /><div><small>{t(adopted ? "wi.adopted-base" : "wi.initial-base")}</small>
            {adopted ? <Link to={workItemLink(taskId, adopted.runId)}><code>{adopted.candidateCommit}</code></Link>
              : <code>{item.baselineCommit}</code>}</div>
          </div>}
          {data.runs.length > 0 && <>
            <h3>{t("wi.attempts")} <small>{data.runs.length}</small></h3>
            <div className="wi-history">{data.runs.map((r) => <Link key={r.runId} to={workItemLink(taskId, r.runId)}
              aria-current={attempt?.runId === r.runId ? "true" : undefined}>
              <code>{r.runId}</code> <StatusBadge status={r.status} /> {adopted?.runId === r.runId && <span>{t("wi.adopted")}</span>}
            </Link>)}</div>
          </>}
          {attempt && <section className="wi-attempt" aria-label={t("wi.result")}>
            {["active", "pending"].includes(attempt.status) && <button type="button" className="btn compact"
              disabled={busy} onClick={() => void perform(() => service.cancelRun({
                sessionId: attempt.sessionId, runId: attempt.runId, requestedBy: service.identity.userId,
              }))}>{t("wstasks.cancel")}</button>}
            {progress && <div className="wi-next">
              <strong>{t("wi.checkpoint")} · {progress.stage} · Luna × {progress.calls}</strong>
              {progress.parent && <Link to={workItemLink(taskId, progress.parent)}>{t("wi.from")} {progress.parent}</Link>}
              {progress.plan && <details><summary>{t("wi.plan")}</summary><pre>{progress.plan}</pre></details>}
              {progress.commit && <code>{progress.commit}</code>}
              {progress.files.length > 0 && <pre>{progress.files.join("\n")}</pre>}
              {progress.report && <details><summary>{t("wi.trialReport")}</summary><pre>{progress.report}</pre></details>}
              {progress.detail && <p>{progress.error} · {progress.detail}</p>}
              {progress.error === "CODEX_QUOTA" && <p>{t("wi.retryAt")} {progress.retryAt || "—"}</p>}
              {recovered ? <Link to={workItemLink(taskId, recovered.runId)}>{t("wi.resumed")}</Link> :
                !receipt && !dispatch && item.verificationCommand && ["failed","cancelled","timed_out"].includes(attempt.status)
                && ["draft","interrupted","planned","candidate","trial","trial_paused"].includes(progress.stage) &&
                <button type="button" className="btn primary" disabled={busy || managedBusy}
                  onClick={() => launch(undefined, attempt.runId)}>
                  {t(progress.trial ? "wi.trialContinue" : progress.stage === "candidate" ? "wi.recheck" : "wi.recover")}
                </button>}
            </div>}
            {receipt?.exitCode === 0 && item.allowedPaths.includes("index.html") && (trial ?
              <Link to={workItemLink(taskId, trial.runId)}>{t("wi.trialReport")}</Link> :
              <><label>{t("wi.mentor")}<select disabled={busy || managedBusy} value={vision} onChange={e => setVision(e.target.value)}>
                <option value="">{t("wi.localOnly")}</option>{choices}
              </select></label>
              {vision && <small>{t("wi.shareWindow")} {vision !== "deepseek-flash" && t("wi.gateway")}</small>}
              <button type="button" className="btn secondary" disabled={busy || managedBusy}
                onClick={() => launch(undefined, undefined, attempt.runId)}>{t(item.aeliaManaged ? "wi.managedTrial" : "wi.trial")}</button></>)}
            {receipt && <><h4>{t(receipt.exitCode === 0 ? "wi.passed" : "wi.failed")}</h4>
              <dl className="wi-facts">
                <dt>{t("wi.base")}</dt><dd><code>{receipt.baseCommit}</code></dd>
                <dt>{t("wi.candidate")}</dt><dd><code>{receipt.candidateCommit}</code></dd>
                <dt>{t("wi.command")}</dt><dd><code>{receipt.command}</code></dd>
                <dt>{t("wi.exit-code")}</dt><dd>{receipt.exitCode}</dd>
              </dl>
              {receipt.exitCode !== 0 && progress?.canRework && !dispatch && !editing && item.verificationCommand && <button className="btn secondary" disabled={busy || managedBusy} type="button"
                onClick={() => launch(receipt.runId)}>{t("wi.rework")}</button>}
              {receipt.exitCode === 0 && adopted?.runId !== receipt.runId && <button className="btn secondary" disabled={busy} type="button"
                onClick={() => void perform(() => service.adoptWorkItemVersion({ taskId, verificationRunId: receipt.runId }))}>{t("wi.adopt")}</button>}
            </>}
            <WorkItemResult key={attempt.runId} ctx={ctx} attempt={attempt} />
          </section>}
        </div>
      </details>
    </>}
  </section>;
}
